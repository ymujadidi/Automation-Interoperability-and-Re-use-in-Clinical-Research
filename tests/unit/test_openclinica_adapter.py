"""The OpenClinica 3 CRF importer and its optional-rules behaviour."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.base import SourceImportError
from ovg_crf_mapper.adapters.openclinica3.adapter import OpenClinica3Adapter
from ovg_crf_mapper.adapters.openclinica3.inline_conditions import (
    parse_simple_conditional_display,
)
from ovg_crf_mapper.adapters.openclinica3.package_status import (
    applicability_status_for_item,
    decide_rule_artifact_status,
)
from ovg_crf_mapper.adapters.openclinica3.response_labels import build_response_label_registry
from ovg_crf_mapper.adapters.openclinica3.rules_xml import parse_rules_file
from ovg_crf_mapper.adapters.openclinica3.version_history import interpret_version_history
from ovg_crf_mapper.adapters.openclinica3.workbook_reader import (
    normalise_header,
    read_crf_workbook,
)
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    ExternalRulesExpected,
    ImportFindingKind,
    ImportWarningSeverity,
    RuleArtifactStatus,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
DIAG_CRF = ROOT / "openclinica_crf_a.xls"
VISIT_CRF = ROOT / "openclinica_crf_b.xls"
RULES = ROOT / "tests" / "fixtures" / "openclinica" / "synthetic_rules"

# Properties of the supplied fixtures.
DIAG_ITEM_COUNT = 71
VISIT_ITEM_COUNT = 138
DIAG_INLINE_CONDITIONS = 27
DIAG_RESPONSE_LABELS = 15
DIAG_LABEL_REFERENCES = 33


@pytest.fixture(scope="module")
def model():
    from ovg_crf_mapper.reference_model.loader import load_reference_model

    return load_reference_model(WORKBOOK_PATH)


def build(crf: Path, **kwargs) -> SourcePackage:
    return SourcePackage(
        source_platform=SourcePlatform.OPENCLINICA3,
        study_id="VAC069",
        primary_crf_file=crf,
        **kwargs,
    )


def run(model, crf: Path, **kwargs):
    with use_reference_model(model):
        return OpenClinica3Adapter().import_package(build(crf, **kwargs), model=model)


@pytest.fixture(scope="module")
def diag(model):
    with use_reference_model(model):
        return OpenClinica3Adapter().import_package(build(DIAG_CRF), model=model)


class TestFidelity:
    def test_every_item_is_imported(self, diag) -> None:
        assert len(diag.occurrences) == DIAG_ITEM_COUNT

    def test_the_second_fixture_imports_too(self, model) -> None:
        assert len(run(model, VISIT_CRF).occurrences) == VISIT_ITEM_COUNT

    def test_item_order_is_preserved(self, diag) -> None:
        assert [o.source_order for o in diag.occurrences] == list(range(1, DIAG_ITEM_COUNT + 1))

    def test_native_identifiers_are_retained(self, diag) -> None:
        occurrence = diag.occurrences[0]
        assert occurrence.source_provenance.native_identifier == occurrence.source_component_id
        assert occurrence.source_provenance.sheet == "Items"

    def test_units_and_validation_are_preserved(self, diag) -> None:
        with_units = [o for o in diag.occurrences if o.source_unit_original]
        assert with_units
        assert any(o.source_validation for o in diag.occurrences)

    def test_determinism(self, model) -> None:
        assert run(model, DIAG_CRF).canonical_digest() == run(model, DIAG_CRF).canonical_digest()


class TestAsteriskHeaders:
    """One supplied template marks required columns with ``*`` and the other does not."""

    def test_asterisks_are_stripped_when_matching(self) -> None:
        assert normalise_header("ITEM_NAME*") == "ITEM_NAME"
        assert normalise_header("ITEM_NAME") == "ITEM_NAME"
        assert normalise_header(None) == ""

    def test_both_templates_expose_the_same_columns(self) -> None:
        starred = read_crf_workbook(DIAG_CRF).columns("Items")
        plain = read_crf_workbook(VISIT_CRF).columns("Items")
        assert set(starred) == set(plain)
        assert "ITEM_NAME" in starred

    def test_both_templates_resolve_the_same_attributes(self, model, diag) -> None:
        other = run(model, VISIT_CRF)
        resolved = {
            a["canonical_attribute"] for a in diag.profile_mapping["attributes"] if a["columns"]
        }
        other_resolved = {
            a["canonical_attribute"] for a in other.profile_mapping["attributes"] if a["columns"]
        }
        assert resolved == other_resolved


class TestVersionHistory:
    """The CRF sheet is a version-history block, not one row."""

    def test_the_current_version_is_the_first_named_row(self, diag) -> None:
        history = diag.platform_profile["version_history"]
        first = next(r for r in history["rows"] if r["crf_name"])
        assert history["crf_name"] == first["crf_name"]
        assert history["current_version"] == first["version"]

    def test_prior_versions_are_retained(self, diag) -> None:
        history = diag.platform_profile["version_history"]
        priors = [r for r in history["rows"] if r["role"] == "prior_version"]
        assert len(priors) >= 2
        assert all(r["version"] for r in priors)
        assert history["current_version"] not in {r["version"] for r in priors}

    def test_a_different_crf_name_is_lineage_not_a_version(self, diag) -> None:
        history = diag.platform_profile["version_history"]
        assert len(history["lineage_crf_names"]) == 1
        assert history["lineage_crf_names"][0] != history["crf_name"]
        lineage = [r for r in history["rows"] if r["role"] == "lineage"]
        assert lineage[0]["crf_name"] == history["lineage_crf_names"][0]

    def test_lineage_is_reported_as_a_finding(self, diag) -> None:
        assert "crf_sheet_names_other_crfs" in {f.code for f in diag.findings}

    def test_the_rule_is_recorded_with_the_evidence(self, diag) -> None:
        history = diag.platform_profile["version_history"]
        assert "first data row carrying a CRF_NAME" in history["rule"]

    def test_the_last_row_is_not_taken_as_current(self, diag) -> None:
        history = diag.platform_profile["version_history"]
        assert history["current_version"] != history["rows"][-1]["version"]

    def test_a_missing_crf_name_falls_back_without_failing(self) -> None:
        history = interpret_version_history(
            [{"CRF_NAME": None, "VERSION": "v9"}], fallback_name="fallback"
        )
        assert history.crf_name == "fallback"


class TestResponseLabelReuse:
    def test_labels_are_resolved_across_items(self, diag) -> None:
        registry = diag.platform_profile["response_labels"]["definitions"]
        assert len(registry) == DIAG_RESPONSE_LABELS

    def test_referencing_items_receive_the_shared_domain(self, diag) -> None:
        referencing = [
            o
            for o in diag.occurrences
            if o.platform_profile["response_label_is_reused"]
            and o.source_response_domain is not None
        ]
        assert len(referencing) >= 2

    def test_a_label_is_not_assumed_unique_to_one_item(self, diag) -> None:
        registry = diag.platform_profile["response_labels"]["definitions"]
        shared = [
            d for d in registry if len(d["defined_by_items"]) + len(d["referenced_by_items"]) > 1
        ]
        assert shared

    def test_every_reference_resolves_in_this_fixture(self, diag) -> None:
        registry = diag.platform_profile["response_labels"]["definitions"]
        unresolved = [d for d in registry if d["options_text"] is None]
        assert unresolved == []
        references = sum(len(d["referenced_by_items"]) for d in registry)
        assert references == DIAG_LABEL_REFERENCES

    def test_the_domain_records_which_label_it_came_from(self, diag) -> None:
        with_domain = next(o for o in diag.occurrences if o.source_response_domain is not None)
        assert with_domain.source_response_domain.response_label_ref

    def test_an_unresolvable_reference_is_reported_not_invented(self) -> None:
        registry = build_response_label_registry(
            [{"ITEM_NAME": "A", "RESPONSE_LABEL": "ghost", "RESPONSE_OPTIONS_TEXT": None}]
        )
        assert registry.unresolved
        assert registry.get("ghost").to_value_domain() is None

    def test_a_conflicting_definition_is_detected(self) -> None:
        registry = build_response_label_registry(
            [
                {"ITEM_NAME": "A", "RESPONSE_LABEL": "yn", "RESPONSE_OPTIONS_TEXT": "Yes,No"},
                {"ITEM_NAME": "B", "RESPONSE_LABEL": "yn", "RESPONSE_OPTIONS_TEXT": "No,Yes"},
            ]
        )
        assert registry.conflicts
        assert len(registry.conflicts[0].conflicting_definitions) == 2


class TestInlineConditions:
    def test_the_three_parts_are_split(self) -> None:
        condition = parse_simple_conditional_display(
            "PYREXIA,1,You may only answer if Pyrexia is Yes."
        )
        assert condition.control_item == "PYREXIA"
        assert condition.control_value == "1"
        assert condition.message.startswith("You may only")

    def test_a_message_containing_commas_is_not_split_further(self) -> None:
        condition = parse_simple_conditional_display("A,1,First, second, third.")
        assert condition.control_value == "1"
        assert condition.message == "First, second, third."

    def test_the_raw_cell_is_always_retained(self, diag) -> None:
        conditioned = [o for o in diag.occurrences if o.source_applicability_raw]
        assert len(conditioned) == DIAG_INLINE_CONDITIONS
        assert all("," in o.source_applicability_raw for o in conditioned)

    def test_a_malformed_cell_is_flagged_not_coerced(self) -> None:
        condition = parse_simple_conditional_display("no separators here")
        assert condition.well_formed is False
        assert condition.expresses_equality is False
        assert condition.raw == "no separators here"

    def test_an_empty_cell_yields_nothing(self) -> None:
        assert parse_simple_conditional_display(None) is None
        assert parse_simple_conditional_display("  ") is None

    def test_the_control_value_is_a_code_not_a_label(self, diag) -> None:
        occurrence = next(o for o in diag.occurrences if o.source_component_id == "PYREXIA_TEMP")
        condition = occurrence.platform_profile["inline_condition"]
        assert condition["control_value"] == "1"


class TestGroupsAndRepeats:
    def test_group_membership_is_preserved(self, diag) -> None:
        grouped = [o for o in diag.occurrences if o.source_group]
        assert len(grouped) == DIAG_ITEM_COUNT

    def test_group_metadata_is_not_flattened_away(self, diag) -> None:
        occurrence = next(o for o in diag.occurrences if o.source_group)
        assert occurrence.platform_profile["group"] is not None
        assert "GROUP_LAYOUT" in occurrence.platform_profile["group"]

    def test_repeat_metadata_is_retained(self, diag) -> None:
        occurrence = next(o for o in diag.occurrences if o.source_group)
        assert "group_repeat_max" in occurrence.platform_profile


class TestEncoding:
    def test_the_declared_encoding_is_recorded(self, diag) -> None:
        assert diag.platform_profile["codepage"] == 1200
        assert diag.platform_profile["declared_encoding"] == "utf_16_le"

    def test_no_legacy_encoding_finding_for_a_unicode_workbook(self, diag) -> None:
        assert "legacy_single_byte_codepage" not in {f.code for f in diag.findings}

    def test_non_ascii_characters_survive_import(self, diag) -> None:
        """Corrects the Stage 0 claim: these files decode cleanly (DL-008)."""
        text = " ".join(
            (o.source_applicability_raw or "") + (o.source_unit_original or "")
            for o in diag.occurrences
        )
        assert "°" in text  # degree sign
        assert "�" not in text  # no replacement character anywhere

    def test_an_unsupported_format_is_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "crf.txt"
        path.write_text("not a workbook", encoding="utf-8")
        with pytest.raises(SourceImportError, match="unsupported CRF template format"):
            read_crf_workbook(path)

    def test_a_workbook_without_items_is_rejected(self, tmp_path: Path) -> None:
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.active.title = "Sections"
        workbook.active.append(["SECTION_LABEL"])
        path = tmp_path / "no_items.xlsx"
        workbook.save(path)
        with pytest.raises(SourceImportError, match="no 'Items' sheet"):
            read_crf_workbook(path)


class TestOptionalRulesCases:
    """Every state of the optional Rule/RuleAssignment XML."""

    def test_case_a_inline_condition_no_xml(self, diag) -> None:
        assert diag.evidence.inline_applicability_present is True
        assert diag.evidence.rule_artifact_status is RuleArtifactStatus.NOT_SUPPLIED
        inline = [
            o
            for o in diag.occurrences
            if o.applicability_evidence_status is ApplicabilityEvidenceStatus.REPRESENTED_INLINE
        ]
        assert len(inline) == DIAG_INLINE_CONDITIONS

    def test_case_c_no_xml_and_owner_says_none_exist(self, model) -> None:
        result = run(model, DIAG_CRF, external_rules_expected=ExternalRulesExpected.FALSE)
        assert result.evidence.rule_artifact_status is RuleArtifactStatus.NOT_EXPECTED
        statuses = Counter(o.applicability_evidence_status for o in result.occurrences)
        assert statuses[ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES] > 0
        assert statuses[ApplicabilityEvidenceStatus.NOT_AVAILABLE] == 0

    def test_case_d_no_xml_and_expectation_unknown(self, diag) -> None:
        """Unavailable is not absence."""
        statuses = Counter(o.applicability_evidence_status for o in diag.occurrences)
        assert statuses[ApplicabilityEvidenceStatus.NOT_AVAILABLE] > 0
        assert statuses[ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES] == 0
        assert "rule_files_not_supplied_expectation_unknown" in {f.code for f in diag.findings}

    def test_case_f_expected_but_absent_produces_a_finding(self, model) -> None:
        result = run(model, DIAG_CRF, external_rules_expected=ExternalRulesExpected.TRUE)
        finding = next(f for f in result.findings if f.code == "expected_rule_files_not_supplied")
        assert finding.severity is ImportWarningSeverity.HIGH
        assert finding.kind is ImportFindingKind.MISSING_EXPECTED_ARTEFACT
        # The import still succeeds and nothing becomes unconditional.
        assert len(result.occurrences) == DIAG_ITEM_COUNT
        statuses = {o.applicability_evidence_status for o in result.occurrences}
        assert ApplicabilityEvidenceStatus.NOT_AVAILABLE in statuses

    def test_case_b_valid_xml_is_parsed_and_linked(self, model) -> None:
        result = run(
            model,
            DIAG_CRF,
            optional_rule_files=(RULES / "valid_rules.xml",),
            external_rules_expected=ExternalRulesExpected.TRUE,
        )
        assert result.evidence.rule_artifact_status is RuleArtifactStatus.PROVIDED_AND_PARSED
        targeted = [
            o.source_component_id
            for o in result.occurrences
            if o.platform_profile["external_rule_refs"]
        ]
        assert set(targeted) == {"PYREXIA_TEMP", "EXAM_SKIN_DETAILS"}

    def test_case_b_inline_plus_external_is_combined(self, model) -> None:
        result = run(model, DIAG_CRF, optional_rule_files=(RULES / "valid_rules.xml",))
        combined = [
            o
            for o in result.occurrences
            if o.applicability_evidence_status is ApplicabilityEvidenceStatus.REPRESENTED_COMBINED
        ]
        assert {o.source_component_id for o in combined} == {
            "PYREXIA_TEMP",
            "EXAM_SKIN_DETAILS",
        }

    def test_case_b_multiple_rule_files(self, model) -> None:
        result = run(
            model,
            DIAG_CRF,
            optional_rule_files=(RULES / "valid_rules.xml", RULES / "second_ruleset.xml"),
        )
        assert result.evidence.rule_files_supplied == 2
        assert result.evidence.rule_files_parsed == 2
        targeted = {
            o.source_component_id
            for o in result.occurrences
            if o.platform_profile["external_rule_refs"]
        }
        assert "EXAM_SKIN_DONE" in targeted

    def test_case_e_malformed_xml_preserves_the_crf_import(self, model) -> None:
        result = run(
            model,
            DIAG_CRF,
            optional_rule_files=(RULES / "malformed_rules.xml",),
            external_rules_expected=ExternalRulesExpected.TRUE,
        )
        assert len(result.occurrences) == DIAG_ITEM_COUNT
        assert result.evidence.rule_artifact_status is RuleArtifactStatus.PROVIDED_BUT_INVALID
        finding = next(f for f in result.findings if f.code == "rule_file_parse_failed")
        assert finding.severity is ImportWarningSeverity.HIGH

    def test_case_e_parse_failure_is_not_evidence_of_no_rule(self, model) -> None:
        result = run(model, DIAG_CRF, optional_rule_files=(RULES / "malformed_rules.xml",))
        statuses = {o.applicability_evidence_status for o in result.occurrences}
        assert ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES not in statuses
        assert ApplicabilityEvidenceStatus.NOT_AVAILABLE in statuses

    def test_valid_xml_that_is_not_rules_is_rejected_as_unparsed(self, model) -> None:
        result = run(model, DIAG_CRF, optional_rule_files=(RULES / "not_rules.xml",))
        assert result.evidence.rule_artifact_status is RuleArtifactStatus.PROVIDED_BUT_INVALID

    def test_zero_rule_files_never_fails(self, diag) -> None:
        assert diag.occurrences

    def test_a_group_target_is_not_attributed_to_an_item(self, model) -> None:
        """The synthetic ruleset contains a group-level target on purpose."""
        parsed = parse_rules_file(RULES / "valid_rules.xml")
        group_assignment = next(a for a in parsed.assignments if a.target.endswith("IG_TREATMENT"))
        assert group_assignment.target_item_name is None


class TestRuleStatusDecision:
    @pytest.mark.parametrize(
        ("supplied", "parsed", "expected", "status"),
        [
            (0, 0, ExternalRulesExpected.FALSE, RuleArtifactStatus.NOT_EXPECTED),
            (0, 0, ExternalRulesExpected.UNKNOWN, RuleArtifactStatus.NOT_SUPPLIED),
            (0, 0, ExternalRulesExpected.TRUE, RuleArtifactStatus.NOT_SUPPLIED),
            (1, 1, ExternalRulesExpected.TRUE, RuleArtifactStatus.PROVIDED_AND_PARSED),
            (1, 0, ExternalRulesExpected.TRUE, RuleArtifactStatus.PROVIDED_BUT_INVALID),
            (2, 1, ExternalRulesExpected.TRUE, RuleArtifactStatus.PROVIDED_BUT_INVALID),
        ],
    )
    def test_status_matrix(self, supplied, parsed, expected, status) -> None:
        result = decide_rule_artifact_status(
            files_supplied=supplied, files_parsed=parsed, expected=expected
        )
        assert result.status is status

    def test_partial_parse_is_not_reported_as_complete(self) -> None:
        result = decide_rule_artifact_status(
            files_supplied=3, files_parsed=2, expected=ExternalRulesExpected.TRUE
        )
        assert result.status is RuleArtifactStatus.PROVIDED_BUT_INVALID
        assert result.files_failed == 1

    def test_unknown_expectation_never_yields_none_encoded(self) -> None:
        status = decide_rule_artifact_status(
            files_supplied=0, files_parsed=0, expected=ExternalRulesExpected.UNKNOWN
        )
        assert (
            applicability_status_for_item(
                has_inline_condition=False, has_external_assignment=False, package=status
            )
            is ApplicabilityEvidenceStatus.NOT_AVAILABLE
        )
