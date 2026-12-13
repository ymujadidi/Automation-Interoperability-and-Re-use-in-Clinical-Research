"""The REDCap data-dictionary importer.

Fixture-specific counts are asserted against the supplied `instrument.csv` and are
properties of that file, not constants in `src/`.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.base import SourceImportError
from ovg_crf_mapper.adapters.redcap.adapter import RedcapAdapter
from ovg_crf_mapper.adapters.redcap.choices import normalise_text, parse_choices, strip_html
from ovg_crf_mapper.adapters.redcap.section_reconstruction import collect_descriptive_evidence
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    ImportFindingKind,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from tests.support.workbook import WORKBOOK_PATH

INSTRUMENT = Path(__file__).resolve().parents[2] / "instrument.csv"

# Properties of the supplied fixture, not of the code.
FIXTURE_ROW_COUNT = 198
FIXTURE_DESCRIPTIVE_ROWS = 44
FIXTURE_CALC_FIELDS = 7
FIXTURE_SECTIONS = 19


@pytest.fixture(scope="module")
def model():
    from ovg_crf_mapper.reference_model.loader import load_reference_model

    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture
def package() -> SourcePackage:
    return SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        study_id="SCREEN-1",
        primary_crf_file=INSTRUMENT,
    )


@pytest.fixture
def result(model, package):
    with use_reference_model(model):
        yield RedcapAdapter().import_package(package, model=model)


class TestFidelity:
    def test_every_row_is_imported(self, result) -> None:
        assert len(result.occurrences) == FIXTURE_ROW_COUNT

    def test_field_order_is_preserved(self, result) -> None:
        assert [o.source_order for o in result.occurrences] == list(range(1, FIXTURE_ROW_COUNT + 1))

    def test_the_complete_original_row_is_retained(self, result) -> None:
        first = result.occurrences[0]
        assert set(first.raw_platform_metadata) == set(result.platform_profile["columns"])
        assert len(first.raw_platform_metadata) == 18

    def test_the_source_filename_is_retained(self, result) -> None:
        assert result.artefacts[0].path == "instrument.csv"
        assert result.occurrences[0].source_provenance.source_file == "instrument.csv"

    def test_provenance_locates_the_original_row(self, result) -> None:
        provenance = result.occurrences[0].source_provenance
        assert provenance.row_number == 2  # row 1 is the header
        assert provenance.native_identifier == result.occurrences[0].source_component_id
        assert provenance.source_file_checksum

    def test_raw_and_normalised_text_are_separate(self, result) -> None:
        heading = next(o for o in result.occurrences if o.source_component_id == "sc_hd")
        assert "<" in (heading.source_text_original or "")
        assert "<" not in (heading.source_text_normalised or "")
        assert heading.source_text_original != heading.source_text_normalised

    def test_occurrence_ids_are_unique(self, result) -> None:
        ids = [o.occurrence_id for o in result.occurrences]
        assert len(set(ids)) == len(ids)


class TestDeterminism:
    def test_two_imports_produce_the_same_digest(self, model, package) -> None:
        with use_reference_model(model):
            first = RedcapAdapter().import_package(package, model=model)
            second = RedcapAdapter().import_package(package, model=model)
        assert first.canonical_digest() == second.canonical_digest()

    def test_the_timestamp_is_excluded_from_the_digest(self, model, package) -> None:
        """A differing import timestamp must not change the digest."""
        from datetime import UTC, datetime

        with use_reference_model(model):
            imported = RedcapAdapter().import_package(package, model=model)
            later = imported.model_copy(update={"imported_at": datetime(2030, 1, 1, tzinfo=UTC)})
        assert later.imported_at != imported.imported_at
        assert later.canonical_digest() == imported.canonical_digest()

    def test_a_changed_study_id_changes_the_digest(self, model, package) -> None:
        with use_reference_model(model):
            first = RedcapAdapter().import_package(package, model=model)
            other = RedcapAdapter().import_package(
                package.model_copy(update={"study_id": "OTHER"}), model=model
            )
        assert first.canonical_digest() != other.canonical_digest()


class TestSectionHeaderIssue:
    """The supplied fixture has an entirely empty Section Header column."""

    def test_the_empty_column_is_reported(self, result) -> None:
        codes = {f.code for f in result.findings}
        assert "section_header_column_empty" in codes

    def test_an_empty_column_does_not_mean_no_sections(self, result) -> None:
        assert len(result.platform_profile["sections"]) == FIXTURE_SECTIONS

    def test_sections_came_from_descriptive_heading_rows(self, result) -> None:
        sources = {s["source"] for s in result.platform_profile["sections"]}
        assert sources == {"descriptive_heading_row"}

    def test_native_headers_are_recorded_as_absent(self, result) -> None:
        assert result.platform_profile["native_section_headers_present"] is False

    def test_occurrences_carry_the_reconstructed_section(self, result) -> None:
        bmi = next(o for o in result.occurrences if o.source_component_id == "sc_bmi")
        assert bmi.source_section
        assert bmi.platform_profile["section_source"] == "descriptive_heading_row"


class TestDescriptiveRowEvidenceWithoutJudgement:
    """Stage 3 gathers evidence; Stage 5 decides. No eligibility decision is made here."""

    def test_descriptive_rows_are_kept_as_occurrences(self, result) -> None:
        descriptive = [o for o in result.occurrences if o.source_native_field_type == "descriptive"]
        assert len(descriptive) == FIXTURE_DESCRIPTIVE_ROWS

    def test_no_occurrence_carries_a_typing_or_eligibility_decision(self, result) -> None:
        for occurrence in result.occurrences:
            dumped = occurrence.model_dump()
            assert "component_kind" not in dumped
            assert "decision" not in dumped
            assert "linkable" not in str(dumped.get("platform_profile", {}))

    def test_presentation_evidence_is_collected(self, result) -> None:
        heading = next(o for o in result.occurrences if o.source_component_id == "sc_hd")
        evidence = heading.platform_profile["descriptive_evidence"]
        assert evidence["heading_level"] == 4
        assert "lavender" in evidence["background_colours"]

    def test_warning_rows_are_distinguishable_from_headings(self, result) -> None:
        warning = next(
            o for o in result.occurrences if o.source_component_id == "sc_consent_warning2"
        )
        evidence = warning.platform_profile["descriptive_evidence"]
        assert any("tomato" in c for c in evidence["background_colours"])
        assert evidence["heading_level"] is None

    def test_evidence_records_structural_position(self, result) -> None:
        heading = next(o for o in result.occurrences if o.source_component_id == "sc_hd")
        evidence = heading.platform_profile["descriptive_evidence"]
        assert evidence["is_first_in_form"] is True
        assert evidence["followed_by_collecting_rows"] > 0


class TestExpressionsStayRaw:
    """Stage 4 parses. Stage 3 preserves."""

    def test_branching_logic_is_kept_verbatim(self, result) -> None:
        occurrence = next(o for o in result.occurrences if o.source_component_id == "sc_bmi")
        assert occurrence.source_applicability_raw == "[sc_weight] <> '' and [sc_height] <> ''"

    def test_the_adapter_parses_nothing(self, result) -> None:
        """Stage 3 records what the source said; Stage 4 parses it (DL-050)."""
        fields = set(type(result.occurrences[0]).model_fields)
        assert not {f for f in fields if f.endswith(("_ast", "_parse_status"))}
        gated = [o for o in result.occurrences if o.source_applicability_raw]
        assert gated
        assert all(isinstance(o.source_applicability_raw, str) for o in gated)

    def test_calculations_are_kept_as_raw_derivations(self, result) -> None:
        calcs = [o for o in result.occurrences if o.source_native_field_type == "calc"]
        assert len(calcs) == FIXTURE_CALC_FIELDS
        bmi = next(o for o in calcs if o.source_component_id == "sc_bmi")
        assert bmi.source_derivation_raw is not None
        assert "sc_weight" in bmi.source_derivation_raw

    def test_a_calculation_is_not_read_as_a_value_domain(self, result) -> None:
        """One column carries choices or a formula; field type decides which."""
        bmi = next(o for o in result.occurrences if o.source_component_id == "sc_bmi")
        assert bmi.source_response_domain is None


class TestPlatformProfile:
    def test_action_tags_are_preserved(self, result) -> None:
        tagged = [o for o in result.occurrences if o.platform_profile["action_tags"]]
        assert tagged
        tags = Counter(t for o in tagged for t in o.platform_profile["action_tags"])
        assert "@NOMISSING" in tags
        assert "@HIDDEN" in tags

    def test_hidden_action_tag_becomes_display_status(self, result) -> None:
        hidden = [o for o in result.occurrences if o.source_display_status == "@HIDDEN"]
        assert hidden

    def test_platform_profile_is_separate_from_raw_row(self, result) -> None:
        occurrence = result.occurrences[0]
        assert occurrence.platform_profile
        assert occurrence.raw_platform_metadata
        assert occurrence.platform_profile != occurrence.raw_platform_metadata


class TestChoices:
    def test_codes_and_labels_stay_separate(self) -> None:
        domain, codes = parse_choices("1, Yes | 0, No")
        assert domain is not None
        assert [(o.code, o.label) for o in domain.options] == [("1", "Yes"), ("0", "No")]
        assert codes == ("1", "0")

    def test_a_label_containing_a_comma_survives(self) -> None:
        domain, _ = parse_choices("1, Yes, definitely | 0, No")
        assert domain is not None
        assert domain.options[0].label == "Yes, definitely"

    def test_a_choice_with_no_code_keeps_its_label(self) -> None:
        domain, codes = parse_choices("Yes | No")
        assert domain is not None
        assert [o.label for o in domain.options] == ["Yes", "No"]
        assert codes == ()

    def test_an_empty_cell_yields_nothing(self) -> None:
        assert parse_choices(None) == (None, ())
        assert parse_choices("   ") == (None, ())

    def test_checkbox_domains_are_marked_multi_select(self, result) -> None:
        checkbox = next(
            (o for o in result.occurrences if o.source_native_field_type == "checkbox"), None
        )
        assert checkbox is not None
        assert checkbox.source_response_domain is not None
        assert checkbox.source_response_domain.multi_select is True

    def test_radio_domains_are_not_multi_select(self, result) -> None:
        radio = next(o for o in result.occurrences if o.source_native_field_type == "radio")
        assert radio.source_response_domain is not None
        assert radio.source_response_domain.multi_select is False


class TestTextNormalisation:
    def test_block_tags_become_spaces(self) -> None:
        assert normalise_text("<p>one</p><p>two</p>") == "one two"

    def test_entities_are_decoded(self) -> None:
        assert normalise_text("37.5&deg;C") == "37.5°C"

    def test_medically_meaningful_punctuation_survives(self) -> None:
        assert normalise_text("<p>Temp &gt;=38.0 °C (oral)</p>") == "Temp >=38.0 °C (oral)"

    def test_strip_html_leaves_plain_text_alone(self) -> None:
        assert strip_html("no markup here") == "no markup here"


class TestFailureModes:
    def test_a_missing_file_raises(self, model, tmp_path: Path) -> None:
        package = SourcePackage(
            source_platform=SourcePlatform.REDCAP, primary_crf_file=tmp_path / "absent.csv"
        )
        with use_reference_model(model), pytest.raises(SourceImportError, match="not found"):
            RedcapAdapter().import_package(package, model=model)

    def test_a_csv_without_redcap_columns_raises(self, model, tmp_path: Path) -> None:
        path = tmp_path / "wrong.csv"
        path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
        package = SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=path)
        with use_reference_model(model), pytest.raises(SourceImportError, match="missing required"):
            RedcapAdapter().import_package(package, model=model)

    def test_undecodable_bytes_raise_rather_than_being_replaced(
        self, model, tmp_path: Path
    ) -> None:
        """Substituting a character would silently corrupt source text."""
        path = tmp_path / "bad.csv"
        path.write_bytes(
            b"Variable / Field Name,Form Name,Field Type,Field Label\nx,f,text,\xff\xfe\xfd\n"
        )
        package = SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=path)
        with use_reference_model(model), pytest.raises(SourceImportError, match="not valid UTF-8"):
            RedcapAdapter().import_package(package, model=model)

    def test_a_header_only_file_raises(self, model, tmp_path: Path) -> None:
        path = tmp_path / "empty.csv"
        path.write_text(
            "Variable / Field Name,Form Name,Field Type,Field Label\n", encoding="utf-8"
        )
        package = SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=path)
        with use_reference_model(model), pytest.raises(SourceImportError, match="no data rows"):
            RedcapAdapter().import_package(package, model=model)

    def test_a_bom_is_handled_without_preprocessing(self, model, tmp_path: Path) -> None:
        path = tmp_path / "bom.csv"
        path.write_text(
            "Variable / Field Name,Form Name,Field Type,Field Label\nx,f,text,Label\n",
            encoding="utf-8-sig",
        )
        package = SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=path)
        with use_reference_model(model):
            imported = RedcapAdapter().import_package(package, model=model)
        assert imported.occurrences[0].source_component_id == "x"

    def test_rule_files_are_rejected_for_redcap(self, model) -> None:
        with pytest.raises(ValueError, match="not supported for the redcap platform"):
            SourcePackage(
                source_platform=SourcePlatform.REDCAP,
                primary_crf_file=INSTRUMENT,
                optional_rule_files=(Path("rules.xml"),),
            )


class TestNoSemanticJudgement:
    def test_no_finding_claims_a_semantic_outcome(self, result) -> None:
        forbidden = {"conformsTo", "refines", "closeMatch", "doesNotMatch", "outOfScope"}
        for finding in result.findings:
            assert not (forbidden & set(finding.message.split()))

    def test_applicability_is_never_asserted_as_unconditional(self, result) -> None:
        """An absent branching-logic cell is an evidence state, not an assertion."""
        for occurrence in result.occurrences:
            if occurrence.source_applicability_raw is None:
                assert occurrence.applicability_evidence_status in {
                    ApplicabilityEvidenceStatus.NOT_APPLICABLE,
                    ApplicabilityEvidenceStatus.NOT_AVAILABLE,
                    ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES,
                }


class TestDescriptiveEvidenceUnit:
    def test_no_markup_yields_empty_evidence(self) -> None:
        evidence = collect_descriptive_evidence("plain instruction text")
        assert evidence.heading_level is None
        assert evidence.background_colours == ()
        assert evidence.has_markup is False

    def test_a_table_is_recorded(self) -> None:
        assert collect_descriptive_evidence("<table><tr><td>x</td></tr></table>").contains_table

    def test_none_is_tolerated(self) -> None:
        assert collect_descriptive_evidence(None).plain_text_length == 0


class TestProfileMappingIsReported:
    def test_mapping_resolution_is_retained(self, result) -> None:
        assert result.profile_mapping["attributes"]

    def test_workbook_confirmations_are_recorded(self, result) -> None:
        confirmed = [
            a for a in result.profile_mapping["attributes"] if a["agrees_with_declared"] is True
        ]
        assert len(confirmed) >= 10

    def test_disagreements_are_reported_as_findings(self, result) -> None:
        codes = {f.code for f in result.findings}
        assert "profile_mapping_disagreement" in codes
        assert all(
            f.kind is ImportFindingKind.PROFILE_MAPPING
            for f in result.findings
            if f.code.startswith("profile_mapping")
        )

    def test_ambiguous_hints_are_never_silently_resolved(self, result) -> None:
        ambiguous = [a for a in result.profile_mapping["attributes"] if a["ambiguous_hints"]]
        assert ambiguous
        for attribute in ambiguous:
            assert attribute["resolved_from"] != "workbook_mapping"
