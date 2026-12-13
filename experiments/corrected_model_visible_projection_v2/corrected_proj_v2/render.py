"""Render W/F/S. S carries source structure only; instructional metadata stays in the manifest."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from ch5_llm_semantics.projections import _W_FORBIDDEN_PROPERTIES, wording_from_occurrence
from ch5_llm_semantics.schemas import EvidenceFact
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.provenance.hashing import hash_text

from . import S_PROSE_FORBIDDEN


def render_w(occurrence: SourceOccurrence) -> dict[str, Any]:
    wording, availability = wording_from_occurrence(occurrence)
    return {"wording": wording, "availability": availability}


def render_f(facts: tuple[EvidenceFact, ...]) -> dict[str, Any]:
    return {
        "facts": [
            {
                "object": fact.object,
                "property": fact.property,
                "value": fact.value,
                "availability": fact.availability,
            }
            for fact in facts
            if fact.fs_visible
        ]
    }


def render_s(facts: tuple[EvidenceFact, ...]) -> dict[str, Any]:
    source: dict[str, Any] = {}
    normalised: dict[str, Any] = {}
    profile: dict[str, Any] = {}
    response: dict[str, Any] = {}
    branching: dict[str, Any] = {}
    parents: dict[str, dict[str, Any]] = {}
    relationships: list[dict[str, Any]] = []
    for fact in facts:
        cell = {"value": fact.value, "availability": fact.availability}
        if fact.object == "source_occurrence":
            source[fact.property] = cell
        elif fact.object == "normalised":
            normalised[fact.property] = cell
        elif fact.object == "platform_profile":
            profile[fact.property] = cell
        elif fact.object == "response_definition":
            response[fact.property] = cell
        elif fact.object == "direct_branching":
            branching[fact.property] = cell
        elif fact.object == "relationship":
            relationships.append(
                {
                    "kind": fact.property,
                    "to": fact.value,
                    "availability": fact.availability,
                }
            )
        elif fact.object.startswith("parent:"):
            parents.setdefault(fact.object, {"parent_id": fact.object})
            parents[fact.object][fact.property] = cell
    return {
        "source_occurrence": source,
        "normalised": normalised,
        "response_definition": response,
        "platform_profile": profile,
        "direct_parents": list(parents.values()),
        "direct_branching": branching,
        "relationships": relationships,
    }


def dump_payload(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def payload_hash(payload: Any) -> str:
    return hash_text(dump_payload(payload))


def assert_w_restricted(payload: dict[str, Any]) -> list[str]:
    return [key for key in payload if key not in {"wording", "availability"}] + [
        key for key in _W_FORBIDDEN_PROPERTIES if key in payload
    ]


def s_prose_hits(payload: dict[str, Any]) -> list[str]:
    text = dump_payload(payload)
    return [token for token in S_PROSE_FORBIDDEN if token in text]


def fact_multiset_from_f(payload: dict[str, Any]) -> Counter[tuple[str, str, str, str]]:
    counts: Counter[tuple[str, str, str, str]] = Counter()
    for record in payload.get("facts") or []:
        counts[
            (
                record["object"],
                record["property"],
                json.dumps(record.get("value"), sort_keys=True, default=str),
                str(record.get("availability")),
            )
        ] += 1
    return counts


def _cell_tuple(obj: str, prop: str, cell: Any) -> tuple[str, str, str, str]:
    if isinstance(cell, dict) and "value" in cell and "availability" in cell:
        value, availability = cell["value"], str(cell["availability"])
    else:
        value, availability = cell, "present"
    return (obj, prop, json.dumps(value, sort_keys=True, default=str), availability)


def fact_multiset_from_s(payload: dict[str, Any]) -> Counter[tuple[str, str, str, str]]:
    counts: Counter[tuple[str, str, str, str]] = Counter()
    for obj, block in (
        ("source_occurrence", payload.get("source_occurrence") or {}),
        ("normalised", payload.get("normalised") or {}),
        ("response_definition", payload.get("response_definition") or {}),
        ("platform_profile", payload.get("platform_profile") or {}),
        ("direct_branching", payload.get("direct_branching") or {}),
    ):
        for prop, cell in block.items():
            counts[_cell_tuple(obj, prop, cell)] += 1
    for parent in payload.get("direct_parents") or []:
        subject = parent.get("parent_id")
        for prop, cell in parent.items():
            if prop == "parent_id":
                continue
            counts[_cell_tuple(str(subject), prop, cell)] += 1
    for rel in payload.get("relationships") or []:
        counts[
            (
                "relationship",
                str(rel.get("kind")),
                json.dumps(rel.get("to"), sort_keys=True, default=str),
                str(rel.get("availability") or "present"),
            )
        ] += 1
    return counts


def parent_bindings_from_f(payload: dict[str, Any]) -> list[tuple[str, str, Any, str]]:
    rows = []
    for record in payload.get("facts") or []:
        if str(record.get("object", "")).startswith("parent:"):
            rows.append(
                (
                    record["object"],
                    record["property"],
                    record.get("value"),
                    str(record.get("availability")),
                )
            )
    return rows


def parent_bindings_from_s(payload: dict[str, Any]) -> list[tuple[str, str, Any, str]]:
    rows = []
    for parent in payload.get("direct_parents") or []:
        subject = parent.get("parent_id")
        for prop, cell in parent.items():
            if prop == "parent_id":
                continue
            if isinstance(cell, dict) and "value" in cell:
                rows.append((str(subject), prop, cell.get("value"), str(cell.get("availability"))))
    return rows


def parity(facts: tuple[EvidenceFact, ...], flat: dict[str, Any], structured: dict[str, Any]) -> dict[str, Any]:
    inventory = Counter(
        (
            fact.object,
            fact.property,
            json.dumps(fact.value, sort_keys=True, default=str),
            fact.availability,
        )
        for fact in facts
        if fact.fs_visible
    )
    left = fact_multiset_from_f(flat)
    right = fact_multiset_from_s(structured)
    return {
        "fs_equal": left == right,
        "f_matches_inventory": left == inventory,
        "s_matches_inventory": right == inventory,
        "only_in_F": [[*item, count] for item, count in (left - right).items()],
        "only_in_S": [[*item, count] for item, count in (right - left).items()],
        "s_prose_hits": s_prose_hits(structured),
        "parent_bindings_equal": sorted(parent_bindings_from_f(flat), key=str)
        == sorted(parent_bindings_from_s(structured), key=str),
    }
