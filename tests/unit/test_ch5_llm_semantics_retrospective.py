"""Targeted tests for legacy_reviewed_reanalysis. Synthetic fixtures only."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ch5_llm_semantics import LEGACY_REVIEWED_REANALYSIS_ID, NEW_CHALLENGE_ID, PACKAGE_VERSION
from ch5_llm_semantics.cli import main
from ch5_llm_semantics.config import DatasetMode, ExperimentConfig, load_config
from ch5_llm_semantics.execution_environment import (
    EDITOR_PROCESS_NAMES,
    EDITOR_LIVE_RUN_REFUSAL,
    inspect_execution_environment,
)
from ch5_llm_semantics.fidelity import (
    FIDELITY_VERSION,
    ComparisonState,
    FidelityStatus,
    audit_input_fidelity,
)
from ch5_llm_semantics.fixtures import make_occurrence, write_synthetic_restricted_archive
from ch5_llm_semantics.freeze import REDCAP_IDENTITY_PLACEHOLDER, evaluate_freeze_prerequisites
from ch5_llm_semantics.metrics import analyse_retrospective_run
from ch5_llm_semantics.predicates import apply_predicates
from ch5_llm_semantics.prepare_sources import match_redcap_cases
from ch5_llm_semantics.projections import parity_report
from ch5_llm_semantics.prompts import build_request
from ch5_llm_semantics.reference import (
    import_classification_reference,
    load_restricted_pair_annotations,
    load_selection_manifest,
)
from ch5_llm_semantics.reviewer_outcomes import (
    derive_joint_outcomes,
    derive_reviewer_streams,
    is_governed_assignment,
    reviewer_states_to_response,
)
from ch5_llm_semantics.schemas import (
    AssessmentResponse,
    D4qWrapper,
    DimensionOutput,
    ReferenceRecord,
    ReferenceStatus,
    ReviewerStream,
)
from ch5_llm_semantics.source_adapter import is_authorised_source_path
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult, SourceArtefact
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.pipeline.orchestrator import RunStore
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
RETRO_YAML = ROOT / "experiments" / "ch5_llm_semantics" / "retrospective_reanalysis.yaml"
NEW_YAML = ROOT / "experiments" / "ch5_llm_semantics" / "experiment.yaml"
AMENDMENT_YAML = (
    ROOT / "experiments" / "ch5_llm_semantics" / "pack_docs" / "rapid_reanalysis.amendment.yaml"
)


@pytest.fixture(scope="module")
def loaded_model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def target_id(loaded_model):
    return next(iter(loaded_model.items)).standard_id


def _retro_config(**updates):
    payload = {
        "dataset_mode": "legacy_reviewed_reanalysis",
        "experiment_id": LEGACY_REVIEWED_REANALYSIS_ID,
        "models": [{"provider": "mock", "requested_id": "mock", "display_name": "mock"}],
        "reference_version": "t",
        "framework_version": "t",
        "software_version": "t",
        "pair_manifest_path": Path("x"),
        "new_human_review_required": False,
        "wording_relative_reference_available": False,
    }
    payload.update(updates)
    return ExperimentConfig.model_validate(payload)


class TestRetrospectiveMode:
    def test_mode_is_explicit_and_not_stage_d(self):
        config = _retro_config()
        assert config.dataset_mode is DatasetMode.LEGACY_REVIEWED_REANALYSIS
        assert config.experiment_id == "ch5_llm_retrospective_reviewed_v1"
        assert config.score_reviewers_separately is True
        assert config.effective_w_relative_available() is False

    def test_does_not_alias_new_challenge(self):
        with pytest.raises(ValueError, match="experiment_id"):
            ExperimentConfig.model_validate(
                {
                    "dataset_mode": "legacy_reviewed_reanalysis",
                    "experiment_id": NEW_CHALLENGE_ID,
                    "models": [{"provider": "mock", "requested_id": "mock", "display_name": "m"}],
                    "reference_version": "t",
                    "framework_version": "t",
                    "software_version": "t",
                    "pair_manifest_path": Path("x"),
                }
            )

    def test_rejects_stage_d_identifier(self):
        with pytest.raises(ValueError, match="experiment_id"):
            ExperimentConfig.model_validate(
                {
                    "dataset_mode": "legacy_reviewed_reanalysis",
                    "experiment_id": "context_first_v1_stage_d",
                    "models": [{"provider": "mock", "requested_id": "mock", "display_name": "m"}],
                    "reference_version": "t",
                    "framework_version": "t",
                    "software_version": "t",
                    "pair_manifest_path": Path("x"),
                }
            )

    def test_rejects_new_review_requirement(self):
        with pytest.raises(ValueError, match="new human review"):
            _retro_config(new_human_review_required=True)

    def test_rejects_w_relative_claim(self):
        with pytest.raises(ValueError, match="W-relative"):
            _retro_config(wording_relative_reference_available=True)

    def test_new_challenge_yaml_unchanged(self):
        config = load_config(NEW_YAML)
        assert config.dataset_mode is DatasetMode.NEW_CHALLENGE
        assert config.experiment_id == NEW_CHALLENGE_ID

    def test_package_yaml_and_amendment_overlay_load(self):
        package = load_config(RETRO_YAML)
        assert package.dataset_mode is DatasetMode.LEGACY_REVIEWED_REANALYSIS
        assert package.secondary_classification_blocks_primary is False
        assert package.permissions.live_execution is True
        assert package.permissions.hosted_openai_approved is False
        assert package.permissions.budget_approved is False
        assert package.source_scope is not None
        assert package.source_scope.live_model_permissions is False
        assert package.source_scope.classification_sources_included is False
        assert len(package.source_scope.openclinica_primary_files) == 12
        assert package.source_scope.redcap_primary_directory is not None
        if AMENDMENT_YAML.is_file():
            overlay = load_config(AMENDMENT_YAML)
            assert overlay.experiment_id == LEGACY_REVIEWED_REANALYSIS_ID
            assert overlay.permissions.live_execution is False

    def test_source_scope_cannot_grant_live_models(self):
        with pytest.raises(ValueError, match="live model permissions"):
            _retro_config(
                source_scope={
                    "permission": "local_read_only_primary_preparation",
                    "live_model_permissions": True,
                    "participant_free_confirmed": True,
                }
            )


class TestAuthorisedSourceMatching:
    def test_file_root_does_not_authorise_siblings(self, tmp_path: Path):
        authorised = tmp_path / "allowed.xls"
        sibling = tmp_path / "other.xls"
        authorised.write_bytes(b"a")
        sibling.write_bytes(b"b")
        assert is_authorised_source_path(authorised, authorised_roots=(authorised,))
        assert not is_authorised_source_path(sibling, authorised_roots=(authorised,))
        assert not is_authorised_source_path(
            sibling, authorised_roots=(authorised,), allowed_files=(authorised,)
        )

    def test_redcap_matching_does_not_pick_the_first_candidate(self):
        rows = [
            {
                "analysis_id": "rc-1",
                "source_block_id": "RCB001",
                "source_form": "form_a",
                "source_field_name": "field_a",
            },
            {
                "analysis_id": "rc-1",
                "source_block_id": "RCB002",
                "source_form": "form_a",
                "source_field_name": "field_a",
            },
            {
                "analysis_id": "rc-2",
                "source_block_id": "RCB003",
                "source_form": "form_b",
                "source_field_name": "field_b",
            },
        ]
        index = [
            {
                "source_block_id": "RCB001",
                "status": "imported",
                "occurrence_keys": [{"source_form": "form_a", "source_component_id": "field_a"}],
            },
            {
                "source_block_id": "RCB002",
                "status": "imported",
                "occurrence_keys": [{"source_form": "form_a", "source_component_id": "field_a"}],
            },
            {
                "source_block_id": "RCB003",
                "status": "imported",
                "occurrence_keys": [{"source_form": "form_b", "source_component_id": "field_b"}],
            },
        ]
        matched = match_redcap_cases(rows, index=index)
        by_id = {item["analysis_id"]: item for item in matched["cases"]}
        assert by_id["rc-1"]["status"] == "multiple_candidates"
        assert by_id["rc-1"]["selected_block_id"] is None
        assert by_id["rc-2"]["status"] == "single_candidate_location_present_identity_unverified"
        assert by_id["rc-2"]["selected_block_id"] is None
        assert matched["summary"]["first_match_used"] is False
        assert matched["summary"]["uniquely_resolved_n"] == 0


class TestStageAPersistLoadBoundary:
    def test_writer_index_and_composer_reader_roundtrip_from_disk(
        self, tmp_path: Path, loaded_model
    ):
        store = RunStore(tmp_path, "stage-a-primary-prep")
        index_rows = []
        for platform, name in (
            (SourcePlatform.REDCAP, "synthetic_redcap.csv"),
            (SourcePlatform.OPENCLINICA3, "synthetic_openclinica.xls"),
        ):
            crf = tmp_path / name
            crf.write_bytes(b"synthetic-crf")
            with use_reference_model(loaded_model):
                occurrence = make_occurrence(
                    occurrence_id=f"{platform.value}-occ-1",
                    form="synthetic_form",
                    component_id="temp",
                    order=1,
                ).model_copy(update={"source_platform": platform})
                imported = CanonicalImportResult(
                    package=SourcePackage(source_platform=platform, primary_crf_file=crf),
                    source_platform=platform,
                    form_id="synthetic_form",
                    occurrences=(occurrence,),
                    artefacts=(
                        SourceArtefact(
                            path=name,
                            role="crf",
                            checksum="0" * 64,
                            byte_size=crf.stat().st_size,
                        ),
                    ),
                    adapter_version="test-persist-1",
                    imported_at=datetime.now(UTC),
                )
                persist_path = store.save(
                    StageId.IMPORT,
                    "0" * 64 if platform is SourcePlatform.REDCAP else "1" * 64,
                    imported,
                )
            index_rows.append(
                {
                    "platform": platform.value,
                    "path": str(crf),
                    "persist_path": str(persist_path),
                    "source_block_id": None
                    if platform is SourcePlatform.OPENCLINICA3
                    else "RCB999",
                    "sha256": persist_path.stem.split("-", 1)[-1],
                }
            )
        index_path = tmp_path / "stage_a_index.json"
        index_path.write_text(json.dumps({"packages": index_rows}) + "\n", encoding="utf-8")
        child = tmp_path / "load_from_disk.py"
        child.write_text(
            "\n".join(
                [
                    "import json, sys",
                    "from pathlib import Path",
                    "from ch5_llm_semantics.instrument import load_instrument",
                    "from ch5_llm_semantics.persist import load_indexed_stage_a_packages",
                    "from ovg_crf_mapper.contracts.validation import use_reference_model",
                    "index = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))",
                    "instrument = load_instrument(Path(sys.argv[2]), d4q_trigger_state='incompatible')",
                    "with use_reference_model(instrument.model):",
                    "    loaded = load_indexed_stage_a_packages(index['packages'], work_dir=Path(sys.argv[3]))",
                    "print(json.dumps([{",
                    "    'platform': row['platform'],",
                    "    'persist_status': row['persist_status'],",
                    "    'occurrence_n': len(row['imported'].occurrences),",
                    "    'persist_is_absolute': Path(row['persist_path']).is_absolute(),",
                    "} for row in loaded]))",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        result = subprocess.run(
            [sys.executable, str(child), str(index_path), str(WORKBOOK_PATH), str(tmp_path)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        loaded = json.loads(result.stdout)
        assert {row["platform"] for row in loaded} == {"redcap", "openclinica3"}
        assert all(row["persist_status"] == "on_disk" for row in loaded)
        assert all(row["occurrence_n"] == 1 for row in loaded)
        assert all(row["persist_is_absolute"] for row in loaded)


class TestDualReviewerDerivation:
    def test_independent_streams_and_no_mixed_vector(self, loaded_model, target_id, tmp_path):
        archive = write_synthetic_restricted_archive(
            tmp_path / "restricted", target_standard_id=target_id
        )
        records = load_restricted_pair_annotations(archive / "pair_annotations_by_reviewer.jsonl")
        selected = load_selection_manifest(archive / "retrospective_selection_manifest.json")
        with use_reference_model(loaded_model):
            streams = derive_reviewer_streams(
                records,
                model=loaded_model,
                freeze_hash="synthetic",
                selected_ids=selected["core_pair_ids"],
            )
        assert {item.reviewer_stream for item in streams["A"]} == {ReviewerStream.A}
        assert {item.reviewer_stream for item in streams["B"]} == {ReviewerStream.B}
        assert all(
            item.derived_outcome is not None or item.reference_status is not None
            for item in streams["A"]
        )
        assert all(
            item.reviewer_provenance.get("predicate", {}).get("relation") is not None
            or item.reference_status
            for item in streams["A"]
        )
        a_by_id = {item.pair_id: item for item in streams["A"]}
        b_by_id = {item.pair_id: item for item in streams["B"]}
        assert a_by_id["syn-pair-agree"].dimensions == b_by_id["syn-pair-agree"].dimensions
        assert (
            a_by_id["syn-pair-disagree"].dimensions["D1"]
            != b_by_id["syn-pair-disagree"].dimensions["D1"]
        )
        mixed = dict(a_by_id["syn-pair-disagree"].dimensions)
        mixed["D1"] = b_by_id["syn-pair-disagree"].dimensions["D1"]
        assert mixed != a_by_id["syn-pair-disagree"].dimensions
        joint, disagreements = derive_joint_outcomes(streams["A"], streams["B"])
        joint_ids = {item.pair_id for item in joint}
        assert "syn-pair-agree" in joint_ids
        assert "syn-pair-disagree" not in joint_ids
        assert any(
            row["reference_status"] == ReferenceStatus.REFERENCE_DISAGREEMENT.value
            for row in disagreements
        )
        assert all(item.d7_state is not None for item in streams["A"])
        assert all(
            "D7"
            not in (item.reviewer_provenance.get("predicate", {}).get("invoked_predicates") or [])
            for item in streams["A"]
        )

    def test_d4q_wrapper_preserves_raw_non_invocation(self):
        record = {
            "analysis_id": "x",
            "reviewer_stream": "A",
            "d4q_invoked": False,
            "dimensions": {
                "D1": {"state": "unknown"},
                "D2": {"state": "unknown"},
                "D3": {"state": "unknown"},
                "D4": {"state": "compatible"},
                "D4q": {"state": "not_applicable"},
                "D5": {"state": "unknown"},
                "D6": {"state": "unknown"},
            },
        }
        response, raw, invoked = reviewer_states_to_response(record)
        assert invoked is False
        assert raw == "not_applicable"
        d4q = next(item for item in response.dimensions if item.dimension == "D4q")
        assert d4q.invocation is D4qWrapper.NOT_INVOKED
        assert d4q.state is None

    def test_unknown_vocabulary_gap_is_not_governed(self):
        assert is_governed_assignment("unknown", "vocabulary_gap") is False
        assert is_governed_assignment("procedural_item", "source_text") is True


class TestFidelityAndPayloads:
    def test_missing_native_path_excludes_primary(self, bound_model):
        occ = make_occurrence()
        findings = audit_input_fidelity(
            [{"analysis_id": "syn-pair-agree", "native_package_path": ""}],
            occurrences=[occ],
            review_packets={"syn-pair-agree": {"evidence": {"source_field_name": "temp"}}},
        )
        assert findings[0].status is FidelityStatus.MISSING_SOURCE
        assert findings[0].primary_eligible is False

    def test_changed_field_blocks_primary(self, bound_model, tmp_path):
        occ = make_occurrence()
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {"evidence": {"source_label": "A different historical label"}}
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert findings[0].primary_eligible is False

    def test_compatible_source_is_eligible(self, bound_model, tmp_path):
        occ = make_occurrence()
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "evidence": {
                        "source_field_name": "temp",
                        "source_form": "synthetic_form",
                        "source_label": "Temperature",
                    }
                }
            },
        )
        assert findings[0].status is FidelityStatus.COMPATIBLE
        assert findings[0].primary_eligible is True
        assert "source_label" in findings[0].executed_checks
        assert findings[0].difference_fields == ()

    def test_assessment_packet_does_not_silently_pass(self, bound_model, tmp_path):
        occ = make_occurrence()
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "reviewer_stream": "A",
                    "dimensions": {"D1": {"state": "same"}},
                }
            },
        )
        assert findings[0].status is FidelityStatus.NO_CHECKS_EXECUTED
        assert findings[0].primary_eligible is False
        assert findings[0].executed_checks == ()
        assert findings[0].compared_fields == ()
        assert findings[0].difference_fields == ()

    def test_restricted_evidence_schema_matching_fields_are_compatible(
        self, bound_model, tmp_path
    ):
        occ = make_occurrence()
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                    "reference_item_id": "SYN-VS-001",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "source_field_name": "temp",
                        "source_form": "synthetic_form",
                        "source_label": "Temperature",
                        "source_datatype": "number",
                        "source_section": "Vitals",
                    },
                    "review_packet_reference_fields": {
                        "standard_id": "SYN-VS-001",
                        "preferred_label": "Synthetic temperature",
                    },
                }
            },
            reference_definitions={
                "syn-pair-agree": {
                    "standard_id": "SYN-VS-001",
                    "preferred_label": "Synthetic temperature",
                }
            },
        )
        assert findings[0].status is FidelityStatus.COMPATIBLE
        assert findings[0].primary_eligible is True
        assert set(findings[0].executed_checks) == {
            "source_field_name",
            "source_form",
            "source_label",
            "source_datatype",
            "source_section",
            "reference:standard_id",
            "reference:preferred_label",
        }
        assert findings[0].difference_fields == ()
        assert findings[0].compared_fields == findings[0].executed_checks

    def test_restricted_evidence_schema_reports_differences_separately(
        self, bound_model, tmp_path
    ):
        occ = make_occurrence()
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Field_Name": "temp",
                        "Form_Name": "synthetic_form",
                        "Question_Label": "A different historical label",
                    }
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert findings[0].primary_eligible is False
        assert "source_label" in findings[0].executed_checks
        assert findings[0].difference_fields == ("source_label",)
        assert findings[0].compared_fields == findings[0].executed_checks

    def test_nested_source_keys_and_value_wrappers_are_compared(self, bound_model, tmp_path):
        occ = make_occurrence(
            options=(("1", "Yes"), ("0", "No")),
            applicability="[fever] = '1'",
            instruction="Record axillary temperature",
        )
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                    "reference_item_id": "SYN-VS-001",
                    "representation_version": "synthetic-1",
                    "target_version": "1.7-RC1",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Label": {"value": "Temperature"},
                        "Source_Note_Instruction": "Record axillary temperature",
                        "Source_Form": "synthetic_form",
                        "Source_Section": "Vitals",
                        "Source_Field_Type": "text",
                        "Source_Datatype": "number",
                        "Source_Choices": "1, Yes | 0, No",
                        "Source_Unit": "degC",
                        "Source_Branching_Expression": "[fever] = '1'",
                        "Source_Heading": "Vital signs header",
                    },
                    "review_packet_reference_fields": {
                        "Standard_ID": "SYN-VS-001",
                        "Preferred_Label": "Synthetic temperature",
                    },
                }
            },
            reference_definitions={
                "syn-pair-agree": {
                    "standard_id": "SYN-VS-001",
                    "preferred_label": "Synthetic temperature",
                }
            },
        )
        finding = findings[0]
        assert finding.status in {
            FidelityStatus.COMPATIBLE,
            FidelityStatus.DOCUMENTED_NORMALISATION,
        }
        assert finding.primary_eligible is True
        assert finding.executed_checks
        assert finding.compared_fields == finding.executed_checks
        assert "source_label" in finding.executed_checks
        assert "source_choices" in finding.executed_checks
        assert "source_branching_expression" in finding.executed_checks
        assert finding.difference_fields == ()
        assert finding.historical_packet_ref == "pair_evidence_audit_only.jsonl#syn-pair-agree"
        assert finding.representation_version == "synthetic-1"
        assert finding.target_version == "1.7-RC1"
        states = {item["property"]: item["state"] for item in finding.property_records}
        assert states["source_label"] == ComparisonState.MATCHING_VALUES.value
        assert states["source_choices"] == ComparisonState.MATCHING_VALUES.value
        assert "Source_Heading" in finding.unassessed_properties

    def test_missing_packet_is_not_compatible(self, bound_model, tmp_path):
        occ = make_occurrence()
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={},
        )
        assert findings[0].status is FidelityStatus.UNRESOLVED
        assert findings[0].primary_eligible is False
        assert findings[0].executed_checks == ()

    def test_changed_response_domain_is_not_compatible(self, bound_model, tmp_path):
        occ = make_occurrence(options=(("1", "Yes"), ("0", "No")))
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Choices": "1, Yes | 2, Maybe | 0, No",
                    },
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert findings[0].primary_eligible is False
        assert "source_choices" in findings[0].executed_checks
        assert findings[0].difference_fields == ("source_choices",)
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_choices"] == ComparisonState.MATERIAL_DIFFERENCE.value

    def test_lost_branching_expression_is_not_compatible(self, bound_model, tmp_path):
        occ = make_occurrence(applicability=None)
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Branching_Expression": "[fever] = '1'",
                    },
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert findings[0].primary_eligible is False
        assert "source_branching_expression" in findings[0].executed_checks
        assert findings[0].difference_fields == ("source_branching_expression",)
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_branching_expression"] == ComparisonState.SOURCE_UNAVAILABLE.value

    def test_changed_branching_expression_is_not_compatible(self, bound_model, tmp_path):
        occ = make_occurrence(applicability="[fever] = '1'")
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Branching_Expression": "[fever] = '0'",
                    },
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert findings[0].primary_eligible is False
        assert findings[0].difference_fields == ("source_branching_expression",)

    def test_documented_choice_parse_is_not_an_exact_string_rule(self, bound_model, tmp_path):
        occ = make_occurrence(options=(("1", "Yes"), ("0", "No")))
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Choices": "1, Yes | 0, No",
                    },
                }
            },
        )
        assert findings[0].primary_eligible is True
        assert findings[0].status is FidelityStatus.DOCUMENTED_NORMALISATION
        assert "redcap_choices_parse" in findings[0].normalisation_applied
        assert findings[0].difference_fields == ()

    def test_both_absent_is_not_preservation(self, bound_model, tmp_path):
        occ = make_occurrence(applicability=None, options=())
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Label": "Temperature",
                        "Source_Choices": "",
                        "Source_Branching_Expression": "",
                    },
                }
            },
        )
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_choices"] == ComparisonState.NOT_RECORDED_HISTORICALLY.value
        assert states["source_branching_expression"] == ComparisonState.NOT_RECORDED_HISTORICALLY.value
        assert "source_choices" not in findings[0].executed_checks
        assert findings[0].primary_eligible is True

    def test_section_path_matches_reconstructed_form_section_group(self, bound_model, tmp_path):
        occ = make_occurrence(platform=SourcePlatform.OPENCLINICA3, datatype="INT", field_type="text")
        native = tmp_path / "synthetic_form.xls"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Section": "synthetic_form > Vitals",
                    },
                }
            },
        )
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_section"] == ComparisonState.MATCHING_VALUES.value
        assert findings[0].primary_eligible is True

    def test_changed_section_path_is_not_collapsed(self, bound_model, tmp_path):
        occ = make_occurrence(section="Vitals")
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Section": "synthetic_form > Other section > group",
                    },
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert "source_section" in findings[0].difference_fields

    def test_openclinica_int_matches_canonical_integer(self, bound_model, tmp_path):
        occ = make_occurrence(
            platform=SourcePlatform.OPENCLINICA3, datatype="INT", field_type="text"
        )
        native = tmp_path / "synthetic_form.xls"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Datatype": "integer",
                    },
                }
            },
        )
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_datatype"] == ComparisonState.MATCHING_VALUES.value
        assert findings[0].primary_eligible is True

    def test_coded_int_is_not_mapped_to_integer(self, bound_model, tmp_path):
        occ = make_occurrence(
            platform=SourcePlatform.OPENCLINICA3,
            datatype="INT",
            field_type="radio",
            options=(("1", "Yes"), ("0", "No")),
        )
        native = tmp_path / "synthetic_form.xls"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Datatype": "integer",
                    },
                }
            },
        )
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_datatype"] == ComparisonState.MATERIAL_DIFFERENCE.value
        assert findings[0].primary_eligible is False

    def test_note_from_description_when_instruction_empty(self, bound_model, tmp_path):
        occ = make_occurrence(instruction=None, description="Record axillary temperature")
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Note_Instruction": "Record axillary temperature",
                    },
                }
            },
        )
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_note_instruction"] == ComparisonState.MATCHING_VALUES.value
        assert findings[0].primary_eligible is True

    def test_lost_instruction_is_not_filled_from_historical(self, bound_model, tmp_path):
        occ = make_occurrence(instruction=None, description=None)
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Note_Instruction": "A note with no native provenance",
                    },
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_note_instruction"] == ComparisonState.SOURCE_UNAVAILABLE.value

    def test_semicolon_code_label_choices_match(self, bound_model, tmp_path):
        occ = make_occurrence(options=(("1", "Yes"), ("0", "No")))
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Choices": "1=Yes; 0=No",
                    },
                }
            },
        )
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_choices"] == ComparisonState.MATCHING_VALUES.value
        assert findings[0].primary_eligible is True

    def test_changed_choice_code_is_not_normalised_away(self, bound_model, tmp_path):
        occ = make_occurrence(options=(("1", "Yes"), ("0", "No")))
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Choices": "2=Yes; 0=No",
                    },
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert "source_choices" in findings[0].difference_fields

    def test_validation_expression_is_not_compared_to_error_message(self, bound_model, tmp_path):
        occ = make_occurrence(
            datatype="INT",
            field_type="text",
            platform=SourcePlatform.OPENCLINICA3,
            validation={
                "validation": "func(item)>=0",
                "validation_error_message": "must be positive",
                "width_decimal": "8(2)",
            },
        )
        native = tmp_path / "synthetic_form.xls"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Validation_Limits": "func(item)>=0",
                    },
                }
            },
        )
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_validation_limits"] == ComparisonState.MATCHING_VALUES.value
        assert findings[0].primary_eligible is True

    def test_changed_validation_bound_is_not_normalised_away(self, bound_model, tmp_path):
        occ = make_occurrence()
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Validation_Limits": "minimum=35; maximum=99",
                    },
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert "source_validation_limits" in findings[0].difference_fields

    def test_value_trace_records_paths_and_values(self, bound_model, tmp_path):
        from ch5_llm_semantics.fidelity import write_fidelity_value_trace

        occ = make_occurrence(
            platform=SourcePlatform.OPENCLINICA3, datatype="INT", field_type="text"
        )
        native = tmp_path / "synthetic_form.xls"
        native.write_text("x\n", encoding="utf-8")
        join = [
            {
                "analysis_id": "PR-0432ff05a973b7ff6641",
                "native_package_path": str(native),
                "source_field_name": "temp",
                "source_form": "synthetic_form",
                "occurrence_id": occ.occurrence_id,
            }
        ]
        packets = {
            "PR-0432ff05a973b7ff6641": {
                "analysis_id": "PR-0432ff05a973b7ff6641",
                "review_packet_source_fields": {
                    "Source_Section": "synthetic_form > Vitals",
                    "Source_Datatype": "integer",
                    "Source_Note_Instruction": "note",
                },
            }
        }
        dest = tmp_path / "trace.json"
        write_fidelity_value_trace(
            dest,
            join_rows=join,
            occurrences=[occ],
            review_packets=packets,
            analysis_ids=["PR-0432ff05a973b7ff6641"],
        )
        payload = json.loads(dest.read_text(encoding="utf-8"))
        props = {row["property"]: row for row in payload["cases"][0]["properties"]}
        assert props["source_section"]["result"] == ComparisonState.MATCHING_VALUES.value
        assert props["source_section"]["comparison_type_imported"] == "section_path_tuple"
        assert props["source_datatype"]["projection_value"] == "integer"
        assert "historical_value" in props["source_datatype"]

    def test_section_identifier_matches_source_section(self, bound_model, tmp_path):
        occ = make_occurrence(section="Vitals")
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {
                        "Source_Field_Name": "temp",
                        "Source_Form": "synthetic_form",
                        "Source_Section": "Vitals",
                    },
                }
            },
        )
        states = {item["property"]: item["state"] for item in findings[0].property_records}
        assert states["source_section"] == ComparisonState.MATCHING_VALUES.value
        assert findings[0].primary_eligible is True

    def test_reference_matches_alone_cannot_establish_source_fidelity(self, bound_model, tmp_path):
        occ = make_occurrence()
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                    "reference_item_id": "SYN-VS-001",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {"Source_Field_Name": ""},
                    "review_packet_reference_fields": {
                        "standard_id": "SYN-VS-001",
                        "preferred_label": "Synthetic temperature",
                    },
                }
            },
            reference_definitions={
                "syn-pair-agree": {
                    "standard_id": "SYN-VS-001",
                    "preferred_label": "Synthetic temperature",
                    "definition": "A fixture item used only to test software.",
                    "datatype": "decimal",
                    "value_set": "open_decimal",
                }
            },
        )
        assert findings[0].status is FidelityStatus.NO_CHECKS_EXECUTED
        assert findings[0].primary_eligible is False
        source_executed = [
            name for name in findings[0].executed_checks if not str(name).startswith("reference:")
        ]
        assert source_executed == []
        assert any(str(name).startswith("reference:") for name in findings[0].executed_checks)

    def test_changed_unit_is_not_case_folded_or_converted(self, bound_model, tmp_path):
        occ = make_occurrence(unit="degC")
        native = tmp_path / "synthetic_form.csv"
        native.write_text("x\n", encoding="utf-8")
        findings = audit_input_fidelity(
            [
                {
                    "analysis_id": "syn-pair-agree",
                    "native_package_path": str(native),
                    "source_field_name": "temp",
                    "source_form": "synthetic_form",
                }
            ],
            occurrences=[occ],
            review_packets={
                "syn-pair-agree": {
                    "analysis_id": "syn-pair-agree",
                    "review_packet_source_fields": {"Source_Unit": "degF"},
                }
            },
        )
        assert findings[0].status is FidelityStatus.CHANGED_FIELD
        assert "source_unit" in findings[0].difference_fields

    def test_evidence_jsonl_loader_does_not_require_reviewer_stream(self, tmp_path, target_id):
        from ch5_llm_semantics.fidelity import load_historical_evidence_packets

        archive = write_synthetic_restricted_archive(
            tmp_path / "restricted", target_standard_id=target_id
        )
        evidence = archive / "pair_evidence_audit_only.jsonl"
        packets = load_historical_evidence_packets(evidence)
        assert "syn-pair-agree" in packets
        assert "review_packet_source_fields" in packets["syn-pair-agree"]
        with pytest.raises(ValueError, match="reviewer_stream"):
            load_restricted_pair_annotations(evidence)

    def test_request_has_no_reference_labels(self, bound_model):
        from ch5_llm_semantics.fixtures import synthetic_bundle
        from ch5_llm_semantics.instrument import load_instrument

        instrument = load_instrument(WORKBOOK_PATH, d4q_trigger_state="incompatible")
        with use_reference_model(instrument.model):
            bundle, _ = synthetic_bundle(make_occurrence(), pair_id="syn-pair-agree")
            request = build_request(
                pair_id=bundle.pair_id,
                condition=bundle.renderings["W"].condition,
                model_revision="mock",
                repetition=0,
                rendering=bundle.renderings["W"],
                candidate=bundle.candidate,
                instrument=instrument,
                source_hash=bundle.inventory_hash,
                reference_hash="r",
            )
        dumped = json.dumps(request.model_dump(mode="json"))
        assert "reviewer_stream" not in dumped
        assert "derived_outcome" not in dumped
        assert "Y_full" not in dumped
        assert '"gold"' not in dumped
        parity = parity_report(bundle.renderings["F"], bundle.renderings["S"])
        assert parity["equal"] is True


class TestRetrospectiveMetrics:
    def test_per_reviewer_not_2n_and_w_relative_unavailable(self):
        refs = [
            ReferenceRecord(
                pair_id="p",
                evidence_scope="full",
                dimensions={"D1": "same"},
                d4q_invocation="not_invoked",
                derived_outcome="doesNotMatch",
                decision_outcome="assert",
                freeze_hash="x",
                reviewer_stream=ReviewerStream.A,
            ),
            ReferenceRecord(
                pair_id="p",
                evidence_scope="full",
                dimensions={"D1": "different"},
                d4q_invocation="invoked",
                d4q_state="yes",
                raw_d4q_state="yes",
                derived_outcome="doesNotMatch",
                decision_outcome="assert",
                freeze_hash="x",
                reviewer_stream=ReviewerStream.B,
            ),
            ReferenceRecord(
                pair_id="p",
                evidence_scope="full",
                dimensions={"D1": "same"},
                d4q_invocation="not_invoked",
                derived_outcome="doesNotMatch",
                decision_outcome="assert",
                freeze_hash="x",
                reviewer_stream=ReviewerStream.JOINT,
            ),
        ]
        preds = [
            {
                "pair_id": "p",
                "condition": "W",
                "model_revision": "mock",
                "repetition": 0,
                "predicate": {
                    "status": "valid",
                    "relation": "doesNotMatch",
                    "decision_outcome": "assert",
                },
                "dimensions": [{"dimension": "D4q", "invocation": "not_invoked", "state": None}],
            }
        ]
        result = analyse_retrospective_run(
            preds, refs, model="mock", condition="W", repetition=0, scheduled_pair_ids=["p"]
        )
        assert result["not_2n"] is True
        assert result["n_scheduled"] == 1
        assert "wording_relative_correctness" in result["unavailable"]
        a_recovery = next(
            row
            for row in result["reviewer_a"]
            if row["name"] == "primary_determinate_recovery_vs_Y_full"
        )
        assert a_recovery["denominator"] == 1
        assert result["d4q_crosstab"]["A"]["counts"]["model_not_ref_not"] == 1
        assert result["d4q_crosstab"]["B"]["counts"]["model_not_ref_invoked"] == 1
        dumped = json.dumps(result)
        assert '"denominator": 86' not in dumped
        assert '"denominator": 35' not in dumped

    def test_execution_failure_is_not_semantic_abstention(self):
        refs = [
            ReferenceRecord(
                pair_id="p",
                evidence_scope="full",
                dimensions={},
                d4q_invocation="not_invoked",
                derived_outcome="doesNotMatch",
                decision_outcome="assert",
                freeze_hash="x",
                reviewer_stream=ReviewerStream.A,
            )
        ]
        preds = [
            {
                "pair_id": "p",
                "condition": "F",
                "model_revision": "mock",
                "repetition": 0,
                "predicate": {
                    "status": "transport_failure",
                    "relation": None,
                    "decision_outcome": None,
                },
            }
        ]
        result = analyse_retrospective_run(
            preds, refs, model="mock", condition="F", repetition=0, scheduled_pair_ids=["p"]
        )
        failures = next(
            row
            for row in result["reviewer_a"]
            if row["name"] == "execution_failures_on_determinate_full"
        )
        abstentions = next(
            row
            for row in result["reviewer_a"]
            if row["name"] == "semantic_abstentions_on_determinate_full"
        )
        assert failures["numerator"] == 1
        assert abstentions["numerator"] == 0


class TestClassificationSecondary:
    def test_classification_import_does_not_block_primary(self, loaded_model, target_id, tmp_path):
        archive = write_synthetic_restricted_archive(
            tmp_path / "restricted", target_standard_id=target_id
        )
        records = import_classification_reference(
            archive / "occurrence_annotations_by_reviewer.jsonl"
        )
        assert len(records) == 4
        gap = next(
            item
            for item in records
            if item.analysis_id == "syn-occ-gap" and item.reviewer_stream is ReviewerStream.A
        )
        assert is_governed_assignment(gap.role, gap.role_decision_basis) is False
        config = load_config(RETRO_YAML)
        assert config.secondary_classification_requested is True
        assert config.secondary_classification_blocks_primary is False


class TestCliSyntheticOutcomes:
    def test_prepare_reviewer_outcomes_writes_both_streams(self, loaded_model, target_id, tmp_path):
        archive = write_synthetic_restricted_archive(
            tmp_path / "restricted", target_standard_id=target_id
        )
        work = tmp_path / "work"
        config_path = tmp_path / "retro.yaml"
        config_path.write_text(
            RETRO_YAML.read_text(encoding="utf-8")
            .replace(
                "work_dir: experiments/ch5_llm_semantics/work/retrospective",
                f"work_dir: {work.as_posix()}",
            )
            .replace(
                "reference_model_path: OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx",
                f"reference_model_path: {WORKBOOK_PATH.as_posix()}",
            ),
            encoding="utf-8",
        )
        code = main(
            [
                "prepare-reviewer-outcomes",
                "--config",
                str(config_path),
                "--restricted-dir",
                str(archive),
                "--out",
                str(work / "reviewer_outcomes"),
            ]
        )
        assert code == 0
        a_path = work / "reviewer_outcomes" / "reviewer_A_outcomes.jsonl"
        b_path = work / "reviewer_outcomes" / "reviewer_B_outcomes.jsonl"
        assert a_path.is_file()
        assert b_path.is_file()
        a_rows = [
            json.loads(line) for line in a_path.read_text(encoding="utf-8").splitlines() if line
        ]
        assert {row["reviewer_stream"] for row in a_rows} == {"A"}
        assert all(row["reviewer_provenance"]["predicate"]["deriver_version"] for row in a_rows)
        assert all(row["reviewer_provenance"]["deriver_status"] for row in a_rows)
        validate = main(["validate", "--config", str(config_path)])
        assert validate == 0


def test_apply_predicates_still_used_for_reviewer_states(loaded_model, target_id):
    response = AssessmentResponse(
        dimensions=(
            DimensionOutput(dimension="D1", state="different"),
            DimensionOutput(dimension="D2", state="same"),
            DimensionOutput(dimension="D3", state="compatible"),
            DimensionOutput(dimension="D4", state="incompatible"),
            DimensionOutput(dimension="D4q", invocation=D4qWrapper.INVOKED, state="yes"),
            DimensionOutput(dimension="D5", state="same"),
            DimensionOutput(dimension="D6", state="same"),
        )
    )
    with use_reference_model(loaded_model):
        outcome = apply_predicates(
            response,
            model=loaded_model,
            occurrence_id="o",
            target_standard_id=target_id,
            d4q_trigger_state="incompatible",
            visible_fact_ids=(),
        )
    assert outcome.derivation is not None
    assert outcome.derivation.correspondence.relation == "doesNotMatch"


class TestProviderProbe:
    def test_ollama_show_records_identity_without_chat(self):
        from ch5_llm_semantics.config import ModelCandidate, ProviderKind
        from ch5_llm_semantics.providers import probe_ollama_identity

        def transport(url: str, body: dict, timeout: float) -> dict:
            assert url.endswith("/api/show")
            assert body == {"model": "qwen3.6:27b"}
            assert timeout > 0
            return {
                "digest": "sha256:synthetic",
                "details": {
                    "family": "qwen3",
                    "parameter_size": "27B",
                    "quantization_level": "Q4_K_M",
                },
                "model_info": {"qwen3.context_length": 32768},
            }

        probe = probe_ollama_identity(
            ModelCandidate(
                provider=ProviderKind.OLLAMA,
                requested_id="qwen3.6:27b",
                display_name="local-qwen3.6-27b",
            ),
            transport=transport,
        )
        assert probe["chat_called"] is False
        assert probe["research_payload_sent"] is False
        assert probe["digest"] == "sha256:synthetic"
        assert probe["requested_id"] == "qwen3.6:27b"

    def test_ollama_probe_refuses_substitution(self):
        from ch5_llm_semantics.config import ModelCandidate, ProviderKind
        from ch5_llm_semantics.errors import AuthorisationError
        from ch5_llm_semantics.providers import probe_ollama_identity

        with pytest.raises(AuthorisationError, match="no substitution"):
            probe_ollama_identity(
                ModelCandidate(
                    provider=ProviderKind.OLLAMA,
                    requested_id="qwen3.6:latest",
                    display_name="not-allowed",
                ),
                transport=lambda *_: {},
            )

    def test_verify_provider_requires_synthetic_only(self, tmp_path):
        config_path = tmp_path / "cfg.yaml"
        config_path.write_text(
            (ROOT / "experiments/ch5_llm_semantics/retrospective_reanalysis.yaml").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        assert main(["verify-provider", "--config", str(config_path), "--provider", "ollama"]) == 1

    def test_tags_records_installed_digest_and_ignores_latest(self):
        from ch5_llm_semantics.config import ModelCandidate, ProviderKind
        from ch5_llm_semantics.providers import probe_ollama_tags

        def getter(url: str, timeout: float) -> dict:
            assert url.endswith("/api/tags")
            return {
                "models": [
                    {
                        "name": "qwen3.6:latest",
                        "digest": "sha256:must-not-use",
                    },
                    {
                        "name": "qwen3.6:27b",
                        "digest": "sha256:full-installed-digest",
                        "size": 123,
                    },
                ]
            }

        tags = probe_ollama_tags(
            ModelCandidate(
                provider=ProviderKind.OLLAMA,
                requested_id="qwen3.6:27b",
                display_name="local-qwen3.6-27b",
            ),
            transport=getter,
        )
        assert tags["digest"] == "sha256:full-installed-digest"
        assert tags["requested_id"] == "qwen3.6:27b"
        assert tags["chat_called"] is False

    def test_tags_refuses_latest_substitution(self):
        from ch5_llm_semantics.config import ModelCandidate, ProviderKind
        from ch5_llm_semantics.errors import AuthorisationError
        from ch5_llm_semantics.providers import probe_ollama_tags

        with pytest.raises(AuthorisationError, match="no substitution"):
            probe_ollama_tags(
                ModelCandidate(
                    provider=ProviderKind.OLLAMA,
                    requested_id="qwen3.6:latest",
                    display_name="not-allowed",
                ),
                transport=lambda *_: {"models": []},
            )

    def test_synthetic_chat_unknown_is_verified_and_metadata_only_is_not(self):
        from ch5_llm_semantics.config import ModelCandidate, ProviderKind
        from ch5_llm_semantics.fixtures import synthetic_bundle
        from ch5_llm_semantics.instrument import load_instrument
        from ch5_llm_semantics.prompts import request_messages
        from ch5_llm_semantics.providers import json_schema, verify_ollama_synthetic_inference

        instrument = load_instrument(WORKBOOK_PATH, d4q_trigger_state="incompatible")
        with use_reference_model(instrument.model):
            bundle, _ = synthetic_bundle(make_occurrence(), pair_id="syn-verify-provider")
            request = build_request(
                pair_id=bundle.pair_id,
                condition=bundle.renderings["W"].condition,
                model_revision="qwen3.6:27b",
                repetition=0,
                rendering=bundle.renderings["W"],
                candidate=bundle.candidate,
                instrument=instrument,
                source_hash=bundle.inventory_hash,
                reference_hash="synthetic",
            )
        expected_messages = [dict(item) for item in request_messages(request)]
        schema = json_schema()

        def getter(url: str, timeout: float) -> dict:
            assert "/api/generate" not in url
            assert url.endswith("/api/tags")
            return {
                "models": [
                    {"name": "qwen3.6:latest", "digest": "sha256:wrong"},
                    {"name": "qwen3.6:27b", "digest": "sha256:full-installed-digest"},
                ]
            }

        def poster(url: str, body: dict, timeout: float) -> dict:
            assert "/api/generate" not in url
            if url.endswith("/api/show"):
                return {
                    "details": {"family": "qwen3", "parameter_size": "27B"},
                    "model_info": {"qwen3.context_length": 262144},
                }
            assert url.endswith("/api/chat")
            assert body["model"] == "qwen3.6:27b"
            assert "latest" not in body["model"]
            assert body["stream"] is False
            assert body["format"] == schema
            assert body["think"] is False
            assert body["options"]["temperature"] == 0.0
            assert body["options"]["num_ctx"] == 8192
            assert body["options"]["num_predict"] == 800
            assert body["messages"][0]["role"] == "system"
            assert json.dumps(schema, sort_keys=True) in body["messages"][0]["content"]
            assert body["messages"][1] == expected_messages[1]
            return {
                "model": "qwen3.6:27b",
                "message": {
                    "role": "assistant",
                    "content": json.dumps(_unknown_assessment()),
                },
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 11,
                "eval_count": 18,
            }

        candidate = ModelCandidate(
            provider=ProviderKind.OLLAMA,
            requested_id="qwen3.6:27b",
            display_name="local-qwen3.6-27b",
            context_length=8192,
            max_output_tokens=800,
            disable_thinking=True,
        )
        result = verify_ollama_synthetic_inference(
            candidate, request, get=getter, post=poster
        )
        assert result["verified"] is True
        assert result["metadata_only"] is False
        assert result["chat_called"] is True
        assert result["generate_called"] is False
        assert result["installed_digest"] == "sha256:full-installed-digest"
        assert result["show_digest"] is None
        assert result["configured_context_length"] == 8192
        assert result["advertised_context_length"] == 262144
        assert result["clinical_correctness_assessed"] is False
        assert result["research_inference_enabled"] is False
        assert result["unknown_or_not_invoked_n"] == 7
        assert result["usage"]["eval_count"] == 18

        from ch5_llm_semantics.providers import probe_ollama_identity

        probe = probe_ollama_identity(candidate, transport=poster)
        assert probe["chat_called"] is False
        assert "verified" not in probe
        assert probe["route"] == "/api/show"

    def test_truncated_chat_is_not_verified(self):
        from ch5_llm_semantics.config import ModelCandidate, ProviderKind
        from ch5_llm_semantics.fixtures import synthetic_bundle
        from ch5_llm_semantics.instrument import load_instrument
        from ch5_llm_semantics.providers import verify_ollama_synthetic_inference

        instrument = load_instrument(WORKBOOK_PATH, d4q_trigger_state="incompatible")
        with use_reference_model(instrument.model):
            bundle, _ = synthetic_bundle(make_occurrence(), pair_id="syn-verify-provider")
            request = build_request(
                pair_id=bundle.pair_id,
                condition=bundle.renderings["W"].condition,
                model_revision="qwen3.6:27b",
                repetition=0,
                rendering=bundle.renderings["W"],
                candidate=bundle.candidate,
                instrument=instrument,
                source_hash=bundle.inventory_hash,
                reference_hash="synthetic",
            )

        def getter(url: str, timeout: float) -> dict:
            return {"models": [{"name": "qwen3.6:27b", "digest": "sha256:full-installed-digest"}]}

        def poster(url: str, body: dict, timeout: float) -> dict:
            if url.endswith("/api/show"):
                return {"details": {}, "model_info": {}}
            return {
                "model": "qwen3.6:27b",
                "message": {"role": "assistant", "content": json.dumps(_unknown_assessment())},
                "done": True,
                "done_reason": "length",
            }

        result = verify_ollama_synthetic_inference(
            ModelCandidate(
                provider=ProviderKind.OLLAMA,
                requested_id="qwen3.6:27b",
                display_name="local-qwen3.6-27b",
            ),
            request,
            get=getter,
            post=poster,
        )
        assert result["verified"] is False
        assert result["truncated"] is True
        assert result["verification_status"] == "inference_incomplete"

    def test_cli_metadata_only_is_not_verified(self, tmp_path, monkeypatch):
        work = tmp_path / "work"
        work.mkdir()
        text = RETRO_YAML.read_text(encoding="utf-8")
        text = text.replace(
            "work_dir: experiments/ch5_llm_semantics/work/retrospective",
            f"work_dir: '{work.as_posix()}'",
        )
        config_path = tmp_path / "cfg.yaml"
        config_path.write_text(text, encoding="utf-8")

        def fake_probe(candidate, transport=None):
            return {
                "route": "/api/show",
                "chat_called": False,
                "generate_called": False,
                "research_payload_sent": False,
                "requested_id": "qwen3.6:27b",
                "digest": None,
            }

        monkeypatch.setattr("ch5_llm_semantics.providers.probe_ollama_identity", fake_probe)
        assert (
            main(
                [
                    "verify-provider",
                    "--config",
                    str(config_path),
                    "--provider",
                    "ollama",
                    "--synthetic-only",
                ]
            )
            == 0
        )
        payload = json.loads((work / "provider_probe.json").read_text(encoding="utf-8"))
        assert payload["verified"] is False
        assert payload["metadata_only"] is True
        assert payload["verification_status"] == "metadata_only_incomplete"
        assert payload["probe"]["chat_called"] is False

    def test_keyed_dimension_object_is_wrong_structure(self):
        from pydantic import ValidationError

        from ch5_llm_semantics.providers import json_schema, parse_response_text

        captured = {
            "D1": {"state": "unknown", "justification": "not enough evidence in the current.", "facts_cited": []},
            "D2": {"state": "unknown", "justification": "not enough evidence in the current.", "facts_cited": []},
            "D3": {"state": "unknown", "justification": "not enough evidence in the current.", "facts_cited": []},
            "D4": {"state": "unknown", "justification": "not enough evidence in the current.", "facts_cited": []},
            "D4q": {"invocation": "not_invoked", "state": None},
            "D5": {"state": "unknown", "justification": "not enough evidence in the current.", "facts_cited": []},
            "D6": {"state": "unknown", "justification": "not enough evidence in the current.", "facts_cited": []},
        }
        with pytest.raises(ValidationError, match="dimensions"):
            parse_response_text(json.dumps(captured))
        schema = json_schema()
        assert schema["required"] == ["dimensions"]
        branches = schema["properties"]["dimensions"]["items"]["anyOf"]
        non_d4q = next(
            branch
            for branch in branches
            if branch["properties"]["dimension"].get("enum") == ["D1", "D2", "D3", "D4", "D5", "D6"]
        )
        d4q = next(
            branch
            for branch in branches
            if branch["properties"]["dimension"].get("enum") == ["D4q"]
        )
        assert "invocation" not in non_d4q["required"]
        assert non_d4q["properties"]["invocation"] == {"type": "null"}
        assert "invocation" in d4q["required"]
        assert d4q["properties"]["invocation"]["enum"] == ["invoked", "not_invoked"]

    def test_non_d4q_invocation_wrapper_is_rejected(self):
        from pydantic import ValidationError

        from ch5_llm_semantics.providers import parse_response_text

        payload = {
            "dimensions": [
                {
                    "dimension": name,
                    "invocation": "invoked",
                    "state": "unknown" if name != "D4q" else None,
                    "evidence_category": None,
                    "fact_refs": [],
                    "justification": None,
                }
                if name != "D4q"
                else {
                    "dimension": "D4q",
                    "invocation": "not_invoked",
                    "state": None,
                    "evidence_category": None,
                    "fact_refs": [],
                    "justification": None,
                }
                for name in ("D1", "D2", "D3", "D4", "D4q", "D5", "D6")
            ]
        }
        with pytest.raises(ValidationError, match="invocation wrappers apply only to D4q"):
            parse_response_text(json.dumps(payload))

    def test_omitted_or_null_non_d4q_invocation_is_valid(self):
        from ch5_llm_semantics.providers import parse_response_text
        from ch5_llm_semantics.schemas import D4qWrapper

        payload = _unknown_assessment()
        for item in payload["dimensions"]:
            if item["dimension"] != "D4q":
                item.pop("invocation", None)
        parsed = parse_response_text(json.dumps(payload))
        by_name = {item.dimension: item for item in parsed.dimensions}
        assert by_name["D1"].invocation is None
        assert by_name["D4"].invocation is None
        assert by_name["D4q"].invocation is D4qWrapper.NOT_INVOKED
        assert by_name["D4q"].state is None

    def test_empty_content_with_thinking_is_not_parsed(self):
        from ch5_llm_semantics.config import ModelCandidate, ProviderKind
        from ch5_llm_semantics.providers import ollama_chat_assessment
        from ch5_llm_semantics.schemas import TransportStatus

        request = _minimal_request()

        def poster(url: str, body: dict, timeout: float) -> dict:
            assert body["think"] is False
            assert body["options"]["temperature"] == 0.0
            return {
                "model": "qwen3.6:27b",
                "message": {"role": "assistant", "content": "", "thinking": "internal notes"},
                "done": True,
                "done_reason": "stop",
            }

        result = ollama_chat_assessment(
            ModelCandidate(
                provider=ProviderKind.OLLAMA,
                requested_id="qwen3.6:27b",
                display_name="local-qwen3.6-27b",
                disable_thinking=True,
            ),
            request,
            post=poster,
        )
        assert result.transport_status is TransportStatus.MALFORMED
        assert "thinking was not parsed" in (result.error or "")
        assert result.parsed is None


def _minimal_request():
    from ch5_llm_semantics.config import Condition
    from ch5_llm_semantics.schemas import ArmRendering, AssessmentRequest

    return AssessmentRequest(
        pair_id="syn-verify-provider",
        condition=Condition.W,
        model_revision="qwen3.6:27b",
        repetition=0,
        prompt_version="v",
        schema_version="v",
        source_projection=ArmRendering(
            condition=Condition.W,
            text="{}",
            fact_ids=(),
            field_manifest=(),
            character_count=2,
            token_count_estimate=1,
            rendering_hash="h",
        ),
        reference_candidate={},
        instrument={
            "d4q_question": "q",
            "d4q_trigger_state": "incompatible",
            "dimensions": {},
        },
        visible_fact_ids=(),
        request_hash="h",
        source_hash="s",
        reference_hash="r",
    )


def _unknown_assessment() -> dict:
    dimensions = []
    for name in ("D1", "D2", "D3", "D4", "D4q", "D5", "D6"):
        if name == "D4q":
            dimensions.append(
                {
                    "dimension": name,
                    "invocation": "not_invoked",
                    "state": None,
                    "evidence_category": "unavailable",
                    "fact_refs": ["f1"],
                    "justification": "synthetic: D4q is not invoked",
                }
            )
        else:
            dimensions.append(
                {
                    "dimension": name,
                    "invocation": None,
                    "state": "unknown",
                    "evidence_category": "unavailable",
                    "fact_refs": ["f1"],
                    "justification": "synthetic: evidence does not settle this dimension",
                }
            )
    return {"dimensions": dimensions}


def _write_freeze_artefacts(work: Path, cases: list[dict]) -> None:
    work.mkdir(parents=True, exist_ok=True)
    prepared_n = len(cases)
    (work / "prepared_case_manifest.json").write_text(
        json.dumps(
            {
                "selected_n": prepared_n + 25,
                "prepared_n": prepared_n,
                "unresolved_n": 25,
                "cases": cases,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (work / "unresolved_matches.json").write_text(
        json.dumps({"n": 25, "cases": [{"analysis_id": f"RCB-{i:03d}"} for i in range(25)]})
        + "\n",
        encoding="utf-8",
    )
    join_lines = [
        "analysis_id,native_package_path,source_form,source_field_name,occurrence_id,reference_item_id,representation_version"
    ]
    for case in cases:
        if str(case.get("platform") or "").startswith("openclinica"):
            join_lines.append(
                f"{case['analysis_id']},C:/oc.xlsx,form,FIELD,OCC-1,OVG-X,openclinica3-1.0.0"
            )
    (work / "source_join_map.csv").write_text("\n".join(join_lines) + "\n", encoding="utf-8")
    (work / "fidelity_audit.json").write_text(
        json.dumps(
            {
                "fidelity_version": FIDELITY_VERSION,
                "prepared_n": prepared_n,
                "selected_n": prepared_n,
                "excluded_n": 0,
                "checks_executed_n": 1,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (work / "inference_bundles.json").write_text(
        json.dumps([{"pair_id": case["analysis_id"]} for case in cases]) + "\n",
        encoding="utf-8",
    )
    (work / "provider_synthetic_inference.json").write_text(
        json.dumps(
            {
                "verified": True,
                "chat_called": True,
                "structured_output_valid": True,
                "requested_id": "qwen3.6:27b",
                "installed_digest": "abc",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    outcomes = work / "reviewer_outcomes"
    outcomes.mkdir(parents=True, exist_ok=True)
    for stream, name in (("A", "reviewer_A_outcomes.jsonl"), ("B", "reviewer_B_outcomes.jsonl")):
        (outcomes / name).write_text(
            "".join(
                json.dumps({"analysis_id": case["analysis_id"], "reviewer_stream": stream}) + "\n"
                for case in cases
            ),
            encoding="utf-8",
        )


def _freeze_config(work: Path, **updates):
    from ovg_crf_mapper.semantic_comparison.orchestrator import COMPARISON_VERSION

    payload = {
        "dataset_mode": "legacy_reviewed_reanalysis",
        "experiment_id": LEGACY_REVIEWED_REANALYSIS_ID,
        "models": [
            {
                "provider": "ollama",
                "requested_id": "qwen3.6:27b",
                "display_name": "local-qwen3.6-27b",
                "local": True,
                "verified": True,
            }
        ],
        "reference_version": "1.7-RC1",
        "framework_version": COMPARISON_VERSION,
        "software_version": PACKAGE_VERSION,
        "pair_manifest_path": work / "prepared_case_manifest.json",
        "work_dir": work,
        "permissions": {
            "live_execution": False,
            "hosted_openai_approved": False,
            "budget_approved": False,
            "send_research_metadata_to_hosted_model": False,
            "ollama_remote_endpoint_approved": False,
        },
        "placeholders": [],
    }
    payload.update(updates)
    return ExperimentConfig.model_validate(payload)


class TestFreezePrerequisites:
    def test_openclinica_only_manifest_does_not_block_on_outside_redcap_identity(
        self, tmp_path: Path
    ):
        work = tmp_path / "work"
        cases = [
            {
                "analysis_id": "PR-oc-1",
                "platform": "openclinica3",
                "input_fidelity_status": "documented_normalisation",
            }
        ]
        _write_freeze_artefacts(work, cases)
        unresolved_before = (work / "unresolved_matches.json").read_text(encoding="utf-8")
        report = evaluate_freeze_prerequisites(_freeze_config(work), repo_root=ROOT)
        assert REDCAP_IDENTITY_PLACEHOLDER not in report["blocked"]
        assert report["resolved"][REDCAP_IDENTITY_PLACEHOLDER]["applies"] is False
        assert report["resolved"]["unresolved_redcap_outside_cohort_n"] == 25
        assert report["resolved"]["redcap_identity_marked_resolved"] is False
        assert (work / "unresolved_matches.json").read_text(encoding="utf-8") == unresolved_before
        assert report["blocked"] == []

    def test_redcap_in_prepared_manifest_still_blocks_identity(self, tmp_path: Path):
        work = tmp_path / "work"
        cases = [
            {
                "analysis_id": "RCB-001",
                "platform": "redcap",
                "input_fidelity_status": "documented_normalisation",
            }
        ]
        _write_freeze_artefacts(work, cases)
        unresolved_before = (work / "unresolved_matches.json").read_text(encoding="utf-8")
        report = evaluate_freeze_prerequisites(_freeze_config(work), repo_root=ROOT)
        assert REDCAP_IDENTITY_PLACEHOLDER in report["blocked"]
        assert report["resolved"]["redcap_identity_marked_resolved"] is False
        assert (work / "unresolved_matches.json").read_text(encoding="utf-8") == unresolved_before

    def test_real_prepared_openclinica_cohort_does_not_require_redcap_identity(self):
        manifest = (
            ROOT
            / "experiments"
            / "ch5_llm_semantics"
            / "work"
            / "retrospective"
            / "prepared_case_manifest.json"
        )
        if not manifest.is_file():
            pytest.skip("prepared retrospective artefacts are local")
        config = load_config(RETRO_YAML)
        report = evaluate_freeze_prerequisites(config, repo_root=ROOT)
        assert REDCAP_IDENTITY_PLACEHOLDER not in report["blocked"]
        assert report["resolved"]["prepared_platforms"] == {"openclinica3": 22}
        assert report["resolved"]["redcap_identity_marked_resolved"] is False
        assert report["resolved"]["unresolved_redcap_outside_cohort_n"] == 25
        assert report["blocked"] == []


class TestRunGuardEnvironment:
    def test_empty_env_without_cursor_ancestor_is_not_cursor(self):
        report = inspect_execution_environment(
            environ={},
            cwd=ROOT,
            ancestors=["pwsh.exe", "explorer.exe"],
        )
        assert report["in_editor_session"] is False
        assert report["editor_env_vars_present"] is False
        assert report["config_flag_in_editor"] is False
        assert report["import_time_editor_state"] is False
        assert report["hard_coded_execution_policy_if_live_models"] is False

    def test_cursor_env_var_classifies_session(self):
        report = inspect_execution_environment(
            environ={"CURSOR_TRACE_ID": "abc"},
            cwd=ROOT,
            ancestors=["pwsh.exe"],
        )
        assert report["in_editor_session"] is True
        assert report["editor_env_var_names"] == ["CURSOR_TRACE_ID"]

    def test_cursor_ancestor_classifies_session(self):
        report = inspect_execution_environment(
            environ={},
            cwd=ROOT,
            ancestors=["pwsh.exe", f"{EDITOR_PROCESS_NAMES[0]}.exe"],
        )
        assert report["in_editor_session"] is True
        assert report["editor_named_ancestor"] is True

    def test_run_without_execute_in_editor_prints_refusal(self, monkeypatch, tmp_path, capsys):
        from io import StringIO

        monkeypatch.setattr(
            "ch5_llm_semantics.cli.inspect_execution_environment",
            lambda: {"in_editor_session": True},
        )
        work = tmp_path / "work"
        work.mkdir()
        config_path = tmp_path / "retro.yaml"
        config_path.write_text(
            RETRO_YAML.read_text(encoding="utf-8").replace(
                "work_dir: experiments/ch5_llm_semantics/work/retrospective",
                f"work_dir: {work.as_posix()}",
            ),
            encoding="utf-8",
        )
        code = main(
            [
                "run",
                "--config",
                str(config_path),
                "--manifest",
                str(work / "frozen_manifest.json"),
                "--authorisation",
                str(tmp_path / "a.json"),
            ],
            out=StringIO(),
        )
        captured = capsys.readouterr()
        assert code == 1
        assert EDITOR_LIVE_RUN_REFUSAL in captured.err

    def test_run_without_execute_outside_cursor_does_not_use_cursor_message(
        self, monkeypatch, tmp_path, capsys
    ):
        from io import StringIO

        from ch5_llm_semantics.fixtures import synthetic_bundle
        from ch5_llm_semantics.runner import write_run_only_bundle
        from ovg_crf_mapper.contracts.validation import use_reference_model
        from ovg_crf_mapper.reference_model.loader import load_reference_model

        monkeypatch.setattr(
            "ch5_llm_semantics.cli.inspect_execution_environment",
            lambda: {"in_editor_session": False},
        )
        work = tmp_path / "work"
        model = load_reference_model(WORKBOOK_PATH)
        with use_reference_model(model):
            bundle, _ = synthetic_bundle(make_occurrence(), pair_id="syn-1")
            write_run_only_bundle(work, [bundle])
        config_path = tmp_path / "retro.yaml"
        text = RETRO_YAML.read_text(encoding="utf-8")
        text = text.replace(
            "work_dir: experiments/ch5_llm_semantics/work/retrospective",
            f"work_dir: {work.as_posix()}",
        )
        text = text.replace(
            "reference_model_path: OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx",
            f"reference_model_path: {WORKBOOK_PATH.as_posix()}",
        )
        config_path.write_text(text, encoding="utf-8")
        out = StringIO()
        code = main(
            [
                "run",
                "--config",
                str(config_path),
                "--manifest",
                str(work / "frozen.json"),
                "--authorisation",
                str(tmp_path / "a.json"),
            ],
            out=out,
        )
        captured = capsys.readouterr()
        assert EDITOR_LIVE_RUN_REFUSAL not in captured.err
        assert code == 1
        payload = json.loads(out.getvalue())
        assert payload["execute"] is False
        assert payload["network"] is False
        assert payload["research_schedule"]["conditions"] == ["W", "F", "S"]
        assert payload["research_schedule"]["repetitions"] == 1
        assert payload["research_schedule"]["models"] == ["qwen3.6:27b"]
        assert payload["research_schedule"]["mock_excluded"] is True
        assert payload["research_schedule"]["openai_excluded"] is True
        assert payload["research_schedule"]["logical_requests"] == 3
        assert payload["research_schedule"]["pairs"] == 1

    def test_diagnose_run_guard_reports_research_schedule(self, monkeypatch):
        from io import StringIO

        monkeypatch.setattr(
            "ch5_llm_semantics.cli.inspect_execution_environment",
            lambda: inspect_execution_environment(
                environ={},
                cwd=ROOT,
                ancestors=["pwsh.exe", "explorer.exe"],
            ),
        )
        out = StringIO()
        code = main(["diagnose-run-guard", "--config", str(RETRO_YAML)], out=out)
        assert code == 0
        payload = json.loads(out.getvalue())
        assert payload["components"]["execute_flag_not_consulted"] is True
        assert payload["components"]["legacy_unconditional_if_live_models"] is True
        assert payload["components"]["current_condition"] == (
            "config_has_non_mock_models AND in_editor_session"
        )
        assert payload["guard_refuses_live_run"] is False
        assert payload["research_schedule"]["pairs"] == 22
        assert payload["research_schedule"]["logical_requests"] == 66
        assert payload["research_schedule"]["models"] == ["qwen3.6:27b"]
        assert payload["research_schedule"]["mock_excluded"] is True
        assert payload["research_schedule"]["openai_excluded"] is True


