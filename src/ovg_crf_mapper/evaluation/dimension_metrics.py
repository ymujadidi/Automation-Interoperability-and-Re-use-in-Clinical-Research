"""Per-dimension agreement against an independent gold reference.

Two things are enforced here rather than left to the reader's care.

First, agreement is reported **per dimension**. D1 and D5 are answerable from CRF metadata;
D2, D4q, D6 and D7 largely are not (DL-032). A mean across dimensions would average a
measurable thing with an unmeasurable one and produce a number that describes neither.

Second, a gold label counts only if its adjudicator did not see the pipeline's proposal. An
adjudicator shown the answer first is measuring their own agreement with an anchor. Labels
without `independent_of_pipeline_output` are excluded from agreement and reported as their own
count, so the exclusion is visible rather than silent.
"""

from __future__ import annotations

from collections.abc import Sequence

from ovg_crf_mapper.contracts.enums import DimensionId, EvidenceSource
from ovg_crf_mapper.evaluation.datasets import GoldDataset, GoldLabel, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import (
    MetricResult,
    cohens_kappa,
    not_evaluable,
    observed_agreement,
)
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun

__all__ = ["dimension_ids", "evaluate_dimensions", "state_distribution"]

_UNKNOWN = "unknown"


def _pair_key(occurrence_id: str, target: str) -> str:
    """The key a pair-level label is filed under: ``{occurrence_id}|{standard_id}``.

    A pair label's ``case_id`` *is* this key already. Re-joining its ``target_standard_id``
    onto it produces ``occurrence|target|target``, which matches nothing — the whole
    dimension agreement then silently reports "no case was rated by both" over a full gold
    set. That is what happened the first time real gold data was loaded.
    """
    return f"{occurrence_id}|{target}"


def _independent(labels: Sequence[GoldLabel]) -> list[GoldLabel]:
    return [label for label in labels if label.provenance.independent_of_pipeline_output]


def state_distribution(comparison: ComparisonRun) -> tuple[MetricResult, ...]:
    """How often each dimension resolved, and how often it stayed unknown.

    Computed without gold, because it is a property of the run. It is the figure that makes
    DL-032 checkable: if six of eight dimensions cannot be resolved from CRF metadata, that
    should be visible here as a near-total unknown rate for those six.
    """
    per_dimension: dict[str, list[str]] = {}
    for assessment in comparison.assessments:
        for entry in assessment.dimensions.assessments:
            per_dimension.setdefault(entry.dimension.value, []).append(entry.state)

    metrics: list[MetricResult] = []
    for dimension, states in sorted(per_dimension.items()):
        unknown = sum(1 for state in states if state == _UNKNOWN)
        metrics.append(
            MetricResult(
                name=f"dimensions/{dimension}/unknown_rate",
                value=unknown / len(states),
                numerator=unknown,
                denominator=len(states),
                detail={
                    f"state[{state}]": float(states.count(state)) for state in sorted(set(states))
                },
            )
        )
    if not metrics:
        return (not_evaluable("dimensions/unknown_rate", "no pair was assessed"),)
    return tuple(metrics)


def evaluate_dimensions(
    comparison: ComparisonRun,
    gold: GoldDataset,
    *,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Raw agreement and Cohen's kappa per dimension, plus the state distribution."""
    metrics: list[MetricResult] = list(state_distribution(comparison))

    labels = gold.for_axis(LabelledAxis.DIMENSION, split)
    if not labels:
        metrics.append(
            not_evaluable(
                "dimensions/agreement",
                "no independent adjudicated dimension labels are available",
            )
        )
        return tuple(metrics)

    independent = _independent(labels)
    metrics.append(
        MetricResult(
            name="dimensions/labels_independent_of_pipeline_output",
            value=len(independent) / len(labels),
            numerator=len(independent),
            denominator=len(labels),
        )
    )
    if not independent:
        metrics.append(
            not_evaluable(
                "dimensions/agreement",
                "every dimension label was adjudicated with the pipeline's proposal in "
                "view, so agreement would measure anchoring rather than correctness",
                denominator=len(labels),
            )
        )
        return tuple(metrics)

    predicted = _predicted_states(comparison)
    by_dimension: dict[str, list[GoldLabel]] = {}
    for label in independent:
        if label.dimension_id:
            by_dimension.setdefault(label.dimension_id, []).append(label)

    for dimension, dimension_labels in sorted(by_dimension.items()):
        gold_states: list[str | None] = []
        pipeline_states: list[str | None] = []
        for label in dimension_labels:
            gold_states.append(label.value)
            pipeline_states.append(predicted.get((label.case_id, dimension)))

        metrics.append(
            observed_agreement(
                gold_states, pipeline_states, name=f"dimensions/{dimension}/observed_agreement"
            )
        )
        metrics.append(
            cohens_kappa(gold_states, pipeline_states, name=f"dimensions/{dimension}/kappa")
        )
        metrics.extend(_by_evidence_condition(comparison, dimension_labels, dimension))

    return tuple(metrics)


def _predicted_states(comparison: ComparisonRun) -> dict[tuple[str, str], str]:
    """(pair key, dimension) -> the state the pipeline assessed."""
    states: dict[tuple[str, str], str] = {}
    for assessment in comparison.assessments:
        key = _pair_key(assessment.occurrence_id, assessment.target_standard_id)
        for entry in assessment.dimensions.assessments:
            states[(key, entry.dimension.value)] = entry.state
    return states


def _by_evidence_condition(
    comparison: ComparisonRun, labels: Sequence[GoldLabel], dimension: str
) -> tuple[MetricResult, ...]:
    """Agreement split by what evidence the pipeline had.

    The plan asks for results by evidence condition, and it matters: agreement on pairs where
    the source carried a response domain is a different claim from agreement on pairs where
    it carried only a label.
    """
    sources = _evidence_sources(comparison, dimension)
    grouped: dict[str, tuple[list[str | None], list[str | None]]] = {}
    predicted = _predicted_states(comparison)

    for label in labels:
        condition = sources.get((label.case_id, dimension), EvidenceSource.NOT_REPRESENTED.value)
        gold_states, pipeline_states = grouped.setdefault(condition, ([], []))
        gold_states.append(label.value)
        pipeline_states.append(predicted.get((label.case_id, dimension)))

    return tuple(
        observed_agreement(
            gold_states,
            pipeline_states,
            name=f"dimensions/{dimension}/agreement[evidence={condition}]",
        )
        for condition, (gold_states, pipeline_states) in sorted(grouped.items())
    )


def _evidence_sources(comparison: ComparisonRun, dimension: str) -> dict[tuple[str, str], str]:
    sources: dict[tuple[str, str], str] = {}
    for assessment in comparison.assessments:
        key = _pair_key(assessment.occurrence_id, assessment.target_standard_id)
        for entry in assessment.dimensions.assessments:
            if entry.dimension.value == dimension:
                sources[(key, dimension)] = entry.evidence_source.value
    return sources


def dimension_ids() -> tuple[str, ...]:
    """Every dimension the pipeline assesses, for report headings."""
    return tuple(dimension.value for dimension in DimensionId)
