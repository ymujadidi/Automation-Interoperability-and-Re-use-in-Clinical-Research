"""Transformation assessment.

Transformation is assessed separately from correspondence. A semantic link does not prove
that values can be converted or derived safely (design rule 7), so nothing in this
module may be inferred from a relation.

Transformation outcomes and rule identifiers are workbook-owned and validated at runtime.

A **candidate rule** and a **final outcome** are different facts and are held in different
fields (DL-085). The reference item's guidance naming TR-012 says which rule a curator should
evaluate; it does not say that the rule's preconditions hold, and only the second entitles the
pipeline to assert ``canDerive``. The validators below enforce the workbook's own meanings
rather than leaving them to the engine.
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import EvidencePointer, WorkbookValidatedContract
from ovg_crf_mapper.contracts.enums import (
    InformationLoss,
    PreconditionState,
    Reversibility,
    VocabularyAxis,
)

__all__ = ["POSITIVE_OUTCOMES", "TransformationDecision", "preconditions_established"]

#: Outcomes that assert a transformation is available. The workbook makes both conditional on
#: preconditions holding, and both carry ``curated/approved`` authority.
POSITIVE_OUTCOMES = frozenset({"normalisesTo", "canDerive"})


def preconditions_established(state: PreconditionState) -> bool:
    """Whether every required precondition is established.

    ``not_applicable`` counts: a rule that declares no preconditions has none outstanding, so
    the requirement is met vacuously. ``unknown`` and ``no`` do not.
    """
    return state in (PreconditionState.YES, PreconditionState.NOT_APPLICABLE)


class TransformationDecision(WorkbookValidatedContract):
    """Whether and how a source value can be converted to the reference representation."""

    __workbook_fields__: ClassVar[dict[str, VocabularyAxis]] = {
        "final_transformation_outcome": VocabularyAxis.TRANSFORMATION_OUTCOME,
        "candidate_rule_id": VocabularyAxis.TRANSFORMATION_RULE_ID,
        "candidate_rule_ids": VocabularyAxis.TRANSFORMATION_RULE_ID,
    }

    # -- the candidate ------------------------------------------------------------------
    candidate_rule_id: str | None = Field(
        default=None,
        description=(
            "The single rule from Transformation_Rules the reference item's guidance names, "
            "e.g. TR-013. A candidate for curator evaluation, not a rule that was applied."
        ),
    )
    candidate_rule_ids: tuple[str, ...] = Field(
        default=(),
        description=(
            "Every rule the guidance names. Longer than one where the item names several and "
            "choosing between them is a semantic decision this stage does not make."
        ),
    )
    candidate_transform_kind: str | None = Field(
        default=None,
        description="The candidate rule's transform_kind, as workbook content.",
    )

    # -- the preconditions --------------------------------------------------------------
    precondition_status: PreconditionState
    missing_preconditions: tuple[str, ...] = ()

    # -- the outcome --------------------------------------------------------------------
    final_transformation_outcome: str = Field(
        min_length=1,
        description="Transformation outcome from Semantic_Link_Types, e.g. normalisesTo.",
    )
    outcome_rule_id: str | None = Field(
        default=None,
        description="Identifier of the outcome policy rule that decided this, e.g. TX-O05.",
    )
    rationale: str | None = None

    reversible: Reversibility = Reversibility.UNKNOWN
    information_loss: InformationLoss = InformationLoss.UNKNOWN
    evidence: tuple[EvidencePointer, ...] = ()

    rule_status: str | None = Field(
        default=None,
        description=(
            "Status of the named rule as loaded, retained so a development-boundary rule "
            "such as TR-015 is visible in the record rather than only at evaluation time."
        ),
    )
    blocked_reason: str | None = Field(
        default=None,
        description="Why an otherwise applicable rule was not executed.",
    )

    @model_validator(mode="after")
    def _unresolved_preconditions_are_named(self) -> TransformationDecision:
        """A missing precondition must say what is missing.

        Recording ``precondition_status=no`` with nothing missing gives a reviewer no way to
        resolve it and no way to tell an assessed failure from an unassessed one.
        """
        if self.precondition_status is PreconditionState.NO and not self.missing_preconditions:
            raise ValueError(
                "precondition_status=no requires missing_preconditions naming what is absent."
            )
        if self.precondition_status is PreconditionState.UNKNOWN and not self.missing_preconditions:
            raise ValueError(
                "precondition_status=unknown requires missing_preconditions naming the "
                "evidence that could not be established."
            )
        return self

    @model_validator(mode="after")
    def _satisfied_preconditions_leave_nothing_missing(self) -> TransformationDecision:
        if preconditions_established(self.precondition_status) and self.missing_preconditions:
            raise ValueError(
                "established preconditions cannot coexist with missing_preconditions; if a "
                "precondition is missing the state is no or unknown."
            )
        return self

    @model_validator(mode="after")
    def _a_positive_outcome_requires_established_preconditions(self) -> TransformationDecision:
        """DL-085, enforced in the contract rather than trusted to the engine.

        The workbook makes both positive outcomes conditional on preconditions holding, so a
        record asserting one while the preconditions are unknown asserts two contradictory
        things at once. ``unknown`` is the state the workbook defines for that situation.
        """
        if self.final_transformation_outcome in POSITIVE_OUTCOMES and not preconditions_established(
            self.precondition_status
        ):
            raise ValueError(
                f"final_transformation_outcome={self.final_transformation_outcome} requires "
                f"established preconditions; got precondition_status="
                f"{self.precondition_status.value}. The workbook defines `unknown` for a "
                "candidate whose preconditions cannot be established (DL-085)."
            )
        return self

    @model_validator(mode="after")
    def _a_positive_outcome_names_the_rule_it_applied(self) -> TransformationDecision:
        """`normalisesTo` and `canDerive` are the workbook's *named-rule* outcomes.

        ``none`` and ``noSafeTransform`` may be reached without one; these two may not.
        """
        if self.final_transformation_outcome in POSITIVE_OUTCOMES and not self.candidate_rule_id:
            raise ValueError(
                f"final_transformation_outcome={self.final_transformation_outcome} requires a "
                "named rule; the workbook defines both under a named rule."
            )
        return self

    @model_validator(mode="after")
    def _a_blocked_rule_produces_no_positive_outcome(self) -> TransformationDecision:
        """A rule the policy will not execute cannot have been applied."""
        if self.final_transformation_outcome in POSITIVE_OUTCOMES and self.blocked_reason:
            raise ValueError(
                "a rule that is blocked under the configured policy cannot produce "
                f"{self.final_transformation_outcome}: {self.blocked_reason}"
            )
        return self

    @model_validator(mode="after")
    def _the_candidate_is_one_of_the_candidates(self) -> TransformationDecision:
        if self.candidate_rule_id and self.candidate_rule_id not in self.candidate_rule_ids:
            raise ValueError(
                f"candidate_rule_id {self.candidate_rule_id!r} is not among candidate_rule_ids "
                f"{self.candidate_rule_ids}; the single candidate must be one of those named."
            )
        return self
