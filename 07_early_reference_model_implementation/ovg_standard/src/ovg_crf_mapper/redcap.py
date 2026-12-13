from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.text_utils import strip_html

NON_DATA_FIELD_TYPES = frozenset({"descriptive", "file", "sql"})

_COLUMN_MAP: dict[str, str] = {
    "Variable / Field Name": "variable",
    "Form Name": "form",
    "Section Header": "section",
    "Field Type": "field_type",
    "Field Label": "label",
    "Choices, Calculations, OR Slider Labels": "choices",
    "Field Note": "field_note",
    "Text Validation Type OR Show Slider Number": "validation",
    "Identifier?": "identifier",
    "Branching Logic (Show field only if...)": "branching_logic",
}

_REQUIRED_COLUMNS = frozenset(_COLUMN_MAP.keys())


def is_non_data_field(field: SourceField) -> bool:
    """True for descriptive / file / sql fields that are not mappable items."""
    return field.field_type.strip().lower() in NON_DATA_FIELD_TYPES


def is_section_header_only(field: SourceField) -> bool:
    """Section header rows with no field label text."""
    if field.label.strip():
        return False
    return bool(field.section and field.section.strip())


def _cell(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    return text


def _parse_identifier(value: Any) -> bool:
    text = _cell(value)
    if text is None:
        return False
    return text.lower() in {"y", "yes", "1", "true"}


def _dataframe_to_fields(df: pd.DataFrame) -> list[SourceField]:
    missing = _REQUIRED_COLUMNS - set(df.columns)
    if missing:
        names = ", ".join(sorted(missing))
        raise ValueError(f"REDCap dictionary missing required columns: {names}")

    fields: list[SourceField] = []
    for row in df.itertuples(index=False):
        record = dict(zip(df.columns, row))
        variable = _cell(record["Variable / Field Name"])
        if not variable:
            continue
        raw_label = _cell(record["Field Label"]) or ""
        fields.append(
            SourceField(
                variable=variable,
                form=_cell(record["Form Name"]) or "",
                section=_cell(record["Section Header"]),
                field_type=_cell(record["Field Type"]) or "",
                label=strip_html(raw_label),
                label_raw=raw_label or None,
                choices=_cell(record["Choices, Calculations, OR Slider Labels"]),
                field_note=_cell(record["Field Note"]),
                validation=_cell(record["Text Validation Type OR Show Slider Number"]),
                branching_logic=_cell(
                    record["Branching Logic (Show field only if...)"]
                ),
                identifier=_parse_identifier(record["Identifier?"]),
            )
        )
    return fields


def parse_redcap_csv(path: str | Path) -> list[SourceField]:
    """Parse a REDCap data dictionary CSV export."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    return _dataframe_to_fields(df)


def parse_redcap_xlsx(path: str | Path) -> list[SourceField]:
    """Parse a REDCap data dictionary Excel export."""
    df = pd.read_excel(path, dtype=str, engine="openpyxl")
    return _dataframe_to_fields(df)


def parse_redcap_dictionary(path: str | Path) -> list[SourceField]:
    """Parse a REDCap data dictionary (.csv or .xlsx)."""
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        return parse_redcap_csv(path)
    if suffix in {".xlsx", ".xls"}:
        return parse_redcap_xlsx(path)
    raise ValueError(f"Unsupported dictionary format: {suffix}")
