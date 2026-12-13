"""Structural parsing of the workbook.

These tests cover the layer that turns sheets into row mappings. Every failure here is a
:class:`WorkbookStructureError` — the artefact is malformed — as distinct from a content
inconsistency, which is a validation error (Stage 2 requirement 11).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.reference_model.exceptions import WorkbookStructureError
from ovg_crf_mapper.reference_model.workbook_schema import (
    REQUIRED_SHEETS,
    read_workbook_tables,
)
from tests.support.workbook import WORKBOOK_PATH, write_workbook


class TestRealWorkbook:
    def test_every_required_sheet_is_read(self) -> None:
        tables, sheets = read_workbook_tables(WORKBOOK_PATH)
        assert set(tables) == {spec.name for spec in REQUIRED_SHEETS}
        assert len(sheets) == 28

    def test_standard_items_header_is_found_below_a_title_row(self) -> None:
        """Row 1 is a title; the header is row 2.

        Assuming row 1 would read the title as a header and produce nameless columns.
        """
        tables, _ = read_workbook_tables(WORKBOOK_PATH)
        rows = tables["Standard_Items"]
        assert len(rows) == 140
        assert rows[0]["standard_id"] == "OVG-DMG-001"

    def test_cells_are_trimmed_and_blanks_become_none(self) -> None:
        tables, _ = read_workbook_tables(WORKBOOK_PATH)
        first = tables["Standard_Items"][0]
        assert first["preferred_label"] == "Participant study identifier"
        assert first["domain_secondary"] is None

    def test_optional_columns_are_read_when_present(self) -> None:
        tables, _ = read_workbook_tables(WORKBOOK_PATH)
        assert tables["Standard_Items"][0]["match_pattern_use"] == "evidence_only"

    def test_the_workbook_is_not_modified(self) -> None:
        """Loading must leave the artefact byte-identical."""
        from ovg_crf_mapper.provenance.hashing import hash_file

        before = hash_file(WORKBOOK_PATH)
        read_workbook_tables(WORKBOOK_PATH)
        assert hash_file(WORKBOOK_PATH) == before


class TestStructuralFailures:
    def test_a_missing_file_is_a_structure_error(self, tmp_path: Path) -> None:
        with pytest.raises(WorkbookStructureError, match="not found"):
            read_workbook_tables(tmp_path / "absent.xlsx")

    def test_a_non_workbook_file_is_a_structure_error(self, tmp_path: Path) -> None:
        broken = tmp_path / "broken.xlsx"
        broken.write_bytes(b"this is not a workbook")
        with pytest.raises(WorkbookStructureError, match="could not be opened"):
            read_workbook_tables(broken)

    def test_a_missing_sheet_names_the_sheet(self, tmp_path: Path) -> None:
        path = write_workbook(tmp_path, drop_sheets={"Dimensions"})
        with pytest.raises(WorkbookStructureError, match="missing required sheet"):
            read_workbook_tables(path)

    def test_a_missing_required_column_names_the_column(self, tmp_path: Path) -> None:
        path = write_workbook(tmp_path, drop_columns={"Dimensions": {"adjudicator_verdicts"}})
        with pytest.raises(WorkbookStructureError, match="adjudicator_verdicts"):
            read_workbook_tables(path)

    def test_an_empty_sheet_is_a_structure_error(self, tmp_path: Path) -> None:
        path = write_workbook(tmp_path, empty_sheets={"Item_Statuses"})
        with pytest.raises(WorkbookStructureError, match="Item_Statuses"):
            read_workbook_tables(path)

    def test_a_header_below_the_search_window_is_reported(self, tmp_path: Path) -> None:
        path = write_workbook(tmp_path, title_rows={"Value_Sets": 6})
        with pytest.raises(WorkbookStructureError, match="no header row found"):
            read_workbook_tables(path)


class TestHeaderTolerance:
    def test_a_trailing_asterisk_on_a_header_is_ignored(self, tmp_path: Path) -> None:
        """Some templates mark required columns with '*'. It carries no data meaning."""
        path = write_workbook(tmp_path, asterisk_sheets={"Value_Sets"})
        tables, _ = read_workbook_tables(path)
        assert tables["Value_Sets"][0]["value_set_id"] == "OVG-VS-YESNO"

    def test_blank_spacer_rows_are_skipped(self, tmp_path: Path) -> None:
        path = write_workbook(tmp_path, blank_row_sheets={"Item_Statuses"})
        tables, _ = read_workbook_tables(path)
        assert all(any(v for v in row.values()) for row in tables["Item_Statuses"])


def test_the_real_workbook_and_the_synthetic_fixture_share_a_shape(tmp_path: Path) -> None:
    """The synthetic fixture must exercise the same reader as the real workbook.

    Without this, a fixture could drift into testing a shape the loader never meets.
    """
    real, _ = read_workbook_tables(WORKBOOK_PATH)
    synthetic, _ = read_workbook_tables(write_workbook(tmp_path))
    assert set(real) == set(synthetic)
