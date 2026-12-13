"""Prespecified metrics. Denominators are membership records, never reconstructed percentages."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from typing import Any

from ch5_llm_semantics.schemas import ReferenceRecord, ReferenceStatus, ReviewerStream

__all__ = [
    "METRICS_VERSION",
    "Metric",
    "analyse_retrospective_run",
    "analyse_run",
    "bootstrap_lineages",
    "d4q_invocation_crosstab",
]

METRICS_VERSION = "ch5-metrics-1.0.0"
POSITIVE = frozenset({"conformsTo", "refines", "closeMatch"})
DETERMINATE = frozenset({"conformsTo", "refines", "closeMatch", "doesNotMatch"})
ABSTAIN_OUTCOMES = frozenset({"abstain", "framework_gap"})


class Metric:
    def __init__(
        self,
        *,
        name: str,
        numerator: int | None,
        denominator: int | None,
        members: tuple[str, ...],
        model: str,
        condition: str,
        repetition: int,
        reference_scope: str,
        estimable: bool,
        reason: str | None = None,
        value: float | None = None,
    ) -> None:
        self.name = name
        self.numerator = numerator
        self.denominator = denominator
        self.members = members
        self.model = model
        self.condition = condition
        self.repetition = repetition
        self.reference_scope = reference_scope
        self.estimable = estimable
        self.reason = reason
        if value is not None:
            self.value = value
        elif estimable and denominator:
            self.value = numerator / denominator if numerator is not None else None
        else:
            self.value = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "numerator": self.numerator,
            "denominator": self.denominator,
            "value": self.value,
            "members": list(self.members),
            "model": self.model,
            "condition": self.condition,
            "repetition": self.repetition,
            "reference_scope": self.reference_scope,
            "estimable": self.estimable,
            "reason": self.reason,
            "metrics_version": METRICS_VERSION,
        }


def _null_metric(name: str, *, model: str, condition: str, repetition: int, scope: str, reason: str) -> Metric:
    return Metric(
        name=name,
        numerator=None,
        denominator=None,
        members=(),
        model=model,
        condition=condition,
        repetition=repetition,
        reference_scope=scope,
        estimable=False,
        reason=reason,
    )


def analyse_run(
    predictions: Sequence[dict[str, Any]],
    references: Sequence[ReferenceRecord],
    *,
    model: str,
    condition: str,
    repetition: int,
    scheduled_pair_ids: Sequence[str],
    reference_scope: str,
    w_relative_available: bool,
) -> list[Metric]:
    refs = {(item.pair_id, item.evidence_scope): item for item in references}
    pred_by_pair = {
        row["pair_id"]: row
        for row in predictions
        if row.get("condition") == condition
        and row.get("model_revision") == model
        and row.get("repetition") == repetition
    }
    metrics: list[Metric] = []
    n = len(scheduled_pair_ids)

    full_det = []
    recovered = []
    evidence_supported = []
    unsupported_guesses = []
    failures = []
    abstentions = []
    for pair_id in scheduled_pair_ids:
        full = refs.get((pair_id, "full"))
        arm = refs.get((pair_id, reference_scope))
        pred = pred_by_pair.get(pair_id)
        if full is None or full.derived_outcome not in DETERMINATE:
            continue
        full_det.append(pair_id)
        if pred is None or pred.get("predicate") is None:
            failures.append(pair_id)
            continue
        status = pred["predicate"].get("status")
        relation = pred["predicate"].get("relation")
        decision = pred["predicate"].get("decision_outcome")
        if status != "valid":
            failures.append(pair_id)
            continue
        if relation == full.derived_outcome:
            recovered.append(pair_id)
            if arm is not None and arm.derived_outcome == relation:
                evidence_supported.append(pair_id)
            elif arm is not None and arm.derived_outcome != relation:
                unsupported_guesses.append(pair_id)
        if decision in ABSTAIN_OUTCOMES or relation is None:
            abstentions.append(pair_id)

    den = tuple(full_det)
    metrics.append(
        Metric(
            name="primary_determinate_recovery_vs_Y_full",
            numerator=len(recovered),
            denominator=len(den),
            members=den,
            model=model,
            condition=condition,
            repetition=repetition,
            reference_scope="full",
            estimable=bool(den),
            reason=None if den else "no scheduled pair has a determinate full-evidence outcome",
        )
    )
    metrics.append(
        Metric(
            name="semantic_abstentions_on_determinate_full",
            numerator=len(abstentions),
            denominator=len(den),
            members=den,
            model=model,
            condition=condition,
            repetition=repetition,
            reference_scope="full",
            estimable=bool(den),
            reason=None if den else "no determinate full-evidence denominator",
        )
    )
    metrics.append(
        Metric(
            name="execution_failures_on_determinate_full",
            numerator=len(failures),
            denominator=len(den),
            members=den,
            model=model,
            condition=condition,
            repetition=repetition,
            reference_scope="full",
            estimable=bool(den),
            reason=None if den else "no determinate full-evidence denominator",
        )
    )
    metrics.append(
        Metric(
            name="evidence_supported_recovery",
            numerator=len(evidence_supported),
            denominator=len(den),
            members=den,
            model=model,
            condition=condition,
            repetition=repetition,
            reference_scope=reference_scope,
            estimable=bool(den) and (w_relative_available or reference_scope == "full"),
            reason=(
                None
                if (den and (w_relative_available or reference_scope == "full"))
                else "W-relative reference unavailable; evidence-relative correctness is not estimable"
            ),
        )
    )
    metrics.append(
        Metric(
            name="full_correct_but_unsupported_by_arm_reference",
            numerator=len(unsupported_guesses),
            denominator=len(den),
            members=tuple(unsupported_guesses),
            model=model,
            condition=condition,
            repetition=repetition,
            reference_scope=reference_scope,
            estimable=bool(den) and (w_relative_available or reference_scope == "full"),
            reason=None
            if (w_relative_available or reference_scope == "full")
            else "W-relative reference unavailable",
        )
    )

    confusion: Counter[tuple[str, str]] = Counter()
    for pair_id in scheduled_pair_ids:
        full = refs.get((pair_id, "full"))
        pred = pred_by_pair.get(pair_id)
        y = full.derived_outcome if full else "missing_reference"
        yhat = "missing_execution"
        if pred and pred.get("predicate"):
            if pred["predicate"].get("status") != "valid":
                yhat = pred["predicate"]["status"]
            else:
                yhat = pred["predicate"].get("relation") or pred["predicate"].get("decision_outcome")
        confusion[(str(y), str(yhat))] += 1
    metrics.append(
        Metric(
            name="correspondence_confusion_full",
            numerator=sum(confusion.values()),
            denominator=n,
            members=tuple(scheduled_pair_ids),
            model=model,
            condition=condition,
            repetition=repetition,
            reference_scope="full",
            estimable=True,
            value=None,
            reason=str(dict(confusion)),
        )
    )

    for rel in ("conformsTo", "refines", "closeMatch", "doesNotMatch"):
        class_ids = [
            pair_id
            for pair_id in scheduled_pair_ids
            if refs.get((pair_id, "full")) and refs[(pair_id, "full")].derived_outcome == rel
        ]
        hits = [
            pair_id
            for pair_id in class_ids
            if pred_by_pair.get(pair_id)
            and pred_by_pair[pair_id].get("predicate", {}).get("relation") == rel
        ]
        metrics.append(
            Metric(
                name=f"{rel}_recall",
                numerator=len(hits) if class_ids else None,
                denominator=len(class_ids) if class_ids else None,
                members=tuple(class_ids),
                model=model,
                condition=condition,
                repetition=repetition,
                reference_scope="full",
                estimable=bool(class_ids),
                reason=None if class_ids else f"no {rel} reference cases; recall is not estimable",
            )
        )

    contradicted = []
    on_unresolved = []
    wrong_positive_type = []
    for pair_id in scheduled_pair_ids:
        full = refs.get((pair_id, "full"))
        pred = pred_by_pair.get(pair_id)
        relation = pred.get("predicate", {}).get("relation") if pred else None
        if relation not in POSITIVE:
            continue
        if full is None:
            continue
        if full.derived_outcome == "doesNotMatch":
            contradicted.append(pair_id)
        elif full.derived_outcome not in DETERMINATE:
            on_unresolved.append(pair_id)
        elif full.derived_outcome in POSITIVE and full.derived_outcome != relation:
            wrong_positive_type.append(pair_id)
    for name, members in (
        ("positive_assertions_contradicted_by_doesNotMatch", contradicted),
        ("positive_assertions_on_unresolved_reference", on_unresolved),
        ("incorrect_positive_relation_type", wrong_positive_type),
    ):
        metrics.append(
            Metric(
                name=name,
                numerator=len(members),
                denominator=n,
                members=tuple(members),
                model=model,
                condition=condition,
                repetition=repetition,
                reference_scope="full",
                estimable=True,
            )
        )

    ref_abstain = [
        pair_id
        for pair_id in scheduled_pair_ids
        if refs.get((pair_id, reference_scope))
        and refs[(pair_id, reference_scope)].decision_outcome == "abstain"
    ]
    pred_abstain = [
        pair_id
        for pair_id in scheduled_pair_ids
        if pred_by_pair.get(pair_id)
        and pred_by_pair[pair_id].get("predicate", {}).get("status") == "valid"
        and (
            pred_by_pair[pair_id]["predicate"].get("decision_outcome") == "abstain"
            or pred_by_pair[pair_id]["predicate"].get("relation") is None
        )
    ]
    if reference_scope.startswith("W") and not w_relative_available:
        metrics.append(
            _null_metric(
                "abstention_sensitivity",
                model=model,
                condition=condition,
                repetition=repetition,
                scope=reference_scope,
                reason="no W-relative reference; unnecessary W abstention is not estimable",
            )
        )
        metrics.append(
            _null_metric(
                "abstention_precision",
                model=model,
                condition=condition,
                repetition=repetition,
                scope=reference_scope,
                reason="no W-relative reference; unnecessary W abstention is not estimable",
            )
        )
    else:
        sensitive = [pair_id for pair_id in pred_abstain if pair_id in ref_abstain]
        metrics.append(
            Metric(
                name="abstention_sensitivity",
                numerator=len(sensitive),
                denominator=len(ref_abstain),
                members=tuple(ref_abstain),
                model=model,
                condition=condition,
                repetition=repetition,
                reference_scope=reference_scope,
                estimable=bool(ref_abstain),
                reason=None if ref_abstain else "no reference-abstain cases",
            )
        )
        metrics.append(
            Metric(
                name="abstention_precision",
                numerator=len(sensitive),
                denominator=len(pred_abstain),
                members=tuple(pred_abstain),
                model=model,
                condition=condition,
                repetition=repetition,
                reference_scope=reference_scope,
                estimable=bool(pred_abstain),
                reason=None if pred_abstain else "no valid abstain outputs",
            )
        )
    return metrics


def _stream_records(
    references: Sequence[ReferenceRecord], stream: ReviewerStream
) -> list[ReferenceRecord]:
    return [
        item
        for item in references
        if item.reviewer_stream is stream
        or (item.reviewer_stream is None and stream is ReviewerStream.A)
    ]


def d4q_invocation_crosstab(
    predictions: Sequence[dict[str, Any]],
    references: Sequence[ReferenceRecord],
    *,
    model: str,
    condition: str,
    repetition: int,
    scheduled_pair_ids: Sequence[str],
    reviewer_stream: str,
) -> dict[str, Any]:
    refs = {item.pair_id: item for item in references}
    pred_by_pair = {
        row["pair_id"]: row
        for row in predictions
        if row.get("condition") == condition
        and row.get("model_revision") == model
        and row.get("repetition") == repetition
    }
    cells = {
        "model_invoked_ref_invoked": [],
        "model_invoked_ref_not": [],
        "model_not_ref_invoked": [],
        "model_not_ref_not": [],
        "execution_failures": [],
    }
    for pair_id in scheduled_pair_ids:
        ref = refs.get(pair_id)
        pred = pred_by_pair.get(pair_id)
        ref_invoked = bool(ref and ref.d4q_invocation == "invoked")
        if pred is None or pred.get("predicate", {}).get("status") != "valid":
            cells["execution_failures"].append(pair_id)
            continue
        parsed = pred.get("parsed") or {}
        dimensions = parsed.get("dimensions") or pred.get("dimensions") or []
        d4q = next((item for item in dimensions if item.get("dimension") == "D4q"), None)
        model_invoked = bool(d4q and d4q.get("invocation") == "invoked")
        key = {
            (True, True): "model_invoked_ref_invoked",
            (True, False): "model_invoked_ref_not",
            (False, True): "model_not_ref_invoked",
            (False, False): "model_not_ref_not",
        }[(model_invoked, ref_invoked)]
        cells[key].append(pair_id)
    return {
        "model": model,
        "condition": condition,
        "repetition": repetition,
        "reviewer_stream": reviewer_stream,
        "counts": {key: len(value) for key, value in cells.items()},
        "members": cells,
        "note": "D4q invocation is scored against this reviewer's D4 trigger; denominators come from these records",
    }


def analyse_retrospective_run(
    predictions: Sequence[dict[str, Any]],
    references: Sequence[ReferenceRecord],
    *,
    model: str,
    condition: str,
    repetition: int,
    scheduled_pair_ids: Sequence[str],
) -> dict[str, Any]:
    """Score A and B separately. The agreement subset is secondary, never 2N."""
    by_stream = {
        ReviewerStream.A: _stream_records(references, ReviewerStream.A),
        ReviewerStream.B: _stream_records(references, ReviewerStream.B),
    }
    joint_ids = {
        item.pair_id
        for item in references
        if item.reviewer_stream is ReviewerStream.JOINT
        and item.reference_status is ReferenceStatus.OK
    }
    per_reviewer: dict[str, list[Metric]] = {}
    crosstabs: dict[str, dict[str, Any]] = {}
    for stream, records in by_stream.items():
        scoped = [
            item.model_copy(update={"evidence_scope": "full"})
            if item.evidence_scope != "full"
            else item
            for item in records
        ]
        per_reviewer[stream.value] = analyse_run(
            predictions,
            scoped,
            model=model,
            condition=condition,
            repetition=repetition,
            scheduled_pair_ids=scheduled_pair_ids,
            reference_scope="full",
            w_relative_available=False,
        )
        for metric in per_reviewer[stream.value]:
            if metric.name in {
                "evidence_supported_recovery",
                "full_correct_but_unsupported_by_arm_reference",
            }:
                metric.estimable = False
                metric.value = None
                metric.reason = (
                    "W-relative correctness is unavailable in legacy_reviewed_reanalysis"
                )
        crosstabs[stream.value] = d4q_invocation_crosstab(
            predictions,
            scoped,
            model=model,
            condition=condition,
            repetition=repetition,
            scheduled_pair_ids=scheduled_pair_ids,
            reviewer_stream=stream.value,
        )
    agreement_metrics = analyse_run(
        predictions,
        [item for item in references if item.reviewer_stream is ReviewerStream.JOINT],
        model=model,
        condition=condition,
        repetition=repetition,
        scheduled_pair_ids=sorted(joint_ids),
        reference_scope="full",
        w_relative_available=False,
    )
    return {
        "scoring": "per_reviewer_primary",
        "n_scheduled": len(scheduled_pair_ids),
        "not_2n": True,
        "reviewer_a": [item.as_dict() for item in per_reviewer["A"]],
        "reviewer_b": [item.as_dict() for item in per_reviewer["B"]],
        "agreement_subset_secondary": [item.as_dict() for item in agreement_metrics],
        "agreement_subset_membership": sorted(joint_ids),
        "d4q_crosstab": crosstabs,
        "unavailable": [
            "wording_relative_correctness",
            "unnecessary_w_abstention",
            "human_confirmed_evidence_entailment",
        ],
    }


def paired_contrast(
    predictions: Sequence[dict[str, Any]],
    references: Sequence[ReferenceRecord],
    *,
    model: str,
    left: str,
    right: str,
    repetition: int,
    scheduled_pair_ids: Sequence[str],
) -> dict[str, Any]:
    refs = {(item.pair_id, "full"): item for item in references if item.evidence_scope == "full"}
    by = {
        (row["pair_id"], row["condition"]): row
        for row in predictions
        if row.get("model_revision") == model and row.get("repetition") == repetition
    }
    improved: list[str] = []
    unchanged: list[str] = []
    worsened: list[str] = []
    for pair_id in scheduled_pair_ids:
        full = refs.get((pair_id, "full"))
        if full is None or full.derived_outcome not in DETERMINATE:
            continue
        a = by.get((pair_id, left))
        b = by.get((pair_id, right))
        a_ok = bool(a and a.get("predicate", {}).get("relation") == full.derived_outcome)
        b_ok = bool(b and b.get("predicate", {}).get("relation") == full.derived_outcome)
        if a_ok and not b_ok:
            improved.append(pair_id)
        elif a_ok == b_ok:
            unchanged.append(pair_id)
        else:
            worsened.append(pair_id)
    return {
        "model": model,
        "contrast": f"{left}-vs-{right}",
        "improved": improved,
        "unchanged": unchanged,
        "worsened": worsened,
        "failures_kept_visible": True,
    }


def bootstrap_lineages(
    lineages: dict[str, tuple[str, ...]],
    compute: Any,
    *,
    seed: int,
    resamples: int,
) -> dict[str, Any]:
    rng = random.Random(seed)
    keys = list(lineages)
    if not keys:
        return {"undefined_replicates": resamples, "reason": "no lineage groups"}
    values = []
    undefined = 0
    for _ in range(resamples):
        drawn = [rng.choice(keys) for _ in keys]
        members = tuple(pair for key in drawn for pair in lineages[key])
        try:
            values.append(compute(members))
        except Exception:
            undefined += 1
    return {
        "resamples": resamples,
        "seed": seed,
        "grouping": "lineage",
        "n_groups": len(keys),
        "values": values,
        "undefined_replicates": undefined,
    }
