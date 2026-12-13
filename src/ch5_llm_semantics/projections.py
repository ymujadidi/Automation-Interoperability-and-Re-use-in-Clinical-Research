"""Canonical evidence inventory and the three audited source projections."""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

from ch5_llm_semantics.config import Condition
from ch5_llm_semantics.schemas import ArmRendering, EvidenceFact
from ovg_crf_mapper.contracts.enums import ApplicabilityEvidenceStatus
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.experiments.context_first_v1.context import clean_label
from ovg_crf_mapper.provenance.hashing import hash_mapping, hash_text

__all__ = [
    "CHAPTER3_MAPPING",
    "CHAPTER4_MAPPING",
    "INVENTORY_VERSION",
    "PROJECTION_VERSION",
    "WORDING_COMPOSITION",
    "FactInventory",
    "build_inventory",
    "normalised_fact_multiset",
    "parity_report",
    "render_arm",
    "wording_from_occurrence",
]

INVENTORY_VERSION = "ch5-fact-inventory-1.0.0"
PROJECTION_VERSION = "ch5-projections-1.0.0"

WORDING_COMPOSITION = (
    "W uses OccurrenceContext.cleaned_field_label composition: clean_label applied to "
    "source_text_normalised if present, otherwise source_text_original. Markup is stripped "
    "and whitespace collapsed. Information already present in that wording is retained. "
    "No source identifier, form title, section, response options, datatype or extra context "
    "is added. Missing wording is recorded as unavailable, never filled from other fields."
)

CHAPTER3_MAPPING = (
    "S.chapter3_canonical_occurrence maps to ovg_crf_mapper.contracts.source_occurrence."
    "SourceOccurrence: typed occurrence identity, text, datatype, value domain, units, "
    "constraints, applicability, derivation, order, containment (form/section/group), and "
    "applicability_evidence_status. Platform behaviour (display/show-hide) stays in "
    "platform_profile and is never promoted to a submission constraint."
)

CHAPTER4_MAPPING = (
    "S.chapter4_form_graph uses graph.projection node/edge kinds without semantic "
    "correspondence edges: Form, Section, SourceOccurrence nodes and occursIn containment "
    "plus explicit dependsOn / derivedFrom / orderedBefore relationship edges. "
    "conformsTo/refines/closeMatch/doesNotMatch edges are excluded: those are correspondence "
    "outcomes, not source facts."
)

_W_FORBIDDEN_PROPERTIES = frozenset(
    {
        "occurrence_id",
        "source_component_id",
        "source_form",
        "source_section",
        "source_group",
        "source_datatype",
        "source_native_field_type",
        "response_options",
        "unit",
        "validation",
        "applicability_raw",
        "derivation_raw",
        "parent_component_id",
        "parent_wording",
        "source_order",
        "event_or_visit",
        "repeat_group",
        "platform_display_status",
    }
)


def wording_from_occurrence(occurrence: SourceOccurrence) -> tuple[str | None, str]:
    """Return (wording, availability) using the documented composition."""
    source = occurrence.source_text_normalised or occurrence.source_text_original
    cleaned = clean_label(source)
    if cleaned:
        return cleaned, "present"
    if occurrence.source_text_original or occurrence.source_text_normalised:
        return None, "examined_empty"
    return None, "unavailable"


def _fid(index: int) -> str:
    return f"f_{index:04d}"


def build_inventory(
    occurrence: SourceOccurrence,
    *,
    parent_wording_by_component: dict[str, str] | None = None,
) -> tuple[EvidenceFact, ...]:
    """Facts actually present or deterministically derived. Nothing is inferred."""
    parents = parent_wording_by_component or {}
    facts: list[EvidenceFact] = []
    index = 1

    def add(
        *,
        obj: str,
        prop: str,
        value: Any,
        value_type: str,
        origin: str,
        category: str,
        locator: str,
        availability: str,
        w_visible: bool,
        fs_visible: bool = True,
    ) -> None:
        nonlocal index
        facts.append(
            EvidenceFact(
                fact_id=_fid(index),
                object=obj,
                property=prop,
                value=value,
                value_type=value_type,
                origin=origin,
                evidence_category=category,
                source_locator=locator,
                availability=availability,
                w_visible=w_visible,
                fs_visible=fs_visible,
            )
        )
        index += 1

    wording, wording_avail = wording_from_occurrence(occurrence)
    add(
        obj="source_occurrence",
        prop="wording",
        value=wording,
        value_type="string_or_null",
        origin="stage_a.source_text",
        category="wording",
        locator="source_text",
        availability=wording_avail,
        w_visible=True,
    )

    def present(value: Any) -> str:
        if value in (None, "", (), {}, []):
            return "unavailable"
        return "present"

    fs_fields: tuple[tuple[str, Any, str, str, str], ...] = (
        ("source_form", occurrence.source_form, "string", "containment", "source_form"),
        ("source_section", occurrence.source_section, "string_or_null", "containment", "source_section"),
        ("source_group", occurrence.source_group, "string_or_null", "containment", "source_group"),
        ("source_order", occurrence.source_order, "int_or_null", "order", "source_order"),
        (
            "source_datatype",
            occurrence.source_datatype,
            "string_or_null",
            "value_domain",
            "source_datatype",
        ),
        (
            "source_native_field_type",
            occurrence.source_native_field_type,
            "string_or_null",
            "value_domain",
            "source_native_field_type",
        ),
        ("unit", occurrence.source_unit_original, "string_or_null", "units", "source_unit_original"),
        (
            "applicability_raw",
            occurrence.source_applicability_raw,
            "string_or_null",
            "constraint",
            "source_applicability_raw",
        ),
        (
            "derivation_raw",
            occurrence.source_derivation_raw,
            "string_or_null",
            "dependency",
            "source_derivation_raw",
        ),
        (
            "event_or_visit",
            occurrence.source_repeat_context or occurrence.source_form_version,
            "string_or_null",
            "context",
            "source_repeat_context",
        ),
        ("repeat_group", occurrence.source_group, "string_or_null", "containment", "source_group"),
    )
    for prop, value, value_type, category, locator in fs_fields:
        add(
            obj="source_occurrence",
            prop=prop,
            value=value,
            value_type=value_type,
            origin="stage_a",
            category=category,
            locator=locator,
            availability=present(value),
            w_visible=False,
        )

    options = ()
    if occurrence.source_response_domain is not None:
        options = tuple(
            {"code": opt.code, "label": opt.label, "order": opt.order}
            for opt in occurrence.source_response_domain.options
        )
    add(
        obj="source_occurrence",
        prop="response_options",
        value=options,
        value_type="option_list",
        origin="stage_a.value_domain",
        category="value_domain",
        locator="source_response_domain",
        availability=present(options),
        w_visible=False,
    )
    add(
        obj="source_occurrence",
        prop="validation",
        value=dict(occurrence.source_validation or {}),
        value_type="mapping",
        origin="stage_a",
        category="constraint",
        locator="source_validation",
        availability=present(occurrence.source_validation),
        w_visible=False,
    )

    evidence_status = occurrence.applicability_evidence_status
    if evidence_status is ApplicabilityEvidenceStatus.NOT_AVAILABLE:
        avail = "unavailable"
        encoded = None
    elif evidence_status is ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES:
        avail = "examined_empty"
        encoded = "none_encoded_in_supplied_sources"
    else:
        avail = "present" if occurrence.source_applicability_raw else "examined_empty"
        encoded = evidence_status.value
    add(
        obj="source_occurrence",
        prop="applicability_evidence_status",
        value=encoded,
        value_type="enum_or_null",
        origin="stage_a.applicability_evidence_status",
        category="constraint",
        locator="applicability_evidence_status",
        availability=avail,
        w_visible=False,
    )

    display = occurrence.source_display_status
    add(
        obj="source_occurrence",
        prop="platform_display_status",
        value=display,
        value_type="string_or_null",
        origin="stage_a.platform_profile",
        category="platform_behaviour",
        locator="source_display_status",
        availability=present(display),
        w_visible=False,
    )

    named_parents = _parent_names(occurrence.source_applicability_raw)
    for name in named_parents:
        add(
            obj="dependency",
            prop="parent_component_id",
            value=name,
            value_type="string",
            origin="stage_a.applicability_expression",
            category="dependency",
            locator="source_applicability_raw",
            availability="present",
            w_visible=False,
        )
        parent_text = parents.get(name)
        add(
            obj="dependency",
            prop="parent_wording",
            value=parent_text,
            value_type="string_or_null",
            origin="stage_a.parent_occurrence",
            category="parent",
            locator=f"parent:{name}",
            availability="present" if parent_text else "unavailable",
            w_visible=False,
        )

    return tuple(facts)


def _parent_names(expression: str | None) -> tuple[str, ...]:
    if not expression:
        return ()
    found = re.findall(r"\[([^]]+)\]", expression)
    unique: list[str] = []
    for name in found:
        token = name.strip()
        if token and token not in unique:
            unique.append(token)
    return tuple(unique)


class FactInventory:
    def __init__(self, facts: tuple[EvidenceFact, ...]) -> None:
        self.facts = facts
        self.version = INVENTORY_VERSION

    def visible(self, condition: Condition) -> tuple[EvidenceFact, ...]:
        if condition is Condition.W:
            return tuple(fact for fact in self.facts if fact.w_visible)
        return tuple(fact for fact in self.facts if fact.fs_visible)

    def hash(self) -> str:
        return hash_mapping(
            {
                "version": self.version,
                "facts": [fact.model_dump(mode="json") for fact in self.facts],
            }
        )


def _estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4) if text else 0


def render_arm(inventory: FactInventory, condition: Condition) -> ArmRendering:
    facts = inventory.visible(condition)
    if condition is Condition.W:
        wording_facts = [fact for fact in facts if fact.property == "wording"]
        wording = wording_facts[0].value if wording_facts else None
        payload = {"wording": wording, "availability": wording_facts[0].availability if wording_facts else "unavailable"}
        leaked = [fact.property for fact in facts if fact.property in _W_FORBIDDEN_PROPERTIES]
        if leaked:
            raise ValueError(f"W rendering leaked non-wording properties: {leaked}")
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        manifest = ("wording",)
    elif condition is Condition.F:
        records = [
            {
                "fact_id": fact.fact_id,
                "object": fact.object,
                "property": fact.property,
                "value": fact.value,
                "value_type": fact.value_type,
                "availability": fact.availability,
                "evidence_category": fact.evidence_category,
            }
            for fact in facts
        ]
        payload = {"representation": "flat_facts", "facts": records}
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        manifest = tuple(sorted({f"{fact.object}.{fact.property}" for fact in facts}))
    else:
        payload = _structured_payload(facts)
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        manifest = tuple(sorted({f"{fact.object}.{fact.property}" for fact in facts}))
    return ArmRendering(
        condition=condition,
        text=text,
        fact_ids=tuple(fact.fact_id for fact in facts),
        field_manifest=manifest,
        character_count=len(text),
        token_count_estimate=_estimate_tokens(text),
        rendering_hash=hash_text(text),
        truncated=False,
    )


def _structured_payload(facts: tuple[EvidenceFact, ...]) -> dict[str, Any]:
    by_prop = {(fact.object, fact.property): fact for fact in facts}

    def value(obj: str, prop: str) -> Any:
        fact = by_prop.get((obj, prop))
        return None if fact is None else fact.value

    parents = [
        {"component_id": fact.value}
        for fact in facts
        if fact.object == "dependency" and fact.property == "parent_component_id"
    ]
    parent_wording = [
        fact.value
        for fact in facts
        if fact.object == "dependency" and fact.property == "parent_wording"
    ]
    for item, wording in zip(parents, parent_wording, strict=False):
        item["wording"] = wording

    occurrence = {
        "source_form": value("source_occurrence", "source_form"),
        "source_section": value("source_occurrence", "source_section"),
        "source_group": value("source_occurrence", "source_group"),
        "source_order": value("source_occurrence", "source_order"),
        "wording": value("source_occurrence", "wording"),
        "source_datatype": value("source_occurrence", "source_datatype"),
        "source_native_field_type": value("source_occurrence", "source_native_field_type"),
        "response_options": value("source_occurrence", "response_options"),
        "unit": value("source_occurrence", "unit"),
        "validation": value("source_occurrence", "validation"),
        "applicability_raw": value("source_occurrence", "applicability_raw"),
        "applicability_evidence_status": value(
            "source_occurrence", "applicability_evidence_status"
        ),
        "derivation_raw": value("source_occurrence", "derivation_raw"),
        "event_or_visit": value("source_occurrence", "event_or_visit"),
        "repeat_group": value("source_occurrence", "repeat_group"),
        "platform_display_status": value("source_occurrence", "platform_display_status"),
        "chapter3_contract": "ovg_crf_mapper.contracts.source_occurrence.SourceOccurrence",
    }
    form = value("source_occurrence", "source_form")
    section = value("source_occurrence", "source_section")
    nodes = [{"kind": "Form", "id": form}]
    edges = []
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
                "to": parent["component_id"],
            }
        )
    derivation = value("source_occurrence", "derivation_raw")
    if derivation:
        edges.append({"kind": "derivedFrom", "from": "source_occurrence", "expression": derivation})
    return {
        "representation": "chapter3_canonical_plus_chapter4_form_graph",
        "chapter3_mapping": CHAPTER3_MAPPING,
        "chapter4_mapping": CHAPTER4_MAPPING,
        "chapter3_canonical_occurrence": occurrence,
        "chapter4_form_graph": {"nodes": nodes, "edges": edges, "parent_fields": parents},
        "availability": {
            fact.property: fact.availability
            for fact in facts
            if fact.object == "source_occurrence"
        },
    }


def normalised_fact_multiset(rendering: ArmRendering) -> Counter[tuple[str, str, str, str]]:
    """Parse a rendering back to (object, property, value_json, availability)."""
    payload = json.loads(rendering.text)
    counts: Counter[tuple[str, str, str, str]] = Counter()
    if rendering.condition is Condition.W:
        counts[
            (
                "source_occurrence",
                "wording",
                json.dumps(payload.get("wording"), sort_keys=True),
                str(payload.get("availability")),
            )
        ] += 1
        return counts
    if rendering.condition is Condition.F:
        for record in payload.get("facts", []):
            counts[
                (
                    record["object"],
                    record["property"],
                    json.dumps(record.get("value"), sort_keys=True),
                    str(record.get("availability")),
                )
            ] += 1
        return counts
    occ = payload.get("chapter3_canonical_occurrence") or {}
    availability = payload.get("availability") or {}
    for prop, value in occ.items():
        if prop == "chapter3_contract":
            continue
        counts[
            (
                "source_occurrence",
                prop,
                json.dumps(value, sort_keys=True),
                str(availability.get(prop, "present" if value not in (None, "", [], {}) else "unavailable")),
            )
        ] += 1
    graph = payload.get("chapter4_form_graph") or {}
    for parent in graph.get("parent_fields") or []:
        counts[
            (
                "dependency",
                "parent_component_id",
                json.dumps(parent.get("component_id"), sort_keys=True),
                "present",
            )
        ] += 1
        counts[
            (
                "dependency",
                "parent_wording",
                json.dumps(parent.get("wording"), sort_keys=True),
                "present" if parent.get("wording") else "unavailable",
            )
        ] += 1
    return counts


def parity_report(flat: ArmRendering, structured: ArmRendering) -> dict[str, Any]:
    left = normalised_fact_multiset(flat)
    right = normalised_fact_multiset(structured)
    only_f = left - right
    only_s = right - left
    return {
        "equal": left == right,
        "only_in_F": [[*item, count] for item, count in only_f.items()],
        "only_in_S": [[*item, count] for item, count in only_s.items()],
        "projection_version": PROJECTION_VERSION,
    }
