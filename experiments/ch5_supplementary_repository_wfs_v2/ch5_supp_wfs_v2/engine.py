"""Compact combined W/F/S inference for qwen3.5:4b."""

from __future__ import annotations

import csv
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_llm_semantics.config import Condition
from ch5_llm_semantics.instrument import load_instrument
from ch5_llm_semantics.predicates import apply_predicates, validate_instrument_output
from ch5_llm_semantics.schemas import AssessmentResponse, D4qWrapper, DimensionOutput
from ovg_crf_mapper.provenance.hashing import hash_text

from ch5_supp_wfs_v2 import (
    D4Q_TRIGGER,
    KEEP_ALIVE,
    NUM_CTX,
    NUM_PREDICT,
    PROMPT_VERSION,
    REQUIRED_MODEL,
    RUN_ID,
    SCHEMA_VERSION,
    TEMPERATURE,
)
from ch5_supp_wfs_v2.paths import V1_DIR, V2_DIR, WORKBOOK

ARMS = ("W", "F", "S")
GOLD_TOKENS = (
    "human_role",
    "human_domain",
    "human_intent",
    "human_reference",
    "gold_label",
    "reviewer_a",
    "reviewer_b",
    "adjudicated",
)
OVG_FIELDS = (
    "preferred_label",
    "definition",
    "subject",
    "observation_mode",
    "datatype",
    "value_set",
    "unit",
    "temporal_frame",
    "applicability",
    "role",
    "domain",
    "intent",
)


def http_get(url: str, timeout: float = 30) -> dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def http_post(url: str, body: dict[str, Any], timeout: float = 300) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_for_api() -> None:
    for _ in range(40):
        try:
            http_get("http://127.0.0.1:11434/api/tags", timeout=2)
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError("Ollama API at 127.0.0.1:11434 is not responsive")


def record_digest() -> dict[str, Any]:
    payload = http_get("http://127.0.0.1:11434/api/tags")
    matches = [
        item
        for item in (payload.get("models") or [])
        if str(item.get("name") or item.get("model") or "") == REQUIRED_MODEL
    ]
    if not matches:
        raise RuntimeError(f"{REQUIRED_MODEL} is not installed")
    digest = str(matches[0].get("digest") or "")
    if not digest:
        raise RuntimeError(f"{REQUIRED_MODEL} has no local digest")
    return {
        "name": matches[0].get("name"),
        "digest": digest,
        "size": matches[0].get("size"),
        "details": matches[0].get("details") or {},
        "recorded_at": datetime.now(UTC).isoformat(),
    }


def load_model_and_check_gpu() -> dict[str, Any]:
    http_post(
        "http://127.0.0.1:11434/api/generate",
        {
            "model": REQUIRED_MODEL,
            "prompt": "ok",
            "stream": False,
            "think": False,
            "keep_alive": KEEP_ALIVE,
            "options": {
                "num_ctx": NUM_CTX,
                "num_predict": 4,
                "temperature": 0,
            },
        },
        timeout=180,
    )
    ps = http_get("http://127.0.0.1:11434/api/ps")
    models = ps.get("models") or []
    loaded = next((item for item in models if item.get("name") == REQUIRED_MODEL), None)
    if loaded is None:
        raise RuntimeError("qwen3.5:4b did not appear in ollama ps after load")
    size = float(loaded.get("size") or 0)
    vram = float(loaded.get("size_vram") or 0)
    offload = 0.0 if size <= 0 else max(0.0, 1.0 - (vram / size))
    report = {
        "name": loaded.get("name"),
        "size": size,
        "size_vram": vram,
        "context_length": loaded.get("context_length"),
        "cpu_offload_fraction": round(offload, 3),
        "fully_on_gpu": offload < 0.15,
        "processor": loaded.get("processor"),
        "details": loaded.get("details") or {},
    }
    if offload >= 0.15:
        raise RuntimeError(
            "significant CPU offload detected before inference: " + json.dumps(report)
        )
    return report


def combined_schema(instrument: Any) -> dict[str, Any]:
    dims = instrument.prompt_instrument()["dimensions"]
    evidence = {"type": "array", "items": {"type": "string"}, "maxItems": 3}
    disc = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "action",
            "candidate_id",
            "relation",
            "direction",
            "confidence",
            "evidence",
        ],
        "properties": {
            "action": {"type": "string", "enum": ["select", "abstain"]},
            "candidate_id": {"type": "string"},
            "relation": {
                "type": "string",
                "enum": ["conformsTo", "refines", "closeMatch", "doesNotMatch", "abstain"],
            },
            "direction": {
                "type": "string",
                "enum": ["source_to_candidate", "symmetric", "none"],
            },
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
            "evidence": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
        },
    }

    def dim_schema(key: str) -> dict[str, Any]:
        states = list(dims[key]["states"])
        return {"type": "string", "enum": states}

    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["classification", "ovg", "same_form", "cross_repository"],
        "properties": {
            "classification": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "role",
                    "role_evidence",
                    "domain",
                    "domain_evidence",
                    "intent",
                    "intent_evidence",
                ],
                "properties": {
                    "role": {"type": "string"},
                    "role_evidence": evidence,
                    "domain": {"type": "string"},
                    "domain_evidence": evidence,
                    "intent": {"type": "string"},
                    "intent_evidence": evidence,
                },
            },
            "ovg": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "routing",
                    "selected_id",
                    "d1",
                    "d2",
                    "d3",
                    "d4",
                    "d4q_invocation",
                    "d4q",
                    "d5",
                    "d6",
                    "evidence",
                ],
                "properties": {
                    "routing": {
                        "type": "string",
                        "enum": [
                            "reference_item",
                            "potential_reference_model_gap",
                            "out_of_scope",
                            "uncertain",
                        ],
                    },
                    "selected_id": {"type": "string"},
                    "d1": dim_schema("D1"),
                    "d2": dim_schema("D2"),
                    "d3": dim_schema("D3"),
                    "d4": dim_schema("D4"),
                    "d4q_invocation": {"type": "string", "enum": ["invoked", "not_invoked"]},
                    "d4q": {"type": "string"},
                    "d5": dim_schema("D5"),
                    "d6": dim_schema("D6"),
                    "evidence": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                },
            },
            "same_form": disc,
            "cross_repository": disc,
        },
    }


def compact_system(instrument: Any) -> str:
    roles = ", ".join(sorted(instrument.model.roles))
    domains = ", ".join(sorted(instrument.model.domains))
    intents = ", ".join(sorted(instrument.model.intents))
    dim_lines = []
    for key in ("D1", "D2", "D3", "D4", "D4q", "D5", "D6"):
        spec = instrument.prompt_instrument()["dimensions"][key]
        dim_lines.append(f"{key}: {spec['name']}. states={','.join(spec['states'])}")
    return "\n".join(
        [
            "Return only this JSON shape. No prose. No chain-of-thought.",
            '{"classification":{"role":"","role_evidence":["wording"],"domain":"","domain_evidence":["wording"],"intent":"","intent_evidence":["wording"]},"ovg":{"routing":"uncertain","selected_id":"","d1":"unknown","d2":"unknown","d3":"unknown","d4":"unknown","d4q_invocation":"not_invoked","d4q":"","d5":"unknown","d6":"unknown","evidence":["wording"]},"same_form":{"action":"abstain","candidate_id":"","relation":"abstain","direction":"none","confidence":"low","evidence":[]},"cross_repository":{"action":"abstain","candidate_id":"","relation":"abstain","direction":"none","confidence":"low","evidence":[]}}',
            "Use empty string for unused ids/values. Evidence arrays: 1-3 short source field names only.",
            "Never cite OVG ids as classification evidence. Never write sentences in evidence arrays.",
            "Classification: role/domain/intent from frozen vocabularies only; empty string if insufficient.",
            f"Roles: {roles}",
            f"Domains: {domains}",
            f"Intents: {intents}",
            "OVG routing: reference_item | potential_reference_model_gap | out_of_scope | uncertain.",
            "Do not convert no-match to out_of_scope.",
            "If routing=reference_item, selected_id must be a supplied OVG id.",
            f"Code will apply D4q iff D4={D4Q_TRIGGER!r}. You still output d4q_invocation and d4q.",
            "Do not infer OVG fields marked absent. Use unknown on unsupported dimensions.",
            *dim_lines,
            "Local discovery: from each fixed pool pick at most one candidate or abstain.",
            "Relations: conformsTo, refines, closeMatch, doesNotMatch; abstain is a decision.",
            "W pointers: wording. F pointers: fact ids such as f_0001. S pointers: occurrence field names.",
        ]
    )


def _drop_empty(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, child in value.items():
            cleaned = _drop_empty(child)
            if cleaned in (None, "", [], {}):
                continue
            out[key] = cleaned
        return out
    if isinstance(value, list):
        return [item for item in (_drop_empty(x) for x in value) if item not in (None, "", [], {})]
    return value


def compact_source(rendering: Any, *, value_limit: int = 160) -> str:
    payload = json.loads(rendering.text)
    if rendering.condition is Condition.W:
        return json.dumps({"wording": payload.get("wording")}, ensure_ascii=False)
    if rendering.condition is Condition.F:
        facts = [
            {
                "id": rec.get("fact_id"),
                "p": rec.get("property"),
                "v": _clip(rec.get("value"), value_limit),
            }
            for rec in payload.get("facts") or []
            if rec.get("value") not in (None, "", [], {})
        ]
        return json.dumps({"facts": facts}, ensure_ascii=False)
    occ = dict(payload.get("chapter3_canonical_occurrence") or {})
    occ.pop("chapter3_contract", None)
    for key, value in list(occ.items()):
        occ[key] = _clip(value, value_limit)
    graph = payload.get("chapter4_form_graph") or {}
    compact = {
        "occurrence": occ,
        "containment": graph.get("nodes"),
        "edges": graph.get("edges"),
        "parent_fields": graph.get("parent_fields"),
    }
    return json.dumps(_drop_empty(compact), ensure_ascii=False)


def contains_gold(text: str) -> bool:
    folded = text.casefold()
    return any(token in folded for token in GOLD_TOKENS)


def _clip(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[: limit - 1] + "…"
    return value


def extract_pointers(values: Any) -> list[str]:
    if values is None or values == "":
        return []
    if isinstance(values, str):
        items = [values]
    elif isinstance(values, list):
        items = [str(item) for item in values]
    else:
        items = [str(values)]
    out: list[str] = []
    for item in items:
        out.extend(re.findall(r"f_\d{4}", item))
        out.extend(
            re.findall(
                r"\b(?:wording|source_form|source_section|source_group|source_datatype|"
                r"source_native_field_type|response_options|unit|validation|"
                r"applicability_raw|applicability_evidence_status|derivation_raw|"
                r"event_or_visit|repeat_group|platform_display_status|occurrence|"
                r"containment|edges|parent_fields)\b",
                item,
            )
        )
        out.extend(re.findall(r"source_occurrence\.[A-Za-z_]+", item))
        token = item.strip()
        if token and len(token) <= 64:
            out.append(token.split()[0].strip(",;"))
    seen: set[str] = set()
    uniq: list[str] = []
    for item in out:
        if item and item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def _empty_to_none(value: Any) -> Any:
    if value in ("", "null", "None"):
        return None
    return value


def coerce_parsed(
    parsed: dict[str, Any],
    *,
    ovg_ids: set[str],
    same_ids: set[str],
    cross_ids: set[str],
) -> dict[str, Any]:
    data = dict(parsed)
    clf = data.get("classification") if isinstance(data.get("classification"), dict) else {}
    for axis in ("role", "domain", "intent"):
        raw = clf.get(axis)
        if isinstance(raw, dict):
            clf[f"{axis}_evidence"] = raw.get("evidence") or clf.get(f"{axis}_evidence")
            clf[axis] = raw.get("value")
        clf[axis] = _empty_to_none(clf.get(axis))
        clf[f"{axis}_evidence"] = extract_pointers(clf.get(f"{axis}_evidence"))
    data["classification"] = clf

    ovg = data.get("ovg") if isinstance(data.get("ovg"), dict) else None
    if ovg is None and isinstance(data.get("ovg_routing"), dict):
        ovg = dict(data["ovg_routing"])
    if ovg is None:
        ovg = {}
        for key in (
            "routing",
            "selected_id",
            "d1",
            "d2",
            "d3",
            "d4",
            "d4q_invocation",
            "d4q",
            "d5",
            "d6",
            "evidence",
        ):
            if key in data:
                ovg[key] = data[key]
    if not ovg.get("routing"):
        ref = ovg.get("reference_item") or data.get("routing")
        if ref in ovg_ids:
            ovg["routing"] = "reference_item"
            ovg["selected_id"] = ovg.get("selected_id") or ref
        elif ref in {
            "potential_reference_model_gap",
            "out_of_scope",
            "uncertain",
        }:
            ovg["routing"] = ref
    ovg["selected_id"] = _empty_to_none(ovg.get("selected_id"))
    if ovg.get("d4") == D4Q_TRIGGER:
        ovg["d4q_invocation"] = "invoked"
        if _empty_to_none(ovg.get("d4q")) is None:
            ovg["d4q"] = "unknown"
    else:
        ovg["d4q_invocation"] = "not_invoked"
        ovg["d4q"] = None
    collected = extract_pointers(ovg.get("evidence"))
    for key, value in list(ovg.items()):
        if str(key).endswith("_evidence"):
            collected.extend(extract_pointers(value))
    ovg["evidence"] = list(dict.fromkeys(collected))
    data["ovg"] = ovg

    def discovery(key: str, ids: set[str]) -> dict[str, Any]:
        block = data.get(key) if isinstance(data.get(key), dict) else {}
        cid = _empty_to_none(block.get("candidate_id"))
        action = block.get("action")
        if action != "select" or cid not in ids:
            return {
                "action": "abstain",
                "candidate_id": None,
                "relation": "abstain",
                "direction": "none",
                "confidence": "low",
                "evidence": extract_pointers(block.get("evidence")),
            }
        relation = block.get("relation") or "closeMatch"
        if relation == "abstain":
            relation = "closeMatch"
        return {
            "action": "select",
            "candidate_id": cid,
            "relation": relation,
            "direction": block.get("direction") or "none",
            "confidence": block.get("confidence") or "low",
            "evidence": extract_pointers(block.get("evidence")),
        }

    data["same_form"] = discovery("same_form", same_ids)
    data["cross_repository"] = discovery("cross_repository", cross_ids)
    return data


def chat(messages: list[dict[str, str]], schema: dict[str, Any]) -> dict[str, Any]:
    body = {
        "model": REQUIRED_MODEL,
        "messages": messages,
        "stream": False,
        "think": False,
        "keep_alive": KEEP_ALIVE,
        "format": schema,
        "options": {
            "temperature": TEMPERATURE,
            "num_ctx": NUM_CTX,
            "num_predict": NUM_PREDICT,
            "top_k": 1,
            "top_p": 1.0,
            "repeat_penalty": 1.0,
            "presence_penalty": 0.0,
            "frequency_penalty": 0.0,
        },
    }
    started = time.perf_counter()
    try:
        shown = http_post("http://127.0.0.1:11434/api/chat", body, timeout=300)
        error = None
    except urllib.error.URLError as exc:
        shown = {}
        error = str(exc)
    elapsed = time.perf_counter() - started
    message = shown.get("message") if isinstance(shown, dict) else None
    raw = str((message or {}).get("content") or "")
    done_reason = shown.get("done_reason") if isinstance(shown, dict) else None
    truncated = done_reason == "length"
    parsed = None
    schema_valid = False
    if raw and error is None:
        try:
            parsed = json.loads(raw)
            schema_valid = isinstance(parsed, dict)
        except Exception as exc:
            error = str(exc)
    return {
        "elapsed_s": elapsed,
        "raw": raw,
        "parsed": parsed,
        "schema_valid": schema_valid,
        "truncated": truncated,
        "done_reason": done_reason,
        "eval_count": shown.get("eval_count") if isinstance(shown, dict) else None,
        "prompt_eval_count": shown.get("prompt_eval_count") if isinstance(shown, dict) else None,
        "error": error,
    }


def one_transport_retry(call: dict[str, Any], retry_fn: Any) -> dict[str, Any]:
    if call.get("error") and not call.get("parsed"):
        time.sleep(1)
        retried = retry_fn()
        retried["retried_transport"] = True
        return retried
    call["retried_transport"] = False
    return call


def load_ovg_audit() -> dict[str, dict[str, str]]:
    path = V1_DIR / "ovg_reference_information_audit.csv"
    rows: dict[str, dict[str, str]] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows[row["reference_item_id"]] = row
    return rows


def ovg_view(model: Any, item_id: str, audit: dict[str, dict[str, str]]) -> dict[str, Any]:
    item = model.item(item_id)
    status = audit.get(item_id) or {}
    if item is None:
        return {"id": item_id, "missing": True}
    payload: dict[str, Any] = {"id": item.standard_id}
    mapping = {
        "preferred_label": item.preferred_label,
        "definition": _clip(item.definition, 160),
        "subject": item.subject,
        "observation_mode": item.observation_mode,
        "datatype": item.datatype,
        "value_set": item.value_set,
        "unit": item.unit,
        "temporal_frame": item.temporal_frame,
        "applicability": _clip(item.applicability, 80),
        "role": item.role,
        "domain": item.domain,
        "intent": item.intent,
    }
    for key, value in mapping.items():
        field_status = status.get(key, "explicit" if value not in (None, "") else "absent")
        if field_status == "absent":
            payload[key] = {"status": "absent"}
        else:
            payload[key] = value
    return payload


def trim_pools(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_occurrence_id": raw["source_occurrence_id"],
        "ovg_candidates": (raw.get("ovg_candidates") or [])[:3],
        "same_upload": (raw.get("same_upload") or [])[:3],
        "cross_repository": (raw.get("cross_repository") or [])[:3],
        "retrieval": raw.get("retrieval"),
    }


def repo_view(
    item: dict[str, Any],
    arm: str,
    cand_renderings: dict[str, dict[str, Any]],
    *,
    compact_level: int = 0,
) -> dict[str, Any]:
    occ_id = item["occurrence_id"]
    rendering = (cand_renderings.get(occ_id) or {}).get(arm)
    if rendering is None or arm == "W" or compact_level >= 2:
        return {"id": occ_id, "wording": item.get("wording")}
    if compact_level >= 1:
        payload = json.loads(rendering.text)
        if arm == "F":
            facts = payload.get("facts") or []
            wanted = {"wording", "source_form", "source_section", "source_datatype", "unit"}
            short = [
                {"id": rec.get("fact_id"), "p": rec.get("property"), "v": _clip(rec.get("value"), 60)}
                for rec in facts
                if rec.get("property") in wanted
            ]
            return {"id": occ_id, "facts": short}
        occ = (payload.get("chapter3_canonical_occurrence") or {})
        return {
            "id": occ_id,
            "form": occ.get("source_form"),
            "section": occ.get("source_section"),
            "wording": occ.get("wording"),
            "datatype": occ.get("source_datatype"),
            "unit": occ.get("unit"),
        }
    return {"id": occ_id, "representation": json.loads(compact_source(rendering, value_limit=80))}


def validate_combined(
    parsed: dict[str, Any],
    *,
    rendering: Any,
    vocabs: dict[str, set[str]],
    ovg_ids: set[str],
    same_ids: set[str],
    cross_ids: set[str],
    occurrence_id: str,
    model: Any,
    pointers_valid: Any,
) -> dict[str, Any]:
    issues: list[str] = []
    parsed = coerce_parsed(
        parsed,
        ovg_ids=ovg_ids,
        same_ids=same_ids,
        cross_ids=cross_ids,
    )
    clf = parsed.get("classification") if isinstance(parsed.get("classification"), dict) else {}
    determinate: dict[str, bool] = {}
    for axis in ("role", "domain", "intent"):
        value = clf.get(axis)
        if isinstance(value, dict):
            ev = list(value.get("evidence") or value.get(f"{axis}_evidence") or [])
            value = value.get("value")
            issues.append(f"{axis}_nested_object")
        else:
            ev = list(clf.get(f"{axis}_evidence") or [])
        if value is not None and value not in vocabs[axis]:
            issues.append(f"ungoverned_{axis}")
        determinate[axis] = value in vocabs[axis]
        if not pointers_valid(ev, rendering):
            issues.append(f"bad_ptr_{axis}")
    ovg = parsed.get("ovg") if isinstance(parsed.get("ovg"), dict) else {}
    routing = ovg.get("routing")
    selected = ovg.get("selected_id")
    if routing == "reference_item" and selected not in ovg_ids:
        issues.append("ovg_id_not_in_pool")
    if routing != "reference_item" and selected:
        issues.append("selected_without_reference_item")
    d4 = ovg.get("d4")
    inv = ovg.get("d4q_invocation")
    d4q = ovg.get("d4q")
    should = d4 == D4Q_TRIGGER
    if should and inv != "invoked":
        issues.append("d4q_missing")
    if (not should) and inv != "not_invoked":
        issues.append("d4q_extra")
    if inv == "not_invoked" and d4q is not None:
        issues.append("d4q_state_not_null")
    if inv == "invoked" and d4q is None:
        issues.append("d4q_state_missing")
    if not pointers_valid(list(ovg.get("evidence") or []), rendering):
        issues.append("bad_ptr_ovg")
    derived = None
    if (
        routing == "reference_item"
        and selected in ovg_ids
        and "d4q_missing" not in issues
        and "d4q_extra" not in issues
        and "d4q_state_not_null" not in issues
        and "d4q_state_missing" not in issues
    ):
        visible = set(rendering.fact_ids)
        refs = tuple(ptr for ptr in (ovg.get("evidence") or []) if ptr in visible)
        try:
            dims = [
                DimensionOutput(
                    dimension=name,
                    state=str(ovg.get(name.lower())),
                    fact_refs=refs,
                )
                for name in ("D1", "D2", "D3", "D4", "D5", "D6")
            ]
            dims.insert(
                4,
                DimensionOutput(
                    dimension="D4q",
                    invocation=D4qWrapper.INVOKED if inv == "invoked" else D4qWrapper.NOT_INVOKED,
                    state=None if inv == "not_invoked" else d4q,
                    fact_refs=refs,
                ),
            )
            resp = AssessmentResponse(dimensions=tuple(dims))
            failure = validate_instrument_output(
                resp,
                d4q_trigger_state=D4Q_TRIGGER,
                visible_fact_ids=tuple(visible),
            )
            if failure is None:
                pred = apply_predicates(
                    resp,
                    model=model,
                    occurrence_id=occurrence_id,
                    target_standard_id=selected,
                    d4q_trigger_state=D4Q_TRIGGER,
                    visible_fact_ids=tuple(visible),
                )
                derived = pred.as_dict()
            else:
                issues.append(failure.value)
        except Exception as exc:
            issues.append(f"derive:{exc}")
    for key, ids in (("same_form", same_ids), ("cross_repository", cross_ids)):
        block = parsed.get(key) if isinstance(parsed.get(key), dict) else {}
        action = block.get("action")
        cid = block.get("candidate_id")
        relation = block.get("relation")
        if action == "select":
            if cid not in ids:
                issues.append(f"{key}_id")
            if relation == "abstain":
                issues.append(f"{key}_abstain_relation")
        elif action == "abstain":
            if cid not in (None, ""):
                issues.append(f"{key}_id_when_abstain")
        if not pointers_valid(list(block.get("evidence") or []), rendering):
            issues.append(f"bad_ptr_{key}")
    return {
        "issues": issues,
        "determinate": determinate,
        "derived": derived,
        "valid": not issues,
        "parsed": parsed,
    }


def load_reused_assets():
    if str(V1_DIR) not in sys.path:
        sys.path.insert(0, str(V1_DIR))
    from ch5_supp_wfs.analyse import build_candidate_renderings
    from ch5_supp_wfs.llm import pointers_valid
    from ch5_supp_wfs.pipeline import (
        build_representations,
        index_stage_a_openclinica,
        load_workbook,
        select_cohort,
    )

    model = load_workbook()
    selected, all_candidates = select_cohort(model)
    v1_ids = []
    with (V1_DIR / "cohort.csv").open(encoding="utf-8", newline="") as handle:
        v1_ids = [row["source_occurrence_id"] for row in csv.DictReader(handle)]
    by_id = {row["source_occurrence_id"]: row for row in all_candidates}
    missing = [occ_id for occ_id in v1_ids if occ_id not in by_id]
    if missing:
        raise RuntimeError(f"v1 cohort IDs missing from Stage A join: {missing[:5]}")
    selected = [by_id[occ_id] for occ_id in v1_ids]
    if len(selected) != 30:
        raise RuntimeError(f"reused cohort size {len(selected)} != 30")
    built = build_representations(selected)
    if any(not row["parity"]["equal"] for row in built):
        raise RuntimeError("reused F/S parity failed")
    pools_raw = [
        json.loads(line)
        for line in (V1_DIR / "candidate_pools.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    pools = {row["source_occurrence_id"]: trim_pools(row) for row in pools_raw}
    if any(occ_id not in pools for occ_id in v1_ids):
        raise RuntimeError("candidate pools do not cover the reused cohort")
    leaked = json.dumps(pools).casefold()
    if any(token in leaked for token in GOLD_TOKENS):
        raise RuntimeError("candidate pools contain gold-label leakage")
    oc_index = index_stage_a_openclinica(model)
    cand_renderings = build_candidate_renderings(list(pools.values()), oc_index)
    instrument = load_instrument(WORKBOOK, d4q_trigger_state=D4Q_TRIGGER)
    audit = load_ovg_audit()
    return model, instrument, built, pools, cand_renderings, pointers_valid, audit


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def one_call(
    *,
    row: dict[str, Any],
    arm: str,
    pool: dict[str, Any],
    model: Any,
    instrument: Any,
    schema: dict[str, Any],
    system: str,
    cand_renderings: dict[str, dict[str, Any]],
    pointers_valid: Any,
    audit: dict[str, dict[str, str]],
) -> dict[str, Any]:
    rendering = row["renderings"][arm]
    user = None
    compact_level = 1
    for compact_level in (1, 2):
        ovg = [ovg_view(model, item["reference_item_id"], audit) for item in pool["ovg_candidates"]]
        same = [
            repo_view(item, arm, cand_renderings, compact_level=compact_level)
            for item in pool["same_upload"]
        ]
        cross = [
            repo_view(item, arm, cand_renderings, compact_level=compact_level)
            for item in pool["cross_repository"]
        ]
        user = (
            f"arm={arm}\n"
            f"<source>{compact_source(rendering)}</source>\n"
            f"<ovg_candidates>{json.dumps(ovg, ensure_ascii=False)}</ovg_candidates>\n"
            f"<same_form_candidates>{json.dumps(same, ensure_ascii=False)}</same_form_candidates>\n"
            f"<cross_repository_candidates>{json.dumps(cross, ensure_ascii=False)}</cross_repository_candidates>\n"
            "Cite source pointers only. Classification evidence must be source fields, never OVG ids.\n"
        )
        if estimate_tokens(system + "\n" + user) + NUM_PREDICT <= NUM_CTX:
            break
    if user is None:
        raise RuntimeError("failed to build prompt")
    prompt = system + "\n" + user
    if contains_gold(prompt):
        raise RuntimeError("gold labels leaked into prompt")
    prompt_tokens = estimate_tokens(prompt)
    if prompt_tokens + NUM_PREDICT > NUM_CTX:
        raise RuntimeError(
            f"prompt cannot fit num_ctx={NUM_CTX}: ~{prompt_tokens} prompt tokens + {NUM_PREDICT} output"
        )
    call = one_transport_retry(
        chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            schema,
        ),
        lambda: chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            schema,
        ),
    )
    vocabs = {
        "role": set(model.roles),
        "domain": set(model.domains),
        "intent": set(model.intents),
    }
    scored = {"issues": ["no_parse"], "determinate": {}, "derived": None, "valid": False, "parsed": None}
    if call["parsed"]:
        try:
            scored = validate_combined(
                call["parsed"],
                rendering=rendering,
                vocabs=vocabs,
                ovg_ids={item["reference_item_id"] for item in pool["ovg_candidates"]},
                same_ids={item["occurrence_id"] for item in pool["same_upload"]},
                cross_ids={item["occurrence_id"] for item in pool["cross_repository"]},
                occurrence_id=row["persisted_occurrence_id"],
                model=model,
                pointers_valid=pointers_valid,
            )
        except Exception as exc:
            scored = {
                "issues": [f"validate:{exc}"],
                "determinate": {},
                "derived": None,
                "valid": False,
                "parsed": call["parsed"],
            }
    status = "completed"
    if call["truncated"]:
        status = "failed_terminal"
    elif call["error"] or not call["schema_valid"] or not scored["valid"]:
        status = "completed_invalid"
    return {
        "run_id": RUN_ID,
        "source_occurrence_id": row["source_occurrence_id"],
        "arm": arm,
        "model_name": REQUIRED_MODEL,
        "prompt_version": PROMPT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "elapsed_s": call["elapsed_s"],
        "eval_count": call["eval_count"],
        "prompt_eval_count": call["prompt_eval_count"],
        "prompt_token_estimate": prompt_tokens,
        "truncated": call["truncated"],
        "schema_valid": call["schema_valid"],
        "instrument_valid": scored["valid"],
        "issues": scored["issues"],
        "determinate": scored["determinate"],
        "derived_correspondence": scored["derived"],
        "parsed_response": scored.get("parsed") or call["parsed"],
        "raw_response": call["raw"],
        "final_execution_status": status,
        "gold_in_prompt": False,
        "retried_transport": call.get("retried_transport", False),
        "input_hash": hash_text(user),
        "error": call.get("error"),
        "done_reason": call.get("done_reason"),
    }


def append_jsonl(path: Path, rec: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")


def write_superseded_note() -> None:
    path = V1_DIR / "scientific_status.md"
    path.write_text(
        "# Scientific status of v1 local-LLM runs\n\n"
        "`scientific_status = superseded_technical_run`\n\n"
        "The 27B and 8B executions under `ch5_supplementary_repository_wfs_v1` were "
        "manually terminated. They are not scientific results and must not be compared "
        f"with `{RUN_ID}`.\n",
        encoding="utf-8",
    )


def copy_reused_static_artefacts() -> None:
    V2_DIR.mkdir(parents=True, exist_ok=True)
    for name in (
        "cohort.csv",
        "representation_parity.csv",
        "ovg_reference_information_audit.csv",
        "ovg_reference_information_summary.md",
    ):
        src = V1_DIR / name
        dst = V2_DIR / name
        if src.is_file():
            dst.write_bytes(src.read_bytes())
