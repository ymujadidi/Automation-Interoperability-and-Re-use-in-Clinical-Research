"""Transformation assessment, separate from correspondence.

design rule 7: a semantic link does not prove that values can be converted or derived
safely. So nothing here reads the correspondence relation, and a test asserts that an
asserted relation produces no transformation on its own.

Rules come from the workbook's ``Transformation_Rules``. A rule is proposed only where the
reference item's own ``transformation_guidance`` names one — that is the workbook stating
which rule applies, rather than this code guessing from a source's shape.

What the guidance names is a **candidate**, not an outcome (DL-085). This module gathers the
candidates and the represented evidence; :mod:`ovg_crf_mapper.transformations.outcomes` holds
the versioned policy that decides which of the workbook's five outcomes has been earned, and
the contract's own validators refuse a record that asserts a positive outcome without its
preconditions.

Two safety properties are enforced rather than documented:

* A rule whose status is not configured as executable is **loaded, reported, and never
  applied**. TR-015 is the case the workbook itself flags.
* Preconditions stated in prose are ``unknown``, and a candidate whose preconditions are
  unknown yields ``unknown`` while keeping its rule identifier for curator review.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.contracts.enums import InformationLoss, Reversibility
from ovg_crf_mapper.contracts.transformation import POSITIVE_OUTCOMES, TransformationDecision
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence
from ovg_crf_mapper.provenance.hashing import reproducible_digest
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import TransformationRule
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, PairAssessment
from ovg_crf_mapper.transformations.outcomes import (
    TRANSFORMATION_POLICY_VERSION,
    decide_outcome,
)

__all__ = [
    "TRANSFORMATION_VERSION",
    "TransformationRun",
    "assess_transformation",
    "assess_transformations",
]

TRANSFORMATION_VERSION = "transformation-1.1.0"

_RULE_REFERENCE = re.compile(r"\bTR-\d{3}\b")

#: Values in the workbook's reversible / information_loss columns, mapped onto the
#: pipeline's own enums. Both columns are free text, so an unrecognised value becomes
#: ``unknown`` rather than a guess.
_REVERSIBLE = {
    "yes": Reversibility.YES,
    "no": Reversibility.NO,
    "conditional": Reversibility.CONDITIONAL,
}
_LOSS = {
    "yes": InformationLoss.YES,
    "no": InformationLoss.NO,
    "conditional": InformationLoss.CONDITIONAL,
}


class TransformationRun(Contract):
    """Transformation assessments for one form."""

    form_id: str = Field(min_length=1)
    decisions: tuple[TransformationDecision, ...] = ()
    pair_keys: tuple[tuple[str, str], ...] = Field(
        default=(),
        description="(occurrence_id, target_standard_id) per decision, in the same order.",
    )
    transformation_version: str = TRANSFORMATION_VERSION
    transformation_policy_version: str = TRANSFORMATION_POLICY_VERSION
    blocked_rules: tuple[str, ...] = Field(
        default=(),
        description="Rules named by a reference item but not executable under the policy.",
    )
    assessed_at: datetime

    @property
    def with_a_named_rule(self) -> tuple[TransformationDecision, ...]:
        """Decisions carrying a single named candidate rule.

        A candidate, not an applied rule: most of these resolve to ``unknown`` because the
        rule's preconditions are stated in prose (DL-085).
        """
        return tuple(d for d in self.decisions if d.candidate_rule_id is not None)

    @property
    def positive(self) -> tuple[TransformationDecision, ...]:
        """Decisions asserting a transformation is available."""
        return tuple(
            d for d in self.decisions if d.final_transformation_outcome in POSITIVE_OUTCOMES
        )

    def canonical_digest(self) -> str:
        return reproducible_digest(self)


def _named_rules(guidance: str | None, model: LoadedReferenceModel) -> list[TransformationRule]:
    """Rules the reference item's own guidance names, in the order it names them."""
    if not guidance:
        return []
    rules = []
    for identifier in dict.fromkeys(_RULE_REFERENCE.findall(guidance)):
        rule = model.transformation_rule(identifier)
        if rule is not None:
            rules.append(rule)
    return rules


def assess_transformation(
    assessment: PairAssessment,
    *,
    model: LoadedReferenceModel,
    normalised: NormalisedOccurrence | None = None,
) -> TransformationDecision:
    """Assess transformation for one pair.

    Reads the reference item, the workbook's rules, and the normalised source representation.
    It does **not** read the pair's correspondence relation, because a relation does not
    establish that a conversion is safe.

    ``normalised`` is optional so that a caller with only a comparison run still gets a
    decision. Without it the representations cannot be compared, so ``none`` is unreachable
    and the outcome falls to ``unknown`` — which is the honest answer for a pair whose
    representation was never inspected.
    """
    item = model.item(assessment.target_standard_id)
    guidance = item.transformation_guidance if item else None
    candidates = tuple(_named_rules(guidance, model))

    outcome, preconditions, applied = decide_outcome(
        model=model,
        item=item,
        candidates=candidates,
        normalised=normalised,
        dimensions=assessment.dimensions,
    )

    evidence: list[EvidencePointer] = [
        EvidencePointer(
            side="reference",
            attribute="transformation_guidance",
            quote=(guidance or "none")[:200],
        )
    ]
    evidence.extend(outcome.evidence)

    # Every non-executable candidate is reported, not only a selected one. Where an item
    # names two rules no single candidate is chosen, and the previous implementation lost the
    # fact that one of them was a development boundary — exactly what a reader needs to see.
    blocked = [
        model.executability_reason(candidate.rule_id)
        for candidate in candidates
        if not model.is_executable(candidate.rule_id)
    ]
    blocked_reason = "; ".join(reason for reason in blocked if reason) or None

    return TransformationDecision(
        candidate_rule_id=applied.rule_id if applied else None,
        candidate_rule_ids=tuple(candidate.rule_id for candidate in candidates),
        candidate_transform_kind=applied.transform_kind if applied else None,
        precondition_status=preconditions.status,
        missing_preconditions=preconditions.missing,
        final_transformation_outcome=outcome.outcome,
        outcome_rule_id=outcome.rule_id,
        rationale=outcome.rationale,
        reversible=(
            _REVERSIBLE.get((applied.reversible or "").strip().casefold(), Reversibility.UNKNOWN)
            if applied
            else Reversibility.UNKNOWN
        ),
        information_loss=(
            _LOSS.get((applied.information_loss or "").strip().casefold(), InformationLoss.UNKNOWN)
            if applied
            else InformationLoss.UNKNOWN
        ),
        rule_status=applied.rule_status if applied else None,
        blocked_reason=blocked_reason,
        evidence=tuple(evidence),
    )


def assess_transformations(
    comparison: ComparisonRun,
    *,
    model: LoadedReferenceModel,
    normalised: tuple[NormalisedOccurrence, ...] = (),
) -> TransformationRun:
    """Assess transformation for every pair in a comparison run."""
    normalised_by_id = {occurrence.occurrence_id: occurrence for occurrence in normalised}
    decisions = []
    keys = []
    blocked: set[str] = set()

    for assessment in comparison.assessments:
        decision = assess_transformation(
            assessment,
            model=model,
            normalised=normalised_by_id.get(assessment.occurrence_id),
        )
        decisions.append(decision)
        keys.append((assessment.occurrence_id, assessment.target_standard_id))
        for identifier in decision.candidate_rule_ids:
            if not model.is_executable(identifier):
                blocked.add(identifier)

    return TransformationRun(
        form_id=comparison.form_id,
        decisions=tuple(decisions),
        pair_keys=tuple(keys),
        blocked_rules=tuple(sorted(blocked)),
        assessed_at=datetime.now(UTC),
    )
