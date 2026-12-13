"""Stage 17: what the structured dimension comparators resolved, and what it cost.

Per dimension: coverage, unknown rate, which rule families fired, where the evidence came
from, agreement where resolved, and the confusion behind that agreement. Then, at the relation
level: what is still blocking, and — the figure that matters most — **which assertions exist
only because a dimension that used to be unknown is now resolved**.

That last one is asked deliberately. An assertion rate that goes up is not by itself a result;
it is a result only if the assertions are right. So every asserted relation is re-derived with
each Stage 17 dimension held back at `unknown`, and any assertion that disappears is named. A
reviewer can then look at exactly those pairs rather than at an aggregate.

**Development results.** The gold is 52 provisional pairs from one instrument, held as
development/regression data. Nothing here is a held-out estimate.
"""

from __future__ import annotations

from collections import Counter

from ovg_crf_mapper.contracts.dimensions import DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import DimensionId
from ovg_crf_mapper.correspondence.deriver import derive_for_pair
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import MetricResult, not_evaluable, observed_agreement
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, PairAssessment

__all__ = [
    "COMPLETED_DIMENSIONS",
    "evaluate_dimension_completion",
    "relation_blocking",
]

#: The dimensions Stage 17 gave structured comparators.
COMPLETED_DIMENSIONS: tuple[DimensionId, ...] = (
    DimensionId.D3,
    DimensionId.D4Q,
    DimensionId.D5,
    DimensionId.D6,
)

_UNKNOWN = "unknown"


def _state(pair: PairAssessment, dimension: DimensionId) -> str | None:
    entry = pair.dimensions.by_dimension(dimension)
    return entry.state if entry is not None else None


def _with_unknown(pair: PairAssessment, dimension: DimensionId) -> PairAssessment:
    """The same pair with one dimension held back at `unknown`.

    ``correspondence_determining`` is cleared alongside the state, because an unknown
    dimension does not determine a relation and leaving the flag set would make the
    counterfactual claim something the pipeline would never produce.
    """
    entries = tuple(
        entry.model_copy(update={"state": _UNKNOWN, "correspondence_determining": False})
        if entry.dimension is dimension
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


def evaluate_dimension_completion(
    comparison: ComparisonRun,
    *,
    gold: GoldDataset | None = None,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Coverage, rules, evidence and agreement, per completed dimension."""
    pairs = comparison.assessments
    if not pairs:
        return (not_evaluable("completion/coverage", "no pair was assessed"),)

    labels_by_dimension: dict[str, dict[str, str]] = {}
    if gold is not None:
        for label in gold.for_axis(LabelledAxis.DIMENSION, split):
            if (
                label.dimension_id
                and label.value
                and label.provenance.independent_of_pipeline_output
            ):
                labels_by_dimension.setdefault(label.dimension_id, {})[label.case_id] = label.value

    metrics: list[MetricResult] = []
    for dimension in COMPLETED_DIMENSIONS:
        assessed = [pair for pair in pairs if _state(pair, dimension) is not None]
        if not assessed:
            metrics.append(
                not_evaluable(
                    f"completion/{dimension.value}/coverage",
                    "the dimension was not assessed on any pair (D4q runs only where D4 is "
                    "incompatible, so an empty set here is a fact about D4)",
                )
            )
            continue

        states = [_state(pair, dimension) or _UNKNOWN for pair in assessed]
        resolved = sum(1 for state in states if state != _UNKNOWN)
        metrics.append(
            MetricResult(
                name=f"completion/{dimension.value}/coverage",
                value=resolved / len(assessed),
                numerator=resolved,
                denominator=len(assessed),
                detail={
                    f"state[{state}]": float(count)
                    for state, count in sorted(Counter(states).items())
                },
            )
        )
        metrics.append(
            MetricResult(
                name=f"completion/{dimension.value}/unknown_rate",
                value=1 - resolved / len(assessed),
                numerator=len(assessed) - resolved,
                denominator=len(assessed),
            )
        )

        entries = [pair.dimensions.by_dimension(dimension) for pair in assessed]
        rules = Counter(entry.rule_id for entry in entries if entry is not None and entry.rule_id)
        metrics.append(
            MetricResult(
                name=f"completion/{dimension.value}/rules_fired",
                value=sum(rules.values()) / len(assessed),
                numerator=sum(rules.values()),
                denominator=len(assessed),
                detail={f"rule[{rule}]": float(count) for rule, count in sorted(rules.items())},
            )
        )
        sources = Counter(entry.evidence_source.value for entry in entries if entry is not None)
        metrics.append(
            MetricResult(
                name=f"completion/{dimension.value}/evidence_source",
                value=None,
                denominator=len(assessed),
                not_evaluable_reason="a distribution, not a score",
                detail={
                    f"evidence[{source}]": float(count) for source, count in sorted(sources.items())
                },
            )
        )

        # -- agreement, on the labelled subset ------------------------------------------
        labels = labels_by_dimension.get(dimension.value, {})
        if not labels:
            metrics.append(
                not_evaluable(
                    f"completion/{dimension.value}/agreement_where_resolved",
                    "no independently adjudicated label is available for this dimension",
                )
            )
            continue

        rated = [
            (state, labels[key])
            for pair in assessed
            if (key := f"{pair.occurrence_id}|{pair.target_standard_id}") in labels
            and (state := _state(pair, dimension) or _UNKNOWN)
        ]
        resolved_pairs = [(seen, want) for seen, want in rated if seen != _UNKNOWN]
        confusion = Counter(
            f"predicted[{seen}]->gold[{want}]" for seen, want in rated if seen != want
        )
        if resolved_pairs:
            agreement = observed_agreement(
                [seen for seen, _ in resolved_pairs],
                [want for _, want in resolved_pairs],
                name=f"completion/{dimension.value}/agreement_where_resolved",
            )
            metrics.append(
                agreement.model_copy(
                    update={
                        "detail": {
                            **agreement.detail,
                            **{key: float(count) for key, count in sorted(confusion.items())},
                        }
                    }
                )
            )
        else:
            metrics.append(
                not_evaluable(
                    f"completion/{dimension.value}/agreement_where_resolved",
                    "the dimension stayed unknown on every labelled pair",
                    denominator=len(rated),
                )
            )
        metrics.append(
            MetricResult(
                name=f"completion/{dimension.value}/labelled_and_resolved",
                value=len(resolved_pairs) / len(rated) if rated else None,
                numerator=len(resolved_pairs),
                denominator=len(rated),
                not_evaluable_reason=None if rated else "no labelled pair is in this run",
                detail={key: float(count) for key, count in sorted(confusion.items())},
            )
        )

    return tuple(metrics)


def relation_blocking(
    comparison: ComparisonRun, *, model: LoadedReferenceModel
) -> tuple[MetricResult, ...]:
    """What is still blocking a relation, and which assertions depend on a Stage 17 answer.

    The second half is the honest check on the first. An assertion that exists only because a
    previously unknown dimension is now resolved is exactly the assertion a reviewer should
    look at, so those are counted and their pairs named rather than folded into a rate.
    """
    pairs = comparison.assessments
    if not pairs:
        return (not_evaluable("completion/relations", "no pair was assessed"),)

    blocking: Counter[str] = Counter()
    relations: Counter[str] = Counter()
    asserted: list[PairAssessment] = []
    gaps = 0
    for pair in pairs:
        derived = derive_for_pair(pair, model=model)
        for dimension in derived.unresolved_dimensions:
            blocking[dimension] += 1
        relation = derived.correspondence.relation
        if relation is None:
            if derived.derivation_status.value == "framework_gap":
                gaps += 1
            continue
        relations[relation] += 1
        asserted.append(pair)

    positive = sum(count for name, count in relations.items() if name != "doesNotMatch")
    metrics = [
        MetricResult(
            name="completion/relations/abstention_rate",
            value=1 - len(asserted) / len(pairs),
            numerator=len(pairs) - len(asserted),
            denominator=len(pairs),
        ),
        MetricResult(
            name="completion/relations/positive",
            value=positive / len(pairs),
            numerator=positive,
            denominator=len(pairs),
            detail={f"relation[{name}]": float(count) for name, count in sorted(relations.items())},
        ),
        MetricResult(
            name="completion/relations/does_not_match",
            value=relations.get("doesNotMatch", 0) / len(pairs),
            numerator=relations.get("doesNotMatch", 0),
            denominator=len(pairs),
        ),
        MetricResult(
            name="completion/relations/framework_gaps",
            value=gaps / len(pairs),
            numerator=gaps,
            denominator=len(pairs),
        ),
        MetricResult(
            name="completion/relations/blocking_dimensions",
            value=sum(blocking.values()) / len(pairs),
            numerator=sum(blocking.values()),
            denominator=len(pairs),
            detail={f"blocks[{name}]": float(count) for name, count in sorted(blocking.items())},
        ),
    ]

    # -- assertions that depend on a Stage 17 answer ------------------------------------
    for dimension in COMPLETED_DIMENSIONS:
        dependent = [
            pair
            for pair in asserted
            if derive_for_pair(_with_unknown(pair, dimension), model=model).correspondence.relation
            is None
        ]
        metrics.append(
            MetricResult(
                name=f"completion/relations/asserted_only_because_{dimension.value}_resolved",
                value=len(dependent) / len(asserted) if asserted else None,
                numerator=len(dependent),
                denominator=len(asserted),
                not_evaluable_reason=None if asserted else "no relation was asserted",
                detail={
                    f"pair[{pair.occurrence_id}|{pair.target_standard_id}]": 1.0
                    for pair in dependent[:20]
                },
            )
        )
    return tuple(metrics)
