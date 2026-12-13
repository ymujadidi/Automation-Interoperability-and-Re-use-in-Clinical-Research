"""Whitelist fact inventory from the traced importer / normaliser / context pipeline."""

from __future__ import annotations

from typing import Any

from ch5_llm_semantics.projections import wording_from_occurrence
from ch5_llm_semantics.schemas import EvidenceFact
from ovg_crf_mapper.contracts.enums import ApplicabilityEvidenceStatus
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence

from . import INVENTORY_VERSION

SOURCE_PROPERTY_WHITELIST: tuple[str, ...] = (
    "wording",
    "source_text_original",
    "source_description",
    "source_instruction",
    "source_platform",
    "source_study",
    "source_form",
    "source_form_version",
    "source_section",
    "source_group",
    "source_group_layout",
    "source_order",
    "source_component_id",
    "source_datatype",
    "source_native_field_type",
    "source_response_type",
    "source_unit_original",
    "source_unit_normalised",
    "source_validation",
    "source_applicability_raw",
    "applicability_evidence_status",
    "rule_artifact_status",
    "source_requiredness",
    "source_derivation_raw",
    "source_repeat_context",
    "source_display_status",
    "response_options",
    "response_label_ref",
    "source_platform_codes",
)

NORMALISED_PROPERTY_WHITELIST: tuple[str, ...] = (
    "normalised_datatype",
    "normalised_unit",
    "normalised_constraints",
    "numeric_range",
    "normalisation_limitations",
)

RESPONSE_PROPERTY_WHITELIST: tuple[str, ...] = (
    "response_label",
    "response_options_text",
    "response_values_text",
    "response_defined_by_items",
    "response_referenced_by_items",
    "response_conflicting_definitions",
    "response_has_conflict",
)

PROFILE_KEY_WHITELIST: tuple[str, ...] = (
    "response_type",
    "data_type",
    "response_label",
    "response_label_is_reused",
    "section",
    "group",
    "header",
    "subheader",
    "inline_condition",
    "item_display_status",
    "group_display_status",
    "group_repeat_number",
    "group_repeat_max",
    "phi",
    "field_type",
    "question_number",
    "page_number",
    "column_number",
)

DEPENDENCY_PROPERTY_WHITELIST: tuple[str, ...] = (
    "parent_component_id",
    "parent_wording",
    "parent_source_form",
    "parent_response_options",
    "parent_relation",
    "unresolved_direct_references",
    "dependency_cycle_detection",
)

EXCLUDED_FROM_MODEL_VISIBLE: tuple[str, ...] = (
    "prior_classification",
    "ovg_match",
    "candidate_score",
    "semantic_judgement",
    "human_gold",
    "previous_question",
    "next_question",
    "transitive_dependency",
    "runtime_event_context",
)


def _fid(index: int) -> str:
    return f"f_{index:04d}"


def _present(value: Any) -> str:
    if value in (None, "", (), {}, []):
        return "unavailable"
    return "present"


def _dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(key): _dump(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_dump(item) for item in value]
    if hasattr(value, "value"):
        return value.value
    return value


def _response_options(occurrence: SourceOccurrence) -> list[dict[str, Any]]:
    domain = occurrence.source_response_domain
    if domain is None:
        return []
    return [
        {"code": option.code, "label": option.label, "order": option.order}
        for option in domain.options
    ]


def _limitations(
    occurrence: SourceOccurrence,
    normalised: NormalisedOccurrence | None,
) -> list[str]:
    notes: list[str] = [
        "dependency_cycle_detection_unsupported",
        "no_sourceoccurrence_repository_materialiser",
        "direct_branching_parents_only_no_transitive_or_runtime_context",
    ]
    raw = dict(occurrence.source_validation or {})
    validation = str(raw.get("validation") or "")
    numeric = None if normalised is None else normalised.constraints.numeric_range
    if "func:range" in validation and numeric is None:
        notes.append("openclinica_func_range_not_parsed_to_numeric_range")
    if occurrence.source_platform.value == "openclinica3":
        if occurrence.source_applicability_raw is None:
            notes.append("external_rule_xml_not_supplied_not_interpreted_as_no_rule")
    if numeric is None:
        notes.append("numeric_range_null_not_an_absolute_admissible_value_restriction")
    return notes


def build_corrected_inventory(
    occurrence: SourceOccurrence,
    *,
    normalised: NormalisedOccurrence | None,
    context: OccurrenceContext | None,
    response_definition: dict[str, Any] | None,
    parent_occurrences: dict[str, SourceOccurrence],
) -> tuple[EvidenceFact, ...]:
    facts: list[EvidenceFact] = []
    index = 1

    def add(
        obj: str,
        prop: str,
        value: Any,
        value_type: str,
        origin: str,
        category: str,
        locator: str,
        availability: str,
        w_visible: bool = False,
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
                fs_visible=True,
            )
        )
        index += 1

    wording, wording_avail = wording_from_occurrence(occurrence)
    add(
        "source_occurrence",
        "wording",
        wording,
        "string_or_null",
        "wording_from_occurrence",
        "wording",
        "source_text_normalised_or_source_text_original",
        wording_avail,
        w_visible=True,
    )

    scalar_fields: tuple[tuple[str, Any, str, str, str], ...] = (
        ("source_text_original", occurrence.source_text_original, "string_or_null", "wording", "source_text_original"),
        ("source_description", occurrence.source_description, "string_or_null", "description", "source_description"),
        ("source_instruction", occurrence.source_instruction, "string_or_null", "instruction", "source_instruction"),
        ("source_platform", occurrence.source_platform.value, "string", "identity", "source_platform"),
        ("source_study", occurrence.source_study, "string_or_null", "identity", "source_study"),
        ("source_form", occurrence.source_form, "string", "containment", "source_form"),
        ("source_form_version", occurrence.source_form_version, "string_or_null", "containment", "source_form_version"),
        ("source_section", occurrence.source_section, "string_or_null", "containment", "source_section"),
        ("source_group", occurrence.source_group, "string_or_null", "containment", "source_group"),
        ("source_group_layout", occurrence.source_group_layout, "string_or_null", "containment", "source_group_layout"),
        ("source_order", occurrence.source_order, "int_or_null", "order", "source_order"),
        ("source_component_id", occurrence.source_component_id, "string", "identity", "source_component_id"),
        ("source_datatype", occurrence.source_datatype, "string_or_null", "value_domain", "source_datatype"),
        (
            "source_native_field_type",
            occurrence.source_native_field_type,
            "string_or_null",
            "value_domain",
            "source_native_field_type",
        ),
        (
            "source_response_type",
            occurrence.source_response_type,
            "string_or_null",
            "value_domain",
            "source_response_type",
        ),
        ("source_unit_original", occurrence.source_unit_original, "string_or_null", "units", "source_unit_original"),
        (
            "source_unit_normalised",
            occurrence.source_unit_normalised,
            "string_or_null",
            "units",
            "source_unit_normalised",
        ),
        (
            "source_applicability_raw",
            occurrence.source_applicability_raw,
            "string_or_null",
            "constraint",
            "source_applicability_raw",
        ),
        ("source_requiredness", occurrence.source_requiredness, "bool_or_null", "constraint", "source_requiredness"),
        (
            "source_derivation_raw",
            occurrence.source_derivation_raw,
            "string_or_null",
            "dependency",
            "source_derivation_raw",
        ),
        (
            "source_repeat_context",
            occurrence.source_repeat_context,
            "string_or_null",
            "context",
            "source_repeat_context",
        ),
        (
            "source_display_status",
            occurrence.source_display_status,
            "string_or_null",
            "platform_behaviour",
            "source_display_status",
        ),
    )
    for prop, value, value_type, category, locator in scalar_fields:
        add(
            "source_occurrence",
            prop,
            _dump(value),
            value_type,
            "imported_source_occurrence",
            category,
            locator,
            _present(value),
        )

    add(
        "source_occurrence",
        "source_validation",
        dict(occurrence.source_validation or {}),
        "mapping",
        "imported_source_occurrence",
        "constraint",
        "source_validation",
        _present(occurrence.source_validation),
    )

    evidence_status = occurrence.applicability_evidence_status
    if evidence_status is ApplicabilityEvidenceStatus.NOT_AVAILABLE:
        status_avail = "unavailable"
        status_value = None
    elif evidence_status is ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES:
        status_avail = "examined_empty"
        status_value = "none_encoded_in_supplied_sources"
    else:
        status_value = evidence_status.value
        status_avail = "present" if occurrence.source_applicability_raw else "examined_empty"
    add(
        "source_occurrence",
        "applicability_evidence_status",
        status_value,
        "enum_or_null",
        "imported_source_occurrence",
        "constraint",
        "applicability_evidence_status",
        status_avail,
    )
    add(
        "source_occurrence",
        "rule_artifact_status",
        None if occurrence.rule_artifact_status is None else occurrence.rule_artifact_status.value,
        "enum_or_null",
        "imported_source_occurrence",
        "constraint",
        "rule_artifact_status",
        _present(occurrence.rule_artifact_status),
    )

    options = _response_options(occurrence)
    add(
        "source_occurrence",
        "response_options",
        options,
        "option_list",
        "imported_source_occurrence.source_response_domain",
        "value_domain",
        "source_response_domain",
        _present(options),
    )
    label_ref = (
        None
        if occurrence.source_response_domain is None
        else occurrence.source_response_domain.response_label_ref
    )
    add(
        "source_occurrence",
        "response_label_ref",
        label_ref,
        "string_or_null",
        "imported_source_occurrence.source_response_domain",
        "value_domain",
        "source_response_domain.response_label_ref",
        _present(label_ref),
    )
    add(
        "source_occurrence",
        "source_platform_codes",
        list(occurrence.source_platform_codes),
        "string_list",
        "imported_source_occurrence",
        "value_domain",
        "source_platform_codes",
        _present(occurrence.source_platform_codes),
    )

    profile = occurrence.platform_profile or {}
    for key in PROFILE_KEY_WHITELIST:
        value = profile.get(key)
        add(
            "platform_profile",
            key,
            _dump(value),
            "json",
            "imported_platform_profile",
            "platform_profile",
            f"platform_profile.{key}",
            _present(value),
        )

    if normalised is None:
        add(
            "normalised",
            "normalised_datatype",
            None,
            "mapping_or_null",
            "normalise_import",
            "normalisation",
            "NormalisedOccurrence.datatype",
            "unavailable",
        )
        add(
            "normalised",
            "normalised_unit",
            None,
            "mapping_or_null",
            "normalise_import",
            "normalisation",
            "NormalisedOccurrence.unit",
            "unavailable",
        )
        add(
            "normalised",
            "normalised_constraints",
            None,
            "mapping_or_null",
            "normalise_import",
            "normalisation",
            "NormalisedOccurrence.constraints",
            "unavailable",
        )
        add(
            "normalised",
            "numeric_range",
            None,
            "mapping_or_null",
            "normalise_constraints",
            "normalisation",
            "constraints.numeric_range",
            "examined_empty",
        )
    else:
        add(
            "normalised",
            "normalised_datatype",
            _dump(normalised.datatype),
            "mapping",
            "normalise_import",
            "normalisation",
            "NormalisedOccurrence.datatype",
            "present",
        )
        add(
            "normalised",
            "normalised_unit",
            None if normalised.unit is None else _dump(normalised.unit),
            "mapping_or_null",
            "normalise_import",
            "normalisation",
            "NormalisedOccurrence.unit",
            _present(normalised.unit),
        )
        add(
            "normalised",
            "normalised_constraints",
            _dump(normalised.constraints),
            "mapping",
            "normalise_import",
            "normalisation",
            "NormalisedOccurrence.constraints",
            "present",
        )
        add(
            "normalised",
            "numeric_range",
            None if normalised.constraints.numeric_range is None else _dump(normalised.constraints.numeric_range),
            "mapping_or_null",
            "normalise_constraints",
            "normalisation",
            "constraints.numeric_range",
            "examined_empty" if normalised.constraints.numeric_range is None else "present",
        )
    add(
        "normalised",
        "normalisation_limitations",
        _limitations(occurrence, normalised),
        "string_list",
        "traced_pipeline_limitations",
        "normalisation",
        "normalise_constraints+context_builder",
        "present",
    )

    definition = response_definition or {}
    add(
        "response_definition",
        "response_label",
        definition.get("label") or label_ref or profile.get("response_label"),
        "string_or_null",
        "build_response_label_registry",
        "value_domain",
        "response_labels.label",
        _present(definition.get("label") or label_ref or profile.get("response_label")),
    )
    add(
        "response_definition",
        "response_options_text",
        definition.get("options_text"),
        "string_or_null",
        "build_response_label_registry",
        "value_domain",
        "response_labels.options_text",
        _present(definition.get("options_text")),
    )
    add(
        "response_definition",
        "response_values_text",
        definition.get("values_text"),
        "string_or_null",
        "build_response_label_registry",
        "value_domain",
        "response_labels.values_text",
        _present(definition.get("values_text")),
    )
    add(
        "response_definition",
        "response_defined_by_items",
        list(definition.get("defined_by_items") or []),
        "string_list",
        "build_response_label_registry",
        "provenance",
        "response_labels.defined_by_items",
        _present(definition.get("defined_by_items")),
    )
    add(
        "response_definition",
        "response_referenced_by_items",
        list(definition.get("referenced_by_items") or []),
        "string_list",
        "build_response_label_registry",
        "provenance",
        "response_labels.referenced_by_items",
        _present(definition.get("referenced_by_items")),
    )
    variants = list(definition.get("conflicting_definitions") or [])
    add(
        "response_definition",
        "response_conflicting_definitions",
        variants,
        "string_list",
        "build_response_label_registry",
        "provenance",
        "response_labels.conflicting_definitions",
        _present(variants),
    )
    add(
        "response_definition",
        "response_has_conflict",
        len(variants) > 1,
        "bool",
        "build_response_label_registry",
        "provenance",
        "response_labels.has_conflict",
        "present" if definition else "unavailable",
    )

    parents = [] if context is None else list(context.parent_fields)
    for parent in parents:
        parent_occ = parent_occurrences.get(parent.component_id.casefold())
        parent_wording, parent_wording_avail = (
            wording_from_occurrence(parent_occ) if parent_occ is not None else (parent.label, _present(parent.label))
        )
        parent_options = _response_options(parent_occ) if parent_occ is not None else []
        add(
            "dependency",
            "parent_component_id",
            parent.component_id,
            "string",
            "context_first_v1.parent_fields",
            "dependency",
            "OccurrenceContext.parent_fields.component_id",
            "present",
        )
        add(
            "dependency",
            "parent_wording",
            parent_wording,
            "string_or_null",
            "wording_from_occurrence",
            "parent",
            f"parent:{parent.component_id}:wording",
            parent_wording_avail if parent_occ is not None else _present(parent_wording),
        )
        add(
            "dependency",
            "parent_source_form",
            None if parent_occ is None else parent_occ.source_form,
            "string_or_null",
            "imported_source_occurrence",
            "parent",
            f"parent:{parent.component_id}:source_form",
            "unavailable" if parent_occ is None else "present",
        )
        add(
            "dependency",
            "parent_response_options",
            parent_options,
            "option_list",
            "imported_source_occurrence.source_response_domain",
            "parent",
            f"parent:{parent.component_id}:response_options",
            _present(parent_options),
        )
        add(
            "dependency",
            "parent_relation",
            parent.relation.value if hasattr(parent.relation, "value") else str(parent.relation),
            "string",
            "context_first_v1.parent_fields",
            "dependency",
            "OccurrenceContext.parent_fields.relation",
            "present",
        )

    unresolved = [] if context is None else list(context.provenance.unresolved_references)
    add(
        "dependency",
        "unresolved_direct_references",
        unresolved,
        "string_list",
        "context_first_v1.provenance.unresolved_references",
        "dependency",
        "ContextProvenance.unresolved_references",
        "examined_empty" if not unresolved else "present",
    )
    add(
        "dependency",
        "dependency_cycle_detection",
        "unsupported",
        "string",
        "traced_pipeline_limitations",
        "limitation",
        "no_cycle_detector",
        "present",
    )

    known = {fact.property for fact in facts}
    always = (
        set(SOURCE_PROPERTY_WHITELIST)
        | set(NORMALISED_PROPERTY_WHITELIST)
        | set(RESPONSE_PROPERTY_WHITELIST)
        | {"unresolved_direct_references", "dependency_cycle_detection"}
    )
    missing = always - known
    if missing:
        raise RuntimeError(f"whitelist properties not emitted: {sorted(missing)}")
    return tuple(facts)


def inventory_version() -> str:
    return INVENTORY_VERSION
