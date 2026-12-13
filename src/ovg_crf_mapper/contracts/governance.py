"""Governed assertions and their audit trail.

Automated output is ``suggested`` or ``needs_review``. It never becomes ``curated`` or
``approved`` without explicit human action (design rule 10). Which statuses those
are is a configured policy validated against ``Link_Statuses``, not a code-side copy of
the vocabulary — see design decision DL-013.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Actor, Contract, WorkbookValidatedContract
from ovg_crf_mapper.contracts.classification import ClassificationResult
from ovg_crf_mapper.contracts.component_typing import ComponentTyping
from ovg_crf_mapper.contracts.correspondence import CorrespondenceDecision
from ovg_crf_mapper.contracts.coverage import CoverageDecision
from ovg_crf_mapper.contracts.dimensions import DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import (
    ActorKind,
    AuditEventType,
    DecisionOutcome,
    DerivationProvenanceStatus,
    ExpressionParseStatus,
    ReviewReason,
    TypingDecision,
    VocabularyAxis,
)
from ovg_crf_mapper.contracts.transformation import TransformationDecision

__all__ = [
    "AuditEvent",
    "DerivedFromLink",
    "GovernedAssertion",
    "ModelVersionRef",
    "SourceProvenance",
]


class AuditEvent(Contract):
    """One append-only audit record.

    ``before`` and ``after`` are recorded for edits so an amendment is reconstructable
    rather than merely noted.
    """

    event_type: AuditEventType
    at: datetime
    actor: Actor
    detail: str | None = None
    before: dict[str, object] | None = None
    after: dict[str, object] | None = None

    @model_validator(mode="after")
    def _amendments_record_both_sides(self) -> AuditEvent:
        if self.event_type is AuditEventType.AMENDED and (
            self.before is None or self.after is None
        ):
            raise ValueError("an amended event must record both before and after values.")
        return self


class ModelVersionRef(Contract):
    """Identifies a model artefact that contributed to an assertion."""

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    role: str | None = Field(default=None, description="e.g. role_classifier, dense_encoder.")
    checksum: str | None = None


class DerivedFromLink(Contract):
    """One calculated component and the source components it is calculated from (DL-086).

    The workbook's provenance axis: *"source component > source component(s): the source
    component is itself calculated/derived from named source fields. This is provenance, not
    semantic correspondence."*

    Built by :func:`ovg_crf_mapper.provenance.derived_from.build_derived_from_links`.
    """

    derived_occurrence_id: str = Field(min_length=1)
    derived_component_id: str = Field(
        min_length=1, description="The platform's own identifier for the calculated field."
    )

    source_occurrence_ids: tuple[str, ...] = Field(
        default=(),
        description="Occurrences the expression names and that resolved, in first-seen order.",
    )
    source_component_ids: tuple[str, ...] = Field(
        default=(),
        description="Platform identifiers of the resolved dependencies, in the same order.",
    )
    unresolved_references: tuple[str, ...] = Field(
        default=(),
        description=(
            "Names the expression mentions that match no occurrence. Listed rather than "
            "dropped: an unresolvable dependency is a fact about the source (DL-086)."
        ),
    )

    original_expression: str = Field(
        min_length=1, description="The formula exactly as the platform stated it."
    )
    normalised_expression: str | None = Field(
        default=None,
        description="Canonical serialisation of the parsed tree. None where nothing parsed.",
    )
    parse_status: ExpressionParseStatus
    parser_version: str = Field(min_length=1)
    evidence_status: DerivationProvenanceStatus
    derived_from_version: str = Field(min_length=1)

    @model_validator(mode="after")
    def _a_resolved_link_resolved_something(self) -> DerivedFromLink:
        """`resolved` claims every named field was found. Nothing found is `unresolved`."""
        if self.evidence_status is DerivationProvenanceStatus.RESOLVED and (
            self.unresolved_references or not self.source_occurrence_ids
        ):
            raise ValueError(
                "evidence_status=resolved requires at least one resolved dependency and no "
                "unresolved reference; otherwise the status is partially_resolved or "
                "unresolved."
            )
        if (
            self.evidence_status is DerivationProvenanceStatus.UNRESOLVED
            and self.source_occurrence_ids
        ):
            raise ValueError("evidence_status=unresolved cannot carry resolved dependencies.")
        return self

    @model_validator(mode="after")
    def _every_resolved_id_has_its_component(self) -> DerivedFromLink:
        if len(self.source_occurrence_ids) != len(self.source_component_ids):
            raise ValueError(
                "source_occurrence_ids and source_component_ids describe the same "
                "dependencies and must be the same length."
            )
        return self


class SourceProvenance(Contract):
    """Where the source occurrence came from, and what it was derived from."""

    source_package_checksum: str | None = None
    source_file_checksums: dict[str, str] = Field(default_factory=dict)
    imported_at: datetime | None = None
    derived_from: tuple[str, ...] = Field(
        default=(),
        description=(
            "Occurrence ids this component is calculated from. Kept separate from "
            "source-to-reference correspondence."
        ),
    )
    derived_from_link: DerivedFromLink | None = Field(
        default=None,
        description=(
            "The workbook's provenance-axis `derivedFrom` statement for this component, with "
            "the expression, its parse and what could not be resolved (DL-086). Present only "
            "where the source states a calculation."
        ),
    )

    @model_validator(mode="after")
    def _the_summary_matches_the_link(self) -> SourceProvenance:
        """`derived_from` is the link's resolved ids, not a second, independent claim."""
        if self.derived_from_link is not None and self.derived_from != (
            self.derived_from_link.source_occurrence_ids
        ):
            raise ValueError(
                "derived_from must equal derived_from_link.source_occurrence_ids; two "
                "differing statements of the same provenance cannot both be right."
            )
        return self


class GovernedAssertion(WorkbookValidatedContract):
    """One reviewable, versioned, evidence-bearing assertion."""

    __workbook_fields__: ClassVar[dict[str, VocabularyAxis]] = {
        "target_standard_id": VocabularyAxis.STANDARD_ID,
        "link_status": VocabularyAxis.LINK_STATUS,
    }

    assertion_id: str = Field(min_length=1)
    source_occurrence_id: str = Field(min_length=1)
    target_standard_id: str | None = Field(
        default=None,
        description="None where the component is notApplicable or no candidate was named.",
    )

    component_typing: ComponentTyping
    classification: ClassificationResult | None = None
    coverage: CoverageDecision | None = None
    dimensions: DimensionAssessmentSet | None = None
    correspondence: CorrespondenceDecision | None = None
    transformation: TransformationDecision | None = None

    source_provenance: SourceProvenance = Field(default_factory=SourceProvenance)
    link_status: str = Field(min_length=1)
    review_reasons: tuple[ReviewReason, ...] = ()

    created_at: datetime
    created_by: Actor
    reviewed_at: datetime | None = None
    reviewed_by: Actor | None = None

    code_version: str | None = None
    config_hash: str | None = None
    reference_model_version: str | None = None
    reference_model_checksum: str | None = None
    model_versions: tuple[ModelVersionRef, ...] = ()
    audit_events: tuple[AuditEvent, ...] = ()

    # -- governance --------------------------------------------------------------------

    @model_validator(mode="after")
    def _human_only_statuses_require_a_reviewer(self) -> GovernedAssertion:
        """Automation cannot promote its own output.

        The status names come from configuration and are checked against ``Link_Statuses``
        when the reference model is bound, so this rule holds without copying the status
        vocabulary into code.
        """
        from ovg_crf_mapper.config.settings import get_settings

        policy = get_settings().governance

        if self.link_status in policy.reviewed_statuses and (
            self.reviewed_by is None or self.reviewed_at is None
        ):
            raise ValueError(
                f"link_status={self.link_status!r} requires reviewed_by and reviewed_at."
            )
        if self.link_status in policy.human_only_statuses and (
            self.reviewed_by is None or self.reviewed_by.kind is not ActorKind.HUMAN
        ):
            raise ValueError(
                f"link_status={self.link_status!r} requires review by a human actor; "
                "automated output cannot be persisted at this status."
            )
        return self

    # -- pipeline consistency ----------------------------------------------------------

    @model_validator(mode="after")
    def _not_applicable_does_not_carry_semantics(self) -> GovernedAssertion:
        """An ineligible component cannot acquire a target or a relation."""
        if self.component_typing.decision is not TypingDecision.NOT_APPLICABLE:
            return self
        if self.target_standard_id is not None:
            raise ValueError(
                "component_typing.decision=notApplicable cannot carry a target_standard_id."
            )
        if self.dimensions is not None:
            raise ValueError(
                "component_typing.decision=notApplicable cannot carry dimension assessments."
            )
        if (
            self.correspondence is not None
            and self.correspondence.decision_outcome is not DecisionOutcome.NOT_APPLICABLE
        ):
            raise ValueError(
                "component_typing.decision=notApplicable requires "
                "correspondence.decision_outcome=notApplicable."
            )
        return self

    @model_validator(mode="after")
    def _asserted_relations_name_their_target(self) -> GovernedAssertion:
        if (
            self.correspondence is not None
            and self.correspondence.decision_outcome is DecisionOutcome.ASSERT
            and self.target_standard_id is None
        ):
            raise ValueError(
                "an asserted correspondence requires target_standard_id: a relation is "
                "always to a named candidate."
            )
        return self

    @model_validator(mode="after")
    def _dimension_set_matches_the_pair(self) -> GovernedAssertion:
        """Dimension assessments must belong to this assertion's pair."""
        if self.dimensions is None:
            return self
        if self.dimensions.occurrence_id != self.source_occurrence_id:
            raise ValueError("dimensions.occurrence_id does not match source_occurrence_id.")
        if (
            self.target_standard_id is not None
            and self.dimensions.target_standard_id != self.target_standard_id
        ):
            raise ValueError("dimensions.target_standard_id does not match target_standard_id.")
        return self

    @model_validator(mode="after")
    def _transformation_is_not_implied_by_a_relation(self) -> GovernedAssertion:
        """Transformation must be assessed, not inherited from correspondence.

        Recording a transformation outcome with no evidence and no precondition assessment
        beside an asserted relation is exactly the inference design rule 7 forbids.
        """
        if self.transformation is None:
            return self
        if not self.transformation.evidence and self.transformation.candidate_rule_id is None:
            raise ValueError(
                "a transformation decision must name a rule or carry evidence; it cannot "
                "rest on the semantic relation alone."
            )
        return self
