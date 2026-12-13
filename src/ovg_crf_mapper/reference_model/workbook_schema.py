"""Sheet specifications and raw table reading.

Header rows are located by looking for the required column names, not by assuming row 1.
``Standard_Items`` carries a title row above its header, and relying on position would
silently read that title as the header and produce 30 nameless columns.

Nothing here interprets meaning. It turns sheets into lists of row mappings, or fails with
a structural error.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ovg_crf_mapper.reference_model.exceptions import WorkbookStructureError

__all__ = [
    "MAX_HEADER_SEARCH_ROWS",
    "REQUIRED_SHEETS",
    "SheetSpec",
    "WorkbookTables",
    "read_workbook_tables",
]

#: How far down a sheet to look for the header row. Three is enough for the one sheet that
#: needs it while still failing fast on a sheet whose header is genuinely absent.
MAX_HEADER_SEARCH_ROWS = 5


@dataclass(frozen=True)
class SheetSpec:
    """One required sheet and the columns the loader depends on."""

    name: str
    required_columns: tuple[str, ...]
    #: Columns read when present but not required. Their absence is not an error.
    optional_columns: tuple[str, ...] = ()

    @property
    def all_columns(self) -> tuple[str, ...]:
        return (*self.required_columns, *self.optional_columns)


#: The sheets Stage 2 must load. The workbook contains further sheets (changelogs,
#: dashboards, adjudication instruments); they are deliberately not depended upon.
REQUIRED_SHEETS: tuple[SheetSpec, ...] = (
    SheetSpec("Framework_Version", ("version", "date", "status"), ("change", "author")),
    SheetSpec(
        "Module_Catalogue",
        ("module_code", "module"),
        ("description", "applicable_scope", "items", "indicative_evidence_fields"),
    ),
    SheetSpec(
        "Standard_Items",
        (
            "standard_id",
            "module",
            "item_kind",
            "canonical_name",
            "preferred_label",
            "definition",
            "role",
            "domain",
            "intent",
            "datatype",
            "value_set",
            "item_status",
        ),
        (
            "domain_secondary",
            "subject",
            "observation_mode",
            "unit",
            "temporal_frame",
            "temporal_reference",
            "applicability",
            "value_constraints",
            "external_alignment",
            "transformation_guidance",
            "curation_notes",
            "evidence_basis",
            "indicative_evidence_fields",
            "evidence_studies",
            "evidence_forms",
            "example_source_fields_indicative",
            "match_pattern",
            "match_pattern_use",
            "dimension_review_status",
        ),
    ),
    SheetSpec(
        "Classification_Vocab",
        ("axis", "value"),
        ("definition", "unit_of_assignment", "role_in_semantic_linking", "adjudication_note"),
    ),
    SheetSpec("Value_Sets", ("value_set_id", "name", "values"), ("use", "mapping_notes")),
    SheetSpec(
        "Dimensions",
        ("dimension", "name", "adjudicator_verdicts"),
        ("reference_property", "verdict_meaning", "role_in_correspondence", "typical_evidence"),
    ),
    SheetSpec(
        "Correspondence_Rules",
        ("relation_or_outcome", "type", "D1", "D2", "D3", "D4", "D5", "D6"),
        ("D4_decisive_mismatch", "additional_rule", "unknown_handling", "logic_expression"),
    ),
    SheetSpec(
        "Transformation_Rules",
        ("rule_id", "transform_kind", "rule", "rule_status"),
        (
            "source",
            "target",
            "applicability",
            "preconditions",
            "precondition_evidence",
            "reversible",
            "information_loss",
            "risk",
        ),
    ),
    SheetSpec(
        "Semantic_Link_Types",
        ("axis", "value"),
        ("direction", "meaning", "authority_required"),
    ),
    SheetSpec("Decision_Outcomes", ("stage", "outcome"), ("meaning", "denominator")),
    SheetSpec("Item_Statuses", ("item_status",), ("meaning",)),
    SheetSpec("Link_Statuses", ("link_status",), ("meaning",)),
    SheetSpec(
        "Source_Profile_Mapping",
        ("canonical_attribute",),
        ("semantic purpose", "REDCap source", "OpenClinica 3 source", "normalisation / caution"),
    ),
    SheetSpec("Scope_and_Use_Guidance", ("Step / section",), ("Guidance",)),
    SheetSpec(
        "Coverage_Gap_Decisions",
        ("evidence / gap", "decision"),
        ("development evidence", "reference item(s) / handling", "rationale"),
    ),
)

#: Sheet name -> rows, each row a mapping from column name to cell text (or ``None``).
WorkbookTables = Mapping[str, tuple[Mapping[str, str | None], ...]]


def _cell_text(value: Any) -> str | None:
    """Normalise a cell to trimmed text, or ``None`` when genuinely empty.

    Trailing and leading whitespace is authoring noise. An empty string becomes ``None`` so
    "absent" and "blank" are one state downstream rather than two.
    """
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalise_header(value: Any) -> str:
    """Normalise a header cell for matching.

    A trailing ``*`` marks a required column in some templates and carries no data meaning.
    Stripping it here keeps the same loader working across authoring conventions.
    """
    if value is None:
        return ""
    return str(value).strip().rstrip("*").strip()


def _find_header_row(rows: Sequence[Sequence[Any]], spec: SheetSpec) -> tuple[int, dict[str, int]]:
    """Locate the header row by required column names.

    Returns the row index and a column-name to column-index map. Raises when no row within
    :data:`MAX_HEADER_SEARCH_ROWS` carries every required column.
    """
    best_missing: set[str] | None = None
    for index, row in enumerate(rows[:MAX_HEADER_SEARCH_ROWS]):
        headers = {_normalise_header(cell): position for position, cell in enumerate(row)}
        headers.pop("", None)
        missing = set(spec.required_columns) - set(headers)
        if not missing:
            return index, {name: headers[name] for name in spec.all_columns if name in headers}
        if best_missing is None or len(missing) < len(best_missing):
            best_missing = missing

    raise WorkbookStructureError(
        f"sheet {spec.name!r}: no header row found in the first {MAX_HEADER_SEARCH_ROWS} "
        f"rows. Closest candidate was missing required column(s): "
        f"{sorted(best_missing or set(spec.required_columns))}."
    )


def read_workbook_tables(path: str | Path) -> tuple[WorkbookTables, tuple[str, ...]]:
    """Read every required sheet into row mappings.

    Returns the tables and the workbook's full sheet-name list, the latter so the manifest
    can record what else was present without depending on it.

    The workbook is opened read-only and is never written. Formula cells are read as their
    cached values, because the reference model is configuration rather than a calculation.
    """
    workbook_path = Path(path)
    if not workbook_path.is_file():
        raise WorkbookStructureError(f"reference workbook not found: {workbook_path}")

    try:
        workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    except Exception as error:  # openpyxl raises a wide range for a corrupt archive
        raise WorkbookStructureError(
            f"reference workbook could not be opened: {workbook_path} ({error})"
        ) from error

    try:
        sheet_names = tuple(workbook.sheetnames)
        missing_sheets = [spec.name for spec in REQUIRED_SHEETS if spec.name not in sheet_names]
        if missing_sheets:
            raise WorkbookStructureError(
                f"reference workbook is missing required sheet(s): {sorted(missing_sheets)}."
            )

        tables: dict[str, tuple[Mapping[str, str | None], ...]] = {}
        for spec in REQUIRED_SHEETS:
            rows = [list(row) for row in workbook[spec.name].iter_rows(values_only=True)]
            if not rows:
                raise WorkbookStructureError(f"sheet {spec.name!r} is empty.")

            header_index, columns = _find_header_row(rows, spec)
            records: list[Mapping[str, str | None]] = []
            for row in rows[header_index + 1 :]:
                record = {
                    name: _cell_text(row[position]) if position < len(row) else None
                    for name, position in columns.items()
                }
                # Skip blank spacer rows rather than emitting empty records.
                if all(value is None for value in record.values()):
                    continue
                records.append(record)
            tables[spec.name] = tuple(records)
        return tables, sheet_names
    finally:
        workbook.close()
