from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ovg_crf_mapper.audit import build_audit_record, prompt_hash, write_audit_json
from ovg_crf_mapper.config import Settings, create_provider
from ovg_crf_mapper.guards import (
    is_instruction_text,
    reconcile_disambiguation_checks,
    run_disambiguation_guards,
)
from ovg_crf_mapper.llm.base import LLMError, LLMProvider
from ovg_crf_mapper.llm.openai_provider import apply_disable_thinking
from ovg_crf_mapper.logging_config import attach_run_log_file, field_label
from ovg_crf_mapper.models import SourceField, StandardItem
from ovg_crf_mapper.pii import assert_safe_for_external_api
from ovg_crf_mapper.export_run import (
    assert_coverage,
    assert_export_integrity,
    build_suggestion_rows,
    write_suggestions_csv,
)
from ovg_crf_mapper.performance import (
    build_performance_summary,
    log_ollama_parallel_hint,
    log_prompt_size_guidance,
    needs_two_pass,
)
from ovg_crf_mapper.payload_utils import enforce_schema_link_status
from ovg_crf_mapper.redcap import (
    NON_DATA_FIELD_TYPES,
    is_section_header_only,
)
from ovg_crf_mapper.retrieval import retrieve_candidates, warm_embedding_cache
from ovg_crf_mapper.standard import OVGStandard
from ovg_crf_mapper.store import Store
from ovg_crf_mapper.validate import load_suggester_schema, validate_suggestion

SYSTEM_PROMPT_FILENAME = "ovg_suggester_system_prompt.md"
TR_REF_RE = re.compile(r"TR-\d{3}")
LLM_CACHE_DIR = Path("data/cache/llm")
_llm_cache_lock = threading.Lock()
logger = logging.getLogger(__name__)


def load_system_prompt(standard_dir: str | Path) -> str:
    path = Path(standard_dir) / SYSTEM_PROMPT_FILENAME
    return path.read_text(encoding="utf-8")


def effective_system_prompt(
    base_prompt: str,
    *,
    settings: Settings,
    provider: LLMProvider,
) -> str:
    return apply_disable_thinking(
        base_prompt,
        model_id=provider.model_id,
        disable_thinking=settings.disable_thinking and provider.name == "local",
        provider_name=provider.name,
    )


def source_field_to_dict(field: SourceField) -> dict[str, Any]:
    return {
        "label": field.label,
        "variable": field.variable,
        "form": field.form,
        "section": field.section,
        "choices": field.choices,
        "branching_logic": field.branching_logic,
        "validation": field.validation,
    }


def field_provenance(field: SourceField, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    base: dict[str, Any] = {
        "label_raw": field.label_raw,
        "field_type": field.field_type,
    }
    if extra:
        base.update(extra)
    return base


def _referenced_value_sets(
    candidates: list[StandardItem], standard: OVGStandard
) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in candidates:
        vs = item.value_set
        if vs in seen:
            continue
        seen.add(vs)
        block = standard.value_set_to_prompt_json(vs)
        if block:
            out.append(block)
    return out


def _referenced_transform_rules(
    candidates: list[StandardItem], standard: OVGStandard
) -> list[dict[str, Any]]:
    rule_ids: set[str] = set()
    candidate_vs = {c.value_set for c in candidates}
    for item in candidates:
        if item.transformation_guidance:
            rule_ids.update(TR_REF_RE.findall(item.transformation_guidance))
    for rule_id, node in standard.transform_rules.items():
        if node.get("target") in candidate_vs:
            rule_ids.add(rule_id)
    out: list[dict[str, Any]] = []
    for rid in sorted(rule_ids):
        block = standard.transform_rule_to_prompt_json(rid)
        if block:
            out.append(block)
    return out


def build_user_payload(
    field: SourceField,
    candidates: list[StandardItem],
    standard: OVGStandard,
    *,
    validation_errors: list[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "source_field": source_field_to_dict(field),
        "candidate_items": [
            standard.candidate_item_to_prompt_json(item) for item in candidates
        ],
        "value_sets": _referenced_value_sets(candidates, standard),
        "transform_rules": _referenced_transform_rules(candidates, standard),
    }
    if validation_errors:
        payload["validation_errors"] = validation_errors
    return payload


def field_fingerprint(field: SourceField) -> str:
    """Stable hash of field content for LLM response cache keys."""
    material = {
        **source_field_to_dict(field),
        "field_type": field.field_type,
    }
    blob = json.dumps(material, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def llm_cache_key(
    field: SourceField,
    candidate_ids: list[str],
    model_id: str,
    prompt_hash_value: str,
) -> str:
    parts = "|".join(
        [
            field_fingerprint(field),
            ",".join(sorted(candidate_ids)),
            model_id,
            prompt_hash_value,
        ]
    )
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()


def _legacy_llm_cache_key(
    field: SourceField,
    candidate_ids: list[str],
    model_id: str,
    prompt_hash_value: str,
) -> str:
    """Pre-v2 cache key (variable+form+label); kept for one-release migration."""
    parts = "|".join(
        [
            field.variable,
            field.form,
            field.label,
            ",".join(sorted(candidate_ids)),
            model_id,
            prompt_hash_value,
        ]
    )
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()


def _cache_path(cache_dir: Path, key: str) -> Path:
    return cache_dir / f"{key}.json"


def read_llm_cache(cache_dir: Path, key: str) -> dict[str, Any] | None:
    path = _cache_path(cache_dir, key)
    with _llm_cache_lock:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


def write_llm_cache(cache_dir: Path, key: str, payload: dict[str, Any]) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _cache_path(cache_dir, key)
    with _llm_cache_lock:
        path.write_text(json.dumps(payload), encoding="utf-8")


def _synthetic_non_data_suggestion(field: SourceField) -> dict[str, Any]:
    return {
        "source_field": source_field_to_dict(field),
        "candidate_standard_items": [],
        "suggested_link_type": "doesNotMatch",
        "link_status": "suggested",
        "classification": {
            "role": "study_administration",
            "domain": "DM",
            "domain_secondary": None,
            "intent": "administrative",
        },
        "rationale": _non_data_rationale(field),
        "value_set_mapping": {
            "value_set_id": None,
            "not_derivable": True,
        },
        "conversion": {
            "transform_rule_id": None,
            "formula": None,
            "conditions": None,
            "no_safe_conversion": True,
        },
        "missing_information": [],
        "confidence": "high",
        "recommended_action": "reject",
        "disambiguation_checks": run_disambiguation_guards(field),
    }


def _synthetic_llm_failure_suggestion(
    field: SourceField, error: str
) -> dict[str, Any]:
    return {
        "source_field": source_field_to_dict(field),
        "candidate_standard_items": [],
        "suggested_link_type": "doesNotMatch",
        "link_status": "suggested",
        "classification": {
            "role": "study_administration",
            "domain": "DM",
            "domain_secondary": None,
            "intent": "administrative",
        },
        "rationale": f"LLM request failed after retries: {error}",
        "value_set_mapping": {
            "value_set_id": None,
            "not_derivable": True,
        },
        "conversion": {
            "transform_rule_id": None,
            "formula": None,
            "conditions": None,
            "no_safe_conversion": True,
        },
        "missing_information": ["llm_request_failed"],
        "confidence": "low",
        "recommended_action": "review",
        "disambiguation_checks": run_disambiguation_guards(field),
    }


def _should_skip_llm(field: SourceField) -> bool:
    if is_section_header_only(field):
        return True
    if is_instruction_text(field):
        return True
    return field.field_type.strip().lower() in NON_DATA_FIELD_TYPES


def _non_data_rationale(field: SourceField) -> str:
    if is_section_header_only(field):
        return "Section header only (no field label); not mappable."
    if field.field_type.strip().lower() in NON_DATA_FIELD_TYPES:
        return "Non-data field (descriptive, file, or sql); not mappable."
    return "Instruction or non-data field; not mappable."


def _call_provider(
    field: SourceField,
    provider: LLMProvider,
    standard: OVGStandard,
    schema: dict[str, Any],
    *,
    candidates: list[StandardItem],
    system_prompt: str,
    settings: Settings,
    cache_dir: Path,
    prompt_hash_value: str,
) -> tuple[dict[str, Any], bool]:
    """Call LLM with optional cache. Returns (raw dict, cache_hit)."""
    candidate_ids = [c.standard_id for c in candidates]
    key = llm_cache_key(field, candidate_ids, provider.model_id, prompt_hash_value)
    cached = read_llm_cache(cache_dir, key)
    if cached is None:
        legacy_key = _legacy_llm_cache_key(
            field, candidate_ids, provider.model_id, prompt_hash_value
        )
        cached = read_llm_cache(cache_dir, legacy_key)
        if cached is not None:
            write_llm_cache(cache_dir, key, cached)
            logger.debug("%s — migrated legacy LLM cache entry", field_label(field))
    if cached is not None:
        logger.info("%s — LLM cache hit", field_label(field))
        return cached, True

    logger.info(
        "%s — calling LLM (%s/%s, %d candidates)",
        field_label(field),
        provider.name,
        provider.model_id,
        len(candidates),
    )
    user_payload = build_user_payload(field, candidates, standard)
    assert_safe_for_external_api(field, user_payload, enabled=settings.pii_guard)
    raw = provider.suggest(system_prompt, user_payload, schema)
    write_llm_cache(cache_dir, key, raw)
    return raw, False


def _finish_suggestion(
    field: SourceField,
    raw: dict[str, Any],
    *,
    provider: LLMProvider,
    standard: OVGStandard,
    schema: dict[str, Any],
    settings: Settings,
    candidates: list[StandardItem],
    system_prompt: str,
    provenance: dict[str, Any],
    tag: str,
) -> dict[str, Any]:
    ok, errors = validate_suggestion(raw, schema, standard)

    if not ok:
        logger.warning(
            "%s — validation failed (%d errors), requesting repair",
            tag,
            len(errors),
        )
        provenance["repair_call"] = True
        provenance["cache_hit"] = False
        repair_payload = build_user_payload(
            field, candidates, standard, validation_errors=errors
        )
        assert_safe_for_external_api(
            field, repair_payload, enabled=settings.pii_guard
        )
        try:
            raw = provider.suggest(system_prompt, repair_payload, schema)
        except LLMError as exc:
            logger.error("%s — LLM repair failed: %s", tag, exc)
            provenance["llm_error"] = str(exc)
            suggestion = enforce_schema_link_status(
                _synthetic_llm_failure_suggestion(field, str(exc))
            )
            ok, errors = validate_suggestion(suggestion, schema, standard)
            return {
                "suggestion": suggestion,
                "link_status": "needs_review",
                "errors": errors if not ok else [str(exc)],
                "provenance": provenance,
            }
        ok, errors = validate_suggestion(raw, schema, standard)

    suggestion = reconcile_disambiguation_checks(raw, field)
    ok_after_reconcile, reconcile_errors = validate_suggestion(
        suggestion, schema, standard
    )
    if not ok_after_reconcile:
        ok = False
        errors = reconcile_errors

    operational_status = "suggested" if ok else "needs_review"
    suggestion = enforce_schema_link_status(suggestion)

    link_type = suggestion.get("suggested_link_type", "?")
    action = suggestion.get("recommended_action", "?")
    confidence = suggestion.get("confidence", "?")
    if outcome_errors := (errors if not ok else []):
        logger.warning(
            "%s — done -> %s (%s, %s) errors=%s",
            tag,
            operational_status,
            link_type,
            confidence,
            outcome_errors,
        )
    else:
        logger.info(
            "%s — done -> %s (%s, %s, action=%s)",
            tag,
            operational_status,
            link_type,
            confidence,
            action,
        )

    return {
        "suggestion": suggestion,
        "link_status": operational_status,
        "errors": errors if not ok else [],
        "provenance": provenance,
    }


def suggest_field(
    field: SourceField,
    provider: LLMProvider,
    standard: OVGStandard,
    schema: dict[str, Any],
    *,
    settings: Settings,
    system_prompt: str,
    prompt_hash_value: str,
    cache_dir: Path | None = None,
    candidates: list[StandardItem] | None = None,
) -> dict[str, Any]:
    """Full per-field pipeline: retrieve → LLM → validate → reconcile."""
    tag = field_label(field)
    logger.info("%s — starting", tag)
    cache = cache_dir or LLM_CACHE_DIR

    provenance: dict[str, Any] = {
        "candidate_ids": [],
        "provider": provider.name,
        "model_id": provider.model_id,
        "cache_hit": False,
        "skipped_llm": False,
    }

    if _should_skip_llm(field):
        suggestion = enforce_schema_link_status(_synthetic_non_data_suggestion(field))
        ok, errors = validate_suggestion(suggestion, schema, standard)
        operational_status = "suggested" if ok else "needs_review"
        provenance.update(field_provenance(field, {"skipped_llm": True}))
        logger.info(
            "%s — skipped LLM (non-data field) -> %s",
            tag,
            operational_status,
        )
        return {
            "suggestion": suggestion,
            "link_status": operational_status,
            "errors": errors if not ok else [],
            "provenance": provenance,
        }

    if candidates is None:
        logger.debug("%s — retrieving candidates", tag)
        candidates = retrieve_candidates(
            field,
            standard,
            top_k=settings.top_k_candidates,
            embedding_model=settings.embedding_model,
            cache_dir=settings.embedding_cache_dir,
        )
        candidate_ids = [c.standard_id for c in candidates]
        logger.info(
            "%s — %d candidates: %s",
            tag,
            len(candidates),
            ", ".join(candidate_ids) if candidate_ids else "(none)",
        )

    provenance["candidate_ids"] = [c.standard_id for c in candidates]

    try:
        raw, cache_hit = _call_provider(
            field,
            provider,
            standard,
            schema,
            candidates=candidates,
            system_prompt=system_prompt,
            settings=settings,
            cache_dir=cache,
            prompt_hash_value=prompt_hash_value,
        )
    except LLMError as exc:
        logger.error("%s — LLM failed: %s", tag, exc)
        provenance["llm_error"] = str(exc)
        suggestion = enforce_schema_link_status(
            _synthetic_llm_failure_suggestion(field, str(exc))
        )
        ok, errors = validate_suggestion(suggestion, schema, standard)
        provenance.update(field_provenance(field, {"llm_error": str(exc)}))
        logger.warning(
            "%s — done -> needs_review (LLM error)",
            tag,
        )
        return {
            "suggestion": suggestion,
            "link_status": "needs_review",
            "errors": errors if not ok else [str(exc)],
            "provenance": provenance,
        }

    provenance["cache_hit"] = cache_hit
    return _finish_suggestion(
        field,
        raw,
        provider=provider,
        standard=standard,
        schema=schema,
        settings=settings,
        candidates=candidates,
        system_prompt=system_prompt,
        provenance=provenance,
        tag=tag,
    )


def run_dictionary(
    fields: list[SourceField],
    *,
    settings: Settings,
    provider: LLMProvider,
    standard: OVGStandard,
    run_dir: Path,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Run the suggester over all fields; persist audit + suggestions."""
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    run_path = run_dir / run_id
    run_path.mkdir(parents=True, exist_ok=True)
    run_log = attach_run_log_file(run_path / "run.log")
    started = time.monotonic()

    logger.info(
        "Run %s — %d field(s), provider=%s/%s, concurrency=%d, standard v%s",
        run_id,
        len(fields),
        provider.name,
        provider.model_id,
        max(1, settings.concurrency),
        standard.standard_version,
    )

    base_system_prompt = load_system_prompt(settings.standard_dir)
    system_prompt = effective_system_prompt(
        base_system_prompt,
        settings=settings,
        provider=provider,
    )
    schema = load_suggester_schema(settings.standard_dir)
    phash = prompt_hash(system_prompt)
    llm_cache = settings.llm_cache_dir

    audit = build_audit_record(
        run_id=run_id,
        settings=settings,
        standard=standard,
        system_prompt=system_prompt,
        provider_name=provider.name,
        model_id=provider.model_id,
        field_count=len(fields),
    )
    write_audit_json(run_path, audit)

    store_path = db_path or (run_path / "run.db")
    store = Store(store_path)
    store.insert_run(
        run_id,
        standard_version=standard.standard_version,
        provider=provider.name,
        model_id=provider.model_id,
        params=audit["params"],
        prompt_hash=phash,
        libraries=audit["libraries"],
        started_utc=audit["started_utc"],
    )

    warm_embedding_cache(
        standard,
        model_name=settings.embedding_model,
        cache_dir=settings.embedding_cache_dir,
    )
    log_ollama_parallel_hint(settings, provider)

    llm_fields = [f for f in fields if not _should_skip_llm(f)]
    if llm_fields:
        sample_field = llm_fields[0]
        sample_candidates = retrieve_candidates(
            sample_field,
            standard,
            top_k=settings.top_k_candidates,
            embedding_model=settings.embedding_model,
            cache_dir=settings.embedding_cache_dir,
        )
        sample_payload = build_user_payload(
            sample_field, sample_candidates, standard
        )
        log_prompt_size_guidance(
            max_user_payload_chars=len(
                json.dumps(sample_payload, ensure_ascii=False, separators=(",", ":"))
            ),
            system_prompt_chars=len(system_prompt),
            num_ctx=settings.num_ctx,
        )

    def process_field(field: SourceField) -> dict[str, Any]:
        return suggest_field(
            field,
            provider,
            standard,
            schema,
            settings=settings,
            system_prompt=base_system_prompt,
            prompt_hash_value=phash,
            cache_dir=llm_cache,
        )

    workers = max(1, settings.concurrency)
    logger.info("Processing fields (workers=%d)...", workers)
    if workers == 1:
        outcomes = [process_field(field) for field in fields]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(process_field, fields))

    two_pass_reruns = 0
    if settings.two_pass:
        rerun_indices = [
            idx
            for idx, outcome in enumerate(outcomes)
            if needs_two_pass(outcome)
        ]
        if rerun_indices:
            slow_settings = settings.model_copy(update={"disable_thinking": False})
            slow_provider = create_provider(slow_settings)
            slow_system_prompt = effective_system_prompt(
                base_system_prompt,
                settings=slow_settings,
                provider=slow_provider,
            )
            slow_phash = prompt_hash(slow_system_prompt)
            logger.info(
                "Two-pass: re-running %d field(s) with thinking enabled",
                len(rerun_indices),
            )
            for idx in rerun_indices:
                field = fields[idx]
                outcomes[idx] = suggest_field(
                    field,
                    slow_provider,
                    standard,
                    schema,
                    settings=slow_settings,
                    system_prompt=base_system_prompt,
                    prompt_hash_value=slow_phash,
                    cache_dir=llm_cache,
                )
                outcomes[idx]["provenance"]["two_pass"] = True
                two_pass_reruns += 1

    results: list[dict[str, Any]] = []
    fields_by_key = {
        (f.variable, f.form): {
            "field_type": f.field_type,
            "label_raw": f.label_raw,
        }
        for f in fields
    }
    for field, outcome in zip(fields, outcomes):
        payload = enforce_schema_link_status(outcome["suggestion"])
        store.insert_suggestion(
            run_id,
            variable=field.variable,
            form=field.form,
            payload=payload,
            link_status=outcome["link_status"],
            errors=outcome.get("errors"),
            provenance=outcome.get("provenance"),
        )
        results.append(
            {
                "variable": field.variable,
                "form": field.form,
                "link_status": outcome["link_status"],
                "recommended_action": payload.get("recommended_action"),
                "provenance": outcome.get("provenance", {}),
                "errors": outcome.get("errors", []),
            }
        )

    assert_coverage(len(fields), len(results))
    export_rows = build_suggestion_rows(
        store, run_id, fields_by_key=fields_by_key
    )
    assert_export_integrity(export_rows)
    write_suggestions_csv(run_path / "export.csv", export_rows)
    logger.info(
        "Coverage OK: %d fields in, %d rows out; export.csv written",
        len(fields),
        len(export_rows),
    )

    store.close()

    elapsed = time.monotonic() - started
    performance = build_performance_summary(
        elapsed_seconds=elapsed,
        field_count=len(fields),
        results=results,
        concurrency=workers,
        settings=settings,
        two_pass_reruns=two_pass_reruns,
    )
    summary_path = run_path / "summary.json"
    summary_path.write_text(
        json.dumps(
            {"run_id": run_id, "performance": performance, "results": results},
            indent=2,
        ),
        encoding="utf-8",
    )

    status_counts: dict[str, int] = {}
    for row in results:
        status_counts[row["link_status"]] = status_counts.get(row["link_status"], 0) + 1
    status_summary = ", ".join(f"{k}={v}" for k, v in sorted(status_counts.items()))
    logger.info(
        "Run %s complete in %.1fs — %s; skipped_llm=%d, llm_calls=%d, "
        "cache_hits=%d, llm_failures=%d, two_pass_reruns=%d",
        run_id,
        elapsed,
        status_summary or "no fields",
        performance["skipped_llm"],
        performance["llm_calls"],
        performance["cache_hits"],
        performance["llm_failures"],
        performance["two_pass_reruns"],
    )
    logger.info("Output -> %s", run_path)
    logger.info("Run log -> %s", run_path / "run.log")
    logger.info("Report CSV -> %s (one row per field)", run_path / "export.csv")

    logging.getLogger().removeHandler(run_log)
    run_log.close()

    return {
        "run_id": run_id,
        "run_dir": str(run_path),
        "db_path": str(store_path),
        "results": results,
        "audit": audit,
        "performance": performance,
    }
