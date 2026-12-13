"""v2 fact inventory: full first-hop parents, parsed expressions, no silent truncation."""

from __future__ import annotations

from typing import Any

from ch5_llm_semantics.projections import wording_from_occurrence
from ch5_llm_semantics.schemas import EvidenceFact
from ovg_crf_mapper.contracts.enums import ApplicabilityEvidenceStatus
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.expressions.parser_base import ParsedExpression
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence

from . import INVENTORY_VERSION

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


def parent_subject_id(component_id: str) -> str:
    return f"parent:{component_id}"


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
    if hasattr(value, "value") and not isinstance(value, (str, bytes, int, float, bool)):
        return value.value
    return value


def _response_options(occurrence: SourceOccurrence | None) -> list[dict[str, Any]]:
    if occurrence is None or occurrence.source_response_domain is None:
        return []
    return [
        {"code": option.code, "label": option.label, "order": option.order}
        for option in occurrence.source_response_domain.options
    ]


def dump_parsed_expression(parsed: ParsedExpression | None) -> dict[str, Any] | None:
    if parsed is None:
        return None
    ast = None if parsed.parsed_ast is None else parsed.parsed_ast.model_dump(mode="json")
    return {
        "original_expression": parsed.original_expression,
        "source_platform": parsed.source_platform.value,
        "expression_kind": parsed.expression_kind.value,
        "parser_version": parsed.parser_version,
        "parse_status": parsed.parse_status.value,
        "parsed_ast": ast,
        "parse_findings": [_dump(item) for item in parsed.parse_findings],
        "referenced_fields": list(parsed.referenced_fields),
        "enforcement_semantics": "not_inferred_from_parse_tree",
    }


def _applicability_expression(normalised: NormalisedOccurrence | None) -> ParsedExpression | None:
    if normalised is None or normalised.applicability is None:
        return None
    return normalised.applicability.expression


def first_hop_names(normalised: NormalisedOccurrence | None) -> tuple[str, ...]:
    parsed = _applicability_expression(normalised)
    if parsed is None:
        return ()
    return tuple(parsed.referenced_fields)


def _limitations(occurrence: SourceOccurrence, normalised: NormalisedOccurrence | None) -> list[str]:
    notes = [
        "dependency_cycle_detection_unsupported",
        "first_hop_branching_only_no_transitive_expansion",
        "expression_parse_is_not_verified_enforcement",
        "v1_context_builder_parent_fields_default_4_max_16_not_applied_as_completeness_claim",
    ]
    raw = dict(occurrence.source_validation or {})
    numeric = None if normalised is None else normalised.constraints.numeric_range
    if "func:range" in str(raw.get("validation") or "") and numeric is None:
        notes.append("openclinica_func_range_not_parsed_to_numeric_range")
    if occurrence.source_platform.value == "openclinica3" and occurrence.source_applicability_raw is None:
        notes.append("external_rule_xml_not_supplied_not_interpreted_as_no_rule")
    if numeric is None:
        notes.append("numeric_range_null_not_an_absolute_admissible_value_restriction")
    return notes


class FactBuilder:
    def __init__(self) -> None:
        self.facts: list[EvidenceFact] = []
        self.index = 1

    def add(
        self,
        obj: str,
        prop: str,
        value: Any,
        *,
        availability: str,
        category: str,
        origin: str,
        locator: str,
        value_type: str = "json",
        w_visible: bool = False,
    ) -> None:
        self.facts.append(
            EvidenceFact(
                fact_id=_fid(self.index),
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
        self.index += 1


def build_inventory(
    occurrence: SourceOccurrence,
    *,
    normalised: NormalisedOccurrence | None,
    response_definition: dict[str, Any] | None,
    parent_occurrences: dict[str, SourceOccurrence],
) -> tuple[EvidenceFact, ...]:
    b = FactBuilder()
    wording, wording_avail = wording_from_occurrence(occurrence)
    b.add(
        "source_occurrence",
        "wording",
        wording,
        availability=wording_avail,
        category="wording",
        origin="wording_from_occurrence",
        locator="source_text_normalised_or_source_text_original",
        value_type="string_or_null",
        w_visible=True,
    )
    scalars: tuple[tuple[str, Any, str, str], ...] = (
        ("source_text_original", occurrence.source_text_original, "wording", "source_text_original"),
        ("source_description", occurrence.source_description, "description", "source_description"),
        ("source_instruction", occurrence.source_instruction, "instruction", "source_instruction"),
        ("source_platform", occurrence.source_platform.value, "identity", "source_platform"),
        ("source_study", occurrence.source_study, "identity", "source_study"),
        ("source_form", occurrence.source_form, "containment", "source_form"),
        ("source_form_version", occurrence.source_form_version, "containment", "source_form_version"),
        ("source_section", occurrence.source_section, "containment", "source_section"),
        ("source_group", occurrence.source_group, "containment", "source_group"),
        ("source_group_layout", occurrence.source_group_layout, "containment", "source_group_layout"),
        ("source_order", occurrence.source_order, "order", "source_order"),
        ("source_component_id", occurrence.source_component_id, "identity", "source_component_id"),
        ("source_datatype", occurrence.source_datatype, "value_domain", "source_datatype"),
        ("source_native_field_type", occurrence.source_native_field_type, "value_domain", "source_native_field_type"),
        ("source_response_type", occurrence.source_response_type, "value_domain", "source_response_type"),
        ("source_unit_original", occurrence.source_unit_original, "units", "source_unit_original"),
        ("source_unit_normalised", occurrence.source_unit_normalised, "units", "source_unit_normalised"),
        ("source_applicability_raw", occurrence.source_applicability_raw, "constraint", "source_applicability_raw"),
        ("source_requiredness", occurrence.source_requiredness, "constraint", "source_requiredness"),
        ("source_derivation_raw", occurrence.source_derivation_raw, "dependency", "source_derivation_raw"),
        ("source_repeat_context", occurrence.source_repeat_context, "context", "source_repeat_context"),
        ("source_display_status", occurrence.source_display_status, "platform_behaviour", "source_display_status"),
    )
    for prop, value, category, locator in scalars:
        b.add(
            "source_occurrence",
            prop,
            _dump(value),
            availability=_present(value),
            category=category,
            origin="imported_source_occurrence",
            locator=locator,
        )
    b.add(
        "source_occurrence",
        "source_validation",
        dict(occurrence.source_validation or {}),
        availability=_present(occurrence.source_validation),
        category="constraint",
        origin="imported_source_occurrence",
        locator="source_validation",
        value_type="mapping",
    )
    status = occurrence.applicability_evidence_status
    if status is ApplicabilityEvidenceStatus.NOT_AVAILABLE:
        status_avail, status_value = "unavailable", None
    elif status is ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES:
        status_avail, status_value = "examined_empty", "none_encoded_in_supplied_sources"
    else:
        status_value = status.value
        status_avail = "present" if occurrence.source_applicability_raw else "examined_empty"
    b.add(
        "source_occurrence",
        "applicability_evidence_status",
        status_value,
        availability=status_avail,
        category="constraint",
        origin="imported_source_occurrence",
        locator="applicability_evidence_status",
    )
    b.add(
        "source_occurrence",
        "rule_artifact_status",
        None if occurrence.rule_artifact_status is None else occurrence.rule_artifact_status.value,
        availability=_present(occurrence.rule_artifact_status),
        category="constraint",
        origin="imported_source_occurrence",
        locator="rule_artifact_status",
    )
    options = _response_options(occurrence)
    b.add(
        "source_occurrence",
        "response_options",
        options,
        availability=_present(options),
        category="value_domain",
        origin="imported_source_occurrence.source_response_domain",
        locator="source_response_domain",
        value_type="option_list",
    )
    label_ref = None if occurrence.source_response_domain is None else occurrence.source_response_domain.response_label_ref
    b.add(
        "source_occurrence",
        "response_label_ref",
        label_ref,
        availability=_present(label_ref),
        category="value_domain",
        origin="imported_source_occurrence.source_response_domain",
        locator="response_label_ref",
    )
    b.add(
        "source_occurrence",
        "source_platform_codes",
        list(occurrence.source_platform_codes),
        availability=_present(occurrence.source_platform_codes),
        category="value_domain",
        origin="imported_source_occurrence",
        locator="source_platform_codes",
    )

    profile = occurrence.platform_profile or {}
    for key in PROFILE_KEY_WHITELIST:
        value = profile.get(key)
        b.add(
            "platform_profile",
            key,
            _dump(value),
            availability=_present(value),
            category="platform_profile",
            origin="imported_platform_profile",
            locator=f"platform_profile.{key}",
        )

    if normalised is None:
        b.add("normalised", "normalised_datatype", None, availability="unavailable", category="normalisation", origin="normalise_import", locator="datatype")
        b.add("normalised", "normalised_unit", None, availability="unavailable", category="normalisation", origin="normalise_import", locator="unit")
        b.add("normalised", "normalised_constraints", None, availability="unavailable", category="normalisation", origin="normalise_import", locator="constraints")
        b.add("normalised", "numeric_range", None, availability="examined_empty", category="normalisation", origin="normalise_constraints", locator="numeric_range")
        b.add("normalised", "findings", [], availability="unavailable", category="normalisation", origin="normalise_import", locator="findings")
        appl = None
        deriv = None
    else:
        b.add("normalised", "normalised_datatype", _dump(normalised.datatype), availability="present", category="normalisation", origin="normalise_import", locator="datatype")
        b.add(
            "normalised",
            "normalised_unit",
            None if normalised.unit is None else _dump(normalised.unit),
            availability=_present(normalised.unit),
            category="normalisation",
            origin="normalise_import",
            locator="unit",
        )
        b.add("normalised", "normalised_constraints", _dump(normalised.constraints), availability="present", category="normalisation", origin="normalise_import", locator="constraints")
        b.add(
            "normalised",
            "numeric_range",
            None if normalised.constraints.numeric_range is None else _dump(normalised.constraints.numeric_range),
            availability="examined_empty" if normalised.constraints.numeric_range is None else "present",
            category="normalisation",
            origin="normalise_constraints",
            locator="numeric_range",
        )
        b.add(
            "normalised",
            "findings",
            [_dump(item) for item in normalised.findings],
            availability=_present(normalised.findings),
            category="normalisation",
            origin="normalise_import",
            locator="findings",
        )
        appl = dump_parsed_expression(_applicability_expression(normalised))
        deriv = dump_parsed_expression(normalised.derivation)
    appl_avail = "unavailable" if appl is None else "present"
    if appl is None and occurrence.source_applicability_raw:
        appl_avail = "examined_empty"
        appl = {
            "original_expression": occurrence.source_applicability_raw,
            "parse_status": "unavailable_parse_not_absence_of_source_rule",
            "parsed_ast": None,
            "parse_findings": [],
            "referenced_fields": [],
            "enforcement_semantics": "not_inferred_from_parse_tree",
        }
    deriv_avail = "unavailable" if deriv is None else "present"
    if deriv is None and occurrence.source_derivation_raw:
        deriv_avail = "examined_empty"
        deriv = {
            "original_expression": occurrence.source_derivation_raw,
            "parse_status": "unavailable_parse_not_absence_of_source_rule",
            "parsed_ast": None,
            "parse_findings": [],
            "referenced_fields": [],
            "enforcement_semantics": "not_inferred_from_parse_tree",
        }
    b.add(
        "normalised",
        "applicability_expression",
        appl,
        availability=appl_avail,
        category="expression",
        origin="normalise_import.applicability.expression",
        locator="ParsedExpression",
        value_type="mapping_or_null",
    )
    b.add(
        "normalised",
        "derivation_expression",
        deriv,
        availability=deriv_avail,
        category="expression",
        origin="normalise_import.derivation",
        locator="ParsedExpression",
        value_type="mapping_or_null",
    )
    b.add(
        "normalised",
        "normalisation_limitations",
        _limitations(occurrence, normalised),
        availability="present",
        category="normalisation",
        origin="traced_pipeline_limitations",
        locator="limitations",
        value_type="string_list",
    )

    definition = response_definition or {}
    b.add("response_definition", "response_label", definition.get("label") or label_ref or profile.get("response_label"), availability=_present(definition.get("label") or label_ref or profile.get("response_label")), category="value_domain", origin="build_response_label_registry", locator="label")
    b.add("response_definition", "response_options_text", definition.get("options_text"), availability=_present(definition.get("options_text")), category="value_domain", origin="build_response_label_registry", locator="options_text")
    b.add("response_definition", "response_values_text", definition.get("values_text"), availability=_present(definition.get("values_text")), category="value_domain", origin="build_response_label_registry", locator="values_text")
    b.add("response_definition", "response_defined_by_items", list(definition.get("defined_by_items") or []), availability=_present(definition.get("defined_by_items")), category="provenance", origin="build_response_label_registry", locator="defined_by_items")
    b.add("response_definition", "response_referenced_by_items", list(definition.get("referenced_by_items") or []), availability=_present(definition.get("referenced_by_items")), category="provenance", origin="build_response_label_registry", locator="referenced_by_items")
    variants = list(definition.get("conflicting_definitions") or [])
    b.add("response_definition", "response_conflicting_definitions", variants, availability=_present(variants), category="provenance", origin="build_response_label_registry", locator="conflicting_definitions")
    b.add("response_definition", "response_has_conflict", len(variants) > 1, availability="present" if definition else "unavailable", category="provenance", origin="build_response_label_registry", locator="has_conflict")

    referenced = list(first_hop_names(normalised))
    exposed: list[str] = []
    omitted: list[str] = []
    unresolved: list[str] = []
    for name in referenced:
        match = parent_occurrences.get(name.casefold())
        subject = parent_subject_id(match.source_component_id if match is not None else name)
        if match is None:
            unresolved.append(name)
            parent_wording, parent_wording_avail = None, "unavailable"
            parent_form, parent_form_avail = None, "unavailable"
            parent_options, parent_opt_avail = [], "unavailable"
            component_id = name
        else:
            exposed.append(match.source_component_id)
            parent_wording, parent_wording_avail = wording_from_occurrence(match)
            parent_form, parent_form_avail = match.source_form, "present"
            parent_options = _response_options(match)
            parent_opt_avail = _present(parent_options)
            component_id = match.source_component_id
        b.add(subject, "component_id", component_id, availability="present", category="parent", origin="parsed.referenced_fields", locator="first_hop")
        b.add(subject, "wording", parent_wording, availability=parent_wording_avail, category="parent", origin="wording_from_occurrence", locator=f"{subject}:wording")
        b.add(subject, "source_form", parent_form, availability=parent_form_avail, category="parent", origin="imported_source_occurrence", locator=f"{subject}:source_form")
        b.add(subject, "response_options", parent_options, availability=parent_opt_avail, category="parent", origin="imported_source_occurrence.source_response_domain", locator=f"{subject}:response_options", value_type="option_list")
        b.add(subject, "relation", "branching_expression_parent", availability="present", category="parent", origin="first_hop_branching", locator=f"{subject}:relation")
        b.add(
            "relationship",
            "dependsOn",
            subject,
            availability="present",
            category="association",
            origin="first_hop_branching",
            locator=subject,
        )

    b.add("direct_branching", "referenced_identifiers", referenced, availability="present" if referenced else "examined_empty", category="dependency", origin="ParsedExpression.referenced_fields", locator="referenced_fields")
    b.add("direct_branching", "referenced_count", len(referenced), availability="present", category="dependency", origin="ParsedExpression.referenced_fields", locator="referenced_count")
    b.add("direct_branching", "exposed_identifiers", exposed, availability="present" if exposed else "examined_empty", category="dependency", origin="package_resolution", locator="exposed")
    b.add("direct_branching", "exposed_count", len(exposed), availability="present", category="dependency", origin="package_resolution", locator="exposed_count")
    b.add("direct_branching", "omitted_by_projection", omitted, availability="examined_empty" if not omitted else "present", category="dependency", origin="exporter_bound", locator="omitted_by_projection")
    b.add("direct_branching", "unresolved_source_reference", unresolved, availability="examined_empty" if not unresolved else "present", category="dependency", origin="package_resolution", locator="unresolved_source_reference")
    complete = (not omitted) and (len(exposed) + len(unresolved) == len(referenced))
    b.add(
        "direct_branching",
        "prompt_exposure_complete",
        complete,
        availability="present",
        category="dependency",
        origin="exporter_bound",
        locator="prompt_exposure_complete",
    )
    b.add(
        "direct_branching",
        "empty_unresolved_is_not_complete_exposure",
        True,
        availability="present",
        category="limitation",
        origin="exporter_bound",
        locator="accounting_rule",
    )
    if occurrence.source_section:
        b.add("relationship", "occursIn", occurrence.source_section, availability="present", category="association", origin="imported_source_occurrence", locator="source_section")
    else:
        b.add("relationship", "occursIn", occurrence.source_form, availability="present", category="association", origin="imported_source_occurrence", locator="source_form")
    return tuple(b.facts)


def inventory_version() -> str:
    return INVENTORY_VERSION
