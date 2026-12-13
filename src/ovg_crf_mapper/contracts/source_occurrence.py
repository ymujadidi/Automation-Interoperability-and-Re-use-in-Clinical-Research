"""The canonical, platform-independent representation of one CRF component occurrence.

The canonical layer is *additional*. Native platform metadata is retained under
``raw_platform_metadata`` as structured JSON rather than a lossy string, so nothing that
arrived from the source is discarded by normalisation (design rule 9).
"""

from __future__ import annotations

from typing import Any

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import (
    Contract,
    SourceImportWarning,
    WorkbookValidatedContract,
)
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    RuleArtifactStatus,
    SourcePlatform,
)

__all__ = [
    "ResponseOption",
    "SourceOccurrence",
    "SourceProvenanceRef",
    "ValueDomain",
]


class SourceProvenanceRef(Contract):
    """Where one occurrence came from, precisely enough to go back and look.

    Structured rather than a formatted string, so an audit can filter by file or
    locate a row without parsing prose.
    """

    source_file: str = Field(min_length=1, description="File name as supplied.")
    source_file_checksum: str | None = Field(
        default=None, description="SHA-256 of the artefact this occurrence came from."
    )
    sheet: str | None = Field(default=None, description="Sheet name, for workbooks.")
    row_number: int | None = Field(
        default=None,
        ge=1,
        description="1-based row in the source file, including its header rows.",
    )
    native_identifier: str | None = Field(
        default=None, description="Native id or OID, where the platform issues one."
    )


class ResponseOption(Contract):
    """One permitted response.

    Code and label are separate fields on purpose. ``Source_Profile_Mapping`` requires
    mapping by meaning or label, never by numeric coincidence, so the two must never be
    merged into a single display string.
    """

    code: str | None = Field(default=None, description="Native stored code, verbatim.")
    label: str | None = Field(default=None, description="Displayed label, verbatim.")
    order: int | None = Field(default=None, description="Position as authored.")

    @model_validator(mode="after")
    def _require_code_or_label(self) -> ResponseOption:
        if self.code is None and self.label is None:
            raise ValueError("A response option must carry at least a code or a label.")
        return self


class ValueDomain(Contract):
    """The permitted response space of one occurrence, as collected."""

    options: tuple[ResponseOption, ...] = ()
    multi_select: bool | None = Field(
        default=None,
        description="Whether more than one option may be selected. None where unknown.",
    )
    ordered: bool | None = Field(
        default=None, description="Whether option order is semantically meaningful."
    )
    response_label_ref: str | None = Field(
        default=None,
        description=(
            "Native reusable response-set identifier, e.g. an OpenClinica RESPONSE_LABEL. "
            "Retained after resolution so the reuse is auditable."
        ),
    )


class SourceOccurrence(WorkbookValidatedContract):
    """One CRF component occurrence in canonical form.

    Carries the reference-model binding that authorised its import. It holds no
    workbook-owned vocabulary of its own, but the binding is required: column mapping
    comes from ``Source_Profile_Mapping``, so an occurrence imported without a loaded
    reference model could not say which mapping produced it.
    """

    occurrence_id: str = Field(min_length=1)

    # -- provenance -------------------------------------------------------------------
    source_platform: SourcePlatform
    source_study: str | None = None
    source_form: str = Field(min_length=1)
    source_form_version: str | None = None
    source_section: str | None = None
    source_group: str | None = None
    source_group_layout: str | None = None
    source_order: int | None = None
    source_component_id: str = Field(min_length=1)

    # -- text -------------------------------------------------------------------------
    source_text_original: str | None = Field(
        default=None, description="Displayed question text exactly as authored, HTML included."
    )
    source_text_normalised: str | None = Field(
        default=None,
        description=(
            "Search/comparison form of the displayed text. Separate from the original; "
            "never a replacement for it."
        ),
    )
    source_description: str | None = None
    source_instruction: str | None = None

    # -- structure and value domain ---------------------------------------------------
    source_native_field_type: str | None = None
    source_response_type: str | None = None
    source_datatype: str | None = None
    source_response_domain: ValueDomain | None = None
    source_platform_codes: tuple[str, ...] = ()
    source_unit_original: str | None = None
    source_unit_normalised: str | None = None
    source_validation: dict[str, Any] = Field(default_factory=dict)

    # -- applicability ----------------------------------------------------------------
    #: The gating expression verbatim. Parsing it is Stage 4's job, and the parsed form
    #: lives on the Stage 4 result: this contract records what the source said, not what a
    #: later stage made of it (DL-050).
    source_applicability_raw: str | None = None
    applicability_evidence_status: ApplicabilityEvidenceStatus
    rule_artifact_status: RuleArtifactStatus | None = Field(
        default=None,
        description="Source-package level status of optional external rule artefacts.",
    )
    source_requiredness: bool | None = None

    # -- derivation and display -------------------------------------------------------
    source_derivation_raw: str | None = None
    source_repeat_context: str | None = None
    source_display_status: str | None = None

    # -- platform profile and audit -----------------------------------------------------
    platform_profile: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Interpreted platform-specific attributes that have no canonical equivalent: "
            "REDCap action tags, OpenClinica OIDs, group repeat metadata, display status. "
            "Distinct from raw_platform_metadata, which is the unmodified source row."
        ),
    )
    source_profile_ref: str | None = Field(
        default=None, description="Trace back to the native artefact for reconstruction."
    )
    source_provenance: SourceProvenanceRef | None = Field(
        default=None, description="Structured pointer to the exact source row."
    )
    raw_platform_metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Every native column value, unmodified. Never a flattened string.",
    )
    import_warnings: tuple[SourceImportWarning, ...] = ()

    @model_validator(mode="after")
    def _applicability_evidence_is_consistent(self) -> SourceOccurrence:
        """Guard the states that carry a claim about missing evidence.

        Missing optional evidence must never be convertible into an unconditional
        applicability assertion, and a status that claims an expression was parsed must be
        backed by one.
        """
        status = self.applicability_evidence_status
        represented = {
            ApplicabilityEvidenceStatus.REPRESENTED_INLINE,
            ApplicabilityEvidenceStatus.REPRESENTED_EXTERNAL,
            ApplicabilityEvidenceStatus.REPRESENTED_COMBINED,
        }
        absent = {
            ApplicabilityEvidenceStatus.NOT_AVAILABLE,
            ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES,
        }

        if status in represented and self.source_applicability_raw is None:
            raise ValueError(
                f"applicability_evidence_status={status.value} claims applicability is "
                "represented, but source_applicability_raw is unset. Missing evidence must "
                "be recorded as not_available or none_encoded_in_supplied_sources."
            )
        if status in absent and self.source_applicability_raw is not None:
            raise ValueError(
                f"applicability_evidence_status={status.value} states that no applicability "
                "evidence was supplied, but source_applicability_raw is set. Absent evidence "
                "must not be turned into an applicability assertion."
            )
        return self
