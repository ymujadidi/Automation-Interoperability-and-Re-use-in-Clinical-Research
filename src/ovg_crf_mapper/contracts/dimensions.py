"""Dimension-specific semantic comparison, D1–D7 and the D4q qualifier.

Dimension *states* are workbook-owned and validated per dimension: D1 admits
``overlapping`` while D2 does not, so a single flat state vocabulary would accept nonsense.

Two structural rules are enforced here:

* D4q is assessable only where D4 holds the configured trigger state.
* D7 is contextual evidence and can never be marked as correspondence-determining.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer, WorkbookValidatedContract
from ovg_crf_mapper.contracts.enums import (
    CONTEXT_ONLY_DIMENSIONS,
    D4Q_PARENT,
    DEFINING_DIMENSIONS,
    AssessmentMethod,
    DimensionId,
    EvidenceSource,
    VocabularyAxis,
)
from ovg_crf_mapper.contracts.validation import validate_vocabulary_value

__all__ = ["DimensionAssessment", "DimensionAssessmentSet"]


class DimensionAssessment(WorkbookValidatedContract):
    """One dimension's verdict for one source-candidate pair."""

    dimension: DimensionId
    state: str = Field(
        min_length=1,
        description="Verdict from Dimensions.adjudicator_verdicts for this dimension.",
    )
    evidence_source: EvidenceSource
    evidence_pointers: tuple[EvidencePointer, ...] = ()
    concise_reason: str | None = Field(
        default=None,
        description="Short evidence-grounded reason. Never hidden chain-of-thought.",
    )
    missing_information: tuple[str, ...] = ()
    method: AssessmentMethod
    model_or_rule_version: str | None = None
    #: The named rule that reached this state, where a named rule did (Stage 17). The audit
    #: handle: `concise_reason` explains the decision in prose, and this says which rule to
    #: look up when the prose is not enough.
    rule_id: str | None = None

    correspondence_determining: bool = Field(
        default=False,
        description="Whether this assessment may feed correspondence derivation.",
    )

    @model_validator(mode="before")
    @classmethod
    def _validate_state_for_its_dimension(cls, data: Any) -> Any:
        """Validate the state against the permitted verdicts of its own dimension."""
        if not isinstance(data, dict):
            return data
        state = data.get("state")
        dimension = data.get("dimension")
        if state is not None and dimension is not None:
            dimension_enum = DimensionId(dimension)
            _, binding = validate_vocabulary_value(
                VocabularyAxis.DIMENSION_STATE,
                str(state),
                dimension=dimension_enum,
            )
            data.setdefault("vocabulary_binding", binding)
        return data

    @model_validator(mode="after")
    def _d7_is_never_correspondence_determining(self) -> DimensionAssessment:
        """D7 is retrieval and analysis context only.

        ``Dimensions.role_in_correspondence`` states it must not change pair correspondence
        in 1.7-RC1, and design rule 6 repeats it.
        """
        if self.dimension in CONTEXT_ONLY_DIMENSIONS and self.correspondence_determining:
            raise ValueError(
                f"{self.dimension.value} is contextual evidence and cannot be marked "
                "correspondence_determining."
            )
        return self

    @model_validator(mode="after")
    def _missing_information_is_recorded(self) -> DimensionAssessment:
        """Evidence that was not supplied must stay visible.

        ``not_represented`` means evidence could exist but was not available; recording it
        without saying what is missing loses the only actionable part of the finding.
        """
        if self.evidence_source is EvidenceSource.NOT_REPRESENTED and not self.missing_information:
            raise ValueError(
                "evidence_source=not_represented requires missing_information naming the "
                "evidence that was not supplied."
            )
        return self


class DimensionAssessmentSet(Contract):
    """The dimension assessments for one source-candidate pair.

    Cross-dimension rules live here because they cannot be checked on a single assessment.
    """

    occurrence_id: str = Field(min_length=1)
    target_standard_id: str = Field(min_length=1)
    assessments: tuple[DimensionAssessment, ...]
    d4q_trigger_state: str = Field(
        description=(
            "The D4 state that makes D4q applicable, from SemanticPolicy. Recorded on the "
            "set so the condition that was applied is reconstructable later."
        )
    )

    @model_validator(mode="after")
    def _dimensions_are_unique(self) -> DimensionAssessmentSet:
        seen = [assessment.dimension for assessment in self.assessments]
        duplicates = {dimension for dimension in seen if seen.count(dimension) > 1}
        if duplicates:
            raise ValueError(
                f"duplicate assessments for {sorted(d.value for d in duplicates)}; each "
                "dimension is assessed once per pair."
            )
        return self

    @model_validator(mode="after")
    def _d4q_only_where_d4_triggers_it(self) -> DimensionAssessmentSet:
        """D4q is a conditional qualifier on D4, not an independent dimension."""
        by_dimension = {assessment.dimension: assessment for assessment in self.assessments}
        d4q = by_dimension.get(DimensionId.D4Q)
        if d4q is None:
            return self

        parent = by_dimension.get(D4Q_PARENT)
        if parent is None:
            raise ValueError(
                f"{DimensionId.D4Q.value} is present without {D4Q_PARENT.value}; the "
                "qualifier cannot be assessed without the dimension it qualifies."
            )
        if parent.state != self.d4q_trigger_state:
            raise ValueError(
                f"{DimensionId.D4Q.value} is only valid when {D4Q_PARENT.value} is "
                f"{self.d4q_trigger_state!r}; {D4Q_PARENT.value} is {parent.state!r}."
            )
        return self

    @property
    def defining(self) -> tuple[DimensionAssessment, ...]:
        """Assessments eligible to feed correspondence derivation. Excludes D7 and D4q."""
        return tuple(a for a in self.assessments if a.dimension in DEFINING_DIMENSIONS)

    def by_dimension(self, dimension: DimensionId) -> DimensionAssessment | None:
        for assessment in self.assessments:
            if assessment.dimension is dimension:
                return assessment
        return None
