"""Check the workbook's correspondence predicates against adjudicated dimension states.

This is the one evaluation that separates *the deriver being wrong* from *the pipeline not
having the evidence*. Everywhere else, an abstention makes the relation unmeasurable: the
pipeline asserts nothing, so there is nothing to score.

Here the pipeline's own dimension assessment is bypassed. The adjudicator's states go straight
into `derive_for_pair`, and the derived relation is compared with the adjudicator's relation.
That is exactly the workflow the specification describes in section 8 — *"the adjudicator
records dimension states first; the final semantic relation is derived using the workbook
correspondence predicates"* — so agreement here is a direct test of whether the implemented
predicates and the DL-001 derived flags mean what the workbook says.

A disagreement here would be a defect in Stage 10 or in DL-001. A disagreement *elsewhere*
while this passes is a Stage 9 evidence problem, which is a different thing to fix and a
different person's job.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.dimensions import DimensionAssessment, DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import AssessmentMethod, DimensionId, EvidenceSource
from ovg_crf_mapper.correspondence.deriver import DerivationStatus, derive_for_pair
from ovg_crf_mapper.evaluation.metrics import MetricResult, not_evaluable
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.orchestrator import PairAssessment

__all__ = ["PredicateCheck", "PredicateCheckResult", "check_predicates"]

#: Pair-table column holding each dimension's adjudicated state.
_COLUMNS: dict[DimensionId, str] = {
    DimensionId.D1: "D1_concept",
    DimensionId.D2: "D2_subject",
    DimensionId.D3: "D3_observation_mode",
    DimensionId.D4: "D4_value_domain",
    DimensionId.D5: "D5_temporal",
    DimensionId.D6: "D6_applicability",
    DimensionId.D7: "D7_usage_context",
}

#: The D4 state that makes D4q assessable. D4q is a conditional qualifier, so it is supplied
#: only when D4 triggers it; a gold `not_applicable` on a non-incompatible D4 says the same
#: thing as omitting it, and the contract refuses the redundant form.
_D4Q_TRIGGER = "incompatible"


class PredicateCheck(Contract):
    """One pair: what the adjudicator concluded, and what the predicates derive."""

    pair_id: str = Field(min_length=1)
    source_field: str | None = None
    reference_id: str | None = None
    pair_type: str | None = Field(
        default=None, description="`target` or `hard_negative`, from the reference table."
    )
    gold_relation: str | None = None
    derived_relation: str | None = None
    derivation_status: str | None = None
    error: str | None = Field(
        default=None, description="Set when the row could not be evaluated at all."
    )

    @property
    def agrees(self) -> bool:
        return self.error is None and self.gold_relation == self.derived_relation


class PredicateCheckResult(Contract):
    """Every pair checked, and the agreement over them."""

    checks: tuple[PredicateCheck, ...] = ()

    @property
    def evaluated(self) -> tuple[PredicateCheck, ...]:
        return tuple(check for check in self.checks if check.error is None)

    @property
    def disagreements(self) -> tuple[PredicateCheck, ...]:
        return tuple(check for check in self.evaluated if not check.agrees)

    @property
    def errors(self) -> tuple[PredicateCheck, ...]:
        return tuple(check for check in self.checks if check.error is not None)

    def agreement(self) -> MetricResult:
        """Fraction of adjudicated pairs whose relation the predicates reproduce."""
        evaluated = self.evaluated
        if not evaluated:
            return not_evaluable(
                "predicates/agreement_with_adjudicated_relation",
                "no pair could be evaluated: every row failed to build a dimension set",
                denominator=len(self.checks),
            )
        agreeing = sum(1 for check in evaluated if check.agrees)
        return MetricResult(
            name="predicates/agreement_with_adjudicated_relation",
            value=agreeing / len(evaluated),
            numerator=agreeing,
            denominator=len(evaluated),
            detail={"rows_that_could_not_be_built": float(len(self.errors))},
        )

    def agreement_on(self, pair_type: str) -> MetricResult:
        """Agreement restricted to one pair type, e.g. the hard negatives."""
        subset = [check for check in self.evaluated if check.pair_type == pair_type]
        name = f"predicates/agreement[{pair_type}]"
        if not subset:
            return not_evaluable(name, f"no pair of type {pair_type!r} was evaluated")
        agreeing = sum(1 for check in subset if check.agrees)
        return MetricResult(
            name=name, value=agreeing / len(subset), numerator=agreeing, denominator=len(subset)
        )


def _dimension_set(row: Mapping[str, str], occurrence: str, target: str) -> DimensionAssessmentSet:
    assessments = [
        DimensionAssessment(
            dimension=dimension,
            state=row[column],
            # The adjudicator worked from the canonical representation. Recording the
            # evidence source honestly matters even here, where it does not affect the
            # derivation: the trace is what makes the check reproducible.
            evidence_source=EvidenceSource.CH3,
            method=AssessmentMethod.HUMAN,
        )
        for dimension, column in _COLUMNS.items()
        if row.get(column)
    ]
    if row.get("D4_value_domain") == _D4Q_TRIGGER and row.get("D4q_decisive_mismatch"):
        assessments.append(
            DimensionAssessment(
                dimension=DimensionId.D4Q,
                state=row["D4q_decisive_mismatch"],
                evidence_source=EvidenceSource.CH3,
                method=AssessmentMethod.HUMAN,
            )
        )
    return DimensionAssessmentSet(
        occurrence_id=occurrence,
        target_standard_id=target,
        assessments=tuple(assessments),
        d4q_trigger_state=_D4Q_TRIGGER,
    )


def check_predicates(
    rows: Sequence[Mapping[str, str]], *, model: LoadedReferenceModel
) -> PredicateCheckResult:
    """Derive a relation from each row's adjudicated states and compare with its own.

    A row that cannot be built into a valid dimension set is recorded with the error rather
    than skipped, so the denominator stays honest.
    """
    checks: list[PredicateCheck] = []

    for row in rows:
        pair_id = row.get("pair_id") or f"{row.get('source_field')}|{row.get('reference_id')}"
        source_field = row.get("source_field") or pair_id
        target = row.get("reference_id") or ""
        gold = row.get("expected_relation") or None

        try:
            assessment = PairAssessment(
                occurrence_id=source_field,
                target_standard_id=target,
                candidate_rank=1,
                state_policy_version="adjudicated-gold",
                dimensions=_dimension_set(row, source_field, target),
            )
            derivation = derive_for_pair(assessment, model=model)
        except (ValueError, KeyError) as error:
            checks.append(
                PredicateCheck(
                    pair_id=pair_id,
                    source_field=source_field,
                    reference_id=target or None,
                    pair_type=row.get("pair_type") or None,
                    gold_relation=gold,
                    error=f"{type(error).__name__}: {error}",
                )
            )
            continue

        checks.append(
            PredicateCheck(
                pair_id=pair_id,
                source_field=source_field,
                reference_id=target or None,
                pair_type=row.get("pair_type") or None,
                gold_relation=gold,
                derived_relation=derivation.correspondence.relation,
                derivation_status=DerivationStatus(derivation.derivation_status).value,
            )
        )

    return PredicateCheckResult(checks=tuple(checks))
