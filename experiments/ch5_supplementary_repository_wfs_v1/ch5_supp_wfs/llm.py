"""Minimum Ollama adapters for classification, OVG routing, and repository links."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_llm_semantics.config import Condition, ModelCandidate, ProviderKind
from ch5_llm_semantics.fixtures import make_occurrence, synthetic_bundle
from ch5_llm_semantics.instrument import load_instrument
from ch5_llm_semantics.predicates import apply_predicates, validate_instrument_output
from ch5_llm_semantics.prompts import common_instructions
from ch5_llm_semantics.providers import (
    json_schema,
    parse_response_text,
    _ollama_json_get,
    _ollama_json_post,
)
from ch5_llm_semantics.schemas import AssessmentResponse, ExecutionStatus, TransportStatus
from ovg_crf_mapper.contracts.validation import use_reference_model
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
from ch5_supp_wfs.paths import EXPERIMENT_DIR, WORKBOOK

D4Q_TRIGGER = "incompatible"
GOLD_LEAK_TOKENS = (
    "human_role",
    "human_domain",
    "human_intent",
    "human_reference_decision",
    "human_reference_item_id",
    "reviewer_a",
    "reviewer_b",
    "gold_label",
    "adjudicated",
)


def model_candidate() -> ModelCandidate:
    return ModelCandidate(
        provider=ProviderKind.OLLAMA,
        requested_id=REQUIRED_MODEL,
        display_name=REQUIRED_MODEL,
        endpoint="http://127.0.0.1:11434",
        local=True,
        max_output_tokens=3000,
        context_length=8192,
        disable_thinking=True,
        temperature=0.0,
        request_timeout_seconds=600.0,
    )


def verify_digest() -> dict[str, Any]:
    candidate = model_candidate()
    endpoint = (candidate.endpoint or "http://127.0.0.1:11434").rstrip("/")
    payload = _ollama_json_get(f"{endpoint}/api/tags", candidate.request_timeout_seconds)
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise RuntimeError("Ollama /api/tags did not return a models list")
    matches = [
        item
        for item in models
        if isinstance(item, dict)
        and str(item.get("name") or item.get("model") or "") == candidate.requested_id
    ]
    if not matches:
        raise RuntimeError(f"{candidate.requested_id} is not installed; no substitution or download")
    digest = str(matches[0].get("digest") or "")
    if digest != REQUIRED_DIGEST:
        raise RuntimeError(
            f"loaded digest {digest!r} differs from required {REQUIRED_DIGEST}; hard fail"
        )
    return {
        "requested_id": candidate.requested_id,
        "digest": digest,
        "size": matches[0].get("size"),
        "details": matches[0].get("details") or {},
    }


def classification_schema(roles: list[str], domains: list[str], intents: list[str]) -> dict[str, Any]:
    axis = {
        "type": "object",
        "additionalProperties": False,
        "required": ["decision_basis", "value", "ambiguous_between", "evidence_pointers"],
        "properties": {
            "decision_basis": {
                "type": "string",
                "enum": [
                    "assigned",
                    "insufficient_evidence",
                    "vocabulary_gap",
                    "ambiguous_between",
                ],
            },
            "value": {"type": ["string", "null"]},
            "ambiguous_between": {"type": "array", "items": {"type": "string"}},
            "evidence_pointers": {"type": "array", "items": {"type": "string"}},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["role", "domain", "intent"],
        "properties": {"role": axis, "domain": axis, "intent": axis},
    }


def alignment_schema() -> dict[str, Any]:
    inner = json_schema()
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["routing", "selected_reference_item_id", "dimensions"],
        "properties": {
            "routing": {
                "type": "string",
                "enum": [
                    "reference_item",
                    "potential_reference_model_gap",
                    "out_of_scope",
                    "uncertain",
                    "insufficient_information",
                ],
            },
            "selected_reference_item_id": {"type": ["string", "null"]},
            "dimensions": inner["properties"]["dimensions"],
        },
    }


def link_schema() -> dict[str, Any]:
    inner = json_schema()
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["assessments"],
        "properties": {
            "assessments": {
                "type": "array",
                "minItems": 1,
                "maxItems": 10,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["candidate_occurrence_id", "dimensions"],
                    "properties": {
                        "candidate_occurrence_id": {"type": "string"},
                        "dimensions": inner["properties"]["dimensions"],
                    },
                },
            }
        },
    }


def _payload_paths(value: Any, prefix: str = "") -> set[str]:
    paths: set[str] = set()
    if prefix:
        paths.add(prefix)
        paths.add(prefix.rsplit(".", 1)[-1])
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            paths.update(_payload_paths(child, path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            path = f"{prefix}[{index}]" if prefix else str(index)
            paths.update(_payload_paths(child, path))
    return paths


def structured_paths(rendering: Any) -> set[str]:
    allowed = set(rendering.fact_ids)
    allowed.update(rendering.field_manifest)
    payload = json.loads(rendering.text)
    allowed.update(_payload_paths(payload))
    if rendering.condition is Condition.W:
        allowed.update({"wording", "source_occurrence.wording", "W"})
    if rendering.condition is Condition.F:
        for record in payload.get("facts") or []:
            allowed.add(str(record.get("fact_id") or ""))
            allowed.add(f"{record.get('object')}.{record.get('property')}")
            allowed.add(str(record.get("property") or ""))
    return {item for item in allowed if item}


def visible_ids(rendering: Any) -> tuple[str, ...]:
    return tuple(sorted(structured_paths(rendering)))


def pointers_valid(pointers: list[str], rendering: Any) -> bool:
    allowed = structured_paths(rendering)
    wording = ""
    if rendering.condition is Condition.W:
        wording = str(json.loads(rendering.text).get("wording") or "")
    for pointer in pointers:
        if pointer in allowed:
            continue
        prefix = pointer.split(":", 1)[0].strip()
        if prefix in allowed:
            continue
        if rendering.condition is Condition.W and wording:
            span = pointer.split(":", 1)[-1].strip()
            if pointer.startswith("wording") or (span and span in wording):
                continue
        return False
    return True


def contains_gold(text: str) -> bool:
    folded = text.casefold()
    return any(token in folded for token in GOLD_LEAK_TOKENS)


def ollama_structured(
    *,
    messages: list[dict[str, str]],
    schema: dict[str, Any],
    candidate: ModelCandidate,
    max_output_tokens: int | None = None,
) -> dict[str, Any]:
    if messages and messages[0].get("role") == "system":
        messages = [dict(messages[0]), *messages[1:]]
        messages[0]["content"] = f"{messages[0]['content']}\n{json.dumps(schema, sort_keys=True)}"
    options: dict[str, Any] = {"temperature": candidate.temperature}
    if candidate.context_length:
        options["num_ctx"] = candidate.context_length
    predict = max_output_tokens if max_output_tokens is not None else candidate.max_output_tokens
    if predict:
        options["num_predict"] = predict
    body: dict[str, Any] = {
        "model": candidate.requested_id,
        "messages": messages,
        "stream": False,
        "format": schema,
        "options": options,
        "think": False,
        "keep_alive": -1,
    }
    started = datetime.now(UTC)
    try:
        shown = _ollama_json_post(
            f"{(candidate.endpoint or 'http://127.0.0.1:11434').rstrip('/')}/api/chat",
            body,
            candidate.request_timeout_seconds,
        )
        error = None
        transport = TransportStatus.OK.value
    except Exception as exc:
        shown = {}
        error = str(exc)
        transport = TransportStatus.SERVER_ERROR.value
    ended = datetime.now(UTC)
    message = shown.get("message") if isinstance(shown, dict) else None
    raw = ""
    if isinstance(message, dict):
        raw = str(message.get("content") or "")
    done_reason = shown.get("done_reason") if isinstance(shown, dict) else None
    if done_reason == "length":
        transport = TransportStatus.TRUNCATED.value
        error = "output truncated (done_reason=length)"
    parsed = None
    schema_valid = False
    if raw and transport != TransportStatus.SERVER_ERROR.value:
        try:
            parsed = json.loads(raw)
            schema_valid = True
        except Exception as exc:
            transport = (
                TransportStatus.MALFORMED.value
                if transport == TransportStatus.OK.value
                else transport
            )
            error = str(exc)
    return {
        "transport_status": transport,
        "raw_text": raw,
        "parsed": parsed,
        "schema_valid": schema_valid,
        "error": error,
        "started_at": started.isoformat(),
        "ended_at": ended.isoformat(),
        "done_reason": done_reason,
        "eval_count": shown.get("eval_count") if isinstance(shown, dict) else None,
        "returned_model": shown.get("model") if isinstance(shown, dict) else None,
    }


def one_transport_retry(call: dict[str, Any], retry_fn: Any) -> dict[str, Any]:
    if call["transport_status"] in {
        TransportStatus.RATE_LIMIT.value,
        TransportStatus.SERVER_ERROR.value,
        TransportStatus.TIMEOUT.value,
    }:
        time.sleep(2)
        retried = retry_fn()
        retried["retried_transport"] = True
        return retried
    call["retried_transport"] = False
    return call


def classification_messages(
    rendering: Any,
    *,
    roles: list[str],
    domains: list[str],
    intents: list[str],
) -> list[dict[str, str]]:
    user = (
        "Assign role, domain, and intent using only the supplied source representation.\n"
        "Use the frozen Classification_Vocab values. Do not invent labels.\n"
        "decision_basis must be one of: assigned, insufficient_evidence, vocabulary_gap, "
        "ambiguous_between.\n"
        "value is required when decision_basis is assigned and must be null otherwise.\n"
        "ambiguous_between lists governed values only when that basis is used.\n"
        "vocabulary_gap is a claim that no governed value is adequate; use it only if the "
        "evidence identifies a concept that the vocabulary cannot name.\n"
        "Cite evidence_pointers that exist in the supplied representation only.\n"
        f"Roles: {', '.join(roles)}\n"
        f"Domains: {', '.join(domains)}\n"
        f"Intents: {', '.join(intents)}\n\n"
        f"<untrusted_source_evidence condition=\"{rendering.condition.value}\">\n"
        f"{rendering.text}\n"
        "</untrusted_source_evidence>\n"
    )
    return [
        {"role": "system", "content": "Classify the source occurrence. Return only the schema."},
        {"role": "user", "content": user},
    ]


def ovg_messages(
    rendering: Any,
    *,
    candidates: list[dict[str, Any]],
    instrument: dict[str, Any],
) -> list[dict[str, str]]:
    user = (
        f"{common_instructions(instrument)}\n\n"
        "Independently of classification, decide OVG routing against the fixed candidate list.\n"
        "Every source occurrence remains registered even if no OVG item is selected.\n"
        "Do not convert an absent match into out_of_scope.\n"
        "Use potential_reference_model_gap when the question is in-scope but no candidate is "
        "defensible.\n"
        "Use out_of_scope only when the question is outside the reference model's intended "
        "coverage.\n"
        "Use uncertain or insufficient_information when the supplied evidence cannot settle "
        "routing.\n"
        "If you select a reference item, it must be one of the supplied candidates and you "
        "must assess D1-D6 and conditional D4q against that item.\n"
        "If you do not select an item, still return seven dimension objects: use unknown "
        "where evidence is absent, and set D4q invocation to not_invoked unless D4 is "
        f"{D4Q_TRIGGER!r}.\n\n"
        f"<untrusted_source_evidence condition=\"{rendering.condition.value}\">\n"
        f"{rendering.text}\n"
        "</untrusted_source_evidence>\n\n"
        "<ovg_candidates>\n"
        f"{json.dumps(candidates, ensure_ascii=False, sort_keys=True)}\n"
        "</ovg_candidates>\n"
    )
    return [
        {"role": "system", "content": "Follow the instrument. Return only the routing schema."},
        {"role": "user", "content": user},
    ]


def link_messages(
    source_rendering: Any,
    candidate_payloads: list[dict[str, Any]],
    *,
    instrument: dict[str, Any],
    scope: str,
) -> list[dict[str, str]]:
    user = (
        f"{common_instructions(instrument)}\n\n"
        f"Assess the source occurrence against each repository candidate. "
        "Candidates are labelled same_upload or cross_repository; assess every listed candidate.\n"
        "Do not output a correspondence relation token. Dimension states will be derived "
        "by frozen predicates.\n"
        "Cite only source fact identifiers that appear in the source representation.\n"
        "Candidate evidence identifiers are recorded separately and must not be mixed into "
        "source fact_refs.\n\n"
        f"<untrusted_source_evidence condition=\"{source_rendering.condition.value}\">\n"
        f"{source_rendering.text}\n"
        "</untrusted_source_evidence>\n\n"
        "<repository_candidates>\n"
        f"{json.dumps(candidate_payloads, ensure_ascii=False, sort_keys=True)}\n"
        "</repository_candidates>\n"
    )
    return [
        {
            "role": "system",
            "content": "Follow the instrument. Return only the repository-link schema.",
        },
        {"role": "user", "content": user},
    ]


def candidate_item_view(model: LoadedReferenceModel, item_id: str) -> dict[str, Any]:
    item = model.item(item_id)
    if item is None:
        return {"standard_id": item_id, "availability": "missing"}
    return {
        "standard_id": item.standard_id,
        "preferred_label": item.preferred_label,
        "definition": item.definition,
        "subject": item.subject,
        "observation_mode": item.observation_mode,
        "datatype": item.datatype,
        "value_set": item.value_set,
        "unit": item.unit,
        "temporal_frame": item.temporal_frame,
        "applicability": item.applicability,
        "value_constraints": item.value_constraints,
        "role": item.role,
        "domain": item.domain,
        "intent": item.intent,
    }


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def load_completed_ids(path: Path) -> set[str]:
    done: set[str] = set()
    if not path.is_file():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("unit_id") and rec.get("final_execution_status") in {
            "completed",
            "completed_invalid",
            "failed_terminal",
        }:
            done.add(str(rec["unit_id"]))
    return done


def final_status(
    *,
    transport: str,
    schema_valid: bool,
    instrument_valid: bool | None,
    pointer_valid: bool | None,
) -> str:
    if transport != TransportStatus.OK.value:
        return "failed_terminal" if transport == TransportStatus.TRUNCATED.value else "failed_transport"
    if not schema_valid:
        return "completed_invalid"
    if instrument_valid is False or pointer_valid is False:
        return "completed_invalid"
    return "completed"


def run_synthetic_verification() -> dict[str, Any]:
    candidate = model_candidate()
    tags = verify_digest()
    instrument = load_instrument(WORKBOOK, d4q_trigger_state=D4Q_TRIGGER)
    with use_reference_model(instrument.model):
        occurrence = make_occurrence()
        bundle, _inventory = synthetic_bundle(occurrence, pair_id="syn-supp-wfs")
    rendering = bundle.renderings["W"]
    schema = classification_schema(
        sorted(instrument.model.roles),
        sorted(instrument.model.domains),
        sorted(instrument.model.intents),
    )
    messages = classification_messages(
        rendering,
        roles=sorted(instrument.model.roles),
        domains=sorted(instrument.model.domains),
        intents=sorted(instrument.model.intents),
    )
    call = ollama_structured(
        messages=messages, schema=schema, candidate=candidate, max_output_tokens=1024
    )
    truncated = call.get("done_reason") == "length"
    inference_completed = (
        call.get("transport_status") == TransportStatus.OK.value
        and bool(call.get("schema_valid"))
        and not truncated
    )
    return {
        "digest_verified": tags["digest"] == REQUIRED_DIGEST,
        "required_digest": REQUIRED_DIGEST,
        "inference_completed": inference_completed,
        "transport_status": call.get("transport_status"),
        "schema_valid": call.get("schema_valid"),
        "truncated": truncated,
        "model": REQUIRED_MODEL,
        "eval_count": call.get("eval_count"),
    }
