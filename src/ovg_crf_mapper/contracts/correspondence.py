"""Correspondence derivation.

The relation is derived from versioned workbook predicates, never selected by a model
(design rule 14, plan Stage 10 rule 1). Stage 1 defines the contract and its
structural invariants; the evaluator itself is Stage 10.

Three invariants are enforced here:

* ``abstain`` cannot coexist with a relation — it is a decision outcome, not a fifth
  relation.
* A coverage outcome such as ``outOfScope`` can never appear as a relation.
* D7 can never appear in a predicate trace.
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import WorkbookValidatedContract
from ovg_crf_mapper.contracts.enums import (
    CONTEXT_ONLY_DIMENSIONS,
    CoverageOutcome,
    DecisionOutcome,
    DimensionId,
    VocabularyAxis,
)

__all__ = ["CorrespondenceDecision", "PredicateTrace"]

#: Coverage outcomes are a different axis from correspondence relations. Reserving their
#: values keeps ``outOfScope`` out of the relation slot without copying the relation
#: vocabulary into code.
_RESERVED_NON_RELATION_VALUES: frozenset[str] = frozenset(
    outcome.value for outcome in CoverageOutcome
) | frozenset(outcome.value for outcome in DecisionOutcome)


class PredicateTrace(WorkbookValidatedContract):
    """The inputs and the rule that produced a relation.

    Retained so an identical dimension input set can be shown to produce an identical
    relation under the same predicate version.
    """

    rule_expression: str | None = Field(
        default=None,
        description="The logic_expression evaluated, verbatim from Correspondence_Rules.",
    )
    dimension_inputs: dict[DimensionId, str] = Field(
        default_factory=dict,
        description="Dimension states the predicate was evaluated over.",
    )
    derived_flags: dict[str, bool] = Field(
        default_factory=dict,
        description=(
            "Evaluator-derived flags such as NARROWING_PRESENT. Their derivation is "
            "deferred to Stage 10; see design decision DL-001."
        ),
    )
    flag_policy_version: str | None = Field(
        default=None,
        description="Version of the flag derivation policy that produced derived_flags.",
    )
    evaluated_rules: tuple[str, ...] = Field(
        default=(),
        description="Every rule considered, so a non-firing rule is visible too.",
    )

    @model_validator(mode="after")
    def _context_dimensions_never_enter_the_trace(self) -> PredicateTrace:
        present = CONTEXT_ONLY_DIMENSIONS & set(self.dimension_inputs)
        if present:
            raise ValueError(
                f"{sorted(d.value for d in present)} is contextual evidence and must not "
                "appear in a correspondence predicate trace."
            )
        return self

    @model_validator(mode="after")
    def _derived_flags_declare_their_policy(self) -> PredicateTrace:
        if self.derived_flags and self.flag_policy_version is None:
            raise ValueError(
                "derived_flags are present without flag_policy_version; the derivation "
                "used must be identifiable (DL-001)."
            )
        return self


class CorrespondenceDecision(WorkbookValidatedContract):
    """The correspondence outcome for one source-candidate pair."""

    __workbook_fields__: ClassVar[dict[str, VocabularyAxis]] = {
        "relation": VocabularyAxis.CORRESPONDENCE_RELATION,
    }

    relation: str | None = Field(
        default=None,
        description=(
            "Correspondence relation from the workbook. None when abstaining, when the "
            "component is notApplicable, or when no candidate exists."
        ),
    )
    decision_outcome: DecisionOutcome
    predicate_version: str | None = Field(
        default=None, description="Reference-model version whose predicates were applied."
    )
    predicate_trace: PredicateTrace | None = None
    abstention_reason: str | None = Field(
        default=None,
        description=(
            "The dimension, qualifier, or precondition whose unknown value blocked a decision."
        ),
    )
    framework_gap: bool = Field(
        default=False,
        description=(
            "Set when a fully determined state combination satisfies no relation rule. "
            "Such a case is reported as a framework gap, not forced to abstain or "
            "doesNotMatch (DL-001)."
        ),
    )

    @model_validator(mode="after")
    def _relation_is_not_a_coverage_or_decision_value(self) -> CorrespondenceDecision:
        if self.relation is not None and self.relation in _RESERVED_NON_RELATION_VALUES:
            raise ValueError(
                f"{self.relation!r} is a coverage outcome or decision outcome, not a "
                "semantic relation, and cannot be stored in the relation field."
            )
        return self

    @model_validator(mode="after")
    def _outcome_and_relation_agree(self) -> CorrespondenceDecision:
        if self.decision_outcome is DecisionOutcome.ABSTAIN:
            if self.relation is not None:
                raise ValueError(
                    "decision_outcome=abstain cannot coexist with a relation: abstain is a "
                    "decision outcome, not a fifth semantic relationship."
                )
            if not self.abstention_reason:
                raise ValueError(
                    "decision_outcome=abstain requires abstention_reason naming the "
                    "unresolved dimension, qualifier, or precondition."
                )
        if self.decision_outcome is DecisionOutcome.NOT_APPLICABLE and self.relation is not None:
            raise ValueError(
                "decision_outcome=notApplicable cannot carry a relation: the component is "
                "not a linkable data component."
            )
        if self.decision_outcome is DecisionOutcome.ASSERT:
            if self.relation is None:
                raise ValueError("decision_outcome=assert requires a relation.")
            if self.predicate_trace is None:
                raise ValueError(
                    "decision_outcome=assert requires a predicate_trace so the derivation "
                    "is reproducible."
                )
        return self

    @model_validator(mode="after")
    def _framework_gap_is_not_a_decision(self) -> CorrespondenceDecision:
        """A framework gap must not be laundered into an ordinary outcome."""
        if self.framework_gap and self.decision_outcome is DecisionOutcome.ASSERT:
            raise ValueError(
                "framework_gap cannot be recorded alongside decision_outcome=assert: a "
                "state combination that satisfies no relation rule has no asserted relation."
            )
        return self
