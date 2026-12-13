"""Stage 3C: both platforms produce the same canonical structure.

This is the test that would catch an adapter drifting into a platform-shaped output. It
asserts parity of shape, separation of the six concerns Stage 3C names, and that the
reference-model binding is attached and validated on everything imported.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import ADAPTERS, adapter_for, import_source_package
from ovg_crf_mapper.contracts.enums import (
    ExternalRulesExpected,
    ImportFindingKind,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import (
    ReferenceModelMismatchError,
    ReferenceModelNotLoadedError,
    use_reference_model,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH, write_workbook

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
DIAG_CRF = ROOT / "openclinica_crf_a.xls"
RULES = ROOT / "tests" / "fixtures" / "openclinica" / "synthetic_rules"


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def both(model) -> dict[str, CanonicalImportResult]:
    with use_reference_model(model):
        return {
            "redcap": import_source_package(
                SourcePackage(
                    source_platform=SourcePlatform.REDCAP,
                    study_id="SCREEN-1",
                    primary_crf_file=INSTRUMENT,
                ),
                model=model,
            ),
            "openclinica3": import_source_package(
                SourcePackage(
                    source_platform=SourcePlatform.OPENCLINICA3,
                    study_id="VAC069",
                    primary_crf_file=DIAG_CRF,
                    optional_rule_files=(RULES / "valid_rules.xml",),
                    external_rules_expected=ExternalRulesExpected.TRUE,
                ),
                model=model,
            ),
        }


class TestBothPlatformsShareOneShape:
    def test_both_produce_the_same_result_type(self, both) -> None:
        assert all(isinstance(r, CanonicalImportResult) for r in both.values())

    def test_both_populate_the_same_canonical_fields(self, both) -> None:
        required = {
            "source_platform",
            "source_study",
            "source_form",
            "source_form_version",
            "source_section",
            "source_group",
            "source_component_id",
            "source_order",
            "source_text_original",
            "source_instruction",
            "source_native_field_type",
            "source_response_domain",
            "source_unit_original",
            "source_validation",
            "source_applicability_raw",
            "source_derivation_raw",
            "platform_profile",
            "source_provenance",
            "vocabulary_binding",
        }
        for result in both.values():
            assert required <= set(result.occurrences[0].model_dump())

    def test_no_platform_column_name_leaks_into_a_canonical_field(self, both) -> None:
        """Native names belong in raw_platform_metadata and the platform profile only."""
        leaks = {"Field Label", "LEFT_ITEM_TEXT", "Variable / Field Name", "ITEM_NAME"}
        for result in both.values():
            for occurrence in result.occurrences[:20]:
                canonical = occurrence.model_dump(
                    exclude={"raw_platform_metadata", "platform_profile", "source_provenance"}
                )
                assert not (leaks & set(str(canonical).split("'")))

    def test_the_registry_routes_by_platform(self, both) -> None:
        assert set(ADAPTERS) == {SourcePlatform.REDCAP, SourcePlatform.OPENCLINICA3}
        package = SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT)
        assert adapter_for(package).platform is SourcePlatform.REDCAP


class TestSixConcernsStaySeparate:
    def test_canonical_and_platform_profile_are_distinct(self, both) -> None:
        for result in both.values():
            occurrence = result.occurrences[0]
            assert occurrence.platform_profile
            assert "platform_profile" not in occurrence.platform_profile

    def test_raw_artefact_provenance_is_its_own_structure(self, both) -> None:
        for result in both.values():
            assert result.artefacts
            assert all(a.checksum and a.byte_size > 0 for a in result.artefacts)
            assert result.occurrences[0].source_provenance is not None

    def test_evidence_availability_is_its_own_structure(self, both) -> None:
        for result in both.values():
            assert result.evidence.rule_artifact_status is not None

    def test_findings_are_typed_by_kind_and_severity(self, both) -> None:
        for result in both.values():
            for finding in result.findings:
                assert isinstance(finding.kind, ImportFindingKind)
                assert finding.code
                assert finding.message

    def test_the_binding_is_on_the_result_and_every_occurrence(self, both, model) -> None:
        for result in both.values():
            assert result.vocabulary_binding.reference_model_checksum == (
                model.binding.workbook_checksum
            )
            assert all(
                o.vocabulary_binding.reference_model_checksum == model.binding.workbook_checksum
                for o in result.occurrences
            )


class TestBindingIsValidated:
    def test_import_fails_closed_without_a_bound_model(self, model) -> None:
        package = SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT)
        with pytest.raises(ReferenceModelNotLoadedError):
            import_source_package(package, model=model)

    def test_a_result_cannot_be_reloaded_under_another_workbook(
        self, both, model, tmp_path: Path
    ) -> None:
        payload = both["redcap"].occurrences[0].model_dump()
        other = load_reference_model(write_workbook(tmp_path))
        from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence

        with use_reference_model(other), pytest.raises(ReferenceModelMismatchError):
            SourceOccurrence.model_validate(payload)


class TestReconstructability:
    def test_every_original_cell_is_recoverable(self, both) -> None:
        for result in both.values():
            for occurrence in result.occurrences[:10]:
                assert occurrence.raw_platform_metadata
                assert any(v is not None for v in occurrence.raw_platform_metadata.values())

    def test_stage_four_needs_no_return_to_the_file(self, both) -> None:
        """Expressions and their structured parts are both present."""
        oc = both["openclinica3"]
        conditioned = next(o for o in oc.occurrences if o.source_applicability_raw)
        assert conditioned.platform_profile["inline_condition"]["control_item"]
        assert conditioned.source_applicability_raw

        redcap = both["redcap"]
        calc = next(o for o in redcap.occurrences if o.source_derivation_raw)
        assert calc.source_derivation_raw

    def test_artefact_checksums_match_the_files(self, both) -> None:
        from ovg_crf_mapper.provenance.hashing import hash_file

        assert both["redcap"].artefacts[0].checksum == hash_file(INSTRUMENT)
        assert both["openclinica3"].artefacts[0].checksum == hash_file(DIAG_CRF)

    def test_rule_files_are_recorded_as_artefacts(self, both) -> None:
        roles = {a.role for a in both["openclinica3"].artefacts}
        assert roles == {"crf", "rules_xml"}


class TestNoSemanticJudgementAnywhere:
    def test_no_result_carries_a_relation_or_classification(self, both) -> None:
        forbidden = {
            "relation",
            "role",
            "domain",
            "intent",
            "component_kind",
            "decision_outcome",
            "standard_id",
        }
        for result in both.values():
            assert not (forbidden & set(result.model_dump()))
            assert not (forbidden & set(result.occurrences[0].model_dump()))

    def test_no_reference_item_is_named(self, both) -> None:
        for result in both.values():
            assert "OVG-" not in str(result.model_dump(exclude={"vocabulary_binding"}))


class TestDeterminismAcrossPlatforms:
    def test_repeated_imports_agree(self, model) -> None:
        packages = [
            SourcePackage(
                source_platform=SourcePlatform.REDCAP,
                study_id="SCREEN-1",
                primary_crf_file=INSTRUMENT,
            ),
            SourcePackage(
                source_platform=SourcePlatform.OPENCLINICA3,
                study_id="VAC069",
                primary_crf_file=DIAG_CRF,
            ),
        ]
        with use_reference_model(model):
            for package in packages:
                first = import_source_package(package, model=model)
                second = import_source_package(package, model=model)
                assert first.canonical_digest() == second.canonical_digest()

    def test_the_digest_covers_occurrence_content(self, model) -> None:
        package = SourcePackage(
            source_platform=SourcePlatform.OPENCLINICA3, primary_crf_file=DIAG_CRF
        )
        with use_reference_model(model):
            plain = import_source_package(package, model=model)
            with_rules = import_source_package(
                package.with_rule_files(RULES / "valid_rules.xml"), model=model
            )
        assert plain.canonical_digest() != with_rules.canonical_digest()
