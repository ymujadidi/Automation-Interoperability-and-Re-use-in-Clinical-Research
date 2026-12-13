"""Classification metrics, per axis.

Role, domain, and intent are scored separately and never averaged into one number. They are
different questions with different class distributions, and a macro-F1 over all three would be
dominated by whichever axis happens to have the most classes.

Abstention is reported for every axis whether or not gold exists, because the abstention rate
is a property of the run rather than of the evaluation, and it is the figure that makes an
accuracy on the answered subset interpretable.
"""

from __future__ import annotations

from ovg_crf_mapper.classification.service import ClassificationRun
from ovg_crf_mapper.contracts.classification import AxisClassification, ClassificationResult
from ovg_crf_mapper.contracts.enums import ClassificationAxis
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import (
    MetricResult,
    Prediction,
    accuracy,
    macro_f1,
    not_evaluable,
    per_class_scores,
    risk_coverage,
)

__all__ = ["AXIS_TO_LABEL", "evaluate_classification"]

#: Which gold axis holds the answers for which classification axis.
AXIS_TO_LABEL: dict[ClassificationAxis, LabelledAxis] = {
    ClassificationAxis.ROLE: LabelledAxis.ROLE,
    ClassificationAxis.DOMAIN: LabelledAxis.DOMAIN,
    ClassificationAxis.INTENT: LabelledAxis.INTENT,
}


def _axis_of(result: ClassificationResult, axis: ClassificationAxis) -> AxisClassification:
    """The result's entry for one axis. The axis value *is* the field name."""
    entry = getattr(result, axis.value)
    if not isinstance(entry, AxisClassification):  # pragma: no cover - contract guarantees it
        raise TypeError(f"{axis.value} is not an axis classification on {type(result).__name__}")
    return entry


def evaluate_classification(
    classification: ClassificationRun,
    gold: GoldDataset,
    *,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Per-axis macro-F1, per-class precision and recall, abstention, and risk–coverage."""
    metrics: list[MetricResult] = []

    for axis, labelled in AXIS_TO_LABEL.items():
        answers = gold.as_lookup(labelled, split)
        predictions = [
            Prediction(
                case_id=result.occurrence_id,
                gold=answers.get(result.occurrence_id),
                predicted=_axis_of(result, axis).label,
                confidence=_axis_of(result, axis).fused_score or _axis_of(result, axis).rule_score,
            )
            for result in classification.results
        ]

        metrics.append(_abstention_rate(predictions, axis))

        if not answers:
            metrics.append(
                not_evaluable(
                    f"classification/{axis.value}/macro_f1",
                    f"no adjudicated {axis.value} labels are available",
                    denominator=len(predictions),
                )
            )
            continue

        metrics.append(macro_f1(predictions, name=f"classification/{axis.value}/macro_f1"))
        metrics.append(accuracy(predictions, name=f"classification/{axis.value}/accuracy"))
        for label, counts in sorted(per_class_scores(predictions).items()):
            if counts.precision is not None:
                metrics.append(
                    MetricResult(
                        name=f"classification/{axis.value}/precision[{label}]",
                        value=counts.precision,
                        numerator=counts.true_positive,
                        denominator=counts.true_positive + counts.false_positive,
                    )
                )
            if counts.recall is not None:
                metrics.append(
                    MetricResult(
                        name=f"classification/{axis.value}/recall[{label}]",
                        value=counts.recall,
                        numerator=counts.true_positive,
                        denominator=counts.true_positive + counts.false_negative,
                    )
                )
        metrics.extend(risk_coverage(predictions, name=f"classification/{axis.value}/risk"))

    return tuple(metrics)


def _abstention_rate(predictions: list[Prediction], axis: ClassificationAxis) -> MetricResult:
    """How often the axis declined to answer. Reported with or without gold."""
    total = len(predictions)
    if total == 0:
        return not_evaluable(
            f"classification/{axis.value}/abstention_rate", "nothing was classified"
        )
    abstained = sum(1 for p in predictions if p.predicted is None)
    return MetricResult(
        name=f"classification/{axis.value}/abstention_rate",
        value=abstained / total,
        numerator=abstained,
        denominator=total,
    )
