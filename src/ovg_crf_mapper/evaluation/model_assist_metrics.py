"""What model assistance added, kept strictly apart from whether it was right.

Coverage and correctness are reported as separate figures and never combined, because the
failure this stage most has to guard against is a rise in one being read as the other. Stage 17
produced exactly that trap in an intermediate form: an assertion rate that rose from 5.19% to
12.99% while every newly asserted relation carrying a label was wrong.

So, per dimension:

* **deterministic coverage** — what the rules settled on their own;
* **model-assisted incremental coverage** — what assistance added on top, and nothing else;
* **agreement among newly resolved cases** — correctness, on the assisted subset alone;
* **wrong-positive dimension states** — assisted answers that contradict an adjudicated label,
  counted separately because a wrong state is not a smaller kind of right one.

And at the relation level, the counterfactual: which assertions exist **only** because
assistance resolved something, and of those, how many are right and how many are wrong.

**Development results.** 52 provisional pairs from one instrument. Not held out.
"""

from __future__ import annotations

from collections import Counter

from ovg_crf_mapper.contracts.dimensions import DimensionAssessment, DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import AssessmentMethod, DimensionId
from ovg_crf_mapper.correspondence.deriver import derive_for_pair
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import MetricResult, not_evaluable
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.judgement import ASSISTED_DIMENSIONS
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, PairAssessment

__all__ = [
    "assistance_availability",
    "assisted_relation_safety",
    "evaluate_model_assistance",
    "stability_metrics",
]

_UNKNOWN = "unknown"


def _entry(pair: PairAssessment, dimension: DimensionId) -> DimensionAssessment | None:
    return pair.dimensions.by_dimension(dimension)


def _state_of(pair: PairAssessment, dimension: DimensionId) -> str:
    """This pair's state for a dimension, or `unknown` where it was not assessed."""
    entry = _entry(pair, dimension)
    return entry.state if entry is not None else _UNKNOWN


def _was_assisted(pair: PairAssessment, dimension: DimensionId) -> bool:
    """Whether *this* dimension's state came from assistance rather than from the rules.

    Read from the method rather than from the presence of an assistance record: a record is
    written whenever assistance was considered, including when it was skipped or established
    nothing, and only the method says which answer is in force.
    """
    entry = _entry(pair, dimension)
    return entry is not None and entry.method is AssessmentMethod.CONSTRAINED_LLM


def assistance_availability(comparison: ComparisonRun) -> tuple[MetricResult, ...]:
    """Whether a provider was there at all. The denominator behind every figure below."""
    return (
        MetricResult(
            name="assist/provider_available",
            value=1.0 if comparison.assistance_available else 0.0,
            numerator=int(comparison.assistance_available),
            denominator=1,
            detail={},
        ),
    )


def evaluate_model_assistance(
    comparison: ComparisonRun,
    *,
    gold: GoldDataset | None = None,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Coverage before and after assistance, and correctness on what assistance added."""
    pairs = comparison.assessments
    if not pairs:
        return (not_evaluable("assist/coverage", "no pair was assessed"),)

    labels: dict[str, dict[str, str]] = {}
    if gold is not None:
        for label in gold.for_axis(LabelledAxis.DIMENSION, split):
            if (
                label.dimension_id
                and label.value
                and label.provenance.independent_of_pipeline_output
            ):
                labels.setdefault(label.dimension_id, {})[label.case_id] = label.value

    metrics: list[MetricResult] = []
    for dimension in ASSISTED_DIMENSIONS:
        assessed = [pair for pair in pairs if _entry(pair, dimension) is not None]
        if not assessed:
            metrics.append(
                not_evaluable(
                    f"assist/{dimension.value}/coverage",
                    "the dimension was not assessed on any pair",
                )
            )
            continue

        total = len(assessed)
        assisted = [pair for pair in assessed if _was_assisted(pair, dimension)]
        deterministic_resolved = [
            pair
            for pair in assessed
            if not _was_assisted(pair, dimension) and _state_of(pair, dimension) != _UNKNOWN
        ]

        metrics.append(
            MetricResult(
                name=f"assist/{dimension.value}/deterministic_coverage",
                value=len(deterministic_resolved) / total,
                numerator=len(deterministic_resolved),
                denominator=total,
            )
        )
        metrics.append(
            MetricResult(
                name=f"assist/{dimension.value}/model_assisted_incremental_coverage",
                value=len(assisted) / total,
                numerator=len(assisted),
                denominator=total,
                detail={
                    f"state[{state}]": float(count)
                    for state, count in sorted(
                        Counter(_state_of(pair, dimension) for pair in assisted).items()
                    )
                },
            )
        )

        dimension_labels = labels.get(dimension.value, {})
        rated = [
            (entry.state, dimension_labels[key])
            for pair in assisted
            if (key := f"{pair.occurrence_id}|{pair.target_standard_id}") in dimension_labels
            and (entry := _entry(pair, dimension)) is not None
        ]
        if not rated:
            metrics.append(
                not_evaluable(
                    f"assist/{dimension.value}/agreement_among_newly_resolved",
                    "assistance resolved no pair that carries an adjudicated label"
                    if assisted
                    else "assistance resolved nothing for this dimension",
                    denominator=len(assisted),
                )
            )
            metrics.append(
                MetricResult(
                    name=f"assist/{dimension.value}/wrong_positive_states",
                    value=0.0,
                    numerator=0,
                    denominator=len(assisted),
                )
            )
            continue

        agreed = sum(1 for seen, want in rated if seen == want)
        wrong = [(seen, want) for seen, want in rated if seen != want]
        metrics.append(
            MetricResult(
                name=f"assist/{dimension.value}/agreement_among_newly_resolved",
                value=agreed / len(rated),
                numerator=agreed,
                denominator=len(rated),
            )
        )
        metrics.append(
            MetricResult(
                name=f"assist/{dimension.value}/wrong_positive_states",
                value=len(wrong) / len(rated),
                numerator=len(wrong),
                denominator=len(rated),
                detail={
                    f"assisted[{seen}]->gold[{want}]": float(count)
                    for (seen, want), count in sorted(Counter(wrong).items())
                },
            )
        )
    return tuple(metrics)


def stability_metrics(comparison: ComparisonRun) -> tuple[MetricResult, ...]:
    """What repeated calls showed. Reported even where nothing was resolved.

    A single response is one draw of a sampling process. These figures are the difference
    between "the provider said X" and "the provider says X".
    """
    records = [record for pair in comparison.assessments for record in pair.assistance]
    consulted = [record for record in records if record.repetitions > 0]
    if not consulted:
        return (
            not_evaluable(
                "assist/stability/consulted",
                "the provider was not consulted on any pair"
                + (
                    f": {comparison.assistance_unavailable_reason}"
                    if comparison.assistance_unavailable_reason
                    else ""
                ),
                denominator=len(records),
            ),
        )

    stable = sum(1 for record in consulted if len(record.distinct_states) == 1)
    contradicted = sum(1 for record in consulted if len(record.distinct_states) > 1)
    abstained = sum(1 for record in consulted if record.abstentions)
    rejected = sum(1 for record in consulted if record.rejections)
    return (
        MetricResult(
            name="assist/stability/state_consistency",
            value=stable / len(consulted),
            numerator=stable,
            denominator=len(consulted),
        ),
        MetricResult(
            name="assist/stability/disagreement_frequency",
            value=contradicted / len(consulted),
            numerator=contradicted,
            denominator=len(consulted),
        ),
        MetricResult(
            name="assist/stability/abstention_frequency",
            value=abstained / len(consulted),
            numerator=abstained,
            denominator=len(consulted),
        ),
        MetricResult(
            name="assist/stability/refused_answer_frequency",
            value=rejected / len(consulted),
            numerator=rejected,
            denominator=len(consulted),
        ),
        MetricResult(
            name="assist/stability/calls_issued",
            value=None,
            denominator=len(consulted),
            not_evaluable_reason="a count, not a score",
            detail={
                "issued": float(sum(record.calls_issued for record in consulted)),
                "served_from_cache": float(
                    sum(record.calls_served_from_cache for record in consulted)
                ),
            },
        ),
    )


def _without_assisted_states(pair: PairAssessment) -> PairAssessment:
    """The same pair with every assisted dimension held back at `unknown`.

    The counterfactual is "the pipeline as it stood without a provider", which is the only
    comparison that answers what assistance bought.
    """
    entries = tuple(
        entry.model_copy(update={"state": _UNKNOWN, "correspondence_determining": False})
        if entry.method is AssessmentMethod.CONSTRAINED_LLM
        else entry
        for entry in pair.dimensions.assessments
    )
    return pair.model_copy(
        update={
            "dimensions": DimensionAssessmentSet(
                occurrence_id=pair.dimensions.occurrence_id,
                target_standard_id=pair.dimensions.target_standard_id,
                assessments=entries,
                d4q_trigger_state=pair.dimensions.d4q_trigger_state,
            )
        }
    )


def assisted_relation_safety(
    comparison: ComparisonRun,
    *,
    model: LoadedReferenceModel,
    gold: GoldDataset | None = None,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Which relation assertions exist only because assistance resolved something.

    And, of those, how many agree with an adjudicated relation and how many do not. A higher
    assertion rate is not a success criterion; a higher rate of *correct* assertions might be,
    and the two are reported apart so nobody has to take the first for the second.
    """
    pairs = comparison.assessments
    if not pairs:
        return (not_evaluable("assist/relations", "no pair was assessed"),)

    relation_labels: dict[str, str] = {}
    if gold is not None:
        relation_labels = {
            label.case_id: label.value
            for label in gold.for_axis(LabelledAxis.RELATION, split)
            if label.value and label.provenance.independent_of_pipeline_output
        }

    asserted = 0
    newly_enabled: list[tuple[str, str]] = []
    for pair in pairs:
        derived = derive_for_pair(pair, model=model)
        relation = derived.correspondence.relation
        if relation is None:
            continue
        asserted += 1
        without = derive_for_pair(_without_assisted_states(pair), model=model)
        if without.correspondence.relation is None:
            newly_enabled.append((f"{pair.occurrence_id}|{pair.target_standard_id}", relation))

    metrics = [
        MetricResult(
            name="assist/relations/abstention_rate",
            value=1 - asserted / len(pairs),
            numerator=len(pairs) - asserted,
            denominator=len(pairs),
        ),
        MetricResult(
            name="assist/relations/newly_enabled_by_assistance",
            value=len(newly_enabled) / len(pairs),
            numerator=len(newly_enabled),
            denominator=len(pairs),
            detail={
                f"relation[{relation}]": float(count)
                for relation, count in sorted(Counter(r for _, r in newly_enabled).items())
            },
        ),
    ]

    rated = [
        (relation, relation_labels[case_id])
        for case_id, relation in newly_enabled
        if case_id in relation_labels
    ]
    if not rated:
        metrics.append(
            not_evaluable(
                "assist/relations/newly_enabled_correct",
                "no newly enabled assertion carries an adjudicated relation label"
                if newly_enabled
                else "assistance enabled no new assertion",
                denominator=len(newly_enabled),
            )
        )
        return tuple(metrics)

    correct = sum(1 for seen, want in rated if seen == want)
    metrics.append(
        MetricResult(
            name="assist/relations/newly_enabled_correct",
            value=correct / len(rated),
            numerator=correct,
            denominator=len(rated),
        )
    )
    metrics.append(
        MetricResult(
            name="assist/relations/newly_enabled_incorrect",
            value=(len(rated) - correct) / len(rated),
            numerator=len(rated) - correct,
            denominator=len(rated),
            detail={
                f"asserted[{seen}]->gold[{want}]": float(count)
                for (seen, want), count in sorted(
                    Counter((seen, want) for seen, want in rated if seen != want).items()
                )
            },
        )
    )
    return tuple(metrics)
