"""Read an OpenClinica 3 CRF template workbook.

Handles both legacy ``.xls`` (BIFF, via ``xlrd``) and ``.xlsx`` (via ``openpyxl``), because
the repository holds both.

Two template conventions are accommodated. Headers may carry a trailing ``*`` marking a
required column — one supplied fixture uses it and the other does not — and the ``*`` carries
no data meaning. And sheets may be absent from older templates.

Encoding is recorded, never guessed at silently. Both supplied fixtures declare codepage
1200 (UTF-16LE) and decode cleanly; a legacy single-byte codepage is reported as an encoding
finding so the interpretation is visible. Decoding never uses a replacing error handler.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ovg_crf_mapper.adapters.base import SourceImportError

__all__ = [
    "CRF_SHEETS",
    "WorkbookContent",
    "normalise_header",
    "read_crf_workbook",
]

#: Sheets an OpenClinica CRF template may carry. Only ``Items`` is indispensable.
CRF_SHEETS: tuple[str, ...] = ("CRF", "Sections", "Groups", "Items", "Instructions")

#: Codepages that identify a legacy single-byte encoding rather than Unicode.
_LEGACY_CODEPAGES: frozenset[int] = frozenset({1250, 1251, 1252, 1253, 1254, 1255, 1256, 10000})


@dataclass(frozen=True)
class WorkbookContent:
    """Parsed sheets, plus what was observed about the file itself."""

    sheets: Mapping[str, tuple[Mapping[str, str | None], ...]]
    sheet_names: tuple[str, ...]
    headers: Mapping[str, tuple[str, ...]]
    declared_encoding: str | None
    codepage: int | None
    format: str

    @property
    def is_legacy_encoding(self) -> bool:
        return self.codepage in _LEGACY_CODEPAGES

    def rows(self, sheet: str) -> tuple[Mapping[str, str | None], ...]:
        return self.sheets.get(sheet, ())

    def columns(self, sheet: str) -> tuple[str, ...]:
        return self.headers.get(sheet, ())


def normalise_header(value: object) -> str:
    """Normalise a header cell.

    A trailing ``*`` marks a required column in the OpenClinica template and is not part of
    the name. Stripping it lets one reader handle both supplied fixtures, one of which uses
    the convention and one of which does not.
    """
    if value is None:
        return ""
    return str(value).strip().rstrip("*").strip()


def _cell(value: object) -> str | None:
    """Trim a cell to text, or ``None`` when genuinely empty.

    Floats that are whole numbers are rendered without a trailing ``.0``: spreadsheet
    readers return numeric cells as floats, and ``REQUIRED`` reading ``1.0`` instead of ``1``
    would corrupt a code comparison later.
    """
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value).strip()
    return text or None


def _tabulate(
    header_row: Sequence[object], data_rows: Sequence[Sequence[object]]
) -> tuple[tuple[Mapping[str, str | None], ...], tuple[str, ...]]:
    columns = [normalise_header(cell) for cell in header_row]
    named = [(index, name) for index, name in enumerate(columns) if name]
    records: list[Mapping[str, str | None]] = []
    for row in data_rows:
        record = {name: _cell(row[index]) if index < len(row) else None for index, name in named}
        if all(value is None for value in record.values()):
            continue
        records.append(record)
    return tuple(records), tuple(name for _, name in named)


def _read_xls(path: Path) -> WorkbookContent:
    import xlrd

    try:
        workbook = xlrd.open_workbook(path)
    except Exception as error:
        raise SourceImportError(
            f"{path.name} could not be read as a legacy .xls: {error}"
        ) from error

    sheets: dict[str, tuple[Mapping[str, str | None], ...]] = {}
    headers: dict[str, tuple[str, ...]] = {}
    for name in workbook.sheet_names():
        sheet = workbook.sheet_by_name(name)
        if sheet.nrows == 0:
            continue
        rows = [sheet.row_values(index) for index in range(sheet.nrows)]
        records, columns = _tabulate(rows[0], rows[1:])
        sheets[name] = records
        headers[name] = columns

    return WorkbookContent(
        sheets=sheets,
        sheet_names=tuple(workbook.sheet_names()),
        headers=headers,
        declared_encoding=workbook.encoding,
        codepage=workbook.codepage,
        format="xls",
    )


def _read_xlsx(path: Path) -> WorkbookContent:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as error:
        raise SourceImportError(f"{path.name} could not be read as .xlsx: {error}") from error

    try:
        sheets: dict[str, tuple[Mapping[str, str | None], ...]] = {}
        headers: dict[str, tuple[str, ...]] = {}
        for name in workbook.sheetnames:
            rows = [list(row) for row in workbook[name].iter_rows(values_only=True)]
            if not rows:
                continue
            records, columns = _tabulate(rows[0], rows[1:])
            sheets[name] = records
            headers[name] = columns
        return WorkbookContent(
            sheets=sheets,
            sheet_names=tuple(workbook.sheetnames),
            headers=headers,
            # .xlsx is XML and always Unicode; there is no per-file codepage to record.
            declared_encoding="utf-8",
            codepage=None,
            format="xlsx",
        )
    finally:
        workbook.close()


def read_crf_workbook(path: Path) -> WorkbookContent:
    """Read a CRF template, choosing the reader by file extension."""
    if not path.is_file():
        raise SourceImportError(f"CRF template not found: {path}")

    suffix = path.suffix.casefold()
    if suffix == ".xls":
        content = _read_xls(path)
    elif suffix in {".xlsx", ".xlsm"}:
        content = _read_xlsx(path)
    else:
        raise SourceImportError(
            f"{path.name}: unsupported CRF template format {suffix!r}. Supported: .xls, .xlsx."
        )

    if "Items" not in content.sheets:
        raise SourceImportError(
            f"{path.name} has no 'Items' sheet; it does not appear to be an OpenClinica CRF "
            "template."
        )
    return content
