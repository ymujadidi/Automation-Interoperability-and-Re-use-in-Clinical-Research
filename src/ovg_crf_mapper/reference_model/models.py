"""Typed, immutable representations of the reference model's content.

Every model is frozen. The workbook is authority; a loaded copy that could be edited in
memory would let a later stage diverge from it without leaving a trace.

Raw text is retained alongside every parsed form. Where the workbook's authoring is
ambiguous — a state list separated inconsistently, a status expressed in prose — the parse
is a convenience and the raw cell remains the evidence.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "CorrespondenceRule",
    "CoverageGapDecision",
    "DecisionOutcomeEntry",
    "Dimension",
    "FrameworkRelease",
    "ModuleEntry",
    "ReferenceModelBinding",
    "ReferenceModelManifest",
    "SemanticLinkType",
    "Severity",
    "SourceProfileMappingEntry",
    "StandardItem",
    "StatusEntry",
    "TransformationRule",
    "ValidationFinding",
    "ValidationReport",
    "ValueSet",
    "VocabularyCompatibility",
]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --------------------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------------------


class Severity(StrEnum):
    """Severity of a workbook finding.

    ``ERROR`` prevents loading. ``WARNING`` and ``INFO`` are retained on the loaded model
    and surfaced in the manifest, so an inconsistency is reported rather than resolved
    silently.
    """

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class ValidationFinding(_Frozen):
    """One observation about the workbook's content."""

    severity: Severity
    code: str = Field(min_length=1, description="Stable machine-readable finding code.")
    message: str = Field(min_length=1)
    locator: str | None = Field(
        default=None, description="Sheet, row, or identifier the finding concerns."
    )


class ValidationReport(_Frozen):
    """Every finding raised while validating one workbook."""

    findings: tuple[ValidationFinding, ...] = ()

    @property
    def errors(self) -> tuple[ValidationFinding, ...]:
        return tuple(f for f in self.findings if f.severity is Severity.ERROR)

    @property
    def warnings(self) -> tuple[ValidationFinding, ...]:
        return tuple(f for f in self.findings if f.severity is Severity.WARNING)

    @property
    def ok(self) -> bool:
        """True when nothing prevents loading. Warnings do not make a workbook unusable."""
        return not self.errors

    def summary(self) -> str:
        counts: dict[str, int] = {}
        for finding in self.findings:
            counts[finding.severity.value] = counts.get(finding.severity.value, 0) + 1
        if not counts:
            return "no findings"
        return ", ".join(f"{count} {name}" for name, count in sorted(counts.items()))


# --------------------------------------------------------------------------------------
# Workbook content
# --------------------------------------------------------------------------------------


class FrameworkRelease(_Frozen):
    """One row of ``Framework_Version``."""

    version: str = Field(min_length=1)
    date: str | None = None
    status: str = Field(min_length=1)
    change: str | None = None
    author: str | None = None

    @property
    def is_superseded(self) -> bool:
        return "superseded" in self.status.casefold()

    @property
    def is_reserved(self) -> bool:
        """A placeholder for a future freeze that has not happened.

        The 1.7 row is reserved: same semantic content, freeze permitted only after the
        prespecified adjudication succeeds. It must never be reported as the loaded model.
        """
        return "reserved" in self.status.casefold()


class ModuleEntry(_Frozen):
    """One row of ``Module_Catalogue``."""

    module_code: str = Field(min_length=1)
    module: str = Field(min_length=1)
    description: str | None = None
    applicable_scope: str | None = None
    declared_items: int | None = Field(
        default=None, description="Item count as declared by the workbook, not as counted."
    )
    indicative_evidence_fields: str | None = None


class StandardItem(_Frozen):
    """One OVG reference item."""

    standard_id: str = Field(min_length=1)
    module: str = Field(min_length=1)
    item_kind: str = Field(min_length=1)
    canonical_name: str = Field(min_length=1)
    preferred_label: str = Field(min_length=1)
    definition: str = Field(min_length=1)

    role: str = Field(min_length=1)
    domain: str = Field(min_length=1)
    domain_secondary: str | None = None
    intent: str = Field(min_length=1)

    subject: str | None = None
    observation_mode: str | None = None
    datatype: str = Field(min_length=1)
    value_set: str = Field(min_length=1)
    unit: str | None = None
    temporal_frame: str | None = None
    temporal_reference: str | None = None
    applicability: str | None = None
    value_constraints: str | None = None

    external_alignment: str | None = None
    transformation_guidance: str | None = None
    curation_notes: str | None = None
    item_status: str = Field(min_length=1)

    evidence_basis: str | None = None
    indicative_evidence_fields: str | None = None
    evidence_studies: str | None = None
    evidence_forms: str | None = None
    example_source_fields_indicative: str | None = None

    match_pattern: str | None = None
    match_pattern_use: str | None = Field(
        default=None,
        description=(
            "How the match pattern may be used. Every 1.7-RC1 item carries 'evidence_only': "
            "a pattern is retrieval evidence, never a curated semantic link."
        ),
    )
    dimension_review_status: str | None = None


class ValueSet(_Frozen):
    """One row of ``Value_Sets``."""

    value_set_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    values_raw: str = Field(min_length=1)
    values: tuple[str, ...] = Field(
        default=(),
        description=(
            "Enumerated members where the cell lists them. Empty for open sets such as "
            "'decimal degC' or 'unconstrained text', where the raw text is the definition."
        ),
    )
    use: str | None = None
    mapping_notes: str | None = None

    @property
    def is_enumerated(self) -> bool:
        return bool(self.values)


class Dimension(_Frozen):
    """One row of ``Dimensions``, including its own permitted state vocabulary."""

    dimension_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    reference_property: str | None = None
    permitted_states: frozenset[str] = Field(
        description="States permitted for THIS dimension. Never merged across dimensions."
    )
    verdicts_raw: str = Field(min_length=1)
    verdict_meaning: str | None = None
    role_in_correspondence: str | None = None
    typical_evidence: str | None = None


class CorrespondenceRule(_Frozen):
    """One row of ``Correspondence_Rules``.

    Stage 2 loads and validates. It does not evaluate: derivation is Stage 10, and the
    synthetic flags in ``logic_expression`` remain undefined until then (DL-001).
    """

    relation_or_outcome: str = Field(min_length=1)
    rule_type: str = Field(min_length=1, description="'correspondence' or 'decision_outcome'.")
    dimension_conditions_raw: Mapping[str, str | None] = Field(
        default_factory=dict, description="Per-dimension condition cells, verbatim."
    )
    parsed_conditions: Mapping[str, frozenset[str]] = Field(
        default_factory=dict,
        description=(
            "State tokens extracted per dimension, for validation only. Absent for prose "
            "cells and for the 'any' wildcard."
        ),
    )
    wildcard_dimensions: frozenset[str] = Field(
        default=frozenset(), description="Dimensions whose condition is the 'any' wildcard."
    )
    d4q_condition_raw: str | None = None
    additional_rule: str | None = None
    unknown_handling: str | None = None
    logic_expression: str | None = Field(
        default=None, description="Machine-readable predicate, verbatim. Evaluated at Stage 10."
    )

    @property
    def is_correspondence(self) -> bool:
        return self.rule_type.casefold() == "correspondence"


class TransformationRule(_Frozen):
    """One row of ``Transformation_Rules``.

    ``rule_status`` is preserved verbatim. Whether a status is executable is a policy
    decision checked against the workbook, not a property of the rule (DL-013).
    """

    rule_id: str = Field(min_length=1)
    transform_kind: str = Field(min_length=1)
    source: str | None = None
    target: str | None = None
    rule: str = Field(min_length=1)
    applicability: str | None = None
    preconditions: str | None = None
    precondition_evidence: str | None = None
    reversible: str | None = None
    information_loss: str | None = None
    risk: str | None = None
    rule_status: str = Field(min_length=1)


class SemanticLinkType(_Frozen):
    """One row of ``Semantic_Link_Types``."""

    axis: str = Field(min_length=1, description="Normalised axis, e.g. 'correspondence'.")
    axis_raw: str = Field(min_length=1, description="Axis as authored, e.g. '1 correspondence'.")
    value: str = Field(min_length=1)
    direction: str | None = None
    meaning: str | None = None
    authority_required: str | None = None


class StatusEntry(_Frozen):
    """One row of ``Item_Statuses`` or ``Link_Statuses``."""

    value: str = Field(min_length=1)
    meaning: str | None = None


class DecisionOutcomeEntry(_Frozen):
    """One row of ``Decision_Outcomes``."""

    stage: str = Field(min_length=1)
    outcome: str = Field(min_length=1)
    meaning: str | None = None
    denominator: str | None = None


class SourceProfileMappingEntry(_Frozen):
    """One row of ``Source_Profile_Mapping``, the authority for Stage 3 column mapping."""

    canonical_attribute: str = Field(min_length=1)
    semantic_purpose: str | None = None
    redcap_source: str | None = None
    openclinica3_source: str | None = None
    normalisation_caution: str | None = None


class CoverageGapDecision(_Frozen):
    """One row of ``Coverage_Gap_Decisions``, the seed for the Stage 8 gap registry."""

    evidence_or_gap: str = Field(min_length=1)
    development_evidence: str | None = None
    decision: str = Field(min_length=1)
    handling: str | None = None
    rationale: str | None = None


# --------------------------------------------------------------------------------------
# Binding and manifest
# --------------------------------------------------------------------------------------


class VocabularyCompatibility(_Frozen):
    """Result of checking this code against the loaded workbook.

    Retained on the binding so an assertion records not only which workbook authorised it
    but whether that workbook was compatible with the code that processed it.
    """

    dimension_ids_supported: tuple[str, ...]
    dimension_ids_in_workbook: tuple[str, ...]
    dimensions_added: tuple[str, ...] = ()
    dimensions_removed: tuple[str, ...] = ()
    policy_references_checked: tuple[str, ...] = ()
    policy_version: str | None = None
    compatible: bool = True

    @property
    def dimension_mismatch(self) -> bool:
        return bool(self.dimensions_added or self.dimensions_removed)


class ReferenceModelBinding(_Frozen):
    """Identity and compatibility of one loaded reference model.

    Every workbook-bound contract validates against this. It is the record that ties an
    assertion to the exact workbook and loader that authorised its vocabulary.
    """

    framework_version: str = Field(min_length=1)
    framework_status: str = Field(min_length=1)
    framework_frozen: bool = Field(
        description="True only for a dated freeze. A release candidate is never frozen."
    )
    workbook_checksum: str = Field(min_length=1)
    workbook_path: str | None = None
    loaded_at: datetime
    loader_version: str = Field(min_length=1)
    compatibility: VocabularyCompatibility


class ReferenceModelManifest(_Frozen):
    """Machine-readable summary of a load, for run manifests and the CLI."""

    binding: ReferenceModelBinding
    item_count: int
    module_count: int
    value_set_count: int
    dimension_count: int
    correspondence_rule_count: int
    transformation_rule_count: int
    executable_transformation_rule_count: int
    non_executable_transformation_rules: tuple[str, ...]
    role_count: int
    domain_count: int
    intent_count: int
    sheets_present: tuple[str, ...]
    findings: ValidationReport
