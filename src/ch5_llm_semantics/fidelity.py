"""Native-source vs historical-review evidence compatibility.

Pairing facts in a review sheet are not a substitute for source reconstruction.
A material mismatch excludes the case from primary evaluation before inference.

Historical facts are comparison evidence only. They must not be copied into W/F/S.

``compared_fields`` / ``executed_checks`` list every check that ran. Differences live
in ``difference_fields``. An empty difference list is not itself a failed comparison.
Zero executed checks is not compatible.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Mapping, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Any

from ch5_llm_semantics.schemas import ReferenceStatus
from ovg_crf_mapper.adapters.redcap.choices import normalise_text, parse_choices
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence, ValueDomain
from ovg_crf_mapper.normalisation.datatypes import normalise_datatype
from ovg_crf_mapper.normalisation.units import normalise_unit

__all__ = [
    "COMPARISON_STATES",
    "DIAGNOSTIC_CASE_IDS",
    "FIDELITY_VERSION",
    "ComparisonState",
    "FidelityFinding",
    "FidelityStatus",
    "audit_input_fidelity",
    "load_historical_evidence_packets",
    "load_source_join_map",
    "write_fidelity_audit",
    "write_fidelity_value_trace",
]

FIDELITY_VERSION = "ch5-input-fidelity-1.3.0"
HISTORICAL_EVIDENCE_FILE = "pair_evidence_audit_only.jsonl"
DIAGNOSTIC_CASE_IDS = (
    "PR-0432ff05a973b7ff6641",
    "PR-1292f0977bf550185e23",
    "PR-179832ac2957c2839a38",
    "PR-0403d194db1a8aaea15f",
)
SECTION_PATH_RULE = "context_first_v1_section_path"
DATATYPE_RULE = "normalise_datatype"
FIELD_NOTE_RULE = "field_note_instruction_or_description"
CHOICES_SEMICOLON_RULE = "coded_choices_code_equals_label_semicolon"
VALIDATION_CORRESPONDING_RULE = "corresponding_validation_properties"
UNIT_SPELLING_RULE = "normalise_unit_spelling"

_LIMIT_NAMES = {
    "min": "minimum",
    "minimum": "minimum",
    "max": "maximum",
    "maximum": "maximum",
    "validation": "validation",
    "validation_type": "validation_type",
    "validation_error_message": "validation_error_message",
    "width_decimal": "width_decimal",
}


class ComparisonState(StrEnum):
    NOT_RECORDED_HISTORICALLY = "not_recorded_historically"
    SOURCE_UNAVAILABLE = "source_unavailable"
    MATCHING_VALUES = "matching_values"
    MATERIAL_DIFFERENCE = "material_difference"
    UNSUPPORTED_CONVERSION = "unsupported_conversion"
    MISSING_COMPARISON_INPUT = "missing_comparison_input"


class CauseStage(StrEnum):
    COMPARISON_ADAPTER = "comparison_adapter"
    IMPORTER_MAPPING = "source_importer_mapping"
    PROJECTION_OMISSION = "downstream_projection_omission"
    SUBSTANTIVE_DIFFERENCE = "verified_substantive_difference"
    UNRESOLVED_EVIDENCE = "unresolved_historical_or_unsupported"


COMPARISON_STATES = tuple(item.value for item in ComparisonState)

# Meaning-bearing W/F/S properties plus identity. Aliases match the restricted
# pair_evidence_audit_only.jsonl keys (Source_Label, …) and older lowercase names.
_SOURCE_PROPERTIES: tuple[dict[str, Any], ...] = (
    {
        "name": "source_field_name",
        "occurrence_field": "source_component_id",
        "kind": "identity",
        "aliases": ("Source_Field_Name", "Field_Name", "source_component_id", "field_name"),
    },
    {
        "name": "source_form",
        "occurrence_field": "source_form",
        "kind": "identity",
        "aliases": ("Source_Form", "Form_Name", "source_form"),
    },
    {
        "name": "source_label",
        "occurrence_field": "source_text_original",
        "kind": "displayed_text",
        "aliases": (
            "Source_Label",
            "Question_Label",
            "source_text_original",
            "question_label",
        ),
    },
    {
        "name": "source_note_instruction",
        "occurrence_field": "source_instruction",
        "kind": "field_note",
        "aliases": ("Source_Note_Instruction", "Field_Note_Instruction", "source_instruction"),
    },
    {
        "name": "source_section",
        "occurrence_field": "source_section",
        "kind": "section_path",
        "aliases": ("Source_Section", "Section_Header", "Section_Path", "source_section"),
    },
    {
        "name": "source_field_type",
        "occurrence_field": "source_native_field_type",
        "kind": "identity",
        "aliases": ("Source_Field_Type", "Field_Type", "source_native_field_type"),
    },
    {
        "name": "source_datatype",
        "occurrence_field": "source_datatype",
        "kind": "datatype",
        "aliases": ("Source_Datatype", "Datatype", "source_datatype"),
    },
    {
        "name": "source_choices",
        "occurrence_field": "source_response_domain",
        "kind": "choices",
        "aliases": ("Source_Choices", "Choices_Value_Set", "source_response_domain"),
    },
    {
        "name": "source_unit",
        "occurrence_field": "source_unit_original",
        "kind": "unit",
        "aliases": ("Source_Unit", "Units", "source_unit_original", "source_unit"),
    },
    {
        "name": "source_validation_limits",
        "occurrence_field": "source_validation",
        "kind": "validation",
        "aliases": ("Source_Validation_Limits", "Validation_Limits", "source_validation"),
    },
    {
        "name": "source_branching_expression",
        "occurrence_field": "source_applicability_raw",
        "kind": "expression",
        "aliases": (
            "Source_Branching_Expression",
            "Branching_Logic",
            "source_applicability_raw",
        ),
    },
    {
        "name": "source_calculation_derivation",
        "occurrence_field": "source_derivation_raw",
        "kind": "expression",
        "aliases": (
            "Source_Calculation_Derivation",
            "Calculation_Derivation",
            "source_derivation_raw",
        ),
    },
)

_SOURCE_ALIASES: dict[str, tuple[str, ...]] = {
    str(item["name"]): tuple(item["aliases"]) for item in _SOURCE_PROPERTIES
}

_UNASSESSED_SOURCE_KEYS = frozenset(
    {
        "Source_Heading",
        "Source_Descriptive_Context",
        "Source_Branching_Parent",
        "Source_Subject_Scope",
        "Platform",
        "Pair_Case_ID",
    }
)

_REFERENCE_COMPARED_FIELDS = (
    "standard_id",
    "preferred_label",
    "definition",
    "datatype",
    "value_set",
)

_REFERENCE_ALIASES = {
    "standard_id": ("Standard_ID", "Reference_Item_ID", "reference_item_id", "target_standard_id"),
    "preferred_label": ("Preferred_Label", "Reference_Label", "preferred_label"),
    "definition": ("Definition", "Reference_Definition", "definition"),
    "datatype": ("Datatype", "Reference_Datatype", "datatype"),
    "value_set": ("Value_Set", "Reference_Value_Set", "value_set"),
}


class FidelityStatus(StrEnum):
    COMPATIBLE = "compatible"
    MISSING_SOURCE = "missing_source"
    IMPORT_OMISSION = "import_omission"
    CHANGED_FIELD = "changed_field"
    DOCUMENTED_NORMALISATION = "documented_normalisation"
    UNRESOLVED = "unresolved"
    NO_CHECKS_EXECUTED = "no_checks_executed"


class FidelityFinding:
    def __init__(
        self,
        *,
        analysis_id: str,
        status: FidelityStatus,
        reason: str,
        primary_eligible: bool,
        compared_fields: tuple[str, ...] = (),
        executed_checks: tuple[str, ...] = (),
        difference_fields: tuple[str, ...] = (),
        source_occurrence_id: str | None = None,
        historical_packet_ref: str | None = None,
        representation_version: str | None = None,
        reference_item_id: str | None = None,
        target_version: str | None = None,
        property_records: Sequence[Mapping[str, Any]] = (),
        unassessed_properties: tuple[str, ...] = (),
        normalisation_applied: tuple[str, ...] = (),
    ) -> None:
        self.analysis_id = analysis_id
        self.status = status
        self.reason = reason
        self.primary_eligible = primary_eligible
        self.executed_checks = executed_checks or compared_fields
        self.difference_fields = difference_fields
        # compared_fields is the executed-check list. Differences live in difference_fields.
        self.compared_fields = self.executed_checks
        self.source_occurrence_id = source_occurrence_id
        self.historical_packet_ref = historical_packet_ref
        self.representation_version = representation_version
        self.reference_item_id = reference_item_id
        self.target_version = target_version
        self.property_records = tuple(dict(item) for item in property_records)
        self.unassessed_properties = unassessed_properties
        self.normalisation_applied = normalisation_applied

    def as_dict(self) -> dict[str, Any]:
        reference_status = ReferenceStatus.OK.value
        if self.status is FidelityStatus.MISSING_SOURCE:
            reference_status = ReferenceStatus.MISSING_SOURCE.value
        elif not self.primary_eligible:
            reference_status = ReferenceStatus.SOURCE_EVIDENCE_MISMATCH.value
        return {
            "analysis_id": self.analysis_id,
            "status": self.status.value,
            "reason": self.reason,
            "primary_eligible": self.primary_eligible,
            "compared_fields": list(self.compared_fields),
            "executed_checks": list(self.executed_checks),
            "difference_fields": list(self.difference_fields),
            "source_occurrence_id": self.source_occurrence_id,
            "historical_packet_ref": self.historical_packet_ref,
            "representation_version": self.representation_version,
            "reference_item_id": self.reference_item_id,
            "target_version": self.target_version,
            "property_records": [dict(item) for item in self.property_records],
            "unassessed_properties": list(self.unassessed_properties),
            "normalisation_applied": list(self.normalisation_applied),
            "reference_status": reference_status,
            "fidelity_version": FIDELITY_VERSION,
        }


def load_source_join_map(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [{key: (value or "").strip() for key, value in row.items()} for row in csv.DictReader(handle)]


def load_historical_evidence_packets(path: Path) -> dict[str, dict[str, Any]]:
    """Load pair_evidence_audit_only.jsonl (or a JSON mapping).

    This file holds historical source/reference facts. It is not the reviewer
    assessment JSONL and must not require reviewer_stream A/B.
    """
    if not path.is_file():
        return {}
    if path.suffix.casefold() == ".jsonl":
        packets: dict[str, dict[str, Any]] = {}
        with path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"Invalid JSON in {path.name}:{line_number}") from exc
                if not isinstance(record, dict):
                    raise ValueError(f"{path.name}:{line_number} is not an object")
                analysis_id = str(record.get("analysis_id") or record.get("pair_id") or "")
                if analysis_id:
                    packets[analysis_id] = record
        return packets
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and not _looks_like_packet(payload):
        return {
            str(key): value
            for key, value in payload.items()
            if isinstance(value, Mapping)
        }
    if isinstance(payload, dict):
        analysis_id = str(payload.get("analysis_id") or payload.get("pair_id") or "")
        return {analysis_id: payload} if analysis_id else {}
    raise ValueError(f"{path.name} is not a packet mapping or JSONL of packets")


def _looks_like_packet(payload: Mapping[str, Any]) -> bool:
    return any(
        key in payload
        for key in (
            "analysis_id",
            "pair_id",
            "review_packet_source_fields",
            "review_packet_reference_fields",
            "evidence",
        )
    )


def _norm(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _unwrap_scalar(value: Any) -> Any:
    """Return a comparable scalar/list from a nested evidence cell; never copy into W/F/S."""
    if isinstance(value, Mapping):
        for key in ("value", "text", "raw", "source_value"):
            if key in value and not isinstance(value[key], Mapping):
                return value[key]
        return ""
    return value


def _is_assessment_record(packet: Mapping[str, Any]) -> bool:
    stream = str(packet.get("reviewer_stream") or "")
    return stream in {"A", "B"} and "dimensions" in packet


def _source_fact_blocks(packet: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    blocks: list[Mapping[str, Any]] = []
    nested = packet.get("review_packet_source_fields")
    if isinstance(nested, Mapping):
        blocks.append(nested)
    evidence = packet.get("evidence")
    if isinstance(evidence, Mapping):
        blocks.append(evidence)
    if not _is_assessment_record(packet):
        blocks.append(packet)
    return blocks


def _reference_fact_block(packet: Mapping[str, Any]) -> Mapping[str, Any] | None:
    nested = packet.get("review_packet_reference_fields")
    if isinstance(nested, Mapping):
        return nested
    return None


def _packet_has_source_schema(packet: Mapping[str, Any]) -> bool:
    if _is_assessment_record(packet):
        return False
    for block in _source_fact_blocks(packet):
        for spec in _SOURCE_PROPERTIES:
            if _mapping_value(block, str(spec["name"]), tuple(spec["aliases"])):
                return True
            if any(alias in block for alias in spec["aliases"]) or spec["name"] in block:
                return True
    return False


def _mapping_value(block: Mapping[str, Any], key: str, aliases: tuple[str, ...]) -> Any:
    for candidate in (key, *aliases):
        if candidate not in block:
            continue
        raw = _unwrap_scalar(block[candidate])
        if isinstance(raw, Mapping):
            continue
        if isinstance(raw, (list, tuple)) and raw:
            return raw
        if _norm(raw):
            return raw
    return ""


def _evidence_raw(packet: Mapping[str, Any], key: str) -> Any:
    aliases = _SOURCE_ALIASES.get(key, ())
    for block in _source_fact_blocks(packet):
        value = _mapping_value(block, key, aliases)
        if value not in ("", None):
            return value
    return ""


def _reference_evidence_value(packet: Mapping[str, Any], key: str) -> str:
    block = _reference_fact_block(packet)
    if block is None:
        return ""
    return _norm(_mapping_value(block, key, _REFERENCE_ALIASES.get(key, ())))


def _unassessed_historical_keys(packet: Mapping[str, Any]) -> tuple[str, ...]:
    names: list[str] = []
    compared = {str(item["name"]) for item in _SOURCE_PROPERTIES}
    alias_to_name = {
        alias: str(item["name"]) for item in _SOURCE_PROPERTIES for alias in item["aliases"]
    }
    for block in _source_fact_blocks(packet):
        for key, raw in block.items():
            if key in compared or alias_to_name.get(key) in compared:
                continue
            if key in {"analysis_id", "pair_id", "review_packet_source_fields",
                       "review_packet_reference_fields", "evidence"}:
                continue
            if not _norm(_unwrap_scalar(raw)) and not (
                isinstance(raw, (list, tuple, Mapping)) and raw
            ):
                continue
            if key not in names:
                names.append(str(key))
    return tuple(names)


class MatchResult:
    def __init__(
        self,
        state: ComparisonState,
        *,
        normalisation: str | None = None,
        reason: str = "",
        cause_stage: str | None = None,
        imported_path: str = "",
        hist_type: str = "str",
        imported_type: str = "str",
        hist_repr: Any = None,
        imported_repr: Any = None,
        native_path: str | None = None,
        native_repr: Any = None,
        projection_repr: Any = None,
    ) -> None:
        self.state = state
        self.normalisation = normalisation
        self.reason = reason
        self.cause_stage = cause_stage
        self.imported_path = imported_path
        self.hist_type = hist_type
        self.imported_type = imported_type
        self.hist_repr = hist_repr
        self.imported_repr = imported_repr
        self.native_path = native_path
        self.native_repr = native_repr
        self.projection_repr = projection_repr

    def record(self, name: str) -> dict[str, Any]:
        return {
            "property": name,
            "state": self.state.value,
            "normalisation": self.normalisation,
            "reason": self.reason,
            "cause_stage": self.cause_stage,
            "imported_object_path": self.imported_path,
            "comparison_type_historical": self.hist_type,
            "comparison_type_imported": self.imported_type,
        }


def _option_pairs(domain: ValueDomain | None) -> tuple[tuple[str, str], ...]:
    if domain is None:
        return ()
    return tuple((_norm(opt.code), _norm(opt.label)) for opt in domain.options)


def _parse_semicolon_code_label(text: str) -> tuple[tuple[str, str], ...] | None:
    if ";" not in text or "=" not in text:
        return None
    parts = [part.strip() for part in text.split(";") if part.strip()]
    if not parts or not all("=" in part for part in parts):
        return None
    pairs: list[tuple[str, str]] = []
    for part in parts:
        code, label = part.split("=", 1)
        pairs.append((_norm(code), _norm(label)))
    return tuple(pairs) if pairs else None


def _parse_choice_pairs(raw: Any) -> tuple[tuple[str, str], ...] | None:
    if isinstance(raw, (list, tuple)):
        pairs: list[tuple[str, str]] = []
        for item in raw:
            if isinstance(item, Mapping):
                pairs.append((_norm(item.get("code")), _norm(item.get("label") or item.get("text"))))
            else:
                text = _norm(item)
                if text:
                    pairs.append(("", text))
        return tuple(pairs) if pairs else None
    text = _norm(raw)
    if not text:
        return None
    coded = _parse_semicolon_code_label(text)
    if coded is not None:
        return coded
    if "|" in text:
        domain, _ = parse_choices(text)
        return _option_pairs(domain)
    domain, _ = parse_choices(text)
    redcap_pairs = _option_pairs(domain)
    oc_labels = tuple(part.strip() for part in text.split(",") if part.strip())
    if len(redcap_pairs) == 1 and redcap_pairs[0][0] and len(oc_labels) > 1:
        return None
    if redcap_pairs:
        return redcap_pairs
    if oc_labels:
        return tuple(("", label) for label in oc_labels)
    return None


def _choices_match(expected_raw: Any, observed: SourceOccurrence) -> MatchResult:
    observed_pairs = _option_pairs(observed.source_response_domain)
    parsed = _parse_choice_pairs(expected_raw)
    path = "SourceOccurrence.source_response_domain.options"
    native = None
    profile = observed.platform_profile or {}
    if profile.get("response_label") or observed.raw_platform_metadata:
        native = {
            "RESPONSE_OPTIONS_TEXT": (observed.raw_platform_metadata or {}).get("RESPONSE_OPTIONS_TEXT"),
            "RESPONSE_VALUES_OR_CALCULATIONS": (observed.raw_platform_metadata or {}).get(
                "RESPONSE_VALUES_OR_CALCULATIONS"
            ),
        }
    if parsed is None:
        return MatchResult(
            ComparisonState.UNSUPPORTED_CONVERSION,
            reason="historical choice cell could not be parsed as code-label pairs",
            cause_stage=CauseStage.UNRESOLVED_EVIDENCE.value,
            imported_path=path,
            hist_type="unparsed_choice_cell",
            imported_type="option_pairs",
            hist_repr=expected_raw,
            imported_repr=observed_pairs,
            native_path="raw_platform_metadata.RESPONSE_OPTIONS_TEXT",
            native_repr=native,
        )
    normalisation = None
    text = _norm(expected_raw) if not isinstance(expected_raw, (list, tuple)) else ""
    if _parse_semicolon_code_label(text) is not None:
        normalisation = CHOICES_SEMICOLON_RULE
    elif "|" in text:
        normalisation = "redcap_choices_parse"
    elif "," in text:
        normalisation = "openclinica_options_text"
    if parsed == observed_pairs:
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            normalisation=normalisation,
            reason="parsed code-label pairs match in source order",
            imported_path=path,
            hist_type="option_pairs",
            imported_type="option_pairs",
            hist_repr=parsed,
            imported_repr=observed_pairs,
            native_path="raw_platform_metadata.RESPONSE_OPTIONS_TEXT",
            native_repr=native,
        )
    expected_labels = tuple(label for _, label in parsed if label)
    observed_labels = tuple(label for _, label in observed_pairs if label)
    historical_lacks_codes = all(not code for code, _ in parsed)
    if historical_lacks_codes and expected_labels == observed_labels and expected_labels:
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            normalisation="option_labels",
            reason="historical cell carried labels only; labels match in source order",
            imported_path=path,
            hist_type="option_labels",
            imported_type="option_pairs",
            hist_repr=parsed,
            imported_repr=observed_pairs,
            native_path="raw_platform_metadata.RESPONSE_OPTIONS_TEXT",
            native_repr=native,
        )
    return MatchResult(
        ComparisonState.MATERIAL_DIFFERENCE,
        reason="parsed code-label pairs or their order differ",
        cause_stage=CauseStage.SUBSTANTIVE_DIFFERENCE.value,
        imported_path=path,
        hist_type="option_pairs",
        imported_type="option_pairs",
        hist_repr=parsed,
        imported_repr=observed_pairs,
        native_path="raw_platform_metadata.RESPONSE_OPTIONS_TEXT",
        native_repr=native,
    )


_NAMED_VALIDATION_KEY = re.compile(
    r"^(minimum|maximum|min|max|validation|validation_type|validation_error_message|"
    r"width_decimal)\s*=",
    re.IGNORECASE,
)


def _parse_named_validation(text: str) -> dict[str, str] | None:
    parts = [part.strip() for part in re.split(r"[;|]", text) if part.strip()]
    if not parts:
        return None
    if not all(_NAMED_VALIDATION_KEY.match(part) for part in parts):
        return None
    out: dict[str, str] = {}
    for part in parts:
        key, value = part.split("=", 1)
        mapped = _LIMIT_NAMES.get(key.strip().casefold(), key.strip().casefold())
        if _norm(value):
            out[mapped] = _norm(value)
    return out or None


def _validation_map(raw: Any) -> dict[str, str] | None:
    if isinstance(raw, Mapping):
        out = {}
        for key, value in raw.items():
            text = _norm(value)
            if not text:
                continue
            out[_LIMIT_NAMES.get(str(key).casefold(), str(key).casefold())] = text
        return out
    text = _norm(raw)
    if not text:
        return {}
    named = _parse_named_validation(text)
    if named is not None:
        return named
    return {"validation": text}


def _validation_match(expected_raw: Any, observed: SourceOccurrence) -> MatchResult:
    expected = _validation_map(expected_raw)
    observed_map = _validation_map(observed.source_validation)
    path = "SourceOccurrence.source_validation"
    native = {
        "VALIDATION": (observed.raw_platform_metadata or {}).get("VALIDATION"),
        "VALIDATION_ERROR_MESSAGE": (observed.raw_platform_metadata or {}).get(
            "VALIDATION_ERROR_MESSAGE"
        ),
        "WIDTH_DECIMAL": (observed.raw_platform_metadata or {}).get("WIDTH_DECIMAL"),
    }
    if expected is None or observed_map is None:
        return MatchResult(
            ComparisonState.UNSUPPORTED_CONVERSION,
            reason="validation cell could not be split into corresponding properties",
            cause_stage=CauseStage.UNRESOLVED_EVIDENCE.value,
            imported_path=path,
            hist_type="validation_map",
            imported_type="validation_map",
            hist_repr=expected_raw,
            imported_repr=observed.source_validation,
            native_path="raw_platform_metadata.VALIDATION",
            native_repr=native,
        )
    missing = [key for key in expected if key not in observed_map]
    if missing:
        return MatchResult(
            ComparisonState.SOURCE_UNAVAILABLE,
            reason="historically recorded validation property is absent on the imported occurrence",
            cause_stage=CauseStage.IMPORTER_MAPPING.value,
            imported_path=path,
            hist_type="validation_map",
            imported_type="validation_map",
            hist_repr=expected,
            imported_repr=observed_map,
            native_path="raw_platform_metadata.VALIDATION",
            native_repr=native,
        )
    mismatched = [key for key in expected if observed_map.get(key) != expected[key]]
    if mismatched:
        return MatchResult(
            ComparisonState.MATERIAL_DIFFERENCE,
            reason="corresponding validation properties differ",
            cause_stage=CauseStage.SUBSTANTIVE_DIFFERENCE.value,
            imported_path=path,
            hist_type="validation_map",
            imported_type="validation_map",
            hist_repr=expected,
            imported_repr={key: observed_map.get(key) for key in expected},
            native_path="raw_platform_metadata.VALIDATION",
            native_repr=native,
        )
    extra_observed = [key for key in observed_map if key not in expected]
    reason = "corresponding historically recorded validation properties match"
    if extra_observed:
        reason += "; extra imported metadata keys were not historically recorded and were not required"
    return MatchResult(
        ComparisonState.MATCHING_VALUES,
        normalisation=VALIDATION_CORRESPONDING_RULE if extra_observed or (
            isinstance(expected_raw, str) and "=" in _norm(expected_raw)
        ) else None,
        reason=reason,
        imported_path=path,
        hist_type="validation_map",
        imported_type="validation_map",
        hist_repr=expected,
        imported_repr=observed_map,
        native_path="raw_platform_metadata.VALIDATION",
        native_repr=native,
    )


def _text_match(expected: str, observed: str, *, imported_path: str) -> MatchResult:
    if expected == observed:
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            imported_path=imported_path,
            hist_repr=expected,
            imported_repr=observed,
        )
    expected_n = normalise_text(expected) or ""
    observed_n = normalise_text(observed) or ""
    if expected_n and expected_n == observed_n:
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            normalisation="adapter_normalise_text",
            reason="displayed text matches after documented markup/whitespace normalisation",
            imported_path=imported_path,
            hist_repr=expected,
            imported_repr=observed,
            projection_repr=observed_n,
        )
    return MatchResult(
        ComparisonState.MATERIAL_DIFFERENCE,
        reason="displayed text differs after documented normalisation",
        cause_stage=CauseStage.SUBSTANTIVE_DIFFERENCE.value,
        imported_path=imported_path,
        hist_repr=expected,
        imported_repr=observed,
    )


def _identity_match(expected: str, observed: str, *, imported_path: str) -> MatchResult:
    if expected == observed:
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            imported_path=imported_path,
            hist_repr=expected,
            imported_repr=observed,
        )
    return MatchResult(
        ComparisonState.MATERIAL_DIFFERENCE,
        reason="identifier strings differ",
        cause_stage=CauseStage.SUBSTANTIVE_DIFFERENCE.value,
        imported_path=imported_path,
        hist_repr=expected,
        imported_repr=observed,
    )


def _imported_section_path(occurrence: SourceOccurrence) -> tuple[str, ...]:
    levels = [occurrence.source_form, occurrence.source_section, occurrence.source_group]
    return tuple(level.strip() for level in levels if level and str(level).strip())


def _parse_section_path(text: str) -> tuple[str, ...] | None:
    stripped = text.strip()
    if " > " in stripped:
        return tuple(part.strip() for part in stripped.split(" > ") if part.strip())
    if ">" in stripped:
        return tuple(part.strip() for part in stripped.split(">") if part.strip())
    return None


def _section_aliases(occurrence: SourceOccurrence) -> tuple[str, ...]:
    names: list[str] = []
    for value in (occurrence.source_section,):
        if value and str(value).strip() and str(value).strip() not in names:
            names.append(str(value).strip())
    section = (occurrence.platform_profile or {}).get("section") or {}
    if isinstance(section, Mapping):
        for key in ("SECTION_TITLE", "SECTION_LABEL"):
            value = _norm(section.get(key))
            if value and value not in names:
                names.append(value)
    return tuple(names)


def _section_match(expected_raw: Any, observed: SourceOccurrence) -> MatchResult:
    historical = _norm(expected_raw)
    imported_path = _imported_section_path(observed)
    hist_path = _parse_section_path(historical)
    native = (observed.platform_profile or {}).get("section")
    if hist_path is None:
        aliases = _section_aliases(observed)
        if historical in aliases:
            return MatchResult(
                ComparisonState.MATCHING_VALUES,
                reason="historical value is a section identifier, compared with source_section/title/label",
                imported_path="SourceOccurrence.source_section",
                hist_type="section_identifier",
                imported_type="section_identifier",
                hist_repr=historical,
                imported_repr=observed.source_section,
                native_path="platform_profile.section",
                native_repr=native,
            )
        return MatchResult(
            ComparisonState.MATERIAL_DIFFERENCE,
            reason="section identifier differs from imported section title and label",
            cause_stage=CauseStage.SUBSTANTIVE_DIFFERENCE.value,
            imported_path="SourceOccurrence.source_section",
            hist_type="section_identifier",
            imported_type="section_identifier",
            hist_repr=historical,
            imported_repr=observed.source_section,
            native_path="platform_profile.section",
            native_repr=native,
        )
    if hist_path == imported_path:
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            normalisation=SECTION_PATH_RULE,
            reason="historical containment path matches reconstructed form/section/group path",
            imported_path="SourceOccurrence.{source_form,source_section,source_group}",
            hist_type="section_path_tuple",
            imported_type="section_path_tuple",
            hist_repr=hist_path,
            imported_repr=imported_path,
            native_path="platform_profile.section",
            native_repr=native,
        )
    if (
        len(hist_path) == len(imported_path)
        and hist_path[0] == imported_path[0]
        and (len(hist_path) < 3 or hist_path[2] == imported_path[2])
        and len(hist_path) >= 2
        and hist_path[1] in _section_aliases(observed)
    ):
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            normalisation="section_label_or_title",
            reason="path levels match; section level is the native title or label of the same row",
            imported_path="SourceOccurrence.{source_form,source_section,source_group}",
            hist_type="section_path_tuple",
            imported_type="section_path_tuple",
            hist_repr=hist_path,
            imported_repr=imported_path,
            native_path="platform_profile.section",
            native_repr=native,
        )
    return MatchResult(
        ComparisonState.MATERIAL_DIFFERENCE,
        reason="reconstructed containment path differs from the historical path; levels were not collapsed",
        cause_stage=CauseStage.SUBSTANTIVE_DIFFERENCE.value,
        imported_path="SourceOccurrence.{source_form,source_section,source_group}",
        hist_type="section_path_tuple",
        imported_type="section_path_tuple",
        hist_repr=hist_path,
        imported_repr=imported_path,
        native_path="platform_profile.section",
        native_repr=native,
    )


def _canonical_datatype(occurrence: SourceOccurrence) -> str:
    validation_type = None
    if occurrence.source_platform is SourcePlatform.REDCAP:
        validation_type = (occurrence.source_validation or {}).get("validation_type")
        if not validation_type:
            validation_type = occurrence.source_datatype
    normalised = normalise_datatype(
        platform=occurrence.source_platform,
        native_field_type=occurrence.source_native_field_type,
        native_datatype=occurrence.source_datatype
        if occurrence.source_platform is SourcePlatform.OPENCLINICA3
        else None,
        validation_type=validation_type,
    )
    return normalised.datatype.value


def _datatype_match(expected_raw: Any, observed: SourceOccurrence) -> MatchResult:
    historical = _norm(expected_raw)
    native = observed.source_datatype
    field_type = observed.source_native_field_type
    canonical = _canonical_datatype(observed)
    profile_type = (observed.platform_profile or {}).get("data_type")
    if historical == _norm(native) or historical == _norm(profile_type):
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            reason="historical datatype equals the native stored-type code",
            imported_path="SourceOccurrence.source_datatype",
            hist_type="native_or_canonical_datatype",
            imported_type="native_datatype",
            hist_repr=historical,
            imported_repr=native,
            native_path="SourceOccurrence.source_datatype",
            native_repr=native,
            projection_repr=canonical,
        )
    if historical.casefold() == canonical.casefold():
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            normalisation=DATATYPE_RULE,
            reason="historical datatype is the documented canonical stored type, not the native code or widget type",
            imported_path="SourceOccurrence.source_datatype via normalise_datatype",
            hist_type="canonical_datatype",
            imported_type="canonical_datatype",
            hist_repr=historical,
            imported_repr=canonical,
            native_path="SourceOccurrence.source_datatype",
            native_repr={"DATA_TYPE": native, "RESPONSE_TYPE": field_type},
            projection_repr=canonical,
        )
    return MatchResult(
        ComparisonState.MATERIAL_DIFFERENCE,
        reason="historical datatype matches neither the native stored-type code nor the documented canonical type",
        cause_stage=CauseStage.SUBSTANTIVE_DIFFERENCE.value,
        imported_path="SourceOccurrence.source_datatype via normalise_datatype",
        hist_type="canonical_datatype",
        imported_type="canonical_datatype",
        hist_repr=historical,
        imported_repr=canonical,
        native_path="SourceOccurrence.source_datatype",
        native_repr={"DATA_TYPE": native, "RESPONSE_TYPE": field_type},
        projection_repr=canonical,
    )


def _field_note(occurrence: SourceOccurrence) -> tuple[str, str]:
    instruction = _norm(occurrence.source_instruction)
    description = _norm(occurrence.source_description)
    if instruction:
        return instruction, "SourceOccurrence.source_instruction"
    if description:
        return description, "SourceOccurrence.source_description"
    return "", "SourceOccurrence.source_instruction|source_description"


def _field_note_match(expected_raw: Any, observed: SourceOccurrence) -> MatchResult:
    historical = _norm(expected_raw)
    note, path = _field_note(observed)
    native = {
        "RIGHT_ITEM_TEXT": (observed.raw_platform_metadata or {}).get("RIGHT_ITEM_TEXT"),
        "DESCRIPTION_LABEL": (observed.raw_platform_metadata or {}).get("DESCRIPTION_LABEL"),
        "Field Annotation": (observed.raw_platform_metadata or {}).get("Field Annotation"),
    }
    if not note:
        return MatchResult(
            ComparisonState.SOURCE_UNAVAILABLE,
            reason="historically recorded note/instruction is absent from instruction and description",
            cause_stage=CauseStage.IMPORTER_MAPPING.value,
            imported_path=path,
            hist_repr=historical,
            imported_repr=note,
            native_path="raw_platform_metadata.RIGHT_ITEM_TEXT|DESCRIPTION_LABEL",
            native_repr=native,
        )
    result = _text_match(historical, note, imported_path=path)
    if result.state is ComparisonState.MATCHING_VALUES and path.endswith("source_description"):
        result.normalisation = FIELD_NOTE_RULE
        result.reason = (
            "historical Field_Note matches source_description because source_instruction is empty"
        )
    result.native_path = "raw_platform_metadata.RIGHT_ITEM_TEXT|DESCRIPTION_LABEL"
    result.native_repr = native
    return result


def _unit_match(expected_raw: Any, observed: SourceOccurrence) -> MatchResult:
    historical = _norm(expected_raw)
    original = _norm(observed.source_unit_original)
    normalised_imported = _norm(observed.source_unit_normalised)
    path = "SourceOccurrence.source_unit_original"
    native = (observed.raw_platform_metadata or {}).get("UNITS")
    if historical == original:
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            imported_path=path,
            hist_repr=historical,
            imported_repr=original,
            native_path="raw_platform_metadata.UNITS",
            native_repr=native,
        )
    imported_unit = normalise_unit(original) if original else None
    historical_unit = normalise_unit(historical)
    if (
        imported_unit is not None
        and imported_unit.recognised
        and historical_unit.recognised
        and imported_unit.canonical
        and imported_unit.canonical == historical_unit.canonical
        and imported_unit.dimension == historical_unit.dimension
    ):
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            normalisation=UNIT_SPELLING_RULE,
            reason="unit spellings normalise to the same documented canonical symbol; no conversion",
            imported_path=path,
            hist_type="canonical_unit",
            imported_type="canonical_unit",
            hist_repr=historical,
            imported_repr=original,
            native_path="raw_platform_metadata.UNITS",
            native_repr=native,
            projection_repr=imported_unit.canonical,
        )
    if historical == normalised_imported and normalised_imported:
        return MatchResult(
            ComparisonState.MATCHING_VALUES,
            normalisation=UNIT_SPELLING_RULE,
            reason="historical unit equals the imported normalised spelling",
            imported_path="SourceOccurrence.source_unit_normalised",
            hist_repr=historical,
            imported_repr=normalised_imported,
            native_path="raw_platform_metadata.UNITS",
            native_repr=native,
        )
    return MatchResult(
        ComparisonState.MATERIAL_DIFFERENCE,
        reason="units differ in symbol or dimension; spellings were not case-folded and no conversion was applied",
        cause_stage=CauseStage.SUBSTANTIVE_DIFFERENCE.value,
        imported_path=path,
        hist_repr=historical,
        imported_repr=original,
        native_path="raw_platform_metadata.UNITS",
        native_repr=native,
    )


def _present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return bool(_norm(value))


def _occurrence_present(occurrence: SourceOccurrence, field: str, kind: str) -> bool:
    if kind == "datatype":
        return True
    if kind == "section_path":
        return bool(_imported_section_path(occurrence)) or bool(occurrence.source_section)
    if kind == "field_note":
        note, _ = _field_note(occurrence)
        return bool(note)
    if field == "source_response_domain":
        return bool(_option_pairs(occurrence.source_response_domain))
    if field == "source_validation":
        return bool(occurrence.source_validation)
    return _present(getattr(occurrence, field, None))


def _compare_source_property(
    spec: Mapping[str, Any], expected_raw: Any, occurrence: SourceOccurrence
) -> MatchResult:
    kind = str(spec["kind"])
    field = str(spec["occurrence_field"])
    if kind == "section_path":
        return _section_match(expected_raw, occurrence)
    if kind == "datatype":
        return _datatype_match(expected_raw, occurrence)
    if kind == "field_note":
        return _field_note_match(expected_raw, occurrence)
    if kind == "choices":
        return _choices_match(expected_raw, occurrence)
    if kind == "validation":
        return _validation_match(expected_raw, occurrence)
    if kind == "unit":
        return _unit_match(expected_raw, occurrence)
    if kind == "displayed_text":
        return _text_match(
            _norm(expected_raw),
            _norm(getattr(occurrence, field, None)),
            imported_path=f"SourceOccurrence.{field}",
        )
    return _identity_match(
        _norm(expected_raw) if not isinstance(expected_raw, (list, tuple)) else "",
        _norm(getattr(occurrence, field, None)),
        imported_path=f"SourceOccurrence.{field}",
    )


def _documented_override(
    documented: Mapping[str, str],
    name: str,
    expected: str,
    observed: str,
) -> str | None:
    return documented.get(f"{name}:{expected}->{observed}") or documented.get(name)


def _join_occurrence(
    row: Mapping[str, str],
    occurrences: Sequence[SourceOccurrence],
) -> SourceOccurrence | None:
    wanted_id = row.get("occurrence_id") or ""
    field = (row.get("source_field_name") or "").casefold()
    form = (row.get("source_form") or "").casefold()
    matches: list[SourceOccurrence] = []
    for occurrence in occurrences:
        if wanted_id and occurrence.occurrence_id == wanted_id:
            return occurrence
        if field and occurrence.source_component_id.casefold() != field:
            continue
        if form and occurrence.source_form.casefold() != form:
            continue
        matches.append(occurrence)
    if len(matches) == 1:
        return matches[0]
    return None


def _packet_ref(analysis_id: str, source_name: str | None) -> str:
    name = source_name or HISTORICAL_EVIDENCE_FILE
    return f"{name}#{analysis_id}"


def _finding_from_properties(
    *,
    analysis_id: str,
    occurrence: SourceOccurrence,
    row: Mapping[str, str],
    records: list[dict[str, Any]],
    unassessed: tuple[str, ...],
    packet_source: str | None,
) -> FidelityFinding:
    executed = tuple(
        item["property"]
        for item in records
        if item["state"]
        in {
            ComparisonState.MATCHING_VALUES.value,
            ComparisonState.MATERIAL_DIFFERENCE.value,
            ComparisonState.UNSUPPORTED_CONVERSION.value,
            ComparisonState.SOURCE_UNAVAILABLE.value,
        }
    )
    differences = tuple(
        item["property"]
        for item in records
        if item["state"]
        in {
            ComparisonState.MATERIAL_DIFFERENCE.value,
            ComparisonState.SOURCE_UNAVAILABLE.value,
        }
    )
    unsupported = tuple(
        item["property"]
        for item in records
        if item["state"] == ComparisonState.UNSUPPORTED_CONVERSION.value
    )
    missing_input = tuple(
        item["property"]
        for item in records
        if item["state"] == ComparisonState.MISSING_COMPARISON_INPUT.value
    )
    normalisations = tuple(
        item["normalisation"]
        for item in records
        if item.get("normalisation")
    )
    common = {
        "analysis_id": analysis_id,
        "source_occurrence_id": occurrence.occurrence_id,
        "historical_packet_ref": _packet_ref(analysis_id, packet_source),
        "representation_version": row.get("representation_version") or None,
        "reference_item_id": row.get("reference_item_id") or None,
        "target_version": row.get("target_version") or None,
        "property_records": records,
        "unassessed_properties": unassessed,
        "normalisation_applied": normalisations,
        "executed_checks": executed,
        "difference_fields": differences,
    }
    if not executed:
        return FidelityFinding(
            status=FidelityStatus.NO_CHECKS_EXECUTED,
            reason=(
                "historical source facts were absent, unmapped, or the wrong schema; "
                "zero checks executed"
            ),
            primary_eligible=False,
            **common,
        )
    source_executed = tuple(name for name in executed if not str(name).startswith("reference:"))
    if not source_executed:
        return FidelityFinding(
            status=FidelityStatus.NO_CHECKS_EXECUTED,
            reason="matching reference definitions alone cannot establish source fidelity; zero source checks executed",
            primary_eligible=False,
            **common,
        )
    historically_present = [
        item["property"]
        for item in records
        if item["state"] != ComparisonState.NOT_RECORDED_HISTORICALLY.value
    ]
    assessed_present = [name for name in historically_present if name in executed or name in missing_input]
    if historically_present and len(assessed_present) < len(historically_present):
        return FidelityFinding(
            status=FidelityStatus.UNRESOLVED,
            reason="historically recorded meaning-bearing properties were not assessed",
            primary_eligible=False,
            **common,
        )
    if unsupported or missing_input:
        return FidelityFinding(
            status=FidelityStatus.UNRESOLVED,
            reason="comparison input could not be converted or was missing for a recorded property",
            primary_eligible=False,
            **common,
        )
    if differences:
        return FidelityFinding(
            status=FidelityStatus.CHANGED_FIELD,
            reason="material source/review evidence differs; do not repair from reviewer text",
            primary_eligible=False,
            **common,
        )
    if normalisations:
        return FidelityFinding(
            status=FidelityStatus.DOCUMENTED_NORMALISATION,
            reason="difference is a documented lossless normalisation",
            primary_eligible=True,
            **common,
        )
    return FidelityFinding(
        status=FidelityStatus.COMPATIBLE,
        reason="imported source facts are materially compatible with the historical packet",
        primary_eligible=True,
        **common,
    )


def audit_input_fidelity(
    join_rows: Sequence[Mapping[str, str]],
    *,
    occurrences: Sequence[SourceOccurrence],
    review_packets: Mapping[str, Mapping[str, Any]],
    documented_normalisations: Mapping[str, str] | None = None,
    reference_definitions: Mapping[str, Mapping[str, Any]] | None = None,
    historical_packet_source: str | None = None,
) -> list[FidelityFinding]:
    """Compare independently imported source facts with historical review evidence.

    ``review_packets`` support the comparison only. They must not be used to build W/F/S.

    ``compared_fields`` / ``executed_checks`` list every check that ran. An empty
    difference list with a non-empty executed-check list is a legitimate compatible
    result. Zero executed checks is not compatible.
    """
    documented = documented_normalisations or {}
    definitions = reference_definitions or {}
    findings: list[FidelityFinding] = []
    packet_source = historical_packet_source or HISTORICAL_EVIDENCE_FILE
    for row in join_rows:
        analysis_id = row.get("analysis_id") or row.get("pair_id") or ""
        if not analysis_id:
            continue
        native_path = row.get("native_package_path") or ""
        if not native_path:
            findings.append(
                FidelityFinding(
                    analysis_id=analysis_id,
                    status=FidelityStatus.MISSING_SOURCE,
                    reason="native_package_path is empty; the case cannot join to an authorised source",
                    primary_eligible=False,
                    historical_packet_ref=_packet_ref(analysis_id, packet_source),
                    representation_version=row.get("representation_version") or None,
                    reference_item_id=row.get("reference_item_id") or None,
                    target_version=row.get("target_version") or None,
                )
            )
            continue
        if not Path(native_path).is_file():
            findings.append(
                FidelityFinding(
                    analysis_id=analysis_id,
                    status=FidelityStatus.MISSING_SOURCE,
                    reason="authorised native package is missing on disk",
                    primary_eligible=False,
                    historical_packet_ref=_packet_ref(analysis_id, packet_source),
                    representation_version=row.get("representation_version") or None,
                    reference_item_id=row.get("reference_item_id") or None,
                    target_version=row.get("target_version") or None,
                )
            )
            continue
        occurrence = _join_occurrence(row, occurrences)
        if occurrence is None:
            findings.append(
                FidelityFinding(
                    analysis_id=analysis_id,
                    status=FidelityStatus.IMPORT_OMISSION,
                    reason="source occurrence was not recovered from the authorised native import",
                    primary_eligible=False,
                    historical_packet_ref=_packet_ref(analysis_id, packet_source),
                    representation_version=row.get("representation_version") or None,
                    reference_item_id=row.get("reference_item_id") or None,
                    target_version=row.get("target_version") or None,
                )
            )
            continue
        packet = review_packets.get(analysis_id)
        if packet is None:
            findings.append(
                FidelityFinding(
                    analysis_id=analysis_id,
                    status=FidelityStatus.UNRESOLVED,
                    reason="no historical source-fact packet was supplied for comparison",
                    primary_eligible=False,
                    source_occurrence_id=occurrence.occurrence_id,
                    historical_packet_ref=_packet_ref(analysis_id, packet_source),
                    representation_version=row.get("representation_version") or None,
                    reference_item_id=row.get("reference_item_id") or None,
                    target_version=row.get("target_version") or None,
                )
            )
            continue
        if not _packet_has_source_schema(packet):
            findings.append(
                FidelityFinding(
                    analysis_id=analysis_id,
                    status=FidelityStatus.NO_CHECKS_EXECUTED,
                    reason=(
                        "historical source facts were absent or unmapped; "
                        "zero checks executed"
                    ),
                    primary_eligible=False,
                    executed_checks=(),
                    difference_fields=(),
                    source_occurrence_id=occurrence.occurrence_id,
                    historical_packet_ref=_packet_ref(analysis_id, packet_source),
                    representation_version=row.get("representation_version") or None,
                    reference_item_id=row.get("reference_item_id") or None,
                    target_version=row.get("target_version") or None,
                    property_records=(
                        {
                            "property": "packet_schema",
                            "state": ComparisonState.MISSING_COMPARISON_INPUT.value,
                            "normalisation": None,
                        },
                    ),
                    unassessed_properties=_unassessed_historical_keys(packet),
                )
            )
            continue
        records: list[dict[str, Any]] = []
        for spec in _SOURCE_PROPERTIES:
            name = str(spec["name"])
            expected_raw = _evidence_raw(packet, name)
            kind = str(spec["kind"])
            if not _present(expected_raw):
                records.append(
                    {
                        "property": name,
                        "state": ComparisonState.NOT_RECORDED_HISTORICALLY.value,
                        "normalisation": None,
                        "reason": "no historical value was recorded for this property",
                        "cause_stage": None,
                    }
                )
                continue
            if not _occurrence_present(occurrence, str(spec["occurrence_field"]), kind):
                records.append(
                    {
                        "property": name,
                        "state": ComparisonState.SOURCE_UNAVAILABLE.value,
                        "normalisation": None,
                        "reason": "historically recorded property is absent from the imported occurrence",
                        "cause_stage": CauseStage.IMPORTER_MAPPING.value,
                    }
                )
                continue
            result = _compare_source_property(spec, expected_raw, occurrence)
            expected_scalar = (
                _norm(expected_raw) if not isinstance(expected_raw, (list, tuple)) else ""
            )
            observed_scalar = _norm(getattr(occurrence, str(spec["occurrence_field"]), None))
            override = _documented_override(documented, name, expected_scalar, observed_scalar)
            if override and result.state is ComparisonState.MATERIAL_DIFFERENCE:
                result.state = ComparisonState.MATCHING_VALUES
                result.normalisation = override
                result.cause_stage = CauseStage.COMPARISON_ADAPTER.value
            records.append(result.record(name))
        reference_id = row.get("reference_item_id") or ""
        observed_reference = definitions.get(analysis_id) or definitions.get(reference_id)
        for key in _REFERENCE_COMPARED_FIELDS:
            expected = _reference_evidence_value(packet, key)
            check_name = f"reference:{key}"
            if not expected:
                records.append(
                    {
                        "property": check_name,
                        "state": ComparisonState.NOT_RECORDED_HISTORICALLY.value,
                        "normalisation": None,
                    }
                )
                continue
            if observed_reference is None:
                records.append(
                    {
                        "property": check_name,
                        "state": ComparisonState.MISSING_COMPARISON_INPUT.value,
                        "normalisation": None,
                    }
                )
                continue
            observed = _norm(observed_reference.get(key))
            if not observed:
                records.append(
                    {
                        "property": check_name,
                        "state": ComparisonState.SOURCE_UNAVAILABLE.value,
                        "normalisation": None,
                    }
                )
                continue
            result = _identity_match(
                expected, observed, imported_path=f"reference_definitions.{key}"
            )
            records.append(result.record(check_name))
        unassessed = tuple(
            key
            for key in _unassessed_historical_keys(packet)
            if key in _UNASSESSED_SOURCE_KEYS or key not in _SOURCE_ALIASES
        )
        findings.append(
            _finding_from_properties(
                analysis_id=analysis_id,
                occurrence=occurrence,
                row=row,
                records=records,
                unassessed=unassessed,
                packet_source=packet_source,
            )
        )
    return findings


def write_fidelity_audit(path: Path, findings: Sequence[FidelityFinding]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    status_counts: dict[str, int] = {}
    for item in findings:
        status_counts[item.status.value] = status_counts.get(item.status.value, 0) + 1
    payload = {
        "fidelity_version": FIDELITY_VERSION,
        "selected_n": len(findings),
        "prepared_n": sum(1 for item in findings if item.primary_eligible),
        "excluded_n": sum(1 for item in findings if not item.primary_eligible),
        "zero_check_n": sum(
            1 for item in findings if item.status is FidelityStatus.NO_CHECKS_EXECUTED
        ),
        "checks_executed_n": sum(len(item.executed_checks) for item in findings),
        "source_checks_executed_n": sum(
            len([name for name in item.executed_checks if not str(name).startswith("reference:")])
            for item in findings
        ),
        "target_checks_executed_n": sum(
            len([name for name in item.executed_checks if str(name).startswith("reference:")])
            for item in findings
        ),
        "status_counts": status_counts,
        "findings": [item.as_dict() for item in findings],
        "note": (
            "executed_checks / compared_fields list every comparison that ran. "
            "difference_fields lists material mismatches and lost historically recorded facts. "
            "property_records use comparison states without raw values. "
            "An empty difference list is not a failure when checks ran. "
            "Zero executed checks is not compatible. Exclusions apply identically across "
            "models and W/F/S before inference. Historical packets are not copied into W/F/S."
        ),
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def write_fidelity_value_trace(
    path: Path,
    *,
    join_rows: Sequence[Mapping[str, str]],
    occurrences: Sequence[SourceOccurrence],
    review_packets: Mapping[str, Mapping[str, Any]],
    analysis_ids: Sequence[str],
    historical_packet_source: str | None = None,
) -> Path:
    """Write a restricted value-level comparison trace. Keep this file local."""
    wanted = {item for item in analysis_ids if item}
    by_id = {row.get("analysis_id") or row.get("pair_id"): row for row in join_rows}
    cases: list[dict[str, Any]] = []
    for analysis_id in wanted:
        row = by_id.get(analysis_id)
        packet = review_packets.get(analysis_id)
        if row is None or packet is None:
            cases.append(
                {
                    "analysis_id": analysis_id,
                    "status": "missing_join_or_packet",
                    "properties": [],
                }
            )
            continue
        occurrence = _join_occurrence(row, occurrences)
        if occurrence is None:
            cases.append(
                {
                    "analysis_id": analysis_id,
                    "status": "occurrence_not_joined",
                    "native_package_path": row.get("native_package_path"),
                    "properties": [],
                }
            )
            continue
        properties: list[dict[str, Any]] = []
        for spec in _SOURCE_PROPERTIES:
            name = str(spec["name"])
            expected_raw = _evidence_raw(packet, name)
            kind = str(spec["kind"])
            if not _present(expected_raw):
                continue
            if not _occurrence_present(occurrence, str(spec["occurrence_field"]), kind):
                properties.append(
                    {
                        "property": name,
                        "historical_key": spec["aliases"][0] if spec.get("aliases") else name,
                        "historical_value": expected_raw,
                        "native_package_path": row.get("native_package_path"),
                        "imported_occurrence_id": occurrence.occurrence_id,
                        "imported_object_path": f"SourceOccurrence.{spec['occurrence_field']}",
                        "imported_value": getattr(occurrence, str(spec["occurrence_field"]), None),
                        "result": ComparisonState.SOURCE_UNAVAILABLE.value,
                        "reason": "historically recorded property is absent from the imported occurrence",
                    }
                )
                continue
            result = _compare_source_property(spec, expected_raw, occurrence)
            properties.append(
                {
                    "property": name,
                    "historical_file": historical_packet_source or HISTORICAL_EVIDENCE_FILE,
                    "historical_record": analysis_id,
                    "historical_key": spec["aliases"][0] if spec.get("aliases") else name,
                    "historical_value": result.hist_repr if result.hist_repr is not None else expected_raw,
                    "native_package_path": row.get("native_package_path"),
                    "native_object_path": result.native_path,
                    "native_value": result.native_repr,
                    "imported_occurrence_id": occurrence.occurrence_id,
                    "imported_object_path": result.imported_path,
                    "imported_value": result.imported_repr,
                    "projection_value": result.projection_repr,
                    "comparison_type_historical": result.hist_type,
                    "comparison_type_imported": result.imported_type,
                    "normalisation_rule": result.normalisation,
                    "result": result.state.value,
                    "reason": result.reason,
                    "cause_stage": result.cause_stage,
                }
            )
        cases.append(
            {
                "analysis_id": analysis_id,
                "status": "traced",
                "source_occurrence_id": occurrence.occurrence_id,
                "source_platform": occurrence.source_platform.value,
                "source_form": occurrence.source_form,
                "source_component_id": occurrence.source_component_id,
                "native_package_path": row.get("native_package_path"),
                "properties": properties,
            }
        )
    payload = {
        "fidelity_version": FIDELITY_VERSION,
        "restricted": True,
        "note": (
            "Restricted value-level diagnostic. Raw source text stays local. "
            "Do not copy these values into W/F/S or reviewer files."
        ),
        "cases": cases,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    return path
