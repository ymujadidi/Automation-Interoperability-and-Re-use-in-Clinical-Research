"""Run the typing rules and record how each decision was reached.

Produces a :class:`ComponentTyping` for every occurrence, plus the provenance that makes the
decision reviewable: which rule fired, which rules were considered, what evidence was used,
and whether the outcome awaits a scientific specification.

Nothing here retrieves reference items or makes a semantic judgement about *what* a
component measures. Stage 5 decides only whether a component may enter retrieval at all.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.contracts.component_typing import ComponentTyping
from ovg_crf_mapper.contracts.enums import ComponentKind, TypingDecision
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.eligibility.rules import RULES, RULESET_VERSION, RuleContext
from ovg_crf_mapper.normalisation.service import NormalisationResult, NormalisedOccurrence
from ovg_crf_mapper.provenance.hashing import reproducible_digest

__all__ = [
    "EligibilityAssessment",
    "EligibilityResult",
    "assess_eligibility",
    "type_occurrence",
]


class EligibilityAssessment(Contract):
    """One occurrence's typing decision, with the reasoning that produced it."""

    occurrence_id: str = Field(min_length=1)
    source_order: int | None = None
    typing: ComponentTyping
    rule_id: str = Field(min_length=1, description="The rule that decided this outcome.")
    rules_considered: tuple[str, ...] = Field(
        default=(),
        description="Every rule tried before one fired, in order, so the path is visible.",
    )
    ruleset_version: str = RULESET_VERSION
    decision_requires_specification: bool = Field(
        default=False,
        description=(
            "The eligibility decision itself is unsettled and Chapter 5 would settle it. "
            "Such an outcome is never 'linkable'; it is needs_review."
        ),
    )
    kind_requires_specification: bool = Field(
        default=False,
        description=(
            "The component *kind* is unsettled while the decision is not. A component that "
            "stores a value is eligible; whether that value is clinical or administrative is "
            "a separate semantic question (DL-025)."
        ),
    )

    @model_validator(mode="after")
    def _unsettled_decisions_are_never_linkable(self) -> EligibilityAssessment:
        """A boundary the specification does not settle cannot be decided linkable.

        Forcing one would be exactly the invented semantics the overnight rules forbid. An
        unsettled *kind* does not trigger this: eligibility and kind are separate questions.
        """
        if self.decision_requires_specification and self.typing.decision is TypingDecision.LINKABLE:
            raise ValueError(
                "an eligibility decision awaiting scientific specification cannot be "
                "linkable; it must be needs_review."
            )
        return self

    @property
    def may_enter_retrieval(self) -> bool:
        return self.typing.may_enter_retrieval


class EligibilityResult(Contract):
    """Typing for every occurrence in one form."""

    form_id: str = Field(min_length=1)
    assessments: tuple[EligibilityAssessment, ...] = ()
    ruleset_version: str = RULESET_VERSION
    assessed_at: datetime

    @model_validator(mode="after")
    def _ids_are_unique(self) -> EligibilityResult:
        ids = [a.occurrence_id for a in self.assessments]
        if len(set(ids)) != len(ids):
            raise ValueError("assessment occurrence ids must be unique.")
        return self

    def by_id(self, occurrence_id: str) -> EligibilityAssessment | None:
        for assessment in self.assessments:
            if assessment.occurrence_id == occurrence_id:
                return assessment
        return None

    @property
    def linkable(self) -> tuple[EligibilityAssessment, ...]:
        return tuple(a for a in self.assessments if a.may_enter_retrieval)

    @property
    def needs_review(self) -> tuple[EligibilityAssessment, ...]:
        return tuple(
            a for a in self.assessments if a.typing.decision is TypingDecision.NEEDS_REVIEW
        )

    @property
    def kind_unresolved(self) -> tuple[EligibilityAssessment, ...]:
        """Eligible components whose kind awaits a scientific specification."""
        return tuple(a for a in self.assessments if a.kind_requires_specification)

    @property
    def not_applicable(self) -> tuple[EligibilityAssessment, ...]:
        return tuple(
            a for a in self.assessments if a.typing.decision is TypingDecision.NOT_APPLICABLE
        )

    def canonical_digest(self) -> str:
        return reproducible_digest(self)


def type_occurrence(
    occurrence: SourceOccurrence, normalised: NormalisedOccurrence
) -> EligibilityAssessment:
    """Type one occurrence by running the rules in order."""
    context = RuleContext(occurrence=occurrence, normalised=normalised)
    considered: list[str] = []

    for rule in RULES:
        considered.append(rule.rule_id)
        outcome = rule.evaluate(context)
        if outcome is None:
            continue

        typing = ComponentTyping(
            component_kind=outcome.component_kind,
            decision=outcome.decision,
            reason_codes=outcome.reason_codes,
            evidence=outcome.evidence,
        )
        return EligibilityAssessment(
            occurrence_id=occurrence.occurrence_id,
            source_order=occurrence.source_order,
            typing=typing,
            rule_id=outcome.rule_id,
            rules_considered=tuple(considered),
            decision_requires_specification=outcome.decision_requires_specification,
            kind_requires_specification=outcome.kind_requires_specification,
        )

    # Unreachable while the ruleset ends with a catch-all, but a silent fall-through would be
    # worse than an explicit unknown.
    return EligibilityAssessment(  # pragma: no cover
        occurrence_id=occurrence.occurrence_id,
        source_order=occurrence.source_order,
        typing=ComponentTyping(
            component_kind=ComponentKind.UNKNOWN,
            decision=TypingDecision.NEEDS_REVIEW,
            reason_codes=("no_rule_fired",),
            evidence=(EvidencePointer(side="source", attribute="occurrence_id"),),
        ),
        rule_id="ELIG-000",
        rules_considered=tuple(considered),
        decision_requires_specification=True,
    )


def assess_eligibility(
    imported: CanonicalImportResult, normalised: NormalisationResult
) -> EligibilityResult:
    """Type every occurrence in one import."""
    by_id = {occurrence.occurrence_id: occurrence for occurrence in normalised.occurrences}
    assessments = []
    for occurrence in imported.occurrences:
        match = by_id.get(occurrence.occurrence_id)
        if match is None:
            raise ValueError(
                f"occurrence {occurrence.occurrence_id} has no normalised counterpart; "
                "eligibility cannot be assessed without one."
            )
        assessments.append(type_occurrence(occurrence, match))

    return EligibilityResult(
        form_id=imported.form_id,
        assessments=tuple(assessments),
        assessed_at=datetime.now(UTC),
    )
