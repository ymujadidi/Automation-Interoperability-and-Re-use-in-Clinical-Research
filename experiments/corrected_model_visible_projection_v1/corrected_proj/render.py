"""Render W/F/S from the corrected inventory. S is the existing adapter projection plus whitelist fields."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from ch5_llm_semantics.config import Condition
from ch5_llm_semantics.projections import (
    CHAPTER3_MAPPING,
    CHAPTER4_MAPPING,
    _W_FORBIDDEN_PROPERTIES,
    FactInventory,
    wording_from_occurrence,
)
from ch5_llm_semantics.schemas import EvidenceFact
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.provenance.hashing import hash_text

from . import PROJECTION_VERSION, S_REPOSITORY_MODEL_EXPORT, S_REPRESENTATION_KIND


def render_w(occurrence: SourceOccurrence) -> dict[str, Any]:
    wording, availability = wording_from_occurrence(occurrence)
    return {"wording": wording, "availability": availability}


def render_f(facts: tuple[EvidenceFact, ...]) -> dict[str, Any]:
    inventory = FactInventory(facts)
    visible = inventory.visible(Condition.F)
    return {
        "representation": "flat_facts",
        "facts": [
            {
                "fact_id": fact.fact_id,
                "object": fact.object,
                "property": fact.property,
                "value": fact.value,
                "value_type": fact.value_type,
                "availability": fact.availability,
                "evidence_category": fact.evidence_category,
            }
            for fact in visible
        ],
    }


def render_s(facts: tuple[EvidenceFact, ...]) -> dict[str, Any]:
    """Existing `_structured_payload` shape, with whitelist fields added. Not a repository export."""
    by_prop = {(fact.object, fact.property): fact for fact in facts}

    def value(obj: str, prop: str) -> Any:
        fact = by_prop.get((obj, prop))
        return None if fact is None else fact.value

    def availability(obj: str, prop: str) -> str:
        fact = by_prop.get((obj, prop))
        if fact is None:
            return "unavailable"
        return fact.availability

    parents: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for fact in facts:
        if fact.object != "dependency":
            continue
        if fact.property == "parent_component_id":
            current = {"component_id": fact.value}
            parents.append(current)
        elif current is not None and fact.property in {
            "parent_wording",
            "parent_source_form",
            "parent_response_options",
            "parent_relation",
        }:
            key = fact.property.removeprefix("parent_")
            current[key] = fact.value
            current[f"{key}_availability"] = fact.availability

    occurrence = {
        "source_form": value("source_occurrence", "source_form"),
        "source_section": value("source_occurrence", "source_section"),
        "source_group": value("source_occurrence", "source_group"),
        "source_order": value("source_occurrence", "source_order"),
        "wording": value("source_occurrence", "wording"),
        "source_text_original": value("source_occurrence", "source_text_original"),
        "source_description": value("source_occurrence", "source_description"),
        "source_instruction": value("source_occurrence", "source_instruction"),
        "source_datatype": value("source_occurrence", "source_datatype"),
        "source_native_field_type": value("source_occurrence", "source_native_field_type"),
        "source_response_type": value("source_occurrence", "source_response_type"),
        "response_options": value("source_occurrence", "response_options"),
        "response_label_ref": value("source_occurrence", "response_label_ref"),
        "source_platform_codes": value("source_occurrence", "source_platform_codes"),
        "unit": value("source_occurrence", "source_unit_original"),
        "source_unit_normalised": value("source_occurrence", "source_unit_normalised"),
        "validation": value("source_occurrence", "source_validation"),
        "applicability_raw": value("source_occurrence", "source_applicability_raw"),
        "applicability_evidence_status": value("source_occurrence", "applicability_evidence_status"),
        "rule_artifact_status": value("source_occurrence", "rule_artifact_status"),
        "source_requiredness": value("source_occurrence", "source_requiredness"),
        "derivation_raw": value("source_occurrence", "source_derivation_raw"),
        "source_repeat_context": value("source_occurrence", "source_repeat_context"),
        "platform_display_status": value("source_occurrence", "source_display_status"),
        "source_platform": value("source_occurrence", "source_platform"),
        "source_study": value("source_occurrence", "source_study"),
        "source_form_version": value("source_occurrence", "source_form_version"),
        "source_group_layout": value("source_occurrence", "source_group_layout"),
        "source_component_id": value("source_occurrence", "source_component_id"),
        "chapter3_contract": "ovg_crf_mapper.contracts.source_occurrence.SourceOccurrence",
    }
    form = value("source_occurrence", "source_form")
    section = value("source_occurrence", "source_section")
    nodes = [{"kind": "Form", "id": form}]
    edges: list[dict[str, Any]] = []
    if section:
        nodes.append({"kind": "Section", "id": section})
        edges.append({"kind": "occursIn", "from": section, "to": form})
        edges.append({"kind": "occursIn", "from": "source_occurrence", "to": section})
    else:
        edges.append({"kind": "occursIn", "from": "source_occurrence", "to": form})
    nodes.append({"kind": "SourceOccurrence", "id": "source_occurrence"})
    order = value("source_occurrence", "source_order")
    if order is not None:
        edges.append({"kind": "orderedAs", "from": "source_occurrence", "value": order})
    for parent in parents:
        edges.append(
            {
                "kind": "dependsOn",
                "from": "source_occurrence",
                "to": parent.get("component_id"),
            }
        )
    derivation = value("source_occurrence", "source_derivation_raw")
    if derivation:
        edges.append({"kind": "derivedFrom", "from": "source_occurrence", "expression": derivation})

    availability = {
        fact.property: fact.availability
        for fact in facts
        if fact.object == "source_occurrence"
    }
    return {
        "representation": "chapter3_canonical_plus_chapter4_form_graph",
        "representation_kind": S_REPRESENTATION_KIND,
        "repository_model_export": S_REPOSITORY_MODEL_EXPORT,
        "projection_version": PROJECTION_VERSION,
        "chapter3_mapping": CHAPTER3_MAPPING,
        "chapter4_mapping": CHAPTER4_MAPPING,
        "chapter3_canonical_occurrence": occurrence,
        "normalised": {
            "normalised_datatype": value("normalised", "normalised_datatype"),
            "normalised_unit": value("normalised", "normalised_unit"),
            "normalised_constraints": value("normalised", "normalised_constraints"),
            "numeric_range": value("normalised", "numeric_range"),
            "normalisation_limitations": value("normalised", "normalisation_limitations"),
        },
        "response_definition": {
            "response_label": value("response_definition", "response_label"),
            "response_options_text": value("response_definition", "response_options_text"),
            "response_values_text": value("response_definition", "response_values_text"),
            "response_defined_by_items": value("response_definition", "response_defined_by_items"),
            "response_referenced_by_items": value("response_definition", "response_referenced_by_items"),
            "response_conflicting_definitions": value("response_definition", "response_conflicting_definitions"),
            "response_has_conflict": value("response_definition", "response_has_conflict"),
        },
        "platform_profile": {
            fact.property: fact.value for fact in facts if fact.object == "platform_profile"
        },
        "chapter4_form_graph": {
            "nodes": nodes,
            "edges": edges,
            "parent_fields": parents,
            "unresolved_direct_references": value("dependency", "unresolved_direct_references"),
            "dependency_cycle_detection": value("dependency", "dependency_cycle_detection"),
        },
        "availability": availability,
        "availability_normalised": {
            fact.property: fact.availability for fact in facts if fact.object == "normalised"
        },
        "availability_response_definition": {
            fact.property: fact.availability for fact in facts if fact.object == "response_definition"
        },
        "availability_platform_profile": {
            fact.property: fact.availability for fact in facts if fact.object == "platform_profile"
        },
        "availability_dependency": {
            fact.property: [
                item.availability
                for item in facts
                if item.object == "dependency" and item.property == fact.property
            ]
            for fact in facts
            if fact.object == "dependency"
        },
    }


def dump_payload(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def payload_hash(payload: Any) -> str:
    return hash_text(dump_payload(payload))


def assert_w_restricted(payload: dict[str, Any]) -> list[str]:
    leaked = [key for key in payload if key not in {"wording", "availability"}]
    leaked += [key for key in _W_FORBIDDEN_PROPERTIES if key in payload]
    return leaked


def fact_multiset_from_inventory(facts: tuple[EvidenceFact, ...]) -> Counter[tuple[str, str, str, str]]:
    counts: Counter[tuple[str, str, str, str]] = Counter()
    for fact in facts:
        counts[
            (
                fact.object,
                fact.property,
                json.dumps(fact.value, sort_keys=True, default=str),
                fact.availability,
            )
        ] += 1
    return counts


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


def fact_multiset_from_s(payload: dict[str, Any]) -> Counter[tuple[str, str, str, str]]:
    counts: Counter[tuple[str, str, str, str]] = Counter()
    occ = payload.get("chapter3_canonical_occurrence") or {}
    availability = payload.get("availability") or {}
    remap = {
        "unit": "source_unit_original",
        "validation": "source_validation",
        "applicability_raw": "source_applicability_raw",
        "derivation_raw": "source_derivation_raw",
        "platform_display_status": "source_display_status",
    }
    for prop, raw in occ.items():
        if prop == "chapter3_contract":
            continue
        inventory_prop = remap.get(prop, prop)
        counts[
            (
                "source_occurrence",
                inventory_prop,
                json.dumps(raw, sort_keys=True, default=str),
                str(availability.get(inventory_prop, availability.get(prop, "present" if raw not in (None, "", [], {}) else "unavailable"))),
            )
        ] += 1
    normalised = payload.get("normalised") or {}
    avail_n = payload.get("availability_normalised") or {}
    for prop, raw in normalised.items():
        counts[
            (
                "normalised",
                prop,
                json.dumps(raw, sort_keys=True, default=str),
                str(avail_n.get(prop, "present" if raw not in (None, "", [], {}) else "unavailable")),
            )
        ] += 1
    definition = payload.get("response_definition") or {}
    avail_r = payload.get("availability_response_definition") or {}
    for prop, raw in definition.items():
        counts[
            (
                "response_definition",
                prop,
                json.dumps(raw, sort_keys=True, default=str),
                str(avail_r.get(prop, "present" if raw not in (None, "", [], {}) else "unavailable")),
            )
        ] += 1
    profile = payload.get("platform_profile") or {}
    avail_p = payload.get("availability_platform_profile") or {}
    for prop, raw in profile.items():
        counts[
            (
                "platform_profile",
                prop,
                json.dumps(raw, sort_keys=True, default=str),
                str(avail_p.get(prop, "present" if raw not in (None, "", [], {}) else "unavailable")),
            )
        ] += 1
    graph = payload.get("chapter4_form_graph") or {}
    for parent in graph.get("parent_fields") or []:
        counts[
            (
                "dependency",
                "parent_component_id",
                json.dumps(parent.get("component_id"), sort_keys=True, default=str),
                "present",
            )
        ] += 1
        counts[
            (
                "dependency",
                "parent_wording",
                json.dumps(parent.get("wording"), sort_keys=True, default=str),
                str(parent.get("wording_availability") or ("present" if parent.get("wording") else "unavailable")),
            )
        ] += 1
        counts[
            (
                "dependency",
                "parent_source_form",
                json.dumps(parent.get("source_form"), sort_keys=True, default=str),
                str(parent.get("source_form_availability") or ("present" if parent.get("source_form") else "unavailable")),
            )
        ] += 1
        counts[
            (
                "dependency",
                "parent_response_options",
                json.dumps(parent.get("response_options"), sort_keys=True, default=str),
                str(
                    parent.get("response_options_availability")
                    or ("present" if parent.get("response_options") else "unavailable")
                ),
            )
        ] += 1
        counts[
            (
                "dependency",
                "parent_relation",
                json.dumps(parent.get("relation"), sort_keys=True, default=str),
                str(parent.get("relation_availability") or "present"),
            )
        ] += 1
    counts[
        (
            "dependency",
            "unresolved_direct_references",
            json.dumps(graph.get("unresolved_direct_references"), sort_keys=True, default=str),
            "examined_empty" if not graph.get("unresolved_direct_references") else "present",
        )
    ] += 1
    counts[
        (
            "dependency",
            "dependency_cycle_detection",
            json.dumps(graph.get("dependency_cycle_detection"), sort_keys=True, default=str),
            "present",
        )
    ] += 1
    return counts


def parity(facts: tuple[EvidenceFact, ...], flat: dict[str, Any], structured: dict[str, Any]) -> dict[str, Any]:
    inventory = fact_multiset_from_inventory(facts)
    left = fact_multiset_from_f(flat)
    right = fact_multiset_from_s(structured)
    only_f = left - right
    only_s = right - left
    only_inv_f = inventory - left
    only_f_inv = left - inventory
    return {
        "fs_equal": left == right,
        "f_matches_inventory": left == inventory,
        "s_matches_inventory": right == inventory,
        "only_in_F": [[*item, count] for item, count in only_f.items()],
        "only_in_S": [[*item, count] for item, count in only_s.items()],
        "inventory_not_in_F": [[*item, count] for item, count in only_inv_f.items()],
        "F_not_in_inventory": [[*item, count] for item, count in only_f_inv.items()],
    }
