"""Metric primitives, with denominators that are never implied.

Every metric here returns a :class:`MetricResult` carrying its own denominator and, where it
could not be computed, the reason. That is the whole point of this module: an evaluation over
an empty gold set must report *not evaluable*, not ``0.0``. A zero is a measurement; an empty
denominator is the absence of one, and collapsing the two is how a pipeline acquires a
performance claim it never earned.

Abstention is modelled explicitly. A prediction of ``None`` is an abstention, not a wrong
answer, and it changes the denominator rather than the numerator: precision is computed over
what was *asserted*, coverage over what was *attempted*. Scoring an abstention as an error
would reward a system for guessing.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract

__all__ = [
    "ClassificationCounts",
    "ConfusionMatrix",
    "MetricResult",
    "Prediction",
    "accuracy",
    "cohens_kappa",
    "confusion_matrix",
    "macro_f1",
    "mean_reciprocal_rank",
    "not_evaluable",
    "observed_agreement",
    "per_class_scores",
    "recall_at_k",
    "risk_coverage",
]


class MetricResult(Contract):
    """One measurement, or an explicit statement that it could not be made."""

    name: str = Field(min_length=1)
    value: float | None = Field(
        default=None, description="None where the metric could not be computed."
    )
    numerator: int | None = None
    denominator: int = Field(
        ge=0, description="What the metric was computed over. Always stated, never implied."
    )
    not_evaluable_reason: str | None = Field(
        default=None, description="Why there is no value. Required whenever value is None."
    )
    detail: dict[str, float] = Field(default_factory=dict)

    def __str__(self) -> str:
        if self.value is None:
            return f"{self.name}: not evaluable ({self.not_evaluable_reason})"
        return f"{self.name}: {self.value:.4f} (n={self.denominator})"


def not_evaluable(name: str, reason: str, denominator: int = 0) -> MetricResult:
    """A metric that could not be computed, saying so."""
    return MetricResult(name=name, value=None, denominator=denominator, not_evaluable_reason=reason)


@dataclass(frozen=True)
class Prediction:
    """One predicted-against-gold case.

    ``predicted is None`` means the system abstained. ``gold is None`` means no gold label
    exists for this case, which excludes it from scoring rather than counting as a miss.
    """

    case_id: str
    gold: str | None
    predicted: str | None
    confidence: float | None = None


@dataclass(frozen=True)
class ClassificationCounts:
    """True positives, false positives, and false negatives for one class."""

    label: str
    true_positive: int = 0
    false_positive: int = 0
    false_negative: int = 0

    @property
    def precision(self) -> float | None:
        asserted = self.true_positive + self.false_positive
        return self.true_positive / asserted if asserted else None

    @property
    def recall(self) -> float | None:
        actual = self.true_positive + self.false_negative
        return self.true_positive / actual if actual else None

    @property
    def f1(self) -> float | None:
        precision, recall = self.precision, self.recall
        if precision is None or recall is None or precision + recall == 0:
            return None
        return 2 * precision * recall / (precision + recall)


@dataclass(frozen=True)
class ConfusionMatrix:
    """Gold label against predicted label, with abstentions kept separate.

    Abstentions are not a column of the matrix. Folding them in as a pseudo-class would make
    a cautious system look like a confidently wrong one.
    """

    labels: tuple[str, ...]
    counts: dict[tuple[str, str], int] = field(default_factory=dict)
    abstained: dict[str, int] = field(default_factory=dict)
    ungraded: int = 0

    @property
    def scored(self) -> int:
        """Cases with a gold label and a prediction. The denominator for accuracy."""
        return sum(self.counts.values())

    @property
    def attempted(self) -> int:
        """Cases with a gold label, whether or not the system answered."""
        return self.scored + sum(self.abstained.values())

    def count(self, gold: str, predicted: str) -> int:
        return self.counts.get((gold, predicted), 0)


def _gradable(predictions: Sequence[Prediction]) -> list[Prediction]:
    """Cases carrying a gold label. Everything else cannot be scored, only counted."""
    return [p for p in predictions if p.gold is not None]


def confusion_matrix(predictions: Sequence[Prediction]) -> ConfusionMatrix:
    """Build the matrix, keeping abstentions and ungraded cases out of the cells."""
    gradable = _gradable(predictions)
    labels = sorted(
        {p.gold for p in gradable if p.gold is not None}
        | {p.predicted for p in gradable if p.predicted is not None}
    )
    counts: dict[tuple[str, str], int] = {}
    abstained: dict[str, int] = {}
    for prediction in gradable:
        assert prediction.gold is not None  # guaranteed by _gradable
        if prediction.predicted is None:
            abstained[prediction.gold] = abstained.get(prediction.gold, 0) + 1
            continue
        key = (prediction.gold, prediction.predicted)
        counts[key] = counts.get(key, 0) + 1
    return ConfusionMatrix(
        labels=tuple(labels),
        counts=counts,
        abstained=abstained,
        ungraded=len(predictions) - len(gradable),
    )


def accuracy(predictions: Sequence[Prediction], *, name: str = "accuracy") -> MetricResult:
    """Correct over *answered*, with abstentions excluded from the denominator.

    Reported alongside the abstention rate, because accuracy on the answered subset means
    nothing without knowing how much was answered.
    """
    matrix = confusion_matrix(predictions)
    if matrix.scored == 0:
        reason = (
            "no case has both a gold label and a prediction"
            if matrix.attempted == 0
            else "every case with a gold label was abstained on"
        )
        return not_evaluable(name, reason, denominator=matrix.attempted)
    correct = sum(count for (gold, predicted), count in matrix.counts.items() if gold == predicted)
    return MetricResult(
        name=name,
        value=correct / matrix.scored,
        numerator=correct,
        denominator=matrix.scored,
        detail={
            "abstained": float(sum(matrix.abstained.values())),
            "abstention_rate": sum(matrix.abstained.values()) / matrix.attempted,
            "ungraded": float(matrix.ungraded),
        },
    )


def per_class_scores(predictions: Sequence[Prediction]) -> dict[str, ClassificationCounts]:
    """Precision, recall, and F1 for every class present in gold or prediction."""
    matrix = confusion_matrix(predictions)
    scores: dict[str, ClassificationCounts] = {}
    for label in matrix.labels:
        true_positive = matrix.count(label, label)
        false_positive = sum(
            count
            for (gold, predicted), count in matrix.counts.items()
            if predicted == label and gold != label
        )
        false_negative = sum(
            count
            for (gold, predicted), count in matrix.counts.items()
            if gold == label and predicted != label
        )
        scores[label] = ClassificationCounts(
            label=label,
            true_positive=true_positive,
            false_positive=false_positive,
            false_negative=false_negative,
        )
    return scores


def macro_f1(predictions: Sequence[Prediction], *, name: str = "macro_f1") -> MetricResult:
    """Unweighted mean F1 over classes that appear in gold.

    Classes the system invented but gold never uses are excluded from the mean: averaging in
    an F1 for a class with no gold instances would let a rare hallucination move the headline
    number. They still appear in the per-class table.
    """
    scores = per_class_scores(predictions)
    matrix = confusion_matrix(predictions)
    gold_labels = {p.gold for p in _gradable(predictions) if p.gold is not None}
    usable: list[float] = []
    for label in sorted(gold_labels):
        score = scores[label].f1 if label in scores else None
        if score is not None:
            usable.append(score)
    if not usable:
        return not_evaluable(
            name,
            "no class has both a defined precision and a defined recall",
            denominator=matrix.scored,
        )
    return MetricResult(
        name=name,
        value=sum(usable) / len(usable),
        denominator=matrix.scored,
        detail={"classes_averaged": float(len(usable)), "classes_in_gold": float(len(gold_labels))},
    )


def observed_agreement(
    first: Sequence[str | None], second: Sequence[str | None], *, name: str = "observed_agreement"
) -> MetricResult:
    """Raw agreement between two raters, over cases where both gave a label."""
    if len(first) != len(second):
        raise ValueError("agreement needs two equal-length sequences of ratings.")
    paired = [(a, b) for a, b in zip(first, second, strict=True) if a is not None and b is not None]
    if not paired:
        return not_evaluable(name, "no case was rated by both", denominator=0)
    agreed = sum(1 for a, b in paired if a == b)
    return MetricResult(
        name=name,
        value=agreed / len(paired),
        numerator=agreed,
        denominator=len(paired),
        detail={"unrated_by_one_or_both": float(len(first) - len(paired))},
    )


def cohens_kappa(
    first: Sequence[str | None], second: Sequence[str | None], *, name: str = "cohens_kappa"
) -> MetricResult:
    """Chance-corrected agreement between two raters.

    Cohen's kappa, chosen because the comparison here is always two raters over a nominal
    scale. It is reported beside raw agreement, never instead of it: kappa is unstable when
    one category dominates, and this data is expected to be dominated by ``unknown``.
    """
    if len(first) != len(second):
        raise ValueError("kappa needs two equal-length sequences of ratings.")
    paired = [(a, b) for a, b in zip(first, second, strict=True) if a is not None and b is not None]
    total = len(paired)
    if total == 0:
        return not_evaluable(name, "no case was rated by both", denominator=0)

    observed = sum(1 for a, b in paired if a == b) / total
    categories = {a for a, _ in paired} | {b for _, b in paired}
    expected = sum(
        (sum(1 for a, _ in paired if a == category) / total)
        * (sum(1 for _, b in paired if b == category) / total)
        for category in categories
    )
    if math.isclose(expected, 1.0):
        return not_evaluable(
            name,
            "both raters used a single category, so chance agreement is total and kappa "
            "is undefined; the raw agreement is the meaningful figure here",
            denominator=total,
        )
    return MetricResult(
        name=name,
        value=(observed - expected) / (1 - expected),
        denominator=total,
        detail={"observed": observed, "expected_by_chance": expected},
    )


def recall_at_k(
    ranked: Sequence[tuple[str, Sequence[str]]],
    gold: dict[str, str],
    k: int,
    *,
    name: str | None = None,
) -> MetricResult:
    """Fraction of cases whose gold target appears in the top ``k``.

    Only cases with a gold target are counted. A case where no defensible target exists is
    not a retrieval failure, and including it would penalise the system for the reference
    model's coverage.
    """
    metric_name = name or f"recall_at_{k}"
    gradable = [(case, candidates) for case, candidates in ranked if gold.get(case)]
    if not gradable:
        return not_evaluable(
            metric_name, "no case in this set has a gold reference target", denominator=0
        )
    hits = sum(1 for case, candidates in gradable if gold[case] in list(candidates)[:k])
    return MetricResult(
        name=metric_name,
        value=hits / len(gradable),
        numerator=hits,
        denominator=len(gradable),
        detail={"cases_without_a_gold_target": float(len(ranked) - len(gradable))},
    )


def mean_reciprocal_rank(
    ranked: Sequence[tuple[str, Sequence[str]]],
    gold: dict[str, str],
    *,
    name: str = "mrr",
) -> MetricResult:
    """Mean of 1/rank of the gold target, counting a miss as 0.

    A case whose gold target is absent from the returned list contributes 0 rather than being
    dropped; that is the standard definition and it is stated here because dropping misses
    would silently inflate the figure.
    """
    gradable = [(case, list(candidates)) for case, candidates in ranked if gold.get(case)]
    if not gradable:
        return not_evaluable(name, "no case in this set has a gold reference target", denominator=0)
    total = 0.0
    found = 0
    for case, candidates in gradable:
        if gold[case] in candidates:
            total += 1.0 / (candidates.index(gold[case]) + 1)
            found += 1
    return MetricResult(
        name=name,
        value=total / len(gradable),
        denominator=len(gradable),
        detail={"cases_where_gold_was_retrieved": float(found)},
    )


def risk_coverage(
    predictions: Sequence[Prediction], *, name: str = "risk_coverage"
) -> tuple[MetricResult, ...]:
    """Error rate as a function of how much the system chose to answer.

    Computed by sorting the answered cases by confidence and walking down. Cases without a
    confidence cannot be placed on the curve; they are reported rather than assigned one.
    """
    gradable = [p for p in _gradable(predictions) if p.predicted is not None]
    scored = [p for p in gradable if p.confidence is not None]
    if not scored:
        return (
            not_evaluable(
                name,
                "no answered case carries a confidence, so coverage cannot be varied",
                denominator=len(gradable),
            ),
        )

    ordered = sorted(scored, key=lambda p: p.confidence or 0.0, reverse=True)
    results: list[MetricResult] = []
    errors = 0
    for index, prediction in enumerate(ordered, start=1):
        if prediction.predicted != prediction.gold:
            errors += 1
        if index % max(1, len(ordered) // 10) == 0 or index == len(ordered):
            results.append(
                MetricResult(
                    name=f"{name}@coverage_{index / len(ordered):.2f}",
                    value=errors / index,
                    numerator=errors,
                    denominator=index,
                    detail={
                        "coverage": index / len(gradable),
                        "confidence_threshold": prediction.confidence or 0.0,
                        "answered_without_confidence": float(len(gradable) - len(scored)),
                    },
                )
            )
    return tuple(results)
