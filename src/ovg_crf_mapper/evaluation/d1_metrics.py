"""D1 concept comparison, measured.

Six things the stage asks for, and one it does not but should be reported anyway:

* **coverage by layer** — deterministic, learned, generative, and the residual `unknown`;
* **coverage by rule** — which deterministic families actually fire, so a family that never
  fires can be recognised as dead code rather than assumed to be working;
* **agreement** against independently adjudicated labels;
* **unknown rate**;
* **errors by state pair** — the confusion, not a single accuracy figure;
* **impact on final relation resolution** — how many pairs' relations differ from what they
  would have been with D1 held at `unknown`;
* and the count of pairs D1 **declined** as belonging to another dimension, which is neither
  a success nor a failure but is the point of the guard rule.

**Every figure produced here is a development result.** The gold set is 52 pairs from one
instrument, labelled `provisional_high_confidence`, and it is development/regression data
(Stage 14 governance decision). Nothing here is a held-out estimate of accuracy, and the
relation-impact figure in particular is a statement about *this* run, not about the predicates.
"""

from __future__ import annotations

from collections import Counter

from ovg_crf_mapper.contracts.dimensions import DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import DimensionId
from ovg_crf_mapper.correspondence.deriver import derive_for_pair
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import (
    MetricResult,
    cohens_kappa,
    not_evaluable,
    observed_agreement,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.d1_service import ConceptLayer
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, PairAssessment

__all__ = [
    "d1_agreement",
    "d1_coverage",
    "d1_relation_impact",
    "evaluate_d1",
]

_UNKNOWN = "unknown"


def _d1_state(assessment: PairAssessment) -> str:
    """This pair's D1 state.

    ``by_dimension`` returns None for a dimension that was not assessed. D1 always is — it is
    unconditional in the orchestrator's order — but a missing entry is reported as `unknown`
    rather than crashing an evaluation, because a metrics module should describe a run and
    not fail on one.
    """
    entry = assessment.dimensions.by_dimension(DimensionId.D1)
    return entry.state if entry is not None else _UNKNOWN


def d1_coverage(comparison: ComparisonRun) -> tuple[MetricResult, ...]:
    """Which layer decided, how often, and on which rule.

    Computed without gold, because it is a property of the run. A layer that was never
    available contributes a zero whose reason is recorded on the run, so a zero here is not
    read as "the model tried and failed".
    """
    pairs = comparison.assessments
    if not pairs:
        return (not_evaluable("d1/coverage", "no pair was assessed"),)

    layers = Counter(
        (pair.concept_resolution.layer if pair.concept_resolution else ConceptLayer.NONE.value)
        for pair in pairs
    )
    rules = Counter(
        pair.concept_resolution.rule_id
        for pair in pairs
        if pair.concept_resolution and pair.concept_resolution.rule_id
    )
    declined = sum(
        1 for pair in pairs if pair.concept_resolution and pair.concept_resolution.owning_dimension
    )
    cached = sum(1 for pair in pairs if pair.concept_resolution and pair.concept_resolution.cached)
    unknown = sum(1 for pair in pairs if _d1_state(pair) == _UNKNOWN)
    total = len(pairs)

    metrics = [
        MetricResult(
            name=f"d1/coverage/{layer.value}",
            value=layers.get(layer.value, 0) / total,
            numerator=layers.get(layer.value, 0),
            denominator=total,
        )
        for layer in ConceptLayer
    ]
    metrics.append(
        MetricResult(
            name="d1/unknown_rate",
            value=unknown / total,
            numerator=unknown,
            denominator=total,
            detail={
                f"state[{state}]": float(count)
                for state, count in sorted(Counter(_d1_state(p) for p in pairs).items())
            },
        )
    )
    metrics.append(
        MetricResult(
            name="d1/rules_fired",
            value=sum(rules.values()) / total,
            numerator=sum(rules.values()),
            denominator=total,
            detail={f"rule[{rule}]": float(count) for rule, count in sorted(rules.items())},
        )
    )
    metrics.append(
        MetricResult(
            name="d1/difference_handed_to_another_dimension",
            value=declined / total,
            numerator=declined,
            denominator=total,
            detail={
                f"owner[{pair.concept_resolution.owning_dimension}]": 1.0
                for pair in pairs
                if pair.concept_resolution and pair.concept_resolution.owning_dimension
            },
        )
    )
    metrics.append(
        MetricResult(
            name="d1/decisions_served_from_cache",
            value=cached / total,
            numerator=cached,
            denominator=total,
        )
    )
    return tuple(metrics)


def d1_agreement(
    comparison: ComparisonRun, gold: GoldDataset, *, split: Split | None = None
) -> tuple[MetricResult, ...]:
    """Agreement with independently adjudicated D1 labels, and the confusion behind it.

    A single accuracy figure hides which way the errors run. `overlapping` scored as `same`
    and `different` scored as `same` are both one error, and only one of them can turn a
    `doesNotMatch` into a `refines`.
    """
    labels = [
        label
        for label in gold.for_axis(LabelledAxis.DIMENSION, split)
        if label.dimension_id == DimensionId.D1.value
        and label.provenance.independent_of_pipeline_output
    ]
    if not labels:
        return (
            not_evaluable(
                "d1/agreement",
                "no independently adjudicated D1 label is available; a label adjudicated "
                "with the pipeline's proposal in view would measure anchoring",
            ),
        )

    predicted = {
        f"{pair.occurrence_id}|{pair.target_standard_id}": _d1_state(pair)
        for pair in comparison.assessments
    }
    rated: list[tuple[str, str]] = []
    absent = 0
    for label in labels:
        seen = predicted.get(label.case_id)
        if seen is None:
            absent += 1
            continue
        if label.value is None:
            # A label whose correct answer is "no value" is not a D1 state and cannot be
            # agreed or disagreed with. Excluded rather than coerced.
            continue
        rated.append((seen, label.value))

    if not rated:
        return (
            not_evaluable(
                "d1/agreement",
                "no labelled pair was produced by this run, so nothing was rated by both",
                denominator=len(labels),
            ),
        )

    confusion = Counter(f"predicted[{p}]->gold[{g}]" for p, g in rated if p != g)
    predicted_states = [p for p, _ in rated]
    gold_states = [g for _, g in rated]
    resolved = [(p, g) for p, g in rated if p != _UNKNOWN]

    agreement = observed_agreement(predicted_states, gold_states, name="d1/agreement")
    metrics = [
        # The confusion travels with the agreement figure rather than in a separate metric:
        # "0.62" and "the misses are all overlapping-scored-as-same" are one finding, and a
        # reader who sees only the first has not seen the finding.
        agreement.model_copy(
            update={
                "detail": {
                    **agreement.detail,
                    **{key: float(count) for key, count in sorted(confusion.items())},
                }
            }
        ),
        cohens_kappa(predicted_states, gold_states, name="d1/agreement_kappa"),
        MetricResult(
            name="d1/labelled_but_absent_from_this_run",
            value=absent / len(labels),
            numerator=absent,
            denominator=len(labels),
        ),
    ]
    if resolved:
        metrics.append(
            observed_agreement(
                [p for p, _ in resolved],
                [g for _, g in resolved],
                name="d1/agreement_where_resolved",
            )
        )
    else:
        metrics.append(
            not_evaluable(
                "d1/agreement_where_resolved",
                "D1 stayed unknown on every labelled pair, so there is no resolved subset",
                denominator=len(rated),
            )
        )
    return tuple(metrics)


def _with_d1_unknown(pair: PairAssessment) -> PairAssessment:
    """The same pair with D1 held at `unknown`. The counterfactual, built honestly.

    ``correspondence_determining`` is cleared alongside the state: an unknown dimension does
    not determine a relation, and leaving the flag set would make the counterfactual claim
    something the pipeline would never produce.
    """
    entries = tuple(
        entry.model_copy(update={"state": _UNKNOWN, "correspondence_determining": False})
        if entry.dimension is DimensionId.D1
        else entry
        for entry in pair.dimensions.assessments
    )
    dimensions = DimensionAssessmentSet(
        occurrence_id=pair.dimensions.occurrence_id,
        target_standard_id=pair.dimensions.target_standard_id,
        assessments=entries,
        d4q_trigger_state=pair.dimensions.d4q_trigger_state,
    )
    return pair.model_copy(update={"dimensions": dimensions})


def d1_relation_impact(
    comparison: ComparisonRun, *, model: LoadedReferenceModel
) -> tuple[MetricResult, ...]:
    """How much D1 changed the derived relation, against holding it at `unknown`.

    The counterfactual is the pipeline as it stood before Stage 16, so the figure answers
    "what did the concept comparator buy?" rather than "how good is D1?". Both derivations use
    the workbook's own predicates; nothing here bypasses them.
    """
    pairs = comparison.assessments
    if not pairs:
        return (not_evaluable("d1/relation_impact", "no pair was assessed"),)

    changed: Counter[str] = Counter()
    differing = 0
    for pair in pairs:
        actual = derive_for_pair(pair, model=model)
        counterfactual = derive_for_pair(_with_d1_unknown(pair), model=model)
        before = counterfactual.correspondence.relation or "none"
        after = actual.correspondence.relation or "none"
        if before != after:
            differing += 1
            changed[f"{before}->{after}"] += 1

    return (
        MetricResult(
            name="d1/relation_impact/changed_versus_d1_unknown",
            value=differing / len(pairs),
            numerator=differing,
            denominator=len(pairs),
            detail={key: float(count) for key, count in sorted(changed.items())},
        ),
    )


def evaluate_d1(
    comparison: ComparisonRun,
    *,
    model: LoadedReferenceModel,
    gold: GoldDataset | None = None,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Every D1 figure, in one call. Development results, and labelled as such by the caller."""
    metrics = list(d1_coverage(comparison))
    metrics.extend(d1_relation_impact(comparison, model=model))
    if gold is None:
        metrics.append(
            not_evaluable("d1/agreement", "no gold dataset was supplied to this evaluation")
        )
    else:
        metrics.extend(d1_agreement(comparison, gold, split=split))
    return tuple(metrics)
