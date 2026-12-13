"""Export a review package, and read reviewer decisions back in.

The export is what a curator actually works from, so it carries the source text beside the
proposal: an assertion identified only by ``OCC-redcap-1b77…`` cannot be reviewed. Every
automated conclusion is exported read-only; the reviewer fills three columns — action,
status, and rationale — and the import applies them through :func:`apply_review`, which is
where the human-only status rule is enforced.

A decision without a rationale is refused on import. The rationale is the audit trail; a
review that does not say why is a status change with no evidence behind it.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.governance import GovernedAssertion
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.governance.review import ReviewAction, ReviewDecision, apply_review

__all__ = [
    "DECISION_COLUMNS",
    "REVIEW_COLUMNS",
    "ReviewImportResult",
    "export_review_package",
    "load_review_decisions",
    "review_rows",
]

#: Read-only columns: what the pipeline concluded and what it was working from.
REVIEW_COLUMNS: tuple[str, ...] = (
    "assertion_id",
    "occurrence_id",
    "source_form",
    "source_component_id",
    "source_text",
    "component_kind",
    "typing_decision",
    "role",
    "domain",
    "intent",
    "coverage_outcome",
    "target_standard_id",
    "correspondence_relation",
    "decision_outcome",
    "transformation_outcome",
    "transformation_rule_id",
    "link_status",
    "review_reasons",
    "reference_model_version",
    "reference_model_checksum",
    "config_hash",
)

#: Columns the reviewer fills in. Empty means "not reviewed", which is not a decision.
DECISION_COLUMNS: tuple[str, ...] = ("review_action", "review_status", "review_rationale")


def _text_for(occurrence: SourceOccurrence | None) -> str:
    if occurrence is None:
        return ""
    return occurrence.source_text_original or occurrence.source_text_normalised or ""


def review_rows(
    assertions: Sequence[GovernedAssertion],
    occurrences: Mapping[str, SourceOccurrence] | None = None,
) -> tuple[dict[str, str], ...]:
    """One row per assertion, in the export's column order.

    Values are stringified here rather than at the writer, so the XLSX, CSV, and JSON exports
    cannot disagree about what a column contains.
    """
    lookup = occurrences or {}
    rows: list[dict[str, str]] = []
    for assertion in assertions:
        occurrence = lookup.get(assertion.source_occurrence_id)
        classification = assertion.classification
        rows.append(
            {
                "assertion_id": assertion.assertion_id,
                "occurrence_id": assertion.source_occurrence_id,
                "source_form": occurrence.source_form if occurrence else "",
                "source_component_id": occurrence.source_component_id if occurrence else "",
                "source_text": _text_for(occurrence),
                "component_kind": assertion.component_typing.component_kind.value,
                "typing_decision": assertion.component_typing.decision.value,
                "role": (classification.role.label or "") if classification else "",
                "domain": (classification.domain.label or "") if classification else "",
                "intent": (classification.intent.label or "") if classification else "",
                "coverage_outcome": (
                    assertion.coverage.outcome.value if assertion.coverage else ""
                ),
                "target_standard_id": assertion.target_standard_id or "",
                "correspondence_relation": (
                    (assertion.correspondence.relation or "") if assertion.correspondence else ""
                ),
                "decision_outcome": (
                    assertion.correspondence.decision_outcome.value
                    if assertion.correspondence
                    else ""
                ),
                "transformation_outcome": (
                    assertion.transformation.final_transformation_outcome
                    if assertion.transformation
                    else ""
                ),
                "transformation_rule_id": (
                    (assertion.transformation.candidate_rule_id or "")
                    if assertion.transformation
                    else ""
                ),
                "link_status": assertion.link_status,
                "review_reasons": "; ".join(r.value for r in assertion.review_reasons),
                "reference_model_version": assertion.reference_model_version or "",
                "reference_model_checksum": assertion.reference_model_checksum or "",
                "config_hash": assertion.config_hash or "",
                "review_action": "",
                "review_status": "",
                "review_rationale": "",
            }
        )
    return tuple(rows)


def export_review_package(
    assertions: Sequence[GovernedAssertion],
    path: str | Path,
    *,
    occurrences: Mapping[str, SourceOccurrence] | None = None,
    fmt: str = "xlsx",
) -> Path:
    """Write a review package.

    ``xlsx`` is the working format for curators; ``csv`` and ``json`` exist because a review
    package that can only be opened in one application is not an auditable artefact.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = review_rows(assertions, occurrences)
    columns = (*REVIEW_COLUMNS, *DECISION_COLUMNS)

    match fmt:
        case "xlsx":
            _write_xlsx(rows, columns, target)
        case "csv":
            with target.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(columns))
                writer.writeheader()
                writer.writerows(rows)
        case "json":
            target.write_text(
                json.dumps(list(rows), indent=2, ensure_ascii=False), encoding="utf-8"
            )
        case _:
            raise ValueError(f"unsupported review format {fmt!r}; expected xlsx, csv, or json.")
    return target


def _write_xlsx(rows: Sequence[Mapping[str, str]], columns: Sequence[str], target: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    if sheet is None:  # pragma: no cover - openpyxl always creates one
        sheet = workbook.create_sheet()
    sheet.title = "review"

    sheet.append(list(columns))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append([row.get(column, "") for column in columns])

    # A curator scrolls hundreds of rows; without this the header is gone by row 30.
    sheet.freeze_panes = "A2"
    for index, column in enumerate(columns, start=1):
        width = (
            max(len(column), *(len(row.get(column, "")) for row in rows)) if rows else len(column)
        )
        sheet.column_dimensions[get_column_letter(index)].width = min(max(width + 2, 10), 60)
    workbook.save(target)


class ReviewImportResult:
    """What an imported review package changed, and what it could not."""

    def __init__(
        self,
        applied: tuple[GovernedAssertion, ...],
        skipped: tuple[str, ...],
        rejected: tuple[tuple[str, str], ...],
    ) -> None:
        self.applied = applied
        self.skipped = skipped
        self.rejected = rejected

    @property
    def summary(self) -> str:
        return (
            f"{len(self.applied)} applied, {len(self.skipped)} without a decision, "
            f"{len(self.rejected)} refused"
        )


def _read_rows(path: Path) -> list[dict[str, str]]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [{str(k): "" if v is None else str(v) for k, v in row.items()} for row in raw]
    if suffix == ".csv":
        with path.open(encoding="utf-8", newline="") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        sheet = workbook["review"] if "review" in workbook.sheetnames else workbook.worksheets[0]
        iterator = sheet.iter_rows(values_only=True)
        header = [str(value) if value is not None else "" for value in next(iterator)]
        rows: list[dict[str, str]] = []
        for values in iterator:
            rows.append(
                {
                    key: "" if value is None else str(value)
                    for key, value in zip(header, values, strict=False)
                }
            )
        workbook.close()
        return rows
    raise ValueError(f"unsupported review file {path.suffix!r}; expected .xlsx, .csv, or .json.")


def load_review_decisions(
    path: str | Path,
    assertions: Iterable[GovernedAssertion],
    *,
    reviewer: Actor,
    reviewed_at: datetime | None = None,
) -> ReviewImportResult:
    """Apply the decisions in a review file to the assertions they name.

    Rows with no action are skipped rather than treated as approvals. A row naming an
    assertion that is not present, or omitting a rationale, or asking for a human-only status
    from automation, is refused with its reason kept — never applied partially.
    """
    by_id = {assertion.assertion_id: assertion for assertion in assertions}
    when = reviewed_at or datetime.now(UTC)

    applied: list[GovernedAssertion] = []
    skipped: list[str] = []
    rejected: list[tuple[str, str]] = []

    for row in _read_rows(Path(path)):
        assertion_id = (row.get("assertion_id") or "").strip()
        action_text = (row.get("review_action") or "").strip().lower()
        status = (row.get("review_status") or "").strip()
        rationale = (row.get("review_rationale") or "").strip()

        if not assertion_id:
            continue
        if not action_text:
            skipped.append(assertion_id)
            continue

        assertion = by_id.get(assertion_id)
        if assertion is None:
            rejected.append((assertion_id, "no assertion with this id is under review"))
            continue
        if action_text not in set(ReviewAction):
            rejected.append(
                (
                    assertion_id,
                    f"{action_text!r} is not a review action; expected one of "
                    f"{sorted(a.value for a in ReviewAction)}",
                )
            )
            continue
        if not status:
            rejected.append((assertion_id, "a decision must name the status it moves to"))
            continue
        if not rationale:
            rejected.append((assertion_id, "a decision must record why; the rationale is empty"))
            continue

        try:
            decision = ReviewDecision(
                assertion_id=assertion_id,
                action=ReviewAction(action_text),
                target_status=status,
                rationale=rationale,
                reviewer=reviewer,
                reviewed_at=when,
                amendments=(
                    _amendments(row, assertion) if action_text == ReviewAction.AMEND else {}
                ),
            )
            applied.append(apply_review(assertion, decision))
        except ValueError as error:
            rejected.append((assertion_id, str(error)))

    return ReviewImportResult(tuple(applied), tuple(skipped), tuple(rejected))


def _amendments(row: Mapping[str, str], assertion: GovernedAssertion) -> dict[str, Any]:
    """The values the reviewer actually changed.

    Only the classification axes and the link target are amendable. A dimension state or a
    derived relation is not corrected by typing over it: those follow from the assessment, and
    changing one without changing its basis would leave an assertion whose own evidence
    contradicts it.

    Compared against the exported values rather than taken at face value, so an amendment
    records what moved rather than restating the whole row.
    """
    exported = review_rows([assertion])[0]
    amendable = ("role", "domain", "intent", "target_standard_id")
    changed = {
        column: row[column].strip()
        for column in amendable
        if (row.get(column) or "").strip() and row[column].strip() != exported[column]
    }
    if not changed:
        # An amend that changes nothing is a status change wearing the wrong label. Saying so
        # is better than recording an amendment with an empty diff.
        raise ValueError(
            "an amend decision must change one of role, domain, intent, or "
            "target_standard_id; none of them differs from the exported value."
        )
    return changed
