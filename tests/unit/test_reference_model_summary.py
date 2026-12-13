"""The validated reference-model summary (plan Stage 2 acceptance)."""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.reference_model.loader import build_manifest, load_reference_model
from ovg_crf_mapper.reference_model.summary import format_summary, main
from tests.support.workbook import WORKBOOK_PATH, base_sheets, write_workbook


@pytest.fixture(scope="module")
def summary() -> str:
    return format_summary(build_manifest(load_reference_model(WORKBOOK_PATH)))


class TestSummaryContent:
    def test_it_names_the_version_and_freeze_state(self, summary: str) -> None:
        assert "1.7-RC1" in summary
        assert "NOT FROZEN" in summary

    def test_it_never_presents_a_candidate_as_frozen(self, summary: str) -> None:
        assert "(frozen)" not in summary

    def test_it_shows_the_checksum_in_full(self, summary: str) -> None:
        from ovg_crf_mapper.provenance.hashing import hash_file

        assert hash_file(WORKBOOK_PATH) in summary

    def test_it_reports_counts(self, summary: str) -> None:
        assert "reference items     140" in summary
        assert "16 executable" in summary

    def test_it_names_rules_that_are_not_executable(self, summary: str) -> None:
        assert "TR-015" in summary
        assert "never applied" in summary

    def test_it_shows_every_finding(self, summary: str) -> None:
        """A summary that hid a warning would misrepresent what was loaded."""
        assert "mixed_state_separators" in summary
        assert "framework_status_interpreted_from_prose" in summary

    def test_it_reports_framework_compatibility(self, summary: str) -> None:
        assert "framework compat    ok" in summary
        assert "D4q" in summary


class TestEntryPoint:
    def test_a_valid_workbook_exits_zero(self, capsys) -> None:
        assert main([str(WORKBOOK_PATH)]) == 0
        assert "1.7-RC1" in capsys.readouterr().out

    def test_no_argument_is_a_usage_error(self, capsys) -> None:
        assert main([]) == 2
        assert "usage:" in capsys.readouterr().err

    def test_a_load_failure_names_the_failure_kind(self, tmp_path: Path, capsys) -> None:
        path = write_workbook(tmp_path, drop_sheets={"Dimensions"})
        assert main([str(path)]) == 1
        assert "WorkbookStructureError" in capsys.readouterr().err

    def test_a_framework_conflict_is_reported_as_such(self, tmp_path: Path, capsys) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Dimensions"]
        sheets["Dimensions"] = (
            columns,
            (*rows, ("D9", "Extra", "…", "same | different | unknown", "…", "…", "…")),
        )
        assert main([str(write_workbook(tmp_path, sheets=sheets))]) == 1
        assert "FrameworkCompatibilityError" in capsys.readouterr().err
