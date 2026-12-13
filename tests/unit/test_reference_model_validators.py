"""Workbook content validation.

Every case here is a *content* inconsistency, distinct from a structural parsing failure.
Errors prevent loading; warnings and info are reported and retained, because the loader
reports inconsistencies rather than resolving them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.reference_model.exceptions import (
    WorkbookStructureError,
    WorkbookValidationError,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.reference_model.models import Severity
from tests.support.workbook import base_sheets, write_workbook


def load_with(tmp_path: Path, sheets: dict) -> object:
    return load_reference_model(write_workbook(tmp_path, sheets=sheets))


def replace_rows(sheets: dict, name: str, rows: tuple) -> dict:
    columns, _ = sheets[name]
    sheets[name] = (columns, rows)
    return sheets


class TestReferentialIntegrity:
    def test_a_dangling_value_set_reference_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Standard_Items"]
        broken = list(rows[0])
        broken[columns.index("value_set")] = "OVG-VS-DOES-NOT-EXIST"
        sheets = replace_rows(sheets, "Standard_Items", (tuple(broken), *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="unknown_value_set"):
            load_with(tmp_path, sheets)

    def test_an_unknown_module_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Standard_Items"]
        broken = list(rows[0])
        broken[columns.index("module")] = "ZZZ"
        sheets = replace_rows(sheets, "Standard_Items", (tuple(broken), *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="unknown_module"):
            load_with(tmp_path, sheets)

    @pytest.mark.parametrize(
        ("column", "code"),
        [("role", "unknown_role"), ("domain", "unknown_domain"), ("intent", "unknown_intent")],
    )
    def test_unknown_classification_values_are_errors(
        self, tmp_path: Path, column: str, code: str
    ) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Standard_Items"]
        broken = list(rows[0])
        broken[columns.index(column)] = "not_a_real_value"
        sheets = replace_rows(sheets, "Standard_Items", (tuple(broken), *rows[1:]))
        with pytest.raises(WorkbookValidationError, match=code):
            load_with(tmp_path, sheets)

    def test_an_unknown_secondary_domain_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Standard_Items"]
        broken = list(rows[0])
        broken[columns.index("domain_secondary")] = "not_a_domain"
        sheets = replace_rows(sheets, "Standard_Items", (tuple(broken), *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="unknown_domain"):
            load_with(tmp_path, sheets)

    def test_an_unknown_item_status_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Standard_Items"]
        broken = list(rows[0])
        broken[columns.index("item_status")] = "blessed"
        sheets = replace_rows(sheets, "Standard_Items", (tuple(broken), *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="unknown_item_status"):
            load_with(tmp_path, sheets)


class TestUniqueness:
    def test_a_duplicate_standard_id_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        _, rows = sheets["Standard_Items"]
        sheets = replace_rows(sheets, "Standard_Items", (rows[0], rows[0], *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="duplicate_identifier"):
            load_with(tmp_path, sheets)

    def test_a_duplicate_transformation_rule_id_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        _, rows = sheets["Transformation_Rules"]
        sheets = replace_rows(sheets, "Transformation_Rules", (rows[0], rows[0], *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="duplicate_identifier"):
            load_with(tmp_path, sheets)

    def test_a_duplicate_value_set_id_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        _, rows = sheets["Value_Sets"]
        sheets = replace_rows(sheets, "Value_Sets", (rows[0], rows[0], *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="duplicate_identifier"):
            load_with(tmp_path, sheets)


class TestDimensionStatesInRules:
    def test_a_rule_using_a_state_the_dimension_forbids_is_an_error(self, tmp_path: Path) -> None:
        """D2 does not permit 'overlapping'; a rule may not require it."""
        sheets = base_sheets()
        columns, rows = sheets["Correspondence_Rules"]
        broken = list(rows[0])
        broken[columns.index("D2")] = "overlapping"
        sheets = replace_rows(sheets, "Correspondence_Rules", (tuple(broken), *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="state_not_permitted_by_dimension"):
            load_with(tmp_path, sheets)

    def test_the_any_wildcard_is_not_treated_as_a_state(self, tmp_path: Path) -> None:
        model = load_with(tmp_path, base_sheets())
        rule = model.correspondence_rule("doesNotMatch")
        assert rule is not None
        assert rule.parsed_conditions == {}
        assert rule.wildcard_dimensions == {"D1", "D2", "D3", "D4", "D5", "D6"}

    def test_decision_outcome_prose_is_not_parsed_as_states(self, tmp_path: Path) -> None:
        """'insufficiently known' is prose, not a state vocabulary."""
        model = load_with(tmp_path, base_sheets())
        abstain = model.correspondence_rule("abstain")
        assert abstain is not None
        assert abstain.parsed_conditions == {}
        assert abstain.dimension_conditions_raw["D1"] == "insufficiently known"


class TestReservedValueGuard:
    """outOfScope is a coverage outcome and must never cross axes, even from the workbook."""

    def test_out_of_scope_as_a_relation_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        _, rows = sheets["Semantic_Link_Types"]
        sheets = replace_rows(
            sheets,
            "Semantic_Link_Types",
            (*rows, ("1 correspondence", "outOfScope", "source > reference", "…", "curated")),
        )
        with pytest.raises(WorkbookValidationError, match="reserved_value_used_as_relation"):
            load_with(tmp_path, sheets)

    def test_out_of_scope_as_a_dimension_state_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Dimensions"]
        broken = list(rows[0])
        broken[columns.index("adjudicator_verdicts")] = "same | outOfScope | unknown"
        sheets = replace_rows(sheets, "Dimensions", (tuple(broken), *rows[1:]))
        with pytest.raises(WorkbookValidationError, match="reserved_value_used_as_dimension_state"):
            load_with(tmp_path, sheets)

    def test_abstain_as_a_relation_is_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        _, rows = sheets["Semantic_Link_Types"]
        sheets = replace_rows(
            sheets,
            "Semantic_Link_Types",
            (*rows, ("1 correspondence", "abstain", "source > reference", "…", "curated")),
        )
        with pytest.raises(WorkbookValidationError, match="reserved_value_used_as_relation"):
            load_with(tmp_path, sheets)


class TestRelationVocabularyAgreement:
    def test_disagreement_between_the_two_sheets_is_an_error(self, tmp_path: Path) -> None:
        """Semantic_Link_Types and Correspondence_Rules must name the same relations."""
        sheets = base_sheets()
        _, rows = sheets["Semantic_Link_Types"]
        sheets = replace_rows(
            sheets,
            "Semantic_Link_Types",
            tuple(r for r in rows if r[1] != "closeMatch"),
        )
        with pytest.raises(WorkbookValidationError, match="relation_vocabulary_disagreement"):
            load_with(tmp_path, sheets)


class TestNonFatalFindings:
    def test_a_module_count_mismatch_is_a_warning_not_an_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Module_Catalogue"]
        wrong = list(rows[0])
        wrong[columns.index("items")] = 99
        sheets = replace_rows(sheets, "Module_Catalogue", (tuple(wrong), *rows[1:]))
        model = load_with(tmp_path, sheets)
        codes = {f.code: f.severity for f in model.report.findings}
        assert codes["module_item_count_mismatch"] is Severity.WARNING

    def test_a_pattern_used_for_more_than_evidence_is_a_warning(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Standard_Items"]
        leaky = list(rows[0])
        leaky[columns.index("match_pattern_use")] = "curated_link"
        sheets = replace_rows(sheets, "Standard_Items", (tuple(leaky), *rows[1:]))
        model = load_with(tmp_path, sheets)
        assert "match_pattern_use_not_evidence_only" in {f.code for f in model.report.findings}

    def test_a_dangling_transformation_reference_is_a_warning(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Standard_Items"]
        dangling = list(rows[0])
        dangling[columns.index("transformation_guidance")] = "TR-999 does not exist."
        sheets = replace_rows(sheets, "Standard_Items", (tuple(dangling), *rows[1:]))
        model = load_with(tmp_path, sheets)
        assert "dangling_transformation_reference" in {f.code for f in model.report.findings}

    def test_an_unused_value_set_is_info(self, tmp_path: Path) -> None:
        model = load_with(tmp_path, base_sheets())
        finding = next(f for f in model.report.findings if f.code == "value_set_unused")
        assert finding.severity is Severity.INFO

    def test_warnings_do_not_prevent_loading(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Module_Catalogue"]
        wrong = list(rows[0])
        wrong[columns.index("items")] = 99
        sheets = replace_rows(sheets, "Module_Catalogue", (tuple(wrong), *rows[1:]))
        model = load_with(tmp_path, sheets)
        assert model.report.ok is True
        assert model.report.warnings


class TestErrorKindsAreDistinct:
    """Requirement 11: structural parsing failures and content validation are separate."""

    def test_a_structural_failure_is_not_a_validation_error(self, tmp_path: Path) -> None:
        path = write_workbook(tmp_path, drop_sheets={"Value_Sets"})
        with pytest.raises(WorkbookStructureError):
            load_reference_model(path)

    def test_a_content_failure_is_not_a_structure_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        _, rows = sheets["Standard_Items"]
        sheets = replace_rows(sheets, "Standard_Items", (rows[0], rows[0]))
        with pytest.raises(WorkbookValidationError):
            load_with(tmp_path, sheets)

    def test_a_validation_error_carries_its_report(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        _, rows = sheets["Standard_Items"]
        sheets = replace_rows(sheets, "Standard_Items", (rows[0], rows[0]))
        with pytest.raises(WorkbookValidationError) as excinfo:
            load_with(tmp_path, sheets)
        assert excinfo.value.report is not None
        assert excinfo.value.report.errors

    def test_an_empty_classification_axis_is_a_validation_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        _, rows = sheets["Classification_Vocab"]
        sheets = replace_rows(
            sheets, "Classification_Vocab", tuple(r for r in rows if r[0] != "intent")
        )
        with pytest.raises(WorkbookValidationError, match="no values for axis 'intent'"):
            load_with(tmp_path, sheets)
