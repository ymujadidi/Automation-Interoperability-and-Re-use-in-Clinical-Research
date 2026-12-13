"""Calibration, computed only where a calibration claim is actually made.

A confidence score is not a probability unless someone has claimed it is one. The
classification scores this pipeline produces are rule weights and fused sums; nothing in
Stage 6 claims they are calibrated, and DL-027 records that the fusion threshold is an
unvalidated knob. Computing an expected calibration error over them and putting it in a report
would manufacture a claim the pipeline never made.

So :func:`reliability` requires the caller to state that a calibration claim exists. Without
it, the result is *not evaluable* with that as the reason.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.evaluation.metrics import MetricResult, Prediction, not_evaluable

__all__ = ["ReliabilityBin", "expected_calibration_error", "reliability"]


class ReliabilityBin(Contract):
    """One confidence band: how confident, how often right, how many cases."""

    lower: float = Field(ge=0.0, le=1.0)
    upper: float = Field(ge=0.0, le=1.0)
    count: int = Field(ge=0)
    mean_confidence: float | None = None
    observed_accuracy: float | None = None

    @property
    def gap(self) -> float | None:
        """Confidence minus accuracy. Positive means overconfident."""
        if self.mean_confidence is None or self.observed_accuracy is None:
            return None
        return self.mean_confidence - self.observed_accuracy


def reliability(
    predictions: Sequence[Prediction],
    *,
    calibration_claimed: bool,
    bins: int = 10,
) -> tuple[ReliabilityBin, ...]:
    """Bin answered cases by confidence and report accuracy within each band.

    Returns nothing at all unless a calibration claim has been made, because a reliability
    diagram over uncalibrated scores invites exactly the reading it does not support.
    """
    if not calibration_claimed:
        return ()

    answered = [
        p
        for p in predictions
        if p.predicted is not None and p.gold is not None and p.confidence is not None
    ]
    edges = [i / bins for i in range(bins + 1)]
    result: list[ReliabilityBin] = []
    for lower, upper in pairwise(edges):
        members = [
            p
            for p in answered
            if p.confidence is not None
            and (lower <= p.confidence < upper or (upper == 1.0 and p.confidence == 1.0))
        ]
        if not members:
            result.append(ReliabilityBin(lower=lower, upper=upper, count=0))
            continue
        correct = sum(1 for p in members if p.predicted == p.gold)
        result.append(
            ReliabilityBin(
                lower=lower,
                upper=upper,
                count=len(members),
                mean_confidence=sum(p.confidence or 0.0 for p in members) / len(members),
                observed_accuracy=correct / len(members),
            )
        )
    return tuple(result)


def expected_calibration_error(
    predictions: Sequence[Prediction],
    *,
    calibration_claimed: bool,
    bins: int = 10,
    name: str = "calibration/ece",
) -> MetricResult:
    """Weighted mean gap between confidence and accuracy across bins."""
    if not calibration_claimed:
        return not_evaluable(
            name,
            "no component of this pipeline claims its scores are calibrated probabilities, "
            "so an expected calibration error over them would assert a property nobody "
            "has claimed (see DL-027)",
        )

    bands = reliability(predictions, calibration_claimed=True, bins=bins)
    populated = [band for band in bands if band.count and band.gap is not None]
    total = sum(band.count for band in populated)
    if total == 0:
        return not_evaluable(
            name, "no answered case carries both a confidence and a gold label", denominator=0
        )
    error = sum(band.count * abs(band.gap or 0.0) for band in populated) / total
    return MetricResult(
        name=name,
        value=error,
        denominator=total,
        detail={"populated_bins": float(len(populated))},
    )
