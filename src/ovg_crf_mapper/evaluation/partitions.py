"""Partition by study and form lineage, and detect leakage.

Partitioning by *case* would put two versions of the same CRF question on opposite sides of
the split, and a system that had seen ``Body temperature (degC)`` in development would then be
"evaluated" on ``Body temperature (C)``. Every partition here is by lineage: a whole lineage
goes to one split, or none of it does.

The leakage check is run rather than assumed. It is cheap, and a silent leak makes every
number downstream meaningless while looking entirely healthy.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.evaluation.datasets import GoldDataset, GoldLabel, Split
from ovg_crf_mapper.provenance.hashing import hash_text

__all__ = [
    "LeakageReport",
    "PartitionPlan",
    "check_leakage",
    "partition_by_lineage",
]


class LeakageReport(Contract):
    """Whether any lineage or case spans more than one split."""

    lineages_in_multiple_splits: tuple[str, ...] = ()
    cases_in_multiple_splits: tuple[str, ...] = ()
    labels_without_lineage: int = 0
    labels_without_study: int = 0

    @property
    def clean(self) -> bool:
        return not self.lineages_in_multiple_splits and not self.cases_in_multiple_splits

    def summary(self) -> str:
        if self.clean and not self.labels_without_lineage:
            return "no leakage detected; every lineage sits in exactly one split"
        parts = []
        if self.lineages_in_multiple_splits:
            parts.append(f"{len(self.lineages_in_multiple_splits)} lineage(s) span splits")
        if self.cases_in_multiple_splits:
            parts.append(f"{len(self.cases_in_multiple_splits)} case(s) span splits")
        if self.labels_without_lineage:
            parts.append(
                f"{self.labels_without_lineage} label(s) carry no lineage and cannot be "
                "checked for leakage"
            )
        return "; ".join(parts)


class PartitionPlan(Contract):
    """Which lineage goes to which split, and why it is reproducible."""

    assignment: dict[str, Split] = Field(default_factory=dict)
    seed: int
    development_fraction: float = Field(ge=0.0, le=1.0)
    calibration_fraction: float = Field(ge=0.0, le=1.0)
    unassignable: tuple[str, ...] = Field(
        default=(), description="Cases with no lineage. Never assigned, always reported."
    )

    def split_for(self, lineage: str) -> Split | None:
        return self.assignment.get(lineage)

    def counts(self) -> dict[str, int]:
        counts = {split.value: 0 for split in Split}
        for split in self.assignment.values():
            counts[split.value] += 1
        return counts


def _bucket(lineage: str, seed: int) -> float:
    """A stable pseudo-random position in [0, 1) for one lineage.

    Derived from a hash of the lineage and the seed rather than from a random number
    generator, so the same lineage lands in the same split on any machine, in any order, in
    any process — which is what "reproducible from configuration" has to mean.
    """
    digest = hash_text(f"{seed}:{lineage}")
    return int(digest[:8], 16) / 0xFFFFFFFF


def partition_by_lineage(
    dataset: GoldDataset,
    *,
    seed: int = 20260820,
    development_fraction: float = 0.6,
    calibration_fraction: float = 0.2,
) -> PartitionPlan:
    """Assign each form lineage to development, calibration, or final.

    Fractions are of *lineages*, not of cases: a lineage with 200 questions and one with 12
    each count once. That makes the split sizes uneven in cases, which is the honest
    consequence of the unit of independence being the form, not the question.
    """
    if development_fraction + calibration_fraction > 1.0:
        raise ValueError(
            "development and calibration fractions exceed 1.0, leaving nothing for final "
            "evaluation."
        )

    assignment: dict[str, Split] = {}
    for lineage in dataset.lineages:
        position = _bucket(lineage, seed)
        if position < development_fraction:
            assignment[lineage] = Split.DEVELOPMENT
        elif position < development_fraction + calibration_fraction:
            assignment[lineage] = Split.CALIBRATION
        else:
            assignment[lineage] = Split.FINAL

    unassignable = tuple(
        sorted({label.case_id for label in dataset.labels if not label.form_lineage})
    )
    return PartitionPlan(
        assignment=assignment,
        seed=seed,
        development_fraction=development_fraction,
        calibration_fraction=calibration_fraction,
        unassignable=unassignable,
    )


def check_leakage(labels: Sequence[GoldLabel]) -> LeakageReport:
    """Find any lineage or case that appears in more than one split."""
    lineage_splits: dict[str, set[Split]] = {}
    case_splits: dict[str, set[Split]] = {}
    without_lineage = 0
    without_study = 0

    for label in labels:
        case_splits.setdefault(label.case_id, set()).add(label.split)
        if label.form_lineage:
            lineage_splits.setdefault(label.form_lineage, set()).add(label.split)
        else:
            without_lineage += 1
        if not label.study_id:
            without_study += 1

    return LeakageReport(
        lineages_in_multiple_splits=tuple(
            sorted(lineage for lineage, splits in lineage_splits.items() if len(splits) > 1)
        ),
        cases_in_multiple_splits=tuple(
            sorted(case for case, splits in case_splits.items() if len(splits) > 1)
        ),
        labels_without_lineage=without_lineage,
        labels_without_study=without_study,
    )
