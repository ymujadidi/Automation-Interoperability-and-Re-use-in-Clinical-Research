"""End-to-end orchestration: run, resume, isolate, export, review."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.persistence.repository import SqliteAssertionRepository
from ovg_crf_mapper.pipeline.orchestrator import (
    PipelineRun,
    RunStore,
    StageExecutionError,
    derive_run_id,
    run_package,
    run_request,
)
from ovg_crf_mapper.pipeline.review_package import (
    export_review_package,
    load_review_decisions,
    review_rows,
)
from ovg_crf_mapper.pipeline.run_manifest import RunRequest, StageOutcome, load_run_request
from ovg_crf_mapper.pipeline.stages import STAGE_ORDER, STAGES, StageId, downstream_of
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH, write_workbook

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
OC_CRF = ROOT / "openclinica_crf_b.xls"
SYNTHETIC_RULES = (
    ROOT / "tests" / "fixtures" / "openclinica" / "synthetic_rules" / "valid_rules.xml"
)


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture
def redcap_package():
    return SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT)


class TestStageDeclaration:
    def test_every_stage_runs_after_its_dependencies(self) -> None:
        seen: set[StageId] = set()
        for stage_id in STAGE_ORDER:
            assert set(STAGES[stage_id].depends_on) <= seen
            seen.add(stage_id)

    def test_invalidating_a_stage_invalidates_what_reads_it(self) -> None:
        """Coverage reads retrieval, so a changed retrieval cannot leave coverage standing."""
        assert StageId.COVERAGE in downstream_of(StageId.RETRIEVE)
        assert StageId.ASSEMBLE in downstream_of(StageId.IMPORT)

    def test_a_stage_is_not_downstream_of_itself(self) -> None:
        assert StageId.RETRIEVE not in downstream_of(StageId.RETRIEVE)

    def test_siblings_do_not_invalidate_each_other(self) -> None:
        """Derivation and transformation both read the assessment and neither reads the other."""
        assert StageId.TRANSFORM not in downstream_of(StageId.DERIVE)
        assert StageId.DERIVE not in downstream_of(StageId.TRANSFORM)

    def test_normalisation_does_not_invalidate_the_import_it_read(self) -> None:
        assert StageId.IMPORT not in downstream_of(StageId.NORMALISE)


class TestEndToEnd:
    def test_instrument_csv_runs_to_assertions(self, model, redcap_package, tmp_path) -> None:
        manifest, assertions = run_package(redcap_package, model=model, work_dir=tmp_path)
        assert len(assertions) == 198
        assert manifest.assertion_count == 198
        assert manifest.review_queue_size == 154
        assert all(record.outcome is StageOutcome.COMPUTED for record in manifest.stages)

    def test_the_manifest_records_every_stage(self, model, redcap_package, tmp_path) -> None:
        manifest, _ = run_package(redcap_package, model=model, work_dir=tmp_path)
        assert tuple(record.stage_id for record in manifest.stages) == STAGE_ORDER
        assert all(record.result_digest for record in manifest.stages)

    def test_the_manifest_carries_the_binding_and_the_source_checksums(
        self, model, redcap_package, tmp_path
    ) -> None:
        manifest, _ = run_package(redcap_package, model=model, work_dir=tmp_path)
        assert manifest.reference_model_checksum == model.binding.workbook_checksum
        assert str(INSTRUMENT.name) in " ".join(manifest.source_file_checksums)

    def test_import_findings_reach_the_manifest(self, model, redcap_package, tmp_path) -> None:
        """The DL-019 mapping ambiguities are reported, not buried in the import result."""
        manifest, _ = run_package(redcap_package, model=model, work_dir=tmp_path)
        assert any("profile_mapping" in finding for finding in manifest.findings)

    def test_stopping_early_runs_only_the_prefix(self, model, redcap_package, tmp_path) -> None:
        manifest, assertions = run_package(
            redcap_package, model=model, work_dir=tmp_path, stop_after=StageId.TYPE
        )
        assert tuple(r.stage_id for r in manifest.stages) == (
            StageId.IMPORT,
            StageId.NORMALISE,
            StageId.TYPE,
        )
        assert assertions == ()

    def test_openclinica_runs_without_any_rule_xml(self, model, tmp_path) -> None:
        package = SourcePackage(
            source_platform=SourcePlatform.OPENCLINICA3, primary_crf_file=OC_CRF
        )
        manifest, assertions = run_package(package, model=model, work_dir=tmp_path)
        assert len(assertions) == 138
        assert manifest.record_for(StageId.IMPORT) is not None


class TestResume:
    def test_a_second_run_reuses_everything(self, model, redcap_package, tmp_path) -> None:
        run_package(redcap_package, model=model, work_dir=tmp_path)
        manifest, assertions = run_package(redcap_package, model=model, work_dir=tmp_path)
        assert all(record.outcome is StageOutcome.REUSED for record in manifest.stages)
        assert len(assertions) == 198

    def test_reuse_produces_identical_results(self, model, redcap_package, tmp_path) -> None:
        first, _ = run_package(redcap_package, model=model, work_dir=tmp_path)
        second, _ = run_package(redcap_package, model=model, work_dir=tmp_path)
        assert [r.result_digest for r in first.stages] == [r.result_digest for r in second.stages]

    def test_no_resume_recomputes(self, model, redcap_package, tmp_path) -> None:
        run_package(redcap_package, model=model, work_dir=tmp_path)
        manifest, _ = run_package(redcap_package, model=model, work_dir=tmp_path, resume=False)
        assert all(record.outcome is StageOutcome.COMPUTED for record in manifest.stages)

    def test_a_different_workbook_is_a_different_run(self, model, redcap_package, tmp_path) -> None:
        """The point of DL-035, at the orchestration layer: nothing stale is reused."""
        other = load_reference_model(write_workbook(_fresh(tmp_path / "other")))
        first = derive_run_id((redcap_package,), "cfg", model.binding.workbook_checksum)
        second = derive_run_id((redcap_package,), "cfg", other.binding.workbook_checksum)
        assert first != second

    def test_a_changed_top_k_recomputes_retrieval_and_downstream(
        self, model, redcap_package, tmp_path
    ) -> None:
        run_package(redcap_package, model=model, work_dir=tmp_path, top_k=5)
        manifest, _ = run_package(redcap_package, model=model, work_dir=tmp_path, top_k=3)
        outcomes = {r.stage_id: r.outcome for r in manifest.stages}
        assert outcomes[StageId.IMPORT] is StageOutcome.REUSED
        assert outcomes[StageId.TYPE] is StageOutcome.REUSED
        assert outcomes[StageId.RETRIEVE] is StageOutcome.COMPUTED
        assert outcomes[StageId.COVERAGE] is StageOutcome.COMPUTED
        assert outcomes[StageId.ASSEMBLE] is StageOutcome.COMPUTED

    def test_resuming_after_a_failed_stage_keeps_the_completed_prefix(
        self, model, redcap_package, tmp_path, monkeypatch
    ) -> None:
        """Plan Stage 12 acceptance: resume after a failed optional model stage."""
        import ovg_crf_mapper.pipeline.orchestrator as orchestrator

        def explode(*args, **kwargs):
            raise RuntimeError("the classifier's weights are not available")

        monkeypatch.setattr(orchestrator, "classify_form", explode)
        run = PipelineRun(redcap_package, model=model, store=RunStore(tmp_path, "RUN-resume-test"))
        with pytest.raises(StageExecutionError) as failure:
            run.execute()
        assert failure.value.stage_id is StageId.CLASSIFY

        monkeypatch.undo()
        recovered = PipelineRun(
            redcap_package, model=model, store=RunStore(tmp_path, "RUN-resume-test")
        )
        manifest = recovered.execute()
        outcomes = {r.stage_id: r.outcome for r in manifest.stages}
        assert outcomes[StageId.IMPORT] is StageOutcome.REUSED
        assert outcomes[StageId.NORMALISE] is StageOutcome.REUSED
        assert outcomes[StageId.TYPE] is StageOutcome.REUSED
        assert outcomes[StageId.CLASSIFY] is StageOutcome.COMPUTED
        assert len(recovered.assertions) == 198

    def test_the_failed_stage_is_recorded_before_it_is_raised(
        self, model, redcap_package, tmp_path, monkeypatch
    ) -> None:
        import ovg_crf_mapper.pipeline.orchestrator as orchestrator

        monkeypatch.setattr(
            orchestrator,
            "normalise_import",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        run = PipelineRun(redcap_package, model=model, store=RunStore(tmp_path, "RUN-fail"))
        with pytest.raises(StageExecutionError):
            run.execute()
        record = next(r for r in run._records if r.stage_id is StageId.NORMALISE)
        assert record.outcome is StageOutcome.FAILED
        assert "boom" in (record.error or "")


class TestBatch:
    def test_a_failing_package_does_not_stop_the_others(self, model, tmp_path) -> None:
        request = RunRequest(
            packages=(
                SourcePackage(
                    source_platform=SourcePlatform.REDCAP, primary_crf_file=tmp_path / "absent.csv"
                ),
                SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
            )
        )
        manifests, assertions = run_request(request, model=model, work_dir=tmp_path)
        assert len(manifests) == 2
        assert manifests[0].stages[0].outcome is StageOutcome.FAILED
        assert len(assertions) == 198

    def test_the_failure_is_kept_rather_than_summarised_away(self, model, tmp_path) -> None:
        request = RunRequest(
            packages=(
                SourcePackage(
                    source_platform=SourcePlatform.REDCAP, primary_crf_file=tmp_path / "absent.csv"
                ),
            )
        )
        manifests, _ = run_request(request, model=model, work_dir=tmp_path)
        assert manifests[0].findings
        assert "absent.csv" in manifests[0].findings[0]

    def test_assertions_are_persisted_once(self, model, redcap_package, tmp_path) -> None:
        repository = SqliteAssertionRepository(tmp_path / "store.db")
        request = RunRequest(packages=(redcap_package,))
        with use_reference_model(model):
            run_request(request, model=model, repository=repository, work_dir=tmp_path)
            assert len(repository.all_current()) == 198
            run_request(request, model=model, repository=repository, work_dir=tmp_path)
            assert repository.revision_count(repository.all_current()[0].assertion_id) == 1


class TestRunManifestYaml:
    def test_a_flat_manifest_is_read_as_one_package(self, tmp_path) -> None:
        path = tmp_path / "run.yaml"
        path.write_text(
            "source_platform: redcap\n"
            f"crf_file: {INSTRUMENT.as_posix()}\n"
            "study_id: OVG-DEMO\n"
            "top_k: 3\n",
            encoding="utf-8",
        )
        request = load_run_request(path)
        assert len(request.packages) == 1
        assert request.packages[0].primary_crf_file == INSTRUMENT
        assert request.top_k == 3

    def test_the_documented_spellings_are_accepted(self, tmp_path) -> None:
        path = tmp_path / "run.yaml"
        path.write_text(
            "packages:\n"
            "  - source_platform: openclinica3\n"
            f"    crf_file: {OC_CRF.as_posix()}\n"
            f"    rule_files: [{SYNTHETIC_RULES.as_posix()}]\n"
            "    notes: synthetic fixture\n",
            encoding="utf-8",
        )
        request = load_run_request(path)
        assert request.packages[0].optional_rule_files == (SYNTHETIC_RULES,)
        assert request.packages[0].import_notes == "synthetic fixture"

    def test_naming_a_field_twice_is_refused(self, tmp_path) -> None:
        path = tmp_path / "run.yaml"
        path.write_text(
            "packages:\n"
            "  - source_platform: redcap\n"
            "    crf_file: a.csv\n"
            "    primary_crf_file: b.csv\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="ambiguous"):
            load_run_request(path)

    def test_a_manifest_must_be_a_mapping(self, tmp_path) -> None:
        path = tmp_path / "run.yaml"
        path.write_text("- redcap\n", encoding="utf-8")
        with pytest.raises(ValueError, match="must be a YAML mapping"):
            load_run_request(path)


@pytest.fixture(scope="module")
def rule_xml_imports(model, tmp_path_factory):
    """The same OpenClinica CRF imported twice: without rule XML, then with it."""
    root = tmp_path_factory.mktemp("rules")
    without, _ = run_package(
        SourcePackage(source_platform=SourcePlatform.OPENCLINICA3, primary_crf_file=OC_CRF),
        model=model,
        work_dir=root / "without",
    )
    with_rules, _ = run_package(
        SourcePackage(
            source_platform=SourcePlatform.OPENCLINICA3,
            primary_crf_file=OC_CRF,
            optional_rule_files=(SYNTHETIC_RULES,),
        ),
        model=model,
        work_dir=root / "with",
    )
    return (
        _stage_json(root / "without", without.run_id),
        _stage_json(root / "with", with_rules.run_id),
    )


class TestRuleXmlEnrichment:
    """Plan Stage 12 acceptance: rules enrich applicability without touching anything else."""

    def test_the_same_components_are_imported(self, rule_xml_imports) -> None:
        without, with_rules = rule_xml_imports
        assert {o["occurrence_id"] for o in without["occurrences"]} == {
            o["occurrence_id"] for o in with_rules["occurrences"]
        }

    def test_only_applicability_and_artefact_status_change(self, rule_xml_imports) -> None:
        without, with_rules = rule_xml_imports
        by_id = {o["occurrence_id"]: o for o in with_rules["occurrences"]}
        changed: set[str] = set()
        for occurrence in without["occurrences"]:
            other = by_id[occurrence["occurrence_id"]]
            changed |= {key for key, value in occurrence.items() if other.get(key) != value}
        assert changed == {"applicability_evidence_status", "rule_artifact_status"}

    def test_supplying_rules_turns_unknown_into_looked_and_found_nothing(
        self, rule_xml_imports
    ) -> None:
        """Not "no rule exists" - only that none was encoded in what was supplied."""
        without, with_rules = rule_xml_imports
        by_id = {o["occurrence_id"]: o for o in with_rules["occurrences"]}
        transitions = {
            (
                o["applicability_evidence_status"],
                by_id[o["occurrence_id"]]["applicability_evidence_status"],
            )
            for o in without["occurrences"]
            if by_id[o["occurrence_id"]]["applicability_evidence_status"]
            != o["applicability_evidence_status"]
        }
        assert transitions == {("not_available", "none_encoded_in_supplied_sources")}

    def test_components_with_inline_conditions_are_untouched(self, rule_xml_imports) -> None:
        without, with_rules = rule_xml_imports
        by_id = {o["occurrence_id"]: o for o in with_rules["occurrences"]}
        inline = [
            o
            for o in without["occurrences"]
            if o["applicability_evidence_status"] == "represented_inline"
        ]
        assert inline
        assert all(
            by_id[o["occurrence_id"]]["applicability_evidence_status"] == "represented_inline"
            for o in inline
        )


def _stage_json(work_dir: Path, run_id: str) -> dict:
    path = next((work_dir / "runs" / run_id).glob("import-*.json"))
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def produced(model, tmp_path_factory):
    """One completed REDCap run, reused across the review-package tests."""
    root = tmp_path_factory.mktemp("review")
    package = SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT)
    run = PipelineRun(package, model=model, store=RunStore(root, "RUN-review"))
    run.execute()
    return run, root


class TestReviewPackage:
    def test_the_export_identifies_its_source(self, produced) -> None:
        """An assertion identified only by its hash cannot be reviewed."""
        run, _ = produced
        occurrences = {o.occurrence_id: o for o in run.imported.occurrences}
        rows = review_rows(run.assertions, occurrences)
        assert all(row["source_component_id"] for row in rows)
        assert all(row["source_form"] for row in rows)

    def test_source_text_is_carried_where_the_source_has_any(self, produced) -> None:
        """Four REDCap descriptive fields carry no label at all; that is data, not a gap."""
        run, _ = produced
        occurrences = {o.occurrence_id: o for o in run.imported.occurrences}
        rows = review_rows(run.assertions, occurrences)
        blank = [row for row in rows if not row["source_text"]]
        assert len(blank) == 4
        assert all(occurrences[row["occurrence_id"]].source_text_original is None for row in blank)

    def test_the_export_carries_the_binding_it_was_produced_under(self, produced) -> None:
        run, _ = produced
        rows = review_rows(run.assertions)
        assert all(row["reference_model_checksum"] for row in rows)
        assert all(row["config_hash"] for row in rows)

    def test_decision_columns_start_empty(self, produced) -> None:
        run, _ = produced
        rows = review_rows(run.assertions)
        assert all(row["review_action"] == "" for row in rows)

    @pytest.mark.parametrize("fmt", ["xlsx", "csv", "json"])
    def test_every_format_round_trips(self, produced, fmt, tmp_path) -> None:
        run, _ = produced
        path = export_review_package(run.assertions[:5], tmp_path / f"r.{fmt}", fmt=fmt)
        assert path.is_file()
        result = load_review_decisions(path, run.assertions[:5], reviewer=_curator())
        assert len(result.skipped) == 5  # nothing filled in is not an approval

    def test_an_unsupported_format_is_refused(self, produced, tmp_path) -> None:
        run, _ = produced
        with pytest.raises(ValueError, match="unsupported review format"):
            export_review_package(run.assertions[:1], tmp_path / "r.pdf", fmt="pdf")

    def test_filled_decisions_are_applied(self, produced, tmp_path) -> None:
        run, _ = produced
        path = _filled(run.assertions[:3], tmp_path, action="accept", status="approved")
        result = load_review_decisions(path, run.assertions[:3], reviewer=_curator())
        assert len(result.applied) == 3
        assert all(a.link_status == "approved" for a in result.applied)
        assert all(a.reviewed_by is not None for a in result.applied)

    def test_a_decision_without_a_rationale_is_refused(self, produced, tmp_path) -> None:
        run, _ = produced
        path = _filled(
            run.assertions[:1], tmp_path, action="accept", status="approved", rationale=""
        )
        result = load_review_decisions(path, run.assertions[:1], reviewer=_curator())
        assert not result.applied
        assert "rationale is empty" in result.rejected[0][1]

    def test_an_unknown_action_is_refused(self, produced, tmp_path) -> None:
        run, _ = produced
        path = _filled(run.assertions[:1], tmp_path, action="bless", status="approved")
        result = load_review_decisions(path, run.assertions[:1], reviewer=_curator())
        assert "not a review action" in result.rejected[0][1]

    def test_automation_cannot_approve_through_the_review_file(self, produced, tmp_path) -> None:
        """The governance rule holds at the import boundary too, not only in the API."""
        from ovg_crf_mapper.contracts.base import Actor
        from ovg_crf_mapper.contracts.enums import ActorKind

        run, _ = produced
        path = _filled(run.assertions[:1], tmp_path, action="accept", status="approved")
        result = load_review_decisions(
            path,
            run.assertions[:1],
            reviewer=Actor(kind=ActorKind.AUTOMATED, identifier="bot"),
        )
        assert not result.applied
        assert "human-only" in result.rejected[0][1]

    def test_a_row_naming_an_unknown_assertion_is_refused(self, produced, tmp_path) -> None:
        run, _ = produced
        path = _filled(run.assertions[:1], tmp_path, action="accept", status="approved")
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        rows[0]["assertion_id"] = "ASSERT-not-a-real-one"
        _write_csv(path, rows)
        result = load_review_decisions(path, run.assertions[:1], reviewer=_curator())
        assert "no assertion with this id" in result.rejected[0][1]

    def test_an_amend_that_changes_nothing_is_refused(self, produced, tmp_path) -> None:
        run, _ = produced
        path = _filled(run.assertions[:1], tmp_path, action="amend", status="curated")
        result = load_review_decisions(path, run.assertions[:1], reviewer=_curator())
        assert "must change one of" in result.rejected[0][1]

    def test_an_amend_records_what_moved(self, produced, tmp_path) -> None:
        run, _ = produced
        path = _filled(run.assertions[:1], tmp_path, action="amend", status="curated")
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        rows[0]["domain"] = "VS"
        _write_csv(path, rows)
        result = load_review_decisions(path, run.assertions[:1], reviewer=_curator())
        assert result.applied
        assert result.applied[0].audit_events[-1].after == {
            "link_status": "curated",
            "domain": "VS",
        }


def _fresh(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _curator():
    from ovg_crf_mapper.contracts.base import Actor
    from ovg_crf_mapper.contracts.enums import ActorKind

    return Actor(kind=ActorKind.HUMAN, identifier="curator@ovg")


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _filled(assertions, tmp_path: Path, *, action: str, status: str, rationale: str = "checked"):
    path = export_review_package(assertions, tmp_path / f"filled-{action}-{status}.csv", fmt="csv")
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        row["review_action"] = action
        row["review_status"] = status
        row["review_rationale"] = rationale
    _write_csv(path, rows)
    return path
