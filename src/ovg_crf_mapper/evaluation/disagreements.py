"""Row-by-row disagreements between the pipeline and the reference tables.

A macro-F1 tells a curator that something is wrong. This tells them which row, what each side
said, and — where the pipeline recorded one — why it said it. That is the difference between a
number to worry about and a list to work through.

Two rules, both from the post-overnight instructions:

* **The reference tables are never modified to agree with the pipeline.** Nothing here writes
  to them. A disagreement is a question for a curator, and the answer may perfectly well be
  that the pipeline is right and the reference row needs revising — but that is the curator's
  call, recorded through the review path, not a silent edit.
* **An abstention is not a disagreement.** Where the pipeline declined to answer and the gold
  has a value, that is recorded as `abstained`, separately from `disagreed`. Mixing them would
  make a cautious pipeline look like a wrong one.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import Prediction

__all__ = ["Disagreement", "DisagreementKind", "DisagreementReport", "collect_disagreements"]


class DisagreementKind(StrEnum):
    """How the pipeline and the reference row differ. Pipeline-owned."""

    #: Both answered, and the answers differ. The actionable case.
    DISAGREED = "disagreed"
    #: The pipeline declined to answer where the gold has a value.
    ABSTAINED = "abstained"
    #: The gold row names a case the pipeline never produced an answer for at all.
    NOT_ADJUDICATED = "not_adjudicated"


class Disagreement(Contract):
    """One row where the pipeline and the reference table do not match."""

    axis: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    #: The human-readable source field, where one is known. `sc_age` beats `OCC-redcap-df1e…`.
    source_field: str | None = None
    label: str | None = Field(default=None, description="The source text, for a reviewer.")
    dimension_id: str | None = None
    target_standard_id: str | None = None
    gold_value: str | None = None
    pipeline_value: str | None = None
    kind: DisagreementKind
    #: What the pipeline recorded about its own answer, where it recorded anything.
    pipeline_reason: str | None = None

    def line(self) -> str:
        where = self.source_field or self.case_id
        if self.dimension_id:
            where = f"{where} [{self.dimension_id}]"
        return (
            f"{self.axis:<22} {where:<38} gold={self.gold_value!r:<26} "
            f"pipeline={self.pipeline_value!r:<26} {self.kind.value}"
        )


class DisagreementReport(Contract):
    """Every disagreement, grouped so a curator can work through one axis at a time."""

    rows: tuple[Disagreement, ...] = ()

    def for_axis(self, axis: str) -> tuple[Disagreement, ...]:
        return tuple(row for row in self.rows if row.axis == axis)

    def of_kind(self, kind: DisagreementKind) -> tuple[Disagreement, ...]:
        return tuple(row for row in self.rows if row.kind is kind)

    def counts(self) -> dict[str, dict[str, int]]:
        """Per axis, how many of each kind."""
        out: dict[str, dict[str, int]] = {}
        for row in self.rows:
            out.setdefault(row.axis, {})
            out[row.axis][row.kind.value] = out[row.axis].get(row.kind.value, 0) + 1
        return {axis: dict(sorted(kinds.items())) for axis, kinds in sorted(out.items())}

    def summary(self) -> str:
        disagreed = len(self.of_kind(DisagreementKind.DISAGREED))
        abstained = len(self.of_kind(DisagreementKind.ABSTAINED))
        missing = len(self.of_kind(DisagreementKind.NOT_ADJUDICATED))
        return (
            f"{disagreed} genuine disagreement(s), {abstained} abstention(s) against a gold "
            f"value, {missing} gold row(s) the pipeline never adjudicated"
        )


def _kind(gold: str | None, pipeline: str | None, adjudicated: bool) -> DisagreementKind | None:
    if not adjudicated:
        return DisagreementKind.NOT_ADJUDICATED
    if pipeline is None and gold is not None:
        return DisagreementKind.ABSTAINED
    if pipeline == gold:
        return None
    return DisagreementKind.DISAGREED


def collect_disagreements(
    axis: LabelledAxis,
    predictions: Sequence[Prediction],
    gold: GoldDataset,
    *,
    split: Split | None = None,
    labels: dict[str, str] | None = None,
    source_fields: dict[str, str] | None = None,
    reasons: dict[str, str] | None = None,
    adjudicated: set[str] | None = None,
) -> tuple[Disagreement, ...]:
    """Compare one axis row by row.

    ``adjudicated`` names the cases the pipeline actually reached. A gold row outside it is
    `not_adjudicated` rather than a wrong answer: the pipeline never got the chance to be
    wrong, and counting it as an error would charge retrieval for a coverage decision.
    """
    entries = {label.case_id: label for label in gold.for_axis(axis, split)}
    by_case = {p.case_id: p for p in predictions}
    reached = adjudicated if adjudicated is not None else set(by_case)

    rows: list[Disagreement] = []
    for case_id, entry in sorted(entries.items()):
        prediction = by_case.get(case_id)
        pipeline_value = prediction.predicted if prediction else None
        kind = _kind(entry.value, pipeline_value, case_id in reached)
        if kind is None:
            continue
        rows.append(
            Disagreement(
                axis=axis.value,
                case_id=case_id,
                source_field=(source_fields or {}).get(case_id),
                label=(labels or {}).get(case_id),
                dimension_id=entry.dimension_id,
                target_standard_id=entry.target_standard_id,
                gold_value=entry.value,
                pipeline_value=pipeline_value,
                kind=kind,
                pipeline_reason=(reasons or {}).get(case_id),
            )
        )
    return tuple(rows)
