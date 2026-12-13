"""Execute validation then the 30-case W/F/S run."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_llm_semantics.config import Condition
from ch5_llm_semantics.instrument import load_instrument
from ch5_llm_semantics.predicates import apply_predicates, validate_instrument_output
from ch5_llm_semantics.providers import parse_response_text
from ch5_llm_semantics.schemas import AssessmentResponse, ExecutionStatus
from ovg_crf_mapper.provenance.hashing import hash_mapping, hash_text
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

from ch5_supp_wfs import (
    ALIGNMENT_SCHEMA_VERSION,
    CLASSIFICATION_SCHEMA_VERSION,
    LINK_SCHEMA_VERSION,
    PROMPT_VERSION,
    REQUIRED_DIGEST,
    REQUIRED_MODEL,
    RUN_ID,
)
from ch5_supp_wfs.llm import (
    D4Q_TRIGGER,
    alignment_schema,
    candidate_item_view,
    classification_messages,
    classification_schema,
    contains_gold,
    final_status,
    link_messages,
    link_schema,
    load_completed_ids,
    model_candidate,
    one_transport_retry,
    ollama_structured,
    ovg_messages,
    pointers_valid,
    run_synthetic_verification,
    verify_digest,
    visible_ids,
)
from ch5_supp_wfs.paths import EXPERIMENT_DIR, WORKBOOK
from ch5_supp_wfs.pipeline import build_representations

ARMS = (Condition.W, Condition.F, Condition.S)


def _axis_ok(axis: dict[str, Any], vocab: set[str]) -> tuple[bool, bool]:
    basis = axis.get("decision_basis")
    value = axis.get("value")
    ambiguous = axis.get("ambiguous_between") or []
    if basis == "assigned":
        return value in vocab, value in vocab
    if basis == "ambiguous_between":
        return bool(ambiguous) and all(item in vocab for item in ambiguous), False
    return value is None, False


def score_classification(parsed: dict[str, Any], model: LoadedReferenceModel, rendering: Any) -> dict[str, Any]:
    vocabs = {
        "role": set(model.roles),
        "domain": set(model.domains),
        "intent": set(model.intents),
    }
    instrument_ok = True
    pointer_ok = True
    determinate: dict[str, bool] = {}
    for axis_name in ("role", "domain", "intent"):
        axis = parsed.get(axis_name) or {}
        ok, det = _axis_ok(axis, vocabs[axis_name])
        instrument_ok = instrument_ok and ok
        determinate[axis_name] = det
        pointer_ok = pointer_ok and pointers_valid(list(axis.get("evidence_pointers") or []), rendering)
    return {
        "instrument_valid": instrument_ok,
        "evidence_pointer_valid": pointer_ok,
        "determinate": determinate,
    }


def record_base(
    *,
    unit_id: str,
    occurrence_id: str,
    arm: str,
    task: str,
    messages: list[dict[str, str]],
    call: dict[str, Any],
    extra: dict[str, Any],
) -> dict[str, Any]:
    prompt = "\n".join(item["content"] for item in messages)
    return {
        "run_id": RUN_ID,
        "unit_id": unit_id,
        "source_occurrence_id": occurrence_id,
        "arm": arm,
        "task": task,
        "model_name": REQUIRED_MODEL,
        "model_digest": REQUIRED_DIGEST,
        "model_settings": {
            "temperature": 0,
            "think": False,
            "max_output_tokens": 3000,
            "context_length": 8192,
            "structured_json": True,
        },
        "prompt_version": PROMPT_VERSION,
        "input_hash": hash_text(prompt),
        "gold_in_prompt": contains_gold(prompt),
        "raw_response": call.get("raw_text"),
        "parsed_response": call.get("parsed"),
        "schema_valid": call.get("schema_valid"),
        "transport_status": call.get("transport_status"),
        "error": call.get("error"),
        "done_reason": call.get("done_reason"),
        "eval_count": call.get("eval_count"),
        "retried_transport": call.get("retried_transport", False),
        **extra,
    }


def execute_classification(row: dict[str, Any], model: LoadedReferenceModel, candidate: Any) -> list[dict[str, Any]]:
    path = EXPERIMENT_DIR / "classification_outputs.jsonl"
    done = load_completed_ids(path)
    schema = classification_schema(sorted(model.roles), sorted(model.domains), sorted(model.intents))
    out = []
    for arm in ARMS:
        unit_id = f"classify:{row['source_occurrence_id']}:{arm.value}"
        if unit_id in done:
            continue
        rendering = row["renderings"][arm.value]
        messages = classification_messages(
            rendering,
            roles=sorted(model.roles),
            domains=sorted(model.domains),
            intents=sorted(model.intents),
        )
        call = one_transport_retry(
            ollama_structured(
                messages=messages, schema=schema, candidate=candidate, max_output_tokens=1024
            ),
            lambda m=messages: ollama_structured(
                messages=m, schema=schema, candidate=candidate, max_output_tokens=1024
            ),
        )
        parsed = call.get("parsed") if isinstance(call.get("parsed"), dict) else None
        scored = (
            score_classification(parsed, model, rendering)
            if parsed
            else {"instrument_valid": False, "evidence_pointer_valid": False, "determinate": {}}
        )
        rec = record_base(
            unit_id=unit_id,
            occurrence_id=row["source_occurrence_id"],
            arm=arm.value,
            task="classification",
            messages=messages,
            call=call,
            extra={
                "schema_version": CLASSIFICATION_SCHEMA_VERSION,
                "instrument_valid": scored["instrument_valid"],
                "evidence_pointer_valid": scored["evidence_pointer_valid"],
                "determinate": scored["determinate"],
                "final_execution_status": final_status(
                    transport=call["transport_status"],
                    schema_valid=bool(call.get("schema_valid") and parsed),
                    instrument_valid=scored["instrument_valid"],
                    pointer_valid=scored["evidence_pointer_valid"],
                ),
            },
        )
        append_and_collect(path, rec, out)
    return out


def execute_ovg(
    row: dict[str, Any],
    pool: dict[str, Any],
    model: LoadedReferenceModel,
    instrument: Any,
    candidate: Any,
) -> list[dict[str, Any]]:
    path = EXPERIMENT_DIR / "ovg_alignment_outputs.jsonl"
    done = load_completed_ids(path)
    schema = alignment_schema()
    views = [candidate_item_view(model, item["reference_item_id"]) for item in pool["ovg_candidates"]]
    allowed_ids = {item["reference_item_id"] for item in pool["ovg_candidates"]}
    out = []
    prompt_instrument = instrument.prompt_instrument()
    for arm in ARMS:
        unit_id = f"ovg:{row['source_occurrence_id']}:{arm.value}"
        if unit_id in done:
            continue
        rendering = row["renderings"][arm.value]
        allowed_refs = visible_ids(rendering)
        messages = ovg_messages(rendering, candidates=views, instrument=prompt_instrument)
        call = one_transport_retry(
            ollama_structured(messages=messages, schema=schema, candidate=candidate),
            lambda m=messages: ollama_structured(messages=m, schema=schema, candidate=candidate),
        )
        parsed = call.get("parsed") if isinstance(call.get("parsed"), dict) else None
        instrument_valid = False
        pointer_valid = False
        derived = None
        selected = None
        assessment = None
        if parsed:
            selected = parsed.get("selected_reference_item_id")
            if selected and selected not in allowed_ids:
                instrument_valid = False
            try:
                assessment = parse_response_text(json.dumps({"dimensions": parsed.get("dimensions")}))
                failure = validate_instrument_output(
                    assessment,
                    d4q_trigger_state=D4Q_TRIGGER,
                    visible_fact_ids=allowed_refs,
                )
                pointer_valid = failure != ExecutionStatus.INVALID_EVIDENCE_POINTER
                instrument_valid = failure is None and (not selected or selected in allowed_ids)
                if selected and selected in allowed_ids and failure is None:
                    pred = apply_predicates(
                        assessment,
                        model=model,
                        occurrence_id=row["persisted_occurrence_id"],
                        target_standard_id=selected,
                        d4q_trigger_state=D4Q_TRIGGER,
                        visible_fact_ids=allowed_refs,
                    )
                    derived = pred.as_dict()
                    instrument_valid = pred.status is ExecutionStatus.VALID
            except Exception as exc:
                derived = {"error": str(exc)}
                instrument_valid = False
        rec = record_base(
            unit_id=unit_id,
            occurrence_id=row["source_occurrence_id"],
            arm=arm.value,
            task="ovg_alignment",
            messages=messages,
            call=call,
            extra={
                "schema_version": ALIGNMENT_SCHEMA_VERSION,
                "instrument_valid": instrument_valid,
                "evidence_pointer_valid": pointer_valid,
                "selected_reference_item_id": selected,
                "routing": None if not parsed else parsed.get("routing"),
                "derived_correspondence": derived,
                "candidate_ids": sorted(allowed_ids),
                "final_execution_status": final_status(
                    transport=call["transport_status"],
                    schema_valid=bool(call.get("schema_valid") and parsed),
                    instrument_valid=instrument_valid,
                    pointer_valid=pointer_valid,
                ),
            },
        )
        append_and_collect(path, rec, out)
    return out


def execute_links(
    row: dict[str, Any],
    pool: dict[str, Any],
    model: LoadedReferenceModel,
    instrument: Any,
    candidate: Any,
    candidate_renderings: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    path = EXPERIMENT_DIR / "repository_link_outputs.jsonl"
    done = load_completed_ids(path)
    schema = link_schema()
    prompt_instrument = instrument.prompt_instrument()
    out = []
    for arm in ARMS:
        unit_ids = {
            scope: f"repo:{row['source_occurrence_id']}:{arm.value}:{scope}"
            for scope in ("same_upload", "cross_repository")
        }
        if all(unit_id in done for unit_id in unit_ids.values()):
            continue
        rendering = row["renderings"][arm.value]
        allowed_refs = visible_ids(rendering)
        cands_by_scope: dict[str, list[dict[str, Any]]] = {}
        all_cands: list[dict[str, Any]] = []
        for scope in ("same_upload", "cross_repository"):
            scoped = []
            for item in pool.get(scope) or []:
                occ_id = item["occurrence_id"]
                cand_render = (candidate_renderings.get(occ_id) or {}).get(arm.value)
                payload = {
                    "candidate_occurrence_id": occ_id,
                    "candidate_scope": scope,
                    "form": item.get("form"),
                    "section": item.get("section"),
                    "question_id": item.get("question_id"),
                    "representation": cand_render.text if cand_render is not None else item.get("wording"),
                }
                scoped.append(payload)
                all_cands.append(payload)
            cands_by_scope[scope] = scoped
        if not all_cands:
            for scope, unit_id in unit_ids.items():
                if unit_id in done:
                    continue
                rec = record_base(
                    unit_id=unit_id,
                    occurrence_id=row["source_occurrence_id"],
                    arm=arm.value,
                    task="repository_link",
                    messages=[{"role": "system", "content": "none"}, {"role": "user", "content": "none"}],
                    call={
                        "transport_status": "ok",
                        "raw_text": "",
                        "parsed": {"assessments": []},
                        "schema_valid": True,
                        "error": None,
                        "done_reason": None,
                        "eval_count": 0,
                    },
                    extra={
                        "schema_version": LINK_SCHEMA_VERSION,
                        "instrument_valid": True,
                        "evidence_pointer_valid": True,
                        "candidate_scope": scope,
                        "derived": [],
                        "final_execution_status": "completed",
                        "skipped_empty_pool": True,
                    },
                )
                append_and_collect(path, rec, out)
            continue
        messages = link_messages(
            rendering, all_cands, instrument=prompt_instrument, scope="same_upload+cross_repository"
        )
        call = one_transport_retry(
            ollama_structured(messages=messages, schema=schema, candidate=candidate),
            lambda m=messages: ollama_structured(messages=m, schema=schema, candidate=candidate),
        )
        parsed = call.get("parsed") if isinstance(call.get("parsed"), dict) else None
        assessments = list(parsed.get("assessments") or []) if parsed else []
        by_cid = {item.get("candidate_occurrence_id"): item for item in assessments}
        for scope, unit_id in unit_ids.items():
            if unit_id in done:
                continue
            scoped = cands_by_scope[scope]
            derived_rows = []
            instrument_valid = bool(parsed) or not scoped
            pointer_valid = bool(parsed) or not scoped
            seen = set()
            for cand in scoped:
                cid = cand["candidate_occurrence_id"]
                assessment = by_cid.get(cid)
                if assessment is None:
                    instrument_valid = False
                    derived_rows.append({"candidate_occurrence_id": cid, "error": "missing_from_model_output"})
                    continue
                seen.add(cid)
                try:
                    resp = parse_response_text(json.dumps({"dimensions": assessment.get("dimensions")}))
                    failure = validate_instrument_output(
                        resp,
                        d4q_trigger_state=D4Q_TRIGGER,
                        visible_fact_ids=allowed_refs,
                    )
                    if failure is ExecutionStatus.INVALID_EVIDENCE_POINTER:
                        pointer_valid = False
                    pred = None
                    if failure is None:
                        pred = apply_predicates(
                            resp,
                            model=model,
                            occurrence_id=row["persisted_occurrence_id"],
                            target_standard_id=str(cid),
                            d4q_trigger_state=D4Q_TRIGGER,
                            visible_fact_ids=allowed_refs,
                        )
                        if pred.status is not ExecutionStatus.VALID:
                            instrument_valid = False
                    else:
                        instrument_valid = False
                    derived_rows.append(
                        {
                            "candidate_occurrence_id": cid,
                            "instrument_status": None if failure is None else failure.value,
                            "derived": None if pred is None else pred.as_dict(),
                        }
                    )
                except Exception as exc:
                    instrument_valid = False
                    derived_rows.append({"candidate_occurrence_id": cid, "error": str(exc)})
            rec = record_base(
                unit_id=unit_id,
                occurrence_id=row["source_occurrence_id"],
                arm=arm.value,
                task="repository_link",
                messages=messages,
                call=call,
                extra={
                    "schema_version": LINK_SCHEMA_VERSION,
                    "instrument_valid": instrument_valid,
                    "evidence_pointer_valid": pointer_valid,
                    "candidate_scope": scope,
                    "derived": derived_rows,
                    "combined_call": True,
                    "final_execution_status": final_status(
                        transport=call["transport_status"] if scoped else "ok",
                        schema_valid=bool(call.get("schema_valid") and parsed) if scoped else True,
                        instrument_valid=instrument_valid,
                        pointer_valid=pointer_valid,
                    ),
                },
            )
            append_and_collect(path, rec, out)
    return out


def append_and_collect(path: Path, rec: dict[str, Any], out: list[dict[str, Any]]) -> None:
    from ch5_supp_wfs.llm import append_jsonl

    append_jsonl(path, rec)
    out.append(rec)
    print(
        f"{rec.get('unit_id')} {rec.get('final_execution_status')} "
        f"transport={rec.get('transport_status')} schema={rec.get('schema_valid')} "
        f"instrument={rec.get('instrument_valid')} eval={rec.get('eval_count')}",
        flush=True,
    )


def write_validation_report(
    *,
    synthetic: dict[str, Any],
    pilot: list[dict[str, Any]],
    parity_ok: bool,
    gold_free: bool,
) -> Path:
    path = EXPERIMENT_DIR / "execution_validation_report.md"
    lines = [
        "# Execution validation report",
        "",
        f"Run ID: `{RUN_ID}`",
        "",
        "## Synthetic structured-output verification",
        "",
        f"- digest verified: `{synthetic.get('digest_verified')}`",
        f"- inference completed: `{synthetic.get('inference_completed')}`",
        f"- transport: `{synthetic.get('transport_status') or (synthetic.get('call') or {}).get('transport_status')}`",
        "",
        "## One real occurrence × W/F/S",
        "",
    ]
    for rec in pilot:
        lines.append(
            f"- `{rec['unit_id']}` status={rec.get('final_execution_status')} "
            f"transport={rec.get('transport_status')} schema={rec.get('schema_valid')} "
            f"instrument={rec.get('instrument_valid')} pointers={rec.get('evidence_pointer_valid')} "
            f"truncated={rec.get('done_reason') == 'length'} gold_in_prompt={rec.get('gold_in_prompt')}"
        )
    lines.extend(
        [
            "",
            f"F/S factual parity for the selected cohort: `{parity_ok}`",
            f"No human gold tokens in pilot prompts: `{gold_free}`",
            "",
            "The full cohort is started only when synthetic verification succeeds, the pilot "
            "is schema-valid without truncation, F/S parity holds, and prompts contain no gold.",
            "",
            "Technical notes: (1) W evidence pointers may name the wording field or a span "
            "of the supplied wording (`wording: …`). (2) S pointers may name structured "
            "paths or `field: value` spans, including nested keys such as "
            "`validation_error_message`. A pilot that failed only on that S pointer rule "
            "was discarded for the classification condition and rerun after the validator "
            "change. Valid OVG pilot outputs were retained. Runtime: num_ctx=8192, "
            "keep_alive=-1, Ollama flash attention + q8 KV cache, classification "
            "num_predict=1024, repository same-upload and cross-repository assessed in one "
            "call. Runtime uses local `qwen3:8b` Q4_K_M because `qwen3.6:27b` does not fit "
            "this 12 GB laptop GPU and was not completing the 30-case set in a usable time. "
            "This is a local-LLM capability check, not a comparison of Ollama model sizes. "
            "The 27B pilot outputs are archived under `superseded_27b_pilot/` and are not "
            "the scientific result.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def run_pilot(built: list[dict[str, Any]], model: LoadedReferenceModel, pools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidate = model_candidate()
    instrument = load_instrument(WORKBOOK, d4q_trigger_state=D4Q_TRIGGER)
    first = built[0]
    pool = next(item for item in pools if item["source_occurrence_id"] == first["source_occurrence_id"])
    records = []
    records.extend(execute_classification(first, model, candidate))
    records.extend(execute_ovg(first, pool, model, instrument, candidate))
    return records


def run_full(
    built: list[dict[str, Any]],
    model: LoadedReferenceModel,
    pools: list[dict[str, Any]],
    candidate_renderings: dict[str, dict[str, Any]],
) -> None:
    candidate = model_candidate()
    instrument = load_instrument(WORKBOOK, d4q_trigger_state=D4Q_TRIGGER)
    pool_by_id = {item["source_occurrence_id"]: item for item in pools}
    for row in built:
        execute_classification(row, model, candidate)
        execute_ovg(row, pool_by_id[row["source_occurrence_id"]], model, instrument, candidate)
        execute_links(
            row,
            pool_by_id[row["source_occurrence_id"]],
            model,
            instrument,
            candidate,
            candidate_renderings,
        )
