from pathlib import Path

import pandas as pd
import pytest

from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.redcap import (
    NON_DATA_FIELD_TYPES,
    is_non_data_field,
    parse_redcap_csv,
    parse_redcap_dictionary,
    parse_redcap_xlsx,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MINIMAL_CSV = FIXTURES / "minimal_redcap.csv"
MINIMAL_XLSX = FIXTURES / "minimal_redcap.xlsx"
SAMPLE_CSV = (
    Path(__file__).resolve().parents[1]
    / "data/inputs/study_data_dictionary.csv"
)


@pytest.fixture(scope="module")
def minimal_xlsx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build xlsx from minimal CSV once per test module."""
    if MINIMAL_XLSX.exists():
        return MINIMAL_XLSX
    fields = parse_redcap_csv(MINIMAL_CSV)
    assert fields
    df = pd.read_csv(MINIMAL_CSV, dtype=str)
    out = tmp_path_factory.mktemp("fixtures") / "minimal_redcap.xlsx"
    df.to_excel(out, index=False, engine="openpyxl")
    return out


def test_parse_minimal_csv() -> None:
    fields = parse_redcap_csv(MINIMAL_CSV)
    assert len(fields) == 5
    by_var = {f.variable: f for f in fields}
    assert by_var["study_id"].field_type == "text"
    assert by_var["study_id"].form == "demo"
    assert by_var["study_id"].section is None
    assert by_var["had_fever"].choices == "1, Yes | 0, No"
    assert by_var["had_fever"].label == "Pyrexia > 37.5C ?"


def test_parse_minimal_xlsx(minimal_xlsx: Path) -> None:
    fields = parse_redcap_xlsx(minimal_xlsx)
    assert len(fields) == 5
    assert {f.variable for f in fields} == {
        "study_id",
        "icf_header",
        "had_fever",
        "lab_file",
        "dyn_field",
    }


def test_parse_dictionary_dispatches(minimal_xlsx: Path) -> None:
    csv_fields = parse_redcap_dictionary(MINIMAL_CSV)
    xlsx_fields = parse_redcap_dictionary(minimal_xlsx)
    assert [f.variable for f in csv_fields] == [f.variable for f in xlsx_fields]


def test_non_data_field_types() -> None:
    assert NON_DATA_FIELD_TYPES == frozenset({"descriptive", "file", "sql"})


def test_is_non_data_field_flags() -> None:
    fields = parse_redcap_csv(MINIMAL_CSV)
    by_var = {f.variable: f for f in fields}
    assert is_non_data_field(by_var["icf_header"])
    assert is_non_data_field(by_var["lab_file"])
    assert is_non_data_field(by_var["dyn_field"])
    assert not is_non_data_field(by_var["study_id"])
    assert not is_non_data_field(by_var["had_fever"])


def test_sample_csv_descriptive_count() -> None:
    fields = parse_redcap_csv(SAMPLE_CSV)
    assert len(fields) == 633
    descriptive = [f for f in fields if f.field_type.lower() == "descriptive"]
    assert len(descriptive) == 184
    assert all(is_non_data_field(f) for f in descriptive)


def test_sample_csv_identifier_fields() -> None:
    fields = parse_redcap_csv(SAMPLE_CSV)
    flagged = [f for f in fields if f.identifier]
    assert len(flagged) == 3
    assert all(isinstance(f, SourceField) for f in flagged)


def test_unsupported_format() -> None:
    with pytest.raises(ValueError, match="Unsupported"):
        parse_redcap_dictionary(MINIMAL_CSV.with_suffix(".json"))
