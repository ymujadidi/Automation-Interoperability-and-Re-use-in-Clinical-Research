"""Transformation metrics.

The figure that matters most here is the **unsafe-transform rate**: how often the pipeline
asserted a conversion whose preconditions had been checked and *failed*. That is the one
failure mode with a consequence outside the pipeline — a transformation asserted as safe is
one someone might run on real data.

It is deliberately not the same figure as an outcome asserted with preconditions merely
*unknown*, which is reported separately. On ``instrument.csv`` the first is 0 and the second
is 17 of 154; collapsing them would report an unsafe-transform rate of 11% for a pipeline that
has never asserted a conversion against a failed precondition.

Rule selection and abstention are scored separately. DL-033 means a reference item naming more
than one rule yields no selection at all; those pairs are counted as *refused selection*, not
as wrong selection, because refusing to guess between TR-006 and TR-015 is the intended
behaviour rather than a miss.
"""

from __future__ import annotations

from ovg_crf_mapper.contracts.enums import PreconditionState
from ovg_crf_mapper.contracts.transformation import preconditions_established
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import (
    MetricResult,
    Prediction,
    accuracy,
    macro_f1,
    not_evaluable,
)
from ovg_crf_mapper.transformations.engine import TransformationRun

__all__ = ["evaluate_transformations"]

#: The outcome that claims nothing. Every other outcome in the workbook asserts that a
#: conversion is possible, so "asserts a conversion" is defined as "is not this" rather than
#: by listing outcome names here: the outcome vocabulary belongs to the workbook (DL-011) and
#: a Python copy of it would drift the first time the workbook gained a value.
_UNKNOWN = "unknown"


def evaluate_transformations(
    transformation: TransformationRun,
    gold: GoldDataset,
    *,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Rule selection, precondition recognition, unsafe transforms, and abstention."""
    total = len(transformation.decisions)
    if total == 0:
        return (not_evaluable("transformation/outcome_distribution", "no pair was assessed"),)

    metrics: list[MetricResult] = list(_profile(transformation))

    rule_gold = gold.as_lookup(LabelledAxis.TRANSFORMATION_RULE, split)
    outcome_gold = gold.as_lookup(LabelledAxis.TRANSFORMATION_OUTCOME, split)

    if not rule_gold and not outcome_gold:
        metrics.append(
            not_evaluable(
                "transformation/rule_selection_accuracy",
                "no adjudicated transformation rules or outcomes are available",
                denominator=total,
            )
        )
        return tuple(metrics)

    keys = [f"{occurrence}|{target}" for occurrence, target in transformation.pair_keys]
    if rule_gold:
        metrics.append(
            accuracy(
                [
                    Prediction(
                        case_id=key, gold=rule_gold.get(key), predicted=decision.candidate_rule_id
                    )
                    for key, decision in zip(keys, transformation.decisions, strict=True)
                ],
                name="transformation/rule_selection_accuracy",
            )
        )
    if outcome_gold:
        outcomes = [
            Prediction(
                case_id=key,
                gold=outcome_gold.get(key),
                predicted=None
                if decision.final_transformation_outcome == _UNKNOWN
                else decision.final_transformation_outcome,
            )
            for key, decision in zip(keys, transformation.decisions, strict=True)
        ]
        metrics.append(accuracy(outcomes, name="transformation/outcome_accuracy"))
        metrics.append(macro_f1(outcomes, name="transformation/outcome_macro_f1"))
    return tuple(metrics)


def _profile(transformation: TransformationRun) -> tuple[MetricResult, ...]:
    """Distribution, precondition recognition, and the unsafe rate. No gold needed."""
    decisions = transformation.decisions
    total = len(decisions)

    unknown_outcome = sum(1 for d in decisions if d.final_transformation_outcome == _UNKNOWN)
    no_rule = sum(1 for d in decisions if d.candidate_rule_id is None)
    # `not_applicable` counts as established: a rule declaring no preconditions has none
    # outstanding (DL-085).
    preconditions_met = sum(
        1 for d in decisions if preconditions_established(d.precondition_status)
    )
    preconditions_unknown = sum(
        1 for d in decisions if d.precondition_status is PreconditionState.UNKNOWN
    )
    unnamed_missing = sum(
        1
        for d in decisions
        if not preconditions_established(d.precondition_status) and not d.missing_preconditions
    )
    # Two different failures, kept apart. Asserting a conversion whose preconditions were
    # *checked and failed* is unsafe. Asserting one whose preconditions could not be
    # established is not the same claim, and calling both "unsafe" would either overstate the
    # second or hide the first inside it.
    unsafe = sum(
        1
        for d in decisions
        if d.final_transformation_outcome != _UNKNOWN
        and d.precondition_status is PreconditionState.NO
    )
    unestablished = sum(
        1
        for d in decisions
        if d.final_transformation_outcome != _UNKNOWN
        and d.precondition_status is PreconditionState.UNKNOWN
    )

    return (
        MetricResult(
            name="transformation/abstention_rate",
            value=unknown_outcome / total,
            numerator=unknown_outcome,
            denominator=total,
        ),
        MetricResult(
            name="transformation/refused_rule_selection_rate",
            value=no_rule / total,
            numerator=no_rule,
            denominator=total,
        ),
        MetricResult(
            name="transformation/precondition_recognition",
            value=(total - preconditions_unknown) / total,
            numerator=total - preconditions_unknown,
            denominator=total,
            detail={
                "preconditions_met": float(preconditions_met),
                "preconditions_unknown": float(preconditions_unknown),
            },
        ),
        MetricResult(
            name="transformation/unsafe_transform_rate",
            value=unsafe / total,
            numerator=unsafe,
            denominator=total,
        ),
        MetricResult(
            name="transformation/outcome_asserted_with_unestablished_preconditions",
            value=unestablished / total,
            numerator=unestablished,
            denominator=total,
        ),
        MetricResult(
            name="transformation/unresolved_preconditions_without_a_named_gap",
            value=unnamed_missing / total,
            numerator=unnamed_missing,
            denominator=total,
        ),
        MetricResult(
            name="transformation/blocked_rules",
            value=len(transformation.blocked_rules) / total,
            numerator=len(transformation.blocked_rules),
            denominator=total,
        ),
    )
