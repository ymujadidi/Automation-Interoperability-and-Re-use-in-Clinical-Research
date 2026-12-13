"""Pre-retrieval scope routing through the real pipeline (DL-083, DL-084).

Three things a unit test cannot check:

* **The router sits between classification and retrieval.** A routed-out occurrence reaches
  the retrieval stage, is recorded there with its rule and evidence, and carries no clinical
  candidates — while its occurrence and provenance survive untouched.
* **The batched run invalidates the right stages.** Changing the routing reading must
  recompute retrieval and everything downstream of it and reuse import, normalisation, typing
  and classification, or correcting a marker would mean re-importing a corpus.
* **Nothing was removed from human oversight.** A field that leaves clinical retrieval is
  still queued for review and is never recorded as an approved exclusion.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.enums import (
    ClinicalScopeRoute,
    CoverageOutcome,
    SourcePlatform,
    TypingDecision,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.coverage.gap_registry import GapRegistry
from ovg_crf_mapper.coverage.service import assess_coverage
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.pipeline import large_run
from ovg_crf_mapper.pipeline.batch_store import BatchStore
from ovg_crf_mapper.pipeline.batching import plan_batches
from ovg_crf_mapper.pipeline.large_run import BATCHED_STAGES, LargeRun
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.provenance.scientific_policy import (
    scientific_policy_hash_for,
    scientific_policy_versions,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.service import retrieve_for_form
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

BATCH = 40
STAGES = BATCHED_STAGES[: BATCHED_STAGES.index(StageId.ASSESS) + 1]


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def imported(model):
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=INSTRUMENT,
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )
    with use_reference_model(model):
        return import_source_package(package, model=model)


@pytest.fixture(scope="module")
def run(model, imported):
    """Import through coverage, on the development corpus."""
    with use_reference_model(model):
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        retrieval = retrieve_for_form(imported.occurrences, normalised, eligibility, model=model)
        coverage = assess_coverage(imported.occurrences, retrieval, GapRegistry())
    return imported, eligibility, retrieval, coverage


class TestTheRouterRunsBeforeRetrieval:
    def test_some_occurrences_leave_clinical_scope(self, run) -> None:
        _, _, retrieval, _ = run
        routed = [
            r
            for r in retrieval.results
            if r.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
        ]
        assert routed, "the development corpus contains data-management controls"

    def test_a_routed_out_occurrence_is_eligible_and_still_carries_no_candidates(self, run) -> None:
        """It is value-bearing, so it is not `notApplicable`; it simply has no clinical
        referent, so no clinical top-K was produced (DL-083)."""
        _, _, retrieval, _ = run
        for result in retrieval.results:
            if result.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL:
                assert result.typing_decision is TypingDecision.LINKABLE
                assert result.candidates == ()

    def test_every_route_records_the_rule_and_the_evidence(self, run) -> None:
        _, _, retrieval, _ = run
        for result in retrieval.results:
            if result.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL:
                assert result.scope_rule_id
                assert result.scope_evidence
                assert result.scope_rationale

    def test_the_source_occurrence_and_its_provenance_are_untouched(self, run) -> None:
        imported, _, retrieval, _ = run
        routed = {
            r.occurrence_id
            for r in retrieval.results
            if r.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
        }
        kept = [o for o in imported.occurrences if o.occurrence_id in routed]
        assert len(kept) == len(routed)
        assert all(o.source_text_original for o in kept)
        assert all(o.raw_platform_metadata for o in kept)

    def test_the_routing_version_is_recorded_on_the_run(self, run) -> None:
        _, _, retrieval, _ = run
        assert retrieval.scope_routing_version


class TestNothingLeavesHumanOversight:
    def test_a_routed_out_occurrence_still_gets_a_coverage_record(self, run) -> None:
        _, _, retrieval, coverage = run
        routed = {
            r.occurrence_id
            for r in retrieval.results
            if r.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
        }
        decided = {d.occurrence_id for d in coverage.decisions}
        assert routed <= decided

    def test_the_record_is_uncertain_and_needs_review(self, run) -> None:
        """DL-030 is unchanged: automation does not assert `outOfScope` (DL-083)."""
        _, _, retrieval, coverage = run
        routed = {
            r.occurrence_id
            for r in retrieval.results
            if r.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
        }
        for decision in coverage.decisions:
            if decision.occurrence_id in routed:
                assert decision.outcome is CoverageOutcome.UNCERTAIN
                assert decision.review_status == "needs_review"
                assert decision.evidence

    def test_no_automated_decision_is_out_of_scope(self, run) -> None:
        _, _, _, coverage = run
        assert coverage.out_of_scope == ()

    def test_the_rationale_says_the_clinical_layer_was_not_searched(self, run) -> None:
        _, _, retrieval, coverage = run
        routed = {
            r.occurrence_id
            for r in retrieval.results
            if r.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
        }
        for decision in coverage.decisions:
            if decision.occurrence_id in routed:
                assert "not searched" in decision.rationale
                assert "SCOPE-R" in decision.rationale


class TestAPolicyChangeRecomputesOnlyWhatDependsOnIt:
    """Changing a routing marker must not force a corpus to be re-imported."""

    def test_upstream_batches_survive_a_routing_policy_change(
        self, model, imported, tmp_path, monkeypatch
    ):
        with use_reference_model(model):
            sliced = imported.model_copy(update={"occurrences": imported.occurrences[:120]})
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            store = BatchStore(tmp_path / "batches", "SCOPE")
            LargeRun(sliced, plan, model=model, store=store, settings=Settings()).execute(
                stages=STAGES
            )

            # The routing reading changes. Everything else is untouched.
            real = scientific_policy_versions()
            monkeypatch.setattr(
                large_run,
                "scientific_policy_hash_for",
                lambda stage: scientific_policy_hash_for(
                    stage, {**real, "clinical_scope_routing": "clinical-scope-routing-9.9.9"}
                ),
            )
            resumed = LargeRun(
                sliced,
                plan,
                model=model,
                store=BatchStore(tmp_path / "batches", "SCOPE"),
                settings=Settings(),
            )
            progress = {stage.stage: stage for stage in resumed.execute(stages=STAGES)}

        for stage in ("normalise", "type", "classify"):
            assert progress[stage].cache_hit_rate == 1.0, f"{stage} was needlessly recomputed"
        for stage in ("retrieve", "coverage", "assess"):
            assert progress[stage].cache_hit_rate == 0.0, f"{stage} was not recomputed"

    def test_an_unchanged_policy_reuses_everything(self, model, imported, tmp_path):
        with use_reference_model(model):
            sliced = imported.model_copy(update={"occurrences": imported.occurrences[:120]})
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            LargeRun(
                sliced,
                plan,
                model=model,
                store=BatchStore(tmp_path / "batches", "SCOPE2"),
                settings=Settings(),
            ).execute(stages=STAGES)
            resumed = LargeRun(
                sliced,
                plan,
                model=model,
                store=BatchStore(tmp_path / "batches", "SCOPE2"),
                settings=Settings(),
            )
            rates = [
                stage.cache_hit_rate
                for stage in resumed.execute(stages=STAGES)
                if stage.cache_hit_rate is not None
            ]
        assert rates
        assert all(rate == 1.0 for rate in rates)
