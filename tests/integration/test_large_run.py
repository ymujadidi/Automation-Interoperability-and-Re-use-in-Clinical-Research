"""Production-scale execution: batching, atomic checkpoints, resume, retry.

The forced-failure test is the one that matters. Everything else here checks a property in
isolation; that test kills a run mid-way and proves the properties hold together.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.evaluation.performance_fixture import generate_performance_corpus
from ovg_crf_mapper.normalisation.service import NormalisationResult
from ovg_crf_mapper.pipeline.batch_store import BatchState, BatchStore
from ovg_crf_mapper.pipeline.batching import (
    DEFAULT_BATCH_SIZE,
    plan_batches,
    verify_context_preserved,
)
from ovg_crf_mapper.pipeline.large_manifest import build_manifest, merge_stage
from ovg_crf_mapper.pipeline.large_run import BATCHED_STAGES, LargeRun
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.provenance.scientific_policy import (
    scientific_policy_hash,
    scientific_policy_versions,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

#: Small enough to run in a test, large enough to need several batches.
CORPUS = 600
BATCH = 100


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    """A performance fixture. Not evaluation data."""
    return generate_performance_corpus(
        INSTRUMENT, CORPUS, tmp_path_factory.mktemp("corpus") / "perf.csv"
    )


@pytest.fixture(scope="module")
def imported(model, corpus):
    with use_reference_model(model):
        return import_source_package(
            SourcePackage(
                source_platform=SourcePlatform.REDCAP,
                primary_crf_file=Path(corpus.path),
                subject_scope=SubjectScope.SINGLE_PARTICIPANT,
            ),
            model=model,
        )


@pytest.fixture(scope="module")
def plan(imported):
    return plan_batches(imported.occurrences, batch_size=BATCH)


def _run(imported, plan, model, root: Path, run_id: str = "RUN-test") -> LargeRun:
    return LargeRun(imported, plan, model=model, store=BatchStore(root, run_id))


class TestPerformanceFixture:
    def test_it_is_labelled_as_not_evaluation_data(self, corpus) -> None:
        assert corpus.kind == "performance-fixture-not-evaluation-data"
        assert corpus.is_evaluation_data is False

    def test_a_readme_says_so_beside_it(self, corpus) -> None:
        readme = Path(corpus.path).parent / "README.md"
        assert "NOT evaluation data" in readme.read_text(encoding="utf-8")

    def test_it_replicates_real_structure(self, imported) -> None:
        """Timing depends on shape: empty fields would flatter the pipeline."""
        assert any(o.source_applicability_raw for o in imported.occurrences)
        assert any(o.source_response_domain for o in imported.occurrences)

    def test_generated_forms_cannot_be_mistaken_for_real_ones(self, imported) -> None:
        assert all(o.source_form.startswith("perf_form_") for o in imported.occurrences)


class TestBatching:
    def test_it_produces_the_expected_batches(self, plan, imported) -> None:
        """Form-aligned, so the count follows the forms rather than the arithmetic.

        The fixture holds forms of 198, so a batch size of 100 splits each into 100+98 rather
        than packing across form boundaries. That is the intended behaviour: a batch never
        spans two forms.
        """
        assert plan.total_occurrences == CORPUS
        forms = {o.source_form for o in imported.occurrences}
        assert len(plan.batches) >= len(forms)
        assert all(len(set(batch.occurrence_ids)) == batch.size for batch in plan.batches)
        assert sum(b.size for b in plan.batches) == CORPUS

    def test_a_batch_never_spans_two_forms(self, imported, plan) -> None:
        by_id = {o.occurrence_id: o for o in imported.occurrences}
        for batch in plan.batches:
            forms = {by_id[oid].source_form for oid in batch.occurrence_ids}
            assert forms == {batch.source_form}

    def test_batches_are_form_aligned_where_they_fit(self, imported) -> None:
        """One batch per form when the form fits: the default, and the safe case."""
        big = plan_batches(imported.occurrences, batch_size=1000)
        assert big.form_aligned
        assert big.split_forms == {}

    def test_a_split_form_says_which_slice_each_batch_is(self, imported) -> None:
        small = plan_batches(imported.occurrences, batch_size=50)
        partial = [b for b in small.batches if b.partial_form]
        assert partial
        assert all(b.form_slice is not None for b in partial)
        assert all(b.form_slice[1] > 1 for b in partial)  # type: ignore[index]

    def test_a_partial_batch_without_a_slice_is_refused(self) -> None:
        from ovg_crf_mapper.pipeline.batching import Batch

        with pytest.raises(ValueError, match="does not record which slice"):
            Batch(
                batch_id="B00000-x",
                index=0,
                source_form="f",
                occurrence_ids=("a",),
                input_checksum="c",
                partial_form=True,
            )

    def test_splitting_never_strands_form_context(self, imported) -> None:
        """The claim that a split is safe, checked rather than asserted."""
        small = plan_batches(imported.occurrences, batch_size=17)
        assert small.split_forms
        assert verify_context_preserved(imported.occurrences, small) == ()

    def test_every_occurrence_lands_in_exactly_one_batch(self, imported, plan) -> None:
        seen = [oid for batch in plan.batches for oid in batch.occurrence_ids]
        assert len(seen) == len(set(seen)) == CORPUS

    def test_the_plan_is_deterministic(self, imported) -> None:
        first = plan_batches(imported.occurrences, batch_size=BATCH)
        second = plan_batches(imported.occurrences, batch_size=BATCH)
        assert [b.batch_id for b in first.batches] == [b.batch_id for b in second.batches]

    def test_the_default_batch_size_is_conservative(self) -> None:
        """A default tuned to one machine becomes an incident on a smaller one."""
        assert DEFAULT_BATCH_SIZE <= 1000


class TestAtomicCommit:
    def test_a_committed_batch_carries_its_checksum(self, model, imported, plan, tmp_path):
        run = _run(imported, plan, model, tmp_path)
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, plan.batches[0])
        receipt = run.store.receipt("normalise", plan.batches[0].batch_id)
        assert receipt is not None
        assert receipt.output_checksum
        assert receipt.row_count == BATCH

    def test_a_corrupted_output_is_refused_on_read(self, model, imported, plan, tmp_path):
        """The shape corruption takes. Silently using it would defeat the checkpoint."""
        run = _run(imported, plan, model, tmp_path)
        batch = plan.batches[0]
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, batch)
        path = run.store.output_path("normalise", batch.batch_id)
        path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        with pytest.raises(ValueError, match="does not match the checksum"):
            run.store.load("normalise", batch.batch_id, NormalisationResult)

    def test_a_row_count_mismatch_refuses_the_commit(self, model, imported, plan, tmp_path):
        run = _run(imported, plan, model, tmp_path)
        batch = plan.batches[0]
        with use_reference_model(model):
            payload = run._compute(StageId.NORMALISE, batch)
        key = run.reuse_key(StageId.NORMALISE, batch)
        with pytest.raises(ValueError, match="refusing to commit"):
            run.store.commit("normalise", batch.batch_id, payload, key=key, row_count=BATCH + 1)

    def test_a_refused_commit_leaves_nothing_behind(self, model, imported, plan, tmp_path):
        """A partially written batch must never appear as complete."""
        run = _run(imported, plan, model, tmp_path)
        batch = plan.batches[0]
        with use_reference_model(model):
            payload = run._compute(StageId.NORMALISE, batch)
        key = run.reuse_key(StageId.NORMALISE, batch)
        with pytest.raises(ValueError, match="refusing to commit"):
            run.store.commit("normalise", batch.batch_id, payload, key=key, row_count=9999)
        assert not run.store.output_path("normalise", batch.batch_id).is_file()
        assert run.store.receipt("normalise", batch.batch_id) is None
        assert run.store.orphaned_temporaries() == ()

    def test_a_receipt_without_its_output_is_not_complete(self, model, imported, plan, tmp_path):
        run = _run(imported, plan, model, tmp_path)
        batch = plan.batches[0]
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, batch)
        run.store.output_path("normalise", batch.batch_id).unlink()
        key = run.reuse_key(StageId.NORMALISE, batch)
        assert run.store.state("normalise", batch.batch_id, key) is BatchState.PENDING


class TestReuseKey:
    def test_all_five_components_are_required(self, model, imported, plan) -> None:
        run = LargeRun(imported, plan, model=model, store=BatchStore("/tmp", "x"))
        key = run.reuse_key(StageId.NORMALISE, plan.batches[0])
        assert set(key.model_dump()) == {
            "input_checksum",
            "reference_model_checksum",
            "stage_version",
            "config_hash",
            "scientific_policy_hash",
        }

    @pytest.mark.parametrize(
        "field",
        [
            "input_checksum",
            "reference_model_checksum",
            "stage_version",
            "config_hash",
            "scientific_policy_hash",
        ],
    )
    def test_changing_any_component_makes_a_batch_stale(
        self, model, imported, plan, tmp_path, field
    ) -> None:
        run = _run(imported, plan, model, tmp_path / field)
        batch = plan.batches[0]
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, batch)

        key = run.reuse_key(StageId.NORMALISE, batch)
        changed = key.model_copy(update={field: "changed"})
        assert run.store.state("normalise", batch.batch_id, changed) is BatchState.STALE
        assert field in key.differs_from(changed)

    def test_the_policy_hash_covers_every_accepted_reading(self) -> None:
        versions = scientific_policy_versions()
        assert {
            "applicability",
            "reference_applicability",
            "subject_resolution",
            "occurrence_context",
            "correspondence_flags",
        } <= set(versions)
        assert scientific_policy_hash()

    def test_a_stale_batch_says_which_component_changed(
        self, model, imported, plan, tmp_path
    ) -> None:
        run = _run(imported, plan, model, tmp_path)
        batch = plan.batches[0]
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, batch)
        key = run.reuse_key(StageId.NORMALISE, batch)
        other = key.model_copy(update={"scientific_policy_hash": "different"})
        assert key.differs_from(other) == ("scientific_policy_hash",)


class TestForcedFailureAndResume:
    """Kill a run after several batches, then prove resume continues correctly."""

    def test_resume_skips_completed_batches_and_finishes_the_rest(
        self, model, imported, plan, tmp_path
    ) -> None:
        root = tmp_path / "forced"
        completed_before = 3

        # --- first process: fail hard partway through `normalise`.
        first = _run(imported, plan, model, root)
        done = 0

        def crash_partway() -> None:
            """Stop hard after several batches, as a kill signal would."""
            nonlocal done
            for batch in plan.batches:
                if done == completed_before:
                    raise RuntimeError("simulated crash after several completed batches")
                first.run_batch(StageId.NORMALISE, batch)
                done += 1

        with use_reference_model(model), pytest.raises(RuntimeError, match="simulated crash"):
            crash_partway()

        assert done == completed_before
        store = BatchStore(root, "RUN-test")
        assert len(store.receipts("normalise")) == completed_before

        # --- second process: a fresh object over the same directory, no shared state.
        second = _run(imported, plan, model, root)
        with use_reference_model(model):
            outcomes = [second.run_batch(StageId.NORMALISE, batch) for batch in plan.batches]

        reused = [o for o in outcomes if o.reused]
        computed = [o for o in outcomes if not o.reused]

        # The completed batches were skipped, not redone.
        assert len(reused) == completed_before
        assert len(computed) == len(plan.batches) - completed_before
        # And every batch is now complete.
        assert all(o.state is BatchState.COMPLETE for o in outcomes)
        assert second.incomplete_batches(StageId.NORMALISE) == []

    def test_resume_continues_from_the_first_incomplete_batch(
        self, model, imported, plan, tmp_path
    ) -> None:
        """Not merely 'finishes': the boundary is exactly where the crash left it."""
        root = tmp_path / "boundary"
        run = _run(imported, plan, model, root)
        with use_reference_model(model):
            for batch in plan.batches[:2]:
                run.run_batch(StageId.NORMALISE, batch)

        resumed = _run(imported, plan, model, root)
        incomplete = resumed.incomplete_batches(StageId.NORMALISE)
        assert [b.batch_id for b in incomplete] == [b.batch_id for b in plan.batches[2:]]

    def test_an_interrupted_write_leaves_no_complete_looking_batch(
        self, model, imported, plan, tmp_path
    ) -> None:
        """Simulates a kill between staging and rename."""
        root = tmp_path / "interrupted"
        run = _run(imported, plan, model, root)
        batch = plan.batches[0]
        stage_dir = run.store.stage_dir("normalise")
        (stage_dir / f"{batch.batch_id}.tmp-99999").write_text("half a fi", encoding="utf-8")

        key = run.reuse_key(StageId.NORMALISE, batch)
        assert run.store.state("normalise", batch.batch_id, key) is BatchState.PENDING
        assert run.store.orphaned_temporaries()
        assert run.store.sweep_temporaries() == 1

    def test_a_resumed_run_produces_the_same_output(self, model, imported, plan, tmp_path) -> None:
        """A checkpoint is only useful if resuming is equivalent to not crashing."""
        straight = _run(imported, plan, model, tmp_path / "straight")
        with use_reference_model(model):
            for batch in plan.batches:
                straight.run_batch(StageId.NORMALISE, batch)

        interrupted = _run(imported, plan, model, tmp_path / "interrupted2")
        with use_reference_model(model):
            for batch in plan.batches[:2]:
                interrupted.run_batch(StageId.NORMALISE, batch)
        resumed = _run(imported, plan, model, tmp_path / "interrupted2")
        with use_reference_model(model):
            for batch in plan.batches:
                resumed.run_batch(StageId.NORMALISE, batch)

        for batch in plan.batches:
            a = straight.store.receipt("normalise", batch.batch_id)
            b = resumed.store.receipt("normalise", batch.batch_id)
            assert a is not None
            assert b is not None
            # Compared by content digest, not by byte checksum: stage payloads carry
            # timestamps, so two runs producing identical results write different bytes.
            assert a.content_digest == b.content_digest
            assert a.row_count == b.row_count


class TestFailureIsolation:
    def test_one_failed_batch_does_not_stop_the_others(
        self, model, imported, plan, tmp_path, monkeypatch
    ) -> None:
        run = _run(imported, plan, model, tmp_path)
        target = plan.batches[1].batch_id
        original = run._compute

        def selective(stage, batch):
            if batch.batch_id == target and stage is StageId.NORMALISE:
                raise RuntimeError("one bad form")
            return original(stage, batch)

        monkeypatch.setattr(run, "_compute", selective)
        with use_reference_model(model):
            progress = run.execute(stages=(StageId.NORMALISE,))

        assert progress[0].failed == 1
        assert progress[0].completed == len(plan.batches) - 1

    def test_a_failed_batch_records_its_error(self, model, imported, plan, tmp_path, monkeypatch):
        run = _run(imported, plan, model, tmp_path)
        monkeypatch.setattr(run, "_compute", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, plan.batches[0])
        receipt = run.store.receipt("normalise", plan.batches[0].batch_id)
        assert receipt is not None
        assert receipt.state is BatchState.FAILED
        assert "boom" in (receipt.error or "")

    def test_failed_batches_are_listed_for_retry(
        self, model, imported, plan, tmp_path, monkeypatch
    ) -> None:
        run = _run(imported, plan, model, tmp_path)
        monkeypatch.setattr(run, "_compute", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, plan.batches[0])
        assert run.failed_batches()["normalise"] == [plan.batches[0].batch_id]

    def test_a_failure_never_overwrites_a_good_batch(
        self, model, imported, plan, tmp_path, monkeypatch
    ) -> None:
        run = _run(imported, plan, model, tmp_path)
        batch = plan.batches[0]
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, batch)
        good = run.store.output_path("normalise", batch.batch_id).read_text(encoding="utf-8")

        monkeypatch.setattr(
            run, "_compute", lambda *a: (_ for _ in ()).throw(RuntimeError("later failure"))
        )
        with use_reference_model(model):
            run.run_batch(StageId.NORMALISE, batch, force=True)
        assert run.store.output_path("normalise", batch.batch_id).read_text("utf-8") == good


@pytest.fixture(scope="module")
def executed(model, imported, plan, tmp_path_factory):
    """One complete batched run over every stage."""
    root = tmp_path_factory.mktemp("full")
    run = _run(imported, plan, model, root)
    with use_reference_model(model):
        progress = run.execute()
    return run, plan, progress


class TestFullRunAndManifest:
    def test_every_stage_completes_every_batch(self, executed) -> None:
        _, plan, progress = executed
        assert len(progress) == len(BATCHED_STAGES)
        assert all(stage.completed == len(plan.batches) for stage in progress)
        assert all(stage.failed == 0 for stage in progress)

    def test_a_second_run_reuses_everything(self, model, executed) -> None:
        run, plan, _ = executed
        with use_reference_model(model):
            again = run.execute()
        assert all(stage.reused == len(plan.batches) for stage in again)
        assert all(stage.cache_hit_rate == 1.0 for stage in again)

    def test_the_manifest_records_every_stage_and_batch(self, model, executed) -> None:
        run, plan, _ = executed
        manifest = build_manifest(
            run.store,
            plan,
            reference_model_version=model.binding.framework_version,
            reference_model_checksum=model.binding.workbook_checksum,
            config_hash=Settings().config_hash(),
        )
        assert manifest.complete
        assert len(manifest.stages) == len(BATCHED_STAGES)
        for stage in manifest.stages:
            assert len(stage.batch_checksums) == len(plan.batches)
            assert stage.rows > 0

    def test_the_manifest_records_the_scientific_policy_in_full(self, executed) -> None:
        """A hash cannot tell a reader *which* reading differed."""
        run, plan, _ = executed
        manifest = build_manifest(run.store, plan)
        assert manifest.scientific_policy["reference_applicability"]
        assert manifest.scientific_policy["subject_resolution"]

    def test_merging_streams_every_row(self, executed, tmp_path) -> None:
        run, plan, _ = executed
        target = tmp_path / "normalise.jsonl"
        rows, checksum = merge_stage(run.store, plan, "normalise", target)
        assert rows == CORPUS
        assert checksum
        lines = target.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == CORPUS
        assert json.loads(lines[0])["batch_id"]

    def test_merged_rows_carry_their_batch(self, executed, tmp_path) -> None:
        """So a row in a merged file can be traced back to the checkpoint it came from."""
        run, plan, _ = executed
        target = tmp_path / "type.jsonl"
        merge_stage(run.store, plan, "type", target)
        batches = {
            json.loads(line)["batch_id"]
            for line in target.read_text(encoding="utf-8").strip().splitlines()
        }
        assert batches == {b.batch_id for b in plan.batches}


class TestD1Interface:
    def test_no_assessor_is_configured(self) -> None:
        from ovg_crf_mapper.semantic_comparison.d1_interface import UnavailableConceptAssessor

        capability = UnavailableConceptAssessor().capability()
        assert capability.available is False
        assert capability.reason

    def test_a_concept_assessment_cannot_carry_a_relation(self) -> None:
        """The firewall. There is nowhere to put one."""
        from ovg_crf_mapper.semantic_comparison.d1_interface import ConceptAssessment

        fields = set(ConceptAssessment.model_fields)
        assert "relation" not in fields
        assert not any("relation" in field for field in fields)

    def test_a_proposed_state_must_cite_evidence(self) -> None:
        from ovg_crf_mapper.semantic_comparison.d1_interface import ConceptAssessment

        with pytest.raises(ValueError, match="must cite evidence"):
            ConceptAssessment(state="same")

    def test_an_abstention_must_say_what_is_missing(self) -> None:
        from ovg_crf_mapper.semantic_comparison.d1_interface import ConceptAssessment

        with pytest.raises(ValueError, match="must record what could not be established"):
            ConceptAssessment(state=None)

    def test_a_value_outside_the_workbook_vocabulary_is_discarded(self) -> None:
        from ovg_crf_mapper.contracts.base import EvidencePointer
        from ovg_crf_mapper.semantic_comparison.d1_interface import (
            ConceptAssessment,
            admissible_state,
        )

        assessment = ConceptAssessment(
            state="invented",
            evidence=(EvidencePointer(side="source", attribute="text", quote="x"),),
        )
        state, reason = admissible_state(assessment, frozenset({"same", "different"}))
        assert state is None
        assert "not a permitted D1 state" in reason

    def test_the_unavailable_assessor_abstains_with_a_reason(self) -> None:
        from ovg_crf_mapper.semantic_comparison.d1_interface import (
            UnavailableConceptAssessor,
            admissible_state,
        )

        assessment = UnavailableConceptAssessor().assess(None, None, frozenset())  # type: ignore[arg-type]
        assert assessment.abstained
        assert assessment.missing_information
        state, reason = admissible_state(assessment, frozenset({"same"}))
        assert state is None
        assert "abstained" in reason
