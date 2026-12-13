from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
from jsonschema import Draft202012Validator

from ovg_crf_mapper.standard import OVGStandard

SCHEMA_FILENAME = "ovg_suggester_output.schema.json"


def load_suggester_schema(standard_dir: str | Path) -> dict[str, Any]:
    path = Path(standard_dir) / SCHEMA_FILENAME
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _cross_reference(raw: dict[str, Any], standard: OVGStandard) -> list[str]:
    errors: list[str] = []

    for entry in raw.get("candidate_standard_items", []):
        sid = entry.get("standard_id")
        if sid and sid not in standard.items:
            errors.append(f"candidate standard_id {sid!r} not found in standard")

    vsm = raw.get("value_set_mapping", {})
    vs_id = vsm.get("value_set_id")
    if vs_id is not None and vs_id not in standard.value_set_ids:
        errors.append(f"value_set_id {vs_id!r} not found in standard")

    conv = raw.get("conversion", {})
    tr_id = conv.get("transform_rule_id")
    if tr_id is not None and tr_id not in standard.transform_rule_ids:
        errors.append(f"transform_rule_id {tr_id!r} not found in standard")

    classification = raw.get("classification", {})
    role = classification.get("role")
    if role is not None and role not in standard.role_vocab:
        errors.append(f"classification.role {role!r} not in standard vocabulary")

    domain = classification.get("domain")
    if domain is not None and domain not in standard.domain_vocab:
        errors.append(f"classification.domain {domain!r} not in standard vocabulary")

    domain_secondary = classification.get("domain_secondary")
    if (
        domain_secondary is not None
        and domain_secondary not in standard.domain_vocab
    ):
        errors.append(
            f"classification.domain_secondary {domain_secondary!r} "
            "not in standard vocabulary"
        )

    intent = classification.get("intent")
    if intent is not None and intent not in standard.intent_vocab:
        errors.append(f"classification.intent {intent!r} not in standard vocabulary")

    link_type = raw.get("suggested_link_type")
    if link_type is not None and link_type not in standard.linktype_vocab:
        errors.append(f"suggested_link_type {link_type!r} not in standard vocabulary")

    return errors


def validate_suggestion(
    raw: dict[str, Any],
    schema: dict[str, Any],
    standard: OVGStandard,
) -> tuple[bool, list[str]]:
    """Validate against JSON Schema, then cross-reference standard artefacts."""
    errors: list[str] = []
    validator = Draft202012Validator(schema)
    for err in sorted(validator.iter_errors(raw), key=lambda e: e.path):
        path = ".".join(str(p) for p in err.path) if err.path else "(root)"
        errors.append(f"schema: {path}: {err.message}")

    errors.extend(_cross_reference(raw, standard))
    return (len(errors) == 0, errors)
