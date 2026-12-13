"""Load the supplied OVG reference tables into the evaluation framework's gold contracts.

Two files, one for occurrences and one for semantic pairs. They are keyed by REDCap field name
(`sc_age`), while the pipeline is keyed by occurrence id (`OCC-redcap-df1eb…`), so loading
requires the import result to resolve one to the other. A gold row naming a field that is not
in the import is **reported, never dropped silently**: an unresolved row is a denominator
problem, and a denominator problem that nobody sees is how an evaluation quietly becomes
meaningless.

**These labels are `provisional_high_confidence`, not curator-approved.** Every dataset loaded
here carries `approval=PROVISIONAL`, and the evaluation report is titled *provisional
reference evaluation* until the rows say `approved_by_curator`.

Two vocabulary notes, both deliberate:

* Coverage. The gold says `candidate_available` where the pipeline says `candidate_found`;
  that is the same claim under two names and is aliased. The gold's `potential_gap` has **no**
  pipeline coverage outcome — the pipeline emits `uncertain` and registers a possible gap
  separately — so it is *not* aliased onto anything. It stays its own class and shows up as a
  real disagreement, which is the honest result.
* Eligibility. The gold says `eligible`; the pipeline's workbook-owned value is `linkable`.
  Aliased, same claim.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.evaluation.datasets import (
    DatasetAvailability,
    GoldDataset,
    GoldLabel,
    LabelApproval,
    LabelledAxis,
    LabelProvenance,
    LabelStrength,
    Split,
)

__all__ = [
    "GOLD_SOURCE_VERSION",
    "OvgGoldLoadReport",
    "load_ovg_gold",
]

#: The supplied reference release these readers were written against.
GOLD_SOURCE_VERSION = "OVG_instrument_gold_v0_1"

#: Gold vocabulary that means the same thing as a pipeline value under a different name.
#: Kept minimal and explicit: an alias is a claim that two names denote one judgement.
_ELIGIBILITY_ALIAS = {"eligible": "linkable", "notApplicable": "notApplicable"}
_COVERAGE_ALIAS = {
    "candidate_available": "candidate_found",
    "outOfScope": "outOfScope",
    # `potential_gap` is deliberately absent. See the module docstring.
}

#: Pair-table columns holding a dimension state, and the dimension each belongs to.
_DIMENSION_COLUMNS: dict[str, str] = {
    "D1_concept": "D1",
    "D2_subject": "D2",
    "D3_observation_mode": "D3",
    "D4_value_domain": "D4",
    "D4q_decisive_mismatch": "D4q",
    "D5_temporal": "D5",
    "D6_applicability": "D6",
    "D7_usage_context": "D7",
}

#: Study and lineage for the supplied instrument. One form, so one lineage; partitioning by
#: lineage puts all of it in a single split, which is the correct and visible consequence.
_STUDY_ID = "OVG-instrument-v0_1"
_FORM_LINEAGE = "instrument-screening"


class OvgGoldLoadReport(Contract):
    """What loading resolved, and what it could not."""

    occurrence_rows: int = 0
    pair_rows: int = 0
    labels_created: int = 0
    #: Gold rows naming a source field the import did not produce.
    unresolved_source_fields: tuple[str, ...] = ()
    #: Rows skipped because their `gold_ready_*` flag was not `yes`.
    skipped_not_ready: dict[str, int] = Field(default_factory=dict)
    #: Coverage rows whose gold value has no pipeline equivalent, kept as their own class.
    unaliased_coverage_values: dict[str, int] = Field(default_factory=dict)

    def summary(self) -> str:
        parts = [
            f"{self.occurrence_rows} occurrence rows, {self.pair_rows} pair rows",
            f"{self.labels_created} labels",
        ]
        if self.unresolved_source_fields:
            parts.append(f"{len(self.unresolved_source_fields)} unresolved source field(s)")
        if self.skipped_not_ready:
            skipped = ", ".join(f"{k}={v}" for k, v in sorted(self.skipped_not_ready.items()))
            parts.append(f"not ready: {skipped}")
        return "; ".join(parts)


def _read(path: str | Path) -> list[dict[str, str]]:
    """Read a CSV, tolerating a UTF-8 BOM, with every value stripped."""
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return [
            {key: (value or "").strip() for key, value in row.items() if key is not None}
            for row in csv.DictReader(handle)
        ]


def _provenance(row: Mapping[str, str], *, independent: bool) -> LabelProvenance:
    return LabelProvenance(
        adjudicator="OVG curator (provisional)",
        independent_of_pipeline_output=independent,
        notes=row.get("rationale") or None,
    )


def _label(
    case_id: str,
    axis: LabelledAxis,
    value: str | None,
    row: Mapping[str, str],
    *,
    independent: bool,
    dimension_id: str | None = None,
    target_standard_id: str | None = None,
) -> GoldLabel:
    return GoldLabel(
        case_id=case_id,
        axis=axis,
        value=value,
        dimension_id=dimension_id,
        target_standard_id=target_standard_id,
        # `provisional_high_confidence` is a single adjudicator's considered judgement, which
        # is `adjudicated`. It is not `weak`: it was not derived from pipeline output. The
        # not-yet-approved part is carried by `approval`, not by weakening the strength.
        strength=LabelStrength.ADJUDICATED,
        approval=LabelApproval.PROVISIONAL,
        split=Split.DEVELOPMENT,
        study_id=_STUDY_ID,
        form_lineage=_FORM_LINEAGE,
        provenance=_provenance(row, independent=independent),
    )


def load_ovg_gold(
    occurrence_csv: str | Path,
    pair_csv: str | Path,
    *,
    imported: CanonicalImportResult,
) -> tuple[GoldDataset, OvgGoldLoadReport]:
    """Load both reference tables against one import result.

    Only rows whose relevant ``gold_ready_*`` flag is ``yes`` become labels. The rest are
    counted and reported, so the denominator each metric ran over is visible rather than
    implied.
    """
    by_field = {o.source_component_id: o for o in imported.occurrences}
    occurrence_rows = _read(occurrence_csv)
    pair_rows = _read(pair_csv)

    labels: list[GoldLabel] = []
    unresolved: list[str] = []
    skipped: dict[str, int] = {}
    unaliased: dict[str, int] = {}

    def skip(reason: str) -> None:
        skipped[reason] = skipped.get(reason, 0) + 1

    for row in occurrence_rows:
        field = row["source_field"]
        occurrence = by_field.get(field)
        if occurrence is None:
            unresolved.append(field)
            continue
        case = occurrence.occurrence_id
        labels.extend(_occurrence_labels(row, case, skip, unaliased))

    for row in pair_rows:
        field = row["source_field"]
        occurrence = by_field.get(field)
        if occurrence is None:
            unresolved.append(field)
            continue
        if row.get("gold_ready") != "yes":
            skip("pair")
            continue
        labels.extend(_pair_labels(row, occurrence.occurrence_id))

    report = OvgGoldLoadReport(
        occurrence_rows=len(occurrence_rows),
        pair_rows=len(pair_rows),
        labels_created=len(labels),
        unresolved_source_fields=tuple(sorted(set(unresolved))),
        skipped_not_ready=dict(sorted(skipped.items())),
        unaliased_coverage_values=dict(sorted(unaliased.items())),
    )

    if not labels:
        return (
            GoldDataset(
                availability=DatasetAvailability.ABSENT,
                absence_reason=(
                    f"the supplied reference tables produced no usable labels: {report.summary()}"
                ),
            ),
            report,
        )

    return (
        GoldDataset(
            availability=DatasetAvailability.AVAILABLE,
            source_path=str(Path(occurrence_csv).name) + " + " + str(Path(pair_csv).name),
            labels=tuple(labels),
        ),
        report,
    )


def _occurrence_labels(
    row: Mapping[str, str],
    case: str,
    skip: object,
    unaliased: dict[str, int],
) -> list[GoldLabel]:
    """Typing, classification, coverage and retrieval labels from one occurrence row."""
    out: list[GoldLabel] = []
    note = skip  # callable; named for readability at the call sites below
    assert callable(note)

    if row.get("gold_ready_typing") == "yes":
        out.append(
            _label(case, LabelledAxis.COMPONENT_KIND, row["component_kind"], row, independent=True)
        )
        out.append(
            _label(
                case,
                LabelledAxis.ELIGIBILITY,
                _ELIGIBILITY_ALIAS.get(row["eligibility"], row["eligibility"]),
                row,
                independent=True,
            )
        )
    else:
        note("typing")

    if row.get("gold_ready_classification") == "yes":
        for axis, column in (
            (LabelledAxis.ROLE, "role"),
            (LabelledAxis.DOMAIN, "domain"),
            (LabelledAxis.INTENT, "intent"),
        ):
            if row.get(column):
                out.append(_label(case, axis, row[column], row, independent=True))
    else:
        note("classification")

    coverage = row.get("coverage_outcome") or ""
    if coverage:
        if coverage not in _COVERAGE_ALIAS:
            # No pipeline equivalent. Kept verbatim so the disagreement is real rather than
            # manufactured by an invented alias.
            unaliased[coverage] = unaliased.get(coverage, 0) + 1
        out.append(
            _label(
                case,
                LabelledAxis.COVERAGE,
                _COVERAGE_ALIAS.get(coverage, coverage),
                row,
                independent=True,
            )
        )

    if row.get("gold_ready_retrieval") == "yes":
        # A row with no expected reference id and a `yes` flag would be a contradiction; the
        # supplied data has none, and the guard keeps a future file honest.
        target = row.get("expected_reference_id") or None
        if target:
            out.append(_label(case, LabelledAxis.REFERENCE_TARGET, target, row, independent=True))
    else:
        note("retrieval")

    return out


def _pair_labels(row: Mapping[str, str], occurrence_id: str) -> list[GoldLabel]:
    """Dimension, relation and transformation labels from one pair row."""
    target = row["reference_id"]
    case = f"{occurrence_id}|{target}"
    out: list[GoldLabel] = []

    for column, dimension in _DIMENSION_COLUMNS.items():
        state = row.get(column)
        if not state:
            continue
        out.append(
            _label(
                case,
                LabelledAxis.DIMENSION,
                state,
                row,
                # The adjudicator recorded these before seeing any pipeline output: the
                # pipeline had produced no dimension state other than `unknown` when the
                # reference tables were written.
                independent=True,
                dimension_id=dimension,
                target_standard_id=target,
            )
        )

    # An empty expected_relation with decision_outcome=abstain is a gold abstention, not a
    # missing label. It is recorded as value None so the metrics count it as "the correct
    # answer is to assert nothing".
    out.append(
        _label(
            case,
            LabelledAxis.RELATION,
            row.get("expected_relation") or None,
            row,
            independent=True,
            target_standard_id=target,
        )
    )
    if row.get("transformation_outcome"):
        out.append(
            _label(
                case,
                LabelledAxis.TRANSFORMATION_OUTCOME,
                row["transformation_outcome"],
                row,
                independent=True,
                target_standard_id=target,
            )
        )
    if row.get("transformation_rule_id"):
        out.append(
            _label(
                case,
                LabelledAxis.TRANSFORMATION_RULE,
                row["transformation_rule_id"],
                row,
                independent=True,
                target_standard_id=target,
            )
        )
    return out


def pair_gold_rows(pair_csv: str | Path) -> Sequence[dict[str, str]]:
    """The pair table verbatim, for the predicate check and the disagreement report."""
    return _read(pair_csv)
