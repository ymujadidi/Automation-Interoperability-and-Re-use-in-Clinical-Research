"""Correspondence relation and coverage metrics.

The distinction that matters here is between *abstaining* and *being wrong*. Stage 10 abstains
on every pair it cannot settle, so a naive accuracy over all pairs would be near zero and
would say nothing. Three separate figures are reported instead:

- **abstention rate** — how much the deriver declined to answer. It abstains exactly when a
  counterfactual shows an unresolved dimension would change the relation, so this figure *is*
  predicate sensitivity at the pair level; what varies between them is reported separately as
  which dimensions were blocking;
- **error among asserted links** — of the links it did assert, how many were wrong;
- **framework-gap rate** — pairs where every dimension resolved and no workbook predicate
  matched, which is a reference-model completeness signal rather than a pipeline error.

Which dimensions were blocking is reported beside the abstention rate, because that is the
part a curator can act on: "abstained on 154 pairs" is a status, "D2 was unresolved on all
154" is a work item.
"""

from __future__ import annotations

from ovg_crf_mapper.contracts.enums import CoverageOutcome, DecisionOutcome
from ovg_crf_mapper.correspondence.deriver import DerivationRun, DerivationStatus
from ovg_crf_mapper.coverage.service import CoverageRun
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import (
    MetricResult,
    Prediction,
    accuracy,
    macro_f1,
    not_evaluable,
    per_class_scores,
)

__all__ = [
    "decision_outcome_distribution",
    "evaluate_coverage",
    "evaluate_relations",
]


def evaluate_relations(
    derivation: DerivationRun,
    gold: GoldDataset,
    *,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Typed relation performance, abstention, and predicate sensitivity."""
    metrics: list[MetricResult] = list(_derivation_profile(derivation))

    answers = gold.as_lookup(LabelledAxis.RELATION, split)
    if not answers:
        metrics.append(
            not_evaluable(
                "relations/macro_f1",
                "no adjudicated correspondence relations are available",
                denominator=len(derivation.derivations),
            )
        )
        return tuple(metrics)

    predictions = [
        Prediction(
            case_id=f"{d.occurrence_id}|{d.target_standard_id}",
            gold=answers.get(f"{d.occurrence_id}|{d.target_standard_id}"),
            predicted=d.correspondence.relation,
        )
        for d in derivation.derivations
    ]

    metrics.append(macro_f1(predictions, name="relations/macro_f1"))
    metrics.append(accuracy(predictions, name="relations/accuracy_among_asserted"))
    for label, counts in sorted(per_class_scores(predictions).items()):
        if counts.f1 is not None:
            metrics.append(
                MetricResult(
                    name=f"relations/f1[{label}]",
                    value=counts.f1,
                    denominator=counts.true_positive + counts.false_negative,
                )
            )
    metrics.append(_error_among_asserted(predictions))
    return tuple(metrics)


def _derivation_profile(derivation: DerivationRun) -> tuple[MetricResult, ...]:
    """Abstention, framework gaps, and predicate sensitivity. No gold needed."""
    total = len(derivation.derivations)
    if total == 0:
        return (not_evaluable("relations/abstention_rate", "no pair was derived"),)

    abstained = sum(
        1 for d in derivation.derivations if d.derivation_status is DerivationStatus.ABSTAINED
    )
    gaps = sum(
        1 for d in derivation.derivations if d.derivation_status is DerivationStatus.FRAMEWORK_GAP
    )
    resolved = sum(
        1 for d in derivation.derivations if d.derivation_status is DerivationStatus.RESOLVED
    )
    # Which dimensions are actually blocking. An abstention rate says how often the deriver
    # declined; this says what it was waiting for, which is what a curator can act on.
    blocking: dict[str, int] = {}
    for entry in derivation.derivations:
        for dimension in entry.unresolved_dimensions:
            blocking[dimension] = blocking.get(dimension, 0) + 1

    return (
        MetricResult(
            name="relations/abstention_rate",
            value=abstained / total,
            numerator=abstained,
            denominator=total,
        ),
        MetricResult(
            name="relations/framework_gap_rate",
            value=gaps / total,
            numerator=gaps,
            denominator=total,
        ),
        MetricResult(
            name="relations/resolved_rate",
            value=resolved / total,
            numerator=resolved,
            denominator=total,
        ),
        MetricResult(
            name="relations/blocking_dimensions",
            value=(sum(blocking.values()) / total) if blocking else 0.0,
            numerator=sum(blocking.values()),
            denominator=total,
            detail={
                f"unresolved[{dimension}]": float(count)
                for dimension, count in sorted(blocking.items())
            },
        ),
    )


def _error_among_asserted(predictions: list[Prediction]) -> MetricResult:
    """Of the relations actually asserted, how many disagree with gold.

    The denominator is asserted links, not all pairs. A system that abstains on everything has
    no error rate here, and that is correct: it made no claims to be wrong about. The
    abstention rate beside it is what stops that from looking like success.
    """
    asserted = [p for p in predictions if p.predicted is not None and p.gold is not None]
    if not asserted:
        return not_evaluable(
            "relations/error_among_asserted",
            "no relation was both asserted and adjudicated",
            denominator=0,
        )
    wrong = sum(1 for p in asserted if p.predicted != p.gold)
    return MetricResult(
        name="relations/error_among_asserted",
        value=wrong / len(asserted),
        numerator=wrong,
        denominator=len(asserted),
    )


def evaluate_coverage(
    coverage: CoverageRun,
    gold: GoldDataset,
    *,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Coverage outcome distribution, and accuracy where coverage was adjudicated.

    `outOfScope` is checked explicitly: automation must never assert it (DL-030), so a
    non-zero count here is a defect rather than a metric.
    """
    total = len(coverage.decisions)
    if total == 0:
        return (not_evaluable("coverage/outcome_distribution", "nothing was assessed"),)

    counts = dict.fromkeys(CoverageOutcome, 0)
    for decision in coverage.decisions:
        counts[decision.outcome] += 1

    metrics: list[MetricResult] = [
        MetricResult(
            name=f"coverage/rate[{outcome.value}]",
            value=count / total,
            numerator=count,
            denominator=total,
        )
        for outcome, count in counts.items()
    ]
    # DL-030: automation may never assert outOfScope. A non-zero count is a defect report,
    # not a measurement, so it is named as one.
    metrics.append(
        MetricResult(
            name="coverage/violations_automation_asserted_out_of_scope",
            value=counts[CoverageOutcome.OUT_OF_SCOPE] / total,
            numerator=counts[CoverageOutcome.OUT_OF_SCOPE],
            denominator=total,
        )
    )

    answers = gold.as_lookup(LabelledAxis.COVERAGE, split)
    if not answers:
        metrics.append(
            not_evaluable(
                "coverage/accuracy",
                "no adjudicated coverage decisions are available",
                denominator=total,
            )
        )
        return tuple(metrics)

    predictions = [
        Prediction(
            case_id=d.occurrence_id,
            gold=answers.get(d.occurrence_id),
            predicted=None if d.outcome is CoverageOutcome.UNCERTAIN else d.outcome.value,
        )
        for d in coverage.decisions
    ]
    metrics.append(accuracy(predictions, name="coverage/accuracy"))
    metrics.append(macro_f1(predictions, name="coverage/macro_f1"))
    return tuple(metrics)


def decision_outcome_distribution(derivation: DerivationRun) -> tuple[MetricResult, ...]:
    """How pair adjudication ended: assert, abstain, or notApplicable."""
    total = len(derivation.derivations)
    if total == 0:
        return (not_evaluable("relations/decision_outcome", "no pair was derived"),)
    counts = dict.fromkeys(DecisionOutcome, 0)
    for entry in derivation.derivations:
        counts[entry.correspondence.decision_outcome] += 1
    return tuple(
        MetricResult(
            name=f"relations/decision_outcome[{outcome.value}]",
            value=count / total,
            numerator=count,
            denominator=total,
        )
        for outcome, count in counts.items()
    )
