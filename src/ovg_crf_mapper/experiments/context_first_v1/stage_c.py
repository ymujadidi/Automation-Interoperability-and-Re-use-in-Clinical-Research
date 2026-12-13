"""Stage C evaluation: retrieval, coverage/routing and classification, kept apart (DL-096).

Three questions are answered here and **never** mixed into one number:

**Retrieval** — on the 82 development occurrences where a human selected a concrete reference
item, how highly is that item ranked? Reported as Recall@k, MRR and the rank distribution.

**Coverage / routing** — on all 140, does the pipeline route an occurrence to the right kind of
outcome: a reference item, a potential reference-model gap, or out of scope? A confusion matrix
and per-class F1.

**Contextual classification** — how does the deterministic classifier compare with the human
development gold, per axis? A null human label is *not* a class: it records that the axis was
unavailable, and scoring it as a wrong answer would turn an honest abstention into an error.

Nothing here reads a held-out label, and no result licenses a held-out claim.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Sequence

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.experiments.context_first_v1.retrieval import (
    STAGE_C_VERSION,
    RetrievalResult,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import TERMINOLOGY_VERSION

__all__ = [
    "AxisClassificationScore",
    "CoverageScore",
    "PairedDifference",
    "RetrievalScore",
    "paired_difference",
    "score_axis_classification",
    "score_coverage",
    "score_retrieval",
]

#: The routing classes, in the order every table reports them.
ROUTING_CLASSES = ("reference_item", "potential_reference_model_gap", "out_of_scope")


class RetrievalScore(Contract):
    """Retrieval performance for one arm over one population."""

    arm: str
    population: str
    cases: int = Field(ge=0)
    recall_at_1: float = 0.0
    recall_at_5: float = 0.0
    recall_at_10: float = 0.0
    mrr: float = 0.0
    median_target_rank: float | None = Field(
        default=None,
        description="Median over cases where the target was found. None if it never was.",
    )
    target_rank_distribution: tuple[tuple[str, int], ...] = ()
    not_retrieved: int = 0
    stage_c_version: str = STAGE_C_VERSION
    terminology_version: str = TERMINOLOGY_VERSION


class PairedDifference(Contract):
    """One arm minus another, paired case by case.

    Paired because the arms see the same occurrences: an unpaired difference of two means would
    fold the sample's own variation into the contrast being reported.
    """

    contrast: str
    metric: str
    baseline: float
    comparison: float
    difference: float
    cases: int = Field(ge=0)
    improved: int = 0
    worsened: int = 0
    unchanged: int = 0


class CoverageScore(Contract):
    """Routing performance over the full population."""

    population: str
    cases: int = Field(ge=0)
    accuracy: float = 0.0
    macro_f1: float = 0.0
    per_class: tuple[tuple[str, float, float, float, int], ...] = Field(
        default=(), description="(class, precision, recall, f1, support)."
    )
    confusion: tuple[tuple[str, str, int], ...] = Field(
        default=(), description="(expected, predicted, count)."
    )
    abstention_rate: float = 0.0


class AxisClassificationScore(Contract):
    """The automated classifier against the human development gold, on one axis.

    Scored only where the human assigned a label. A human null records that the axis was
    unavailable -- a vocabulary gap, insufficient evidence, an unresolved ambiguity -- and
    counting it as a class the machine got wrong would invent a ground truth nobody supplied.
    """

    axis: str
    human_assigned: int = Field(ge=0)
    human_null: int = Field(ge=0)
    machine_assigned_where_human_assigned: int = 0
    correct: int = 0
    accuracy_on_assigned: float = Field(
        default=0.0, description="Correct / human-assigned-and-machine-assigned."
    )
    coverage_on_assigned: float = Field(
        default=0.0, description="Machine assigned / human assigned."
    )
    machine_assigned_where_human_null: int = Field(
        default=0,
        description=(
            "The machine named a label where the human recorded none. Reported, not scored: "
            "without a human label there is nothing to be right or wrong against."
        ),
    )
    human_null_by_basis: tuple[tuple[str, int], ...] = ()


def _rank_bucket(rank: int | None) -> str:
    if rank is None:
        return "not_retrieved"
    if rank == 1:
        return "1"
    if rank <= 5:
        return "2-5"
    if rank <= 10:
        return "6-10"
    return ">10"


def score_retrieval(
    results: Sequence[RetrievalResult], *, arm: str, population: str
) -> RetrievalScore:
    """Recall@k, MRR and the rank distribution for one arm."""
    scored = [result for result in results if result.target_reference_item_id]
    total = len(scored)
    if total == 0:
        return RetrievalScore(arm=arm, population=population, cases=0)

    found = [result.target_rank for result in scored if result.target_rank is not None]
    distribution = Counter(_rank_bucket(result.target_rank) for result in scored)
    order = ["1", "2-5", "6-10", ">10", "not_retrieved"]

    return RetrievalScore(
        arm=arm,
        population=population,
        cases=total,
        recall_at_1=sum(result.hit_at(1) for result in scored) / total,
        recall_at_5=sum(result.hit_at(5) for result in scored) / total,
        recall_at_10=sum(result.hit_at(10) for result in scored) / total,
        mrr=sum(result.reciprocal_rank for result in scored) / total,
        median_target_rank=statistics.median(found) if found else None,
        target_rank_distribution=tuple(
            (bucket, distribution[bucket]) for bucket in order if distribution[bucket]
        ),
        not_retrieved=distribution["not_retrieved"],
    )


def paired_difference(
    baseline: Sequence[RetrievalResult],
    comparison: Sequence[RetrievalResult],
    *,
    contrast: str,
    metric: str = "reciprocal_rank",
) -> PairedDifference:
    """One arm minus another, matched on occurrence.

    Only occurrences present in both arms with a target are counted, so the contrast is over the
    same cases on both sides and cannot be moved by a differing denominator.
    """
    by_id = {result.occurrence_id: result for result in baseline if result.target_reference_item_id}
    pairs: list[tuple[float, float]] = []
    for result in comparison:
        other = by_id.get(result.occurrence_id)
        if other is None or not result.target_reference_item_id:
            continue
        pairs.append((_metric_of(other, metric), _metric_of(result, metric)))

    if not pairs:
        return PairedDifference(
            contrast=contrast, metric=metric, baseline=0.0, comparison=0.0, difference=0.0, cases=0
        )

    base = sum(before for before, _ in pairs) / len(pairs)
    after = sum(value for _, value in pairs) / len(pairs)
    return PairedDifference(
        contrast=contrast,
        metric=metric,
        baseline=base,
        comparison=after,
        difference=after - base,
        cases=len(pairs),
        improved=sum(1 for before, value in pairs if value > before),
        worsened=sum(1 for before, value in pairs if value < before),
        unchanged=sum(1 for before, value in pairs if value == before),
    )


def _metric_of(result: RetrievalResult, metric: str) -> float:
    if metric == "reciprocal_rank":
        return result.reciprocal_rank
    if metric == "recall_at_1":
        return float(result.hit_at(1))
    if metric == "recall_at_5":
        return float(result.hit_at(5))
    if metric == "recall_at_10":
        return float(result.hit_at(10))
    raise ValueError(f"unknown paired metric {metric!r}")


def score_coverage(
    expected: Sequence[str], predicted: Sequence[str], *, population: str
) -> CoverageScore:
    """Routing accuracy, macro F1 and the confusion matrix over the full population."""
    if len(expected) != len(predicted):
        raise ValueError("coverage scoring needs one prediction per case")
    total = len(expected)
    if total == 0:
        return CoverageScore(population=population, cases=0)

    confusion: Counter[tuple[str, str]] = Counter(zip(expected, predicted, strict=True))
    correct = sum(count for (want, got), count in confusion.items() if want == got)

    per_class: list[tuple[str, float, float, float, int]] = []
    f1s: list[float] = []
    for name in ROUTING_CLASSES:
        true_positive = confusion[(name, name)]
        predicted_positive = sum(count for (want, got), count in confusion.items() if got == name)
        actual_positive = sum(count for (want, got), count in confusion.items() if want == name)
        precision = true_positive / predicted_positive if predicted_positive else 0.0
        recall = true_positive / actual_positive if actual_positive else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
        per_class.append((name, precision, recall, f1, actual_positive))
        f1s.append(f1)

    abstentions = sum(1 for value in predicted if value not in ROUTING_CLASSES)

    return CoverageScore(
        population=population,
        cases=total,
        accuracy=correct / total,
        macro_f1=sum(f1s) / len(f1s) if f1s else 0.0,
        per_class=tuple(per_class),
        confusion=tuple((want, got, count) for (want, got), count in sorted(confusion.items())),
        abstention_rate=abstentions / total,
    )


def score_axis_classification(
    axis: str,
    human_labels: Sequence[str | None],
    human_bases: Sequence[str],
    machine_labels: Sequence[str | None],
) -> AxisClassificationScore:
    """The classifier against the human gold on one axis, scoring only assigned labels."""
    if not (len(human_labels) == len(human_bases) == len(machine_labels)):
        raise ValueError("axis scoring needs one machine label per human label")

    assigned = [
        (human, machine)
        for human, machine in zip(human_labels, machine_labels, strict=True)
        if human
    ]
    both = [(human, machine) for human, machine in assigned if machine]
    correct = sum(1 for human, machine in both if human.casefold() == machine.casefold())
    null_bases = Counter(
        basis for human, basis in zip(human_labels, human_bases, strict=True) if not human
    )
    machine_on_null = sum(
        1
        for human, machine in zip(human_labels, machine_labels, strict=True)
        if not human and machine
    )

    return AxisClassificationScore(
        axis=axis,
        human_assigned=len(assigned),
        human_null=len(human_labels) - len(assigned),
        machine_assigned_where_human_assigned=len(both),
        correct=correct,
        accuracy_on_assigned=correct / len(both) if both else 0.0,
        coverage_on_assigned=len(both) / len(assigned) if assigned else 0.0,
        machine_assigned_where_human_null=machine_on_null,
        human_null_by_basis=tuple(sorted(null_bases.items())),
    )
