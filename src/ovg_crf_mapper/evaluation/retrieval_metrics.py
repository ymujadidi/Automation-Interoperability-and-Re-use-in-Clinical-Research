"""Retrieval metrics, computed only where a defensible target exists.

The denominator is the point of this module. A component the reference model genuinely does
not cover has no gold target, and counting it as a retrieval miss would charge the retriever
for the model's coverage. Those cases are excluded from recall and MRR and reported as their
own count.

The ablations answer "which signal did the work", and they are computed by re-ranking the
candidates the pipeline already returned under one signal at a time. That is an ablation of
*ranking*, not of *candidate generation*: a signal that would have surfaced an item no other
signal retrieved cannot be credited here, and the reports say so.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from ovg_crf_mapper.contracts.retrieval import CandidateReference, CandidateRetrievalResult
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import (
    MetricResult,
    mean_reciprocal_rank,
    not_evaluable,
    recall_at_k,
)
from ovg_crf_mapper.retrieval.service import RetrievalRun

__all__ = ["RANKING_SIGNALS", "evaluate_retrieval", "signal_ablation"]

#: The per-candidate scores a ranking can be rebuilt from. A candidate whose score for a
#: signal is None is unscored by it, which is not the same as scoring zero (Stage 7), so it
#: sinks to the bottom of that signal's ranking rather than being treated as a bad match.
RANKING_SIGNALS: dict[str, Callable[[CandidateReference], float | None]] = {
    "exact": lambda c: c.exact_match_score,
    "lexical": lambda c: c.lexical_score,
    "dense": lambda c: c.dense_score,
    "reranker": lambda c: c.reranker_score,
    "classification_compatibility": lambda c: c.classification_compatibility,
    "datatype_compatibility": lambda c: c.datatype_compatibility,
    "value_domain_compatibility": lambda c: c.value_domain_compatibility,
}


def _ranked(results: Sequence[CandidateRetrievalResult]) -> list[tuple[str, tuple[str, ...]]]:
    """Each occurrence's candidates in the order the pipeline ranked them."""
    return [
        (
            result.occurrence_id,
            tuple(c.standard_id for c in sorted(result.candidates, key=lambda c: c.rank)),
        )
        for result in results
    ]


def _reranked(
    results: Sequence[CandidateRetrievalResult], score: Callable[[CandidateReference], float | None]
) -> list[tuple[str, tuple[str, ...]]]:
    """Re-order each occurrence's candidates by one signal, keeping unscored ones last."""
    ranked: list[tuple[str, tuple[str, ...]]] = []
    for result in results:
        scored = [(c, score(c)) for c in result.candidates]
        ordered = sorted(
            scored,
            key=lambda pair: (pair[1] is None, -(pair[1] or 0.0), pair[0].rank),
        )
        ranked.append((result.occurrence_id, tuple(c.standard_id for c, _ in ordered)))
    return ranked


def evaluate_retrieval(
    retrieval: RetrievalRun,
    gold: GoldDataset,
    *,
    split: Split | None = None,
    ks: Sequence[int] = (1, 5, 10),
) -> tuple[MetricResult, ...]:
    """Recall@k and MRR over the cases that have a gold reference target."""
    targets = {
        case: value
        for case, value in gold.as_lookup(LabelledAxis.REFERENCE_TARGET, split).items()
        if value
    }
    ranked = _ranked(retrieval.results)

    metrics: list[MetricResult] = [_coverage_of_gold(retrieval, targets)]

    if not targets:
        metrics.append(
            not_evaluable(
                "retrieval/recall_at_1",
                "no adjudicated reference targets are available, so retrieval cannot be "
                "scored; a component with no defensible target is not a retrieval miss",
                denominator=len(ranked),
            )
        )
        return tuple(metrics)

    for k in ks:
        metrics.append(recall_at_k(ranked, targets, k, name=f"retrieval/recall_at_{k}"))
    metrics.append(mean_reciprocal_rank(ranked, targets, name="retrieval/mrr"))
    metrics.extend(signal_ablation(retrieval, targets))
    return tuple(metrics)


def _coverage_of_gold(retrieval: RetrievalRun, targets: dict[str, str]) -> MetricResult:
    """How many scorable cases the evaluation actually has, out of everything retrieved."""
    total = len(retrieval.results)
    if total == 0:
        return not_evaluable("retrieval/scorable_cases", "retrieval produced no results")
    scorable = sum(1 for result in retrieval.results if targets.get(result.occurrence_id))
    return MetricResult(
        name="retrieval/scorable_cases",
        value=scorable / total,
        numerator=scorable,
        denominator=total,
        detail={"cases_without_a_gold_target": float(total - scorable)},
    )


def signal_ablation(
    retrieval: RetrievalRun, targets: dict[str, str], *, k: int = 5
) -> tuple[MetricResult, ...]:
    """Recall@k under each signal alone, against the pipeline's own hybrid ranking.

    A signal that contributed nothing to any candidate is reported as not evaluable rather
    than as scoring zero: an unavailable dense retriever and a useless one are different
    findings, and Stage 7 already keeps them apart.
    """
    if not targets:
        return (
            not_evaluable(
                f"retrieval/ablation/recall_at_{k}",
                "no adjudicated reference targets are available",
            ),
        )

    results: list[MetricResult] = [
        recall_at_k(_ranked(retrieval.results), targets, k, name=f"retrieval/ablation/hybrid@{k}")
    ]
    for name, score in RANKING_SIGNALS.items():
        contributed = any(
            score(candidate) is not None
            for result in retrieval.results
            for candidate in result.candidates
        )
        if not contributed:
            results.append(
                not_evaluable(
                    f"retrieval/ablation/{name}@{k}",
                    f"the {name} signal scored no candidate in this run"
                    + (
                        f" ({'; '.join(retrieval.unavailable_signals)})"
                        if retrieval.unavailable_signals
                        else ""
                    ),
                )
            )
            continue
        results.append(
            recall_at_k(
                _reranked(retrieval.results, score),
                targets,
                k,
                name=f"retrieval/ablation/{name}@{k}",
            )
        )
    return tuple(results)
