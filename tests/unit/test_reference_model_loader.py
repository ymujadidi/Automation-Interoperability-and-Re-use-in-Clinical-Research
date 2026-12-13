"""Loading, binding, and manifest generation.

Fixture-specific counts (140 items, 16 modules, 17 rules) are asserted here against the
supplied v1.7-RC1 workbook. They are properties of that file, deliberately kept out of the
package: no count in ``src/`` is a code constant.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ovg_crf_mapper.config.settings import (
    GovernancePolicy,
    ReferenceModelSettings,
    SemanticPolicy,
    Settings,
)
from ovg_crf_mapper.contracts.enums import DimensionId, VocabularyAxis
from ovg_crf_mapper.provenance.hashing import hash_file
from ovg_crf_mapper.reference_model.exceptions import (
    FrameworkCompatibilityError,
    PolicyReferenceError,
    WorkbookValidationError,
)
from ovg_crf_mapper.reference_model.loader import (
    LOADER_VERSION,
    build_manifest,
    load_reference_model,
)
from ovg_crf_mapper.reference_model.models import Severity
from tests.support.workbook import WORKBOOK_PATH, base_sheets, write_workbook

# --- properties of the supplied v1.7-RC1 fixture, not of the code ----------------------
FIXTURE_ITEM_COUNT = 140
FIXTURE_MODULE_COUNT = 16
FIXTURE_VALUE_SET_COUNT = 26
FIXTURE_TRANSFORMATION_RULE_COUNT = 17
FIXTURE_ROLE_COUNT = 12
FIXTURE_DOMAIN_COUNT = 24
FIXTURE_INTENT_COUNT = 13


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


class TestSuppliedWorkbookContents:
    """Stage 2 acceptance checks against the supplied fixture."""

    def test_counts_match_the_fixture(self, model) -> None:
        manifest = build_manifest(model)
        assert manifest.item_count == FIXTURE_ITEM_COUNT
        assert manifest.module_count == FIXTURE_MODULE_COUNT
        assert manifest.value_set_count == FIXTURE_VALUE_SET_COUNT
        assert manifest.transformation_rule_count == FIXTURE_TRANSFORMATION_RULE_COUNT
        assert manifest.role_count == FIXTURE_ROLE_COUNT
        assert manifest.domain_count == FIXTURE_DOMAIN_COUNT
        assert manifest.intent_count == FIXTURE_INTENT_COUNT

    def test_all_eight_dimensions_load(self, model) -> None:
        assert model.dimension_ids() == {"D1", "D2", "D3", "D4", "D4q", "D5", "D6", "D7"}

    def test_five_correspondence_outcomes_load(self, model) -> None:
        names = {rule.relation_or_outcome for rule in model.correspondence_rules}
        assert names == {"conformsTo", "refines", "closeMatch", "doesNotMatch", "abstain"}

    def test_abstain_is_a_decision_outcome_not_a_relation(self, model) -> None:
        abstain = model.correspondence_rule("abstain")
        assert abstain is not None
        assert abstain.is_correspondence is False
        assert "abstain" not in model.correspondence_relations

    def test_logic_expressions_are_preserved_verbatim(self, model) -> None:
        rule = model.correspondence_rule("conformsTo")
        assert rule is not None
        assert rule.logic_expression is not None
        assert 'D1="same"' in rule.logic_expression

    def test_every_item_marks_its_pattern_as_evidence_only(self, model) -> None:
        """A match pattern is retrieval evidence, never a curated link."""
        assert {item.match_pattern_use for item in model.items} == {"evidence_only"}


class TestFrameworkVersionFromContent:
    def test_version_and_status_come_from_the_sheet_not_the_filename(self, model) -> None:
        assert model.binding.framework_version == "1.7-RC1"
        assert model.binding.framework_status == "FINAL CONTENT CANDIDATE - HUMAN FREEZE PENDING"

    def test_a_release_candidate_is_not_frozen(self, model) -> None:
        assert model.binding.framework_frozen is False

    def test_the_reserved_row_is_not_taken_as_current(self, model) -> None:
        """1.7 is a placeholder for a freeze that has not happened."""
        assert model.binding.framework_version != "1.7"
        assert any(release.version == "1.7" and release.is_reserved for release in model.releases)

    def test_prose_interpretation_is_reported(self, model) -> None:
        codes = {finding.code for finding in model.report.findings}
        assert "framework_status_interpreted_from_prose" in codes

    def test_a_dated_freeze_loads_as_frozen(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, _ = sheets["Framework_Version"]
        sheets["Framework_Version"] = (
            columns,
            (("1.7", "2026-09-01", "DATED FREEZE", "Frozen.", "YFM"),),
        )
        model = load_reference_model(write_workbook(tmp_path, sheets=sheets))
        assert model.binding.framework_frozen is True

    def test_no_current_release_is_a_validation_error(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, _ = sheets["Framework_Version"]
        sheets["Framework_Version"] = (
            columns,
            (("1.6", "2026-08-07", "superseded", "…", "YFM"),),
        )
        with pytest.raises(WorkbookValidationError, match="no current release"):
            load_reference_model(write_workbook(tmp_path, sheets=sheets))

    def test_two_current_releases_are_reported_and_the_last_is_taken(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Framework_Version"]
        sheets["Framework_Version"] = (
            columns,
            (*rows, ("1.8-RC1", "2026-09-01", "SECOND CANDIDATE", "…", "YFM")),
        )
        model = load_reference_model(write_workbook(tmp_path, sheets=sheets))
        assert model.binding.framework_version == "1.8-RC1"
        assert "ambiguous_current_release" in {f.code for f in model.report.findings}


class TestBinding:
    def test_checksum_is_of_the_workbook_bytes(self, model) -> None:
        assert model.binding.workbook_checksum == hash_file(WORKBOOK_PATH)

    def test_binding_carries_every_required_field(self, model) -> None:
        binding = model.binding
        assert binding.framework_version
        assert binding.framework_status
        assert binding.workbook_checksum
        assert isinstance(binding.loaded_at, datetime)
        assert binding.loader_version == LOADER_VERSION
        assert binding.compatibility.compatible is True

    def test_loaded_at_is_timezone_aware(self, model) -> None:
        assert model.binding.loaded_at.tzinfo is not None
        assert model.binding.loaded_at.astimezone(UTC) is not None

    def test_identity_exposes_the_protocol_view(self, model) -> None:
        identity = model.identity
        assert identity.version == model.binding.framework_version
        assert identity.checksum == model.binding.workbook_checksum
        assert identity.frozen is False

    def test_compatibility_records_the_policy_version(self, model) -> None:
        assert model.binding.compatibility.policy_version == "semantic-policy-1"
        assert model.binding.compatibility.policy_references_checked


class TestVocabularies:
    def test_every_axis_resolves(self, model) -> None:
        for axis in VocabularyAxis:
            if axis is VocabularyAxis.DIMENSION_STATE:
                continue
            assert model.permitted_values(axis), f"{axis} resolved to an empty vocabulary"

    def test_dimension_states_are_not_collapsed(self, model) -> None:
        """D1 admits 'overlapping'; D2 does not."""
        d1 = model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=DimensionId.D1)
        d2 = model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=DimensionId.D2)
        assert "overlapping" in d1
        assert "overlapping" not in d2
        assert d1 != d2

    def test_d5_permits_not_applicable_and_d3_does_not(self, model) -> None:
        d5 = model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=DimensionId.D5)
        d3 = model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=DimensionId.D3)
        assert "not_applicable" in d5
        assert "not_applicable" not in d3

    def test_dimension_state_requires_a_dimension(self, model) -> None:
        with pytest.raises(ValueError, match="dimension is required"):
            model.permitted_values(VocabularyAxis.DIMENSION_STATE)

    def test_relations_exclude_coverage_and_decision_values(self, model) -> None:
        relations = model.permitted_values(VocabularyAxis.CORRESPONDENCE_RELATION)
        assert relations == {"conformsTo", "refines", "closeMatch", "doesNotMatch"}
        assert "outOfScope" not in relations
        assert "abstain" not in relations

    def test_transformation_outcomes_load(self, model) -> None:
        assert model.permitted_values(VocabularyAxis.TRANSFORMATION_OUTCOME) == {
            "none",
            "normalisesTo",
            "canDerive",
            "noSafeTransform",
            "unknown",
        }

    def test_statuses_load_from_their_own_sheets(self, model) -> None:
        assert "approved" in model.permitted_values(VocabularyAxis.LINK_STATUS)
        assert "authored" in model.permitted_values(VocabularyAxis.ITEM_STATUS)


class TestTransformationRuleExecutability:
    def test_tr_015_is_loaded_but_not_executable(self, model) -> None:
        """Existing in the workbook is not sufficient to be executable."""
        rule = model.transformation_rule("TR-015")
        assert rule is not None
        assert rule.rule_status == "development_boundary_not_frozen"
        assert model.is_executable("TR-015") is False

    def test_active_rules_are_executable(self, model) -> None:
        assert model.is_executable("TR-013") is True

    def test_the_reason_names_the_status(self, model) -> None:
        assert "development_boundary_not_frozen" in model.executability_reason("TR-015")

    def test_an_absent_rule_is_not_executable(self, model) -> None:
        assert model.is_executable("TR-999") is False

    def test_the_manifest_lists_non_executable_rules(self, model) -> None:
        manifest = build_manifest(model)
        assert manifest.non_executable_transformation_rules == ("TR-015",)
        assert manifest.executable_transformation_rule_count == (
            FIXTURE_TRANSFORMATION_RULE_COUNT - 1
        )

    def test_a_reopened_rule_is_also_not_executable(self, tmp_path: Path) -> None:
        """Any status outside the configured executable set is blocked, not just TR-015."""
        sheets = base_sheets()
        columns, rows = sheets["Transformation_Rules"]
        reopened = list(rows[0])
        reopened[0], reopened[-1] = "TR-020", "reopened"
        sheets["Transformation_Rules"] = (columns, (*rows, tuple(reopened)))
        model = load_reference_model(write_workbook(tmp_path, sheets=sheets))
        assert model.is_executable("TR-020") is False


class TestManifest:
    def test_manifest_records_findings_and_sheets(self, model) -> None:
        manifest = build_manifest(model)
        assert manifest.sheets_present
        assert manifest.findings.ok
        assert manifest.binding is model.binding

    def test_warnings_do_not_prevent_loading(self, model) -> None:
        assert model.report.ok is True
        assert any(f.severity is Severity.WARNING for f in model.report.findings)


class TestIndexes:
    def test_lookup_by_id(self, model) -> None:
        item = model.item("OVG-DMG-004")
        assert item is not None
        assert item.preferred_label == "Age"

    def test_lookup_by_canonical_name_is_case_insensitive(self, model) -> None:
        assert model.index.by_canonical_name["age"][0].standard_id == "OVG-DMG-004"

    def test_module_grouping_covers_every_item(self, model) -> None:
        assert sum(len(v) for v in model.index.by_module.values()) == FIXTURE_ITEM_COUNT

    def test_items_with_patterns_are_indexed(self, model) -> None:
        assert len(model.index.with_match_pattern) > 0


class TestPolicyValidation:
    def test_default_policy_validates(self, model) -> None:
        assert len(model.binding.compatibility.policy_references_checked) >= 5

    def test_an_unknown_link_status_fails_closed(self, tmp_path: Path) -> None:
        settings = Settings(
            governance=GovernancePolicy(
                human_only_statuses=("blessed",),
                reviewed_statuses=("blessed", "curated", "approved", "rejected"),
            )
        )
        with pytest.raises(PolicyReferenceError, match="blessed"):
            load_reference_model(write_workbook(tmp_path), settings=settings)

    def test_an_unknown_d4q_trigger_state_fails_closed(self, tmp_path: Path) -> None:
        settings = Settings(semantic=SemanticPolicy(d4q_trigger_state="not_a_state"))
        with pytest.raises(PolicyReferenceError, match="d4q_trigger_state"):
            load_reference_model(write_workbook(tmp_path), settings=settings)

    def test_the_trigger_state_is_checked_against_d4_specifically(self, tmp_path: Path) -> None:
        """'aligned' is a valid D7 state but not a valid D4 state."""
        settings = Settings(semantic=SemanticPolicy(d4q_trigger_state="aligned"))
        with pytest.raises(PolicyReferenceError, match="dimension_state"):
            load_reference_model(write_workbook(tmp_path), settings=settings)

    def test_an_unknown_executable_status_fails_closed(self, tmp_path: Path) -> None:
        settings = Settings(
            semantic=SemanticPolicy(executable_transformation_rule_statuses=("blessed",))
        )
        with pytest.raises(PolicyReferenceError, match="does not appear in Transformation_Rules"):
            load_reference_model(write_workbook(tmp_path), settings=settings)

    def test_require_frozen_is_checked_separately_by_settings(self, model) -> None:
        settings = Settings(reference_model=ReferenceModelSettings(require_frozen=True))
        with pytest.raises(ValueError, match="not a dated freeze"):
            settings.validate_against_reference_model(model)


class TestFrameworkCompatibility:
    def test_an_added_dimension_stops_loading(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Dimensions"]
        sheets["Dimensions"] = (
            columns,
            (*rows, ("D8", "New dimension", "…", "same | different | unknown", "…", "…", "…")),
        )
        with pytest.raises(FrameworkCompatibilityError) as excinfo:
            load_reference_model(write_workbook(tmp_path, sheets=sheets))
        assert excinfo.value.added == frozenset({"D8"})
        assert "D8" in str(excinfo.value)

    def test_a_removed_dimension_stops_loading(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Dimensions"]
        sheets["Dimensions"] = (columns, tuple(r for r in rows if r[0] != "D4q"))
        with pytest.raises(FrameworkCompatibilityError) as excinfo:
            load_reference_model(write_workbook(tmp_path, sheets=sheets))
        assert excinfo.value.removed == frozenset({"D4q"})

    def test_a_renamed_dimension_reports_both_sides(self, tmp_path: Path) -> None:
        sheets = base_sheets()
        columns, rows = sheets["Dimensions"]
        renamed = tuple(("D4quals", *r[1:]) if r[0] == "D4q" else r for r in rows)
        sheets["Dimensions"] = (columns, renamed)
        with pytest.raises(FrameworkCompatibilityError) as excinfo:
            load_reference_model(write_workbook(tmp_path, sheets=sheets))
        assert excinfo.value.added == frozenset({"D4quals"})
        assert excinfo.value.removed == frozenset({"D4q"})
        assert "rename" in str(excinfo.value)

    def test_a_matching_dimension_set_records_compatibility(self, model) -> None:
        compatibility = model.binding.compatibility
        assert compatibility.compatible is True
        assert compatibility.dimension_mismatch is False
        assert set(compatibility.dimension_ids_in_workbook) == set(
            compatibility.dimension_ids_supported
        )
