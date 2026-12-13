"""Stage 17 through the real pipeline: evidence status, batching, and what did not change.

Three things this file checks that a unit test cannot:

* **OpenClinica missing-rule semantics survive.** A package supplied without its
  Rule/RuleAssignment files must leave D6 unknown, and for the stated reason. The unit tests
  exercise the constraint algebra; only a run exercises the evidence status that gates it.
* **The new comparators run inside the Stage 15 batched `assess` stage**, unchanged, and
  survive a restart.
* **No learned or generative provider was introduced.** Stage 17 was to establish how far
  deterministic reasoning over represented metadata goes, so every assessment must still record
  a deterministic method.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    AssessmentMethod,
    DimensionId,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.evaluation.dimension_completion_metrics import (
    COMPLETED_DIMENSIONS,
    evaluate_dimension_completion,
    relation_blocking,
)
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
from ovg_crf_mapper.semantic_comparison.comparators import ComparisonContext, compare_d6
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, assess_run
from ovg_crf_mapper.semantic_comparison.reference_applicability import (
    interpret_reference_applicability,
)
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
def assessed(model, imported):
    """One full assessment over a slice of the instrument."""
    with use_reference_model(model):
        sliced = imported.model_copy(update={"occurrences": imported.occurrences[:120]})
        normalised = normalise_import(sliced)
        eligibility = assess_eligibility(sliced, normalised)
        retrieval = retrieve_for_form(
            sliced.occurrences, normalised, eligibility, model=model, top_k=3
        )
        return assess_run(normalised, retrieval, model=model, imported=sliced)


class TestOpenClinicaMissingRuleSemantics:
    @pytest.mark.parametrize(
        ("status", "resolves"),
        [
            (ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES, True),
            (ApplicabilityEvidenceStatus.NOT_APPLICABLE, True),
            (ApplicabilityEvidenceStatus.NOT_AVAILABLE, False),
        ],
    )
    def test_only_a_completed_look_counts_as_no_condition(
        self, model, imported, status, resolves
    ) -> None:
        """The distinction Stage 17 had to preserve.

        Two statuses mean "we looked and there is no gating condition". `not_available` means
        the rule artefacts were never supplied, and a blank expression then says nothing.
        """
        with use_reference_model(model):
            normalised = normalise_import(
                imported.model_copy(update={"occurrences": imported.occurrences[:60]})
            )
            # A reference item whose applicability reads as a generic scope, so the reference
            # side is representable and only the source evidence status is under test.
            item = next(
                item
                for item in model.items
                if interpret_reference_applicability(item.applicability).is_generic_scope
            )
            occurrence = next(
                occurrence
                for occurrence in normalised.occurrences
                if occurrence.applicability is None
            )
            outcome = compare_d6(
                ComparisonContext(
                    normalised=occurrence.model_copy(
                        update={"applicability_evidence_status": status}
                    ),
                    item=item,
                    model=model,
                )
            )
        assert (outcome.conclusion.value != "unknown") is resolves
        if not resolves:
            assert "not supplied" in outcome.reason
            assert status.value in outcome.reason


class TestNoLearnedOrGenerativeProviderWasIntroduced:
    def test_every_assessment_records_a_deterministic_method(self, assessed) -> None:
        deterministic = {AssessmentMethod.RULE, AssessmentMethod.SYMBOLIC}
        for pair in assessed.assessments:
            for entry in pair.dimensions.assessments:
                assert entry.method in deterministic

    def test_the_generative_assistant_is_still_disabled(self, assessed) -> None:
        assert assessed.generative_assistant_enabled is False

    def test_the_d1_layers_are_unchanged(self, assessed) -> None:
        """Stage 16's provider interfaces are retained, not extended."""
        assert assessed.concept_layers_available == ("deterministic",)


class TestEveryCompletedDimensionIsAuditable:
    def test_a_resolved_state_names_the_rule_that_reached_it(self, assessed) -> None:
        for pair in assessed.assessments:
            for dimension in COMPLETED_DIMENSIONS:
                entry = pair.dimensions.by_dimension(dimension)
                if entry is None or entry.state == "unknown":
                    continue
                assert entry.rule_id, f"{dimension.value} resolved without naming a rule"

    def test_an_unresolved_state_says_what_was_missing(self, assessed) -> None:
        for pair in assessed.assessments:
            for dimension in COMPLETED_DIMENSIONS:
                entry = pair.dimensions.by_dimension(dimension)
                if entry is None or entry.state != "unknown":
                    continue
                assert entry.missing_information or entry.concise_reason

    def test_every_resolved_state_cites_evidence(self, assessed) -> None:
        for pair in assessed.assessments:
            for dimension in COMPLETED_DIMENSIONS:
                entry = pair.dimensions.by_dimension(dimension)
                if entry is None or entry.state == "unknown":
                    continue
                assert entry.evidence_pointers, f"{dimension.value} resolved with no evidence"


class TestD4qRunsOnlyWhereD4IsIncompatible:
    def test_it_is_absent_where_d4_resolved(self, assessed) -> None:
        for pair in assessed.assessments:
            d4 = pair.dimensions.by_dimension(DimensionId.D4)
            d4q = pair.dimensions.by_dimension(DimensionId.D4Q)
            assert d4 is not None
            if d4.state != pair.dimensions.d4q_trigger_state:
                assert d4q is None


class TestTheMetricsDescribeTheRun:
    def test_completion_metrics_cover_every_dimension(self, model, assessed) -> None:
        with use_reference_model(model):
            names = {metric.name for metric in evaluate_dimension_completion(assessed)}
        for dimension in COMPLETED_DIMENSIONS:
            assert f"completion/{dimension.value}/coverage" in names

    def test_blocking_names_the_dimensions_still_in_the_way(self, assessed, model) -> None:
        with use_reference_model(model):
            blocking = next(
                metric
                for metric in relation_blocking(assessed, model=model)
                if metric.name == "completion/relations/blocking_dimensions"
            )
        assert blocking.detail

    def test_assertions_depending_on_a_stage_17_answer_are_counted(self, assessed, model) -> None:
        """The honest check: an assertion rate that went up is only a result if it is right."""
        with use_reference_model(model):
            metrics = {metric.name: metric for metric in relation_blocking(assessed, model=model)}
        for dimension in COMPLETED_DIMENSIONS:
            key = f"completion/relations/asserted_only_because_{dimension.value}_resolved"
            assert key in metrics


class TestStage17RunsUnderStage15Batching:
    def test_the_batched_assess_stage_produces_every_dimension(self, model, imported, tmp_path):
        with use_reference_model(model):
            sliced = imported.model_copy(update={"occurrences": imported.occurrences[:120]})
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            store = BatchStore(tmp_path / "batches", "S17")
            run = LargeRun(sliced, plan, model=model, store=store, settings=Settings())
            run.execute(stages=STAGES)

            for batch in plan.batches:
                comparison = run.store.load(StageId.ASSESS.value, batch.batch_id, ComparisonRun)
                assert comparison is not None
                for pair in comparison.assessments:
                    for dimension in (DimensionId.D3, DimensionId.D5, DimensionId.D6):
                        assert pair.dimensions.by_dimension(dimension) is not None

    def test_a_restart_reuses_the_committed_batches(self, model, imported, tmp_path):
        with use_reference_model(model):
            sliced = imported.model_copy(update={"occurrences": imported.occurrences[:120]})
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            store = BatchStore(tmp_path / "batches", "S17")
            LargeRun(sliced, plan, model=model, store=store, settings=Settings()).execute(
                stages=STAGES
            )

            resumed = LargeRun(
                sliced,
                plan,
                model=model,
                store=BatchStore(tmp_path / "batches", "S17"),
                settings=Settings(),
            )
            progress = resumed.execute(stages=STAGES)
            rates = [stage.cache_hit_rate for stage in progress if stage.cache_hit_rate is not None]
            assert rates
            assert all(rate == 1.0 for rate in rates)


class TestAPolicyChangeRecomputesOnlyWhatDependsOnIt:
    """Stage 19: correcting a comparator must not re-import and re-retrieve a corpus."""

    def test_upstream_batches_survive_a_comparator_policy_change(
        self, model, imported, tmp_path, monkeypatch
    ):
        with use_reference_model(model):
            sliced = imported.model_copy(update={"occurrences": imported.occurrences[:120]})
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            store = BatchStore(tmp_path / "batches", "S19")
            LargeRun(sliced, plan, model=model, store=store, settings=Settings()).execute(
                stages=STAGES
            )

            # A comparator reading changes. Everything else is untouched.
            real = scientific_policy_versions()
            monkeypatch.setattr(
                large_run,
                "scientific_policy_hash_for",
                lambda stage: scientific_policy_hash_for(
                    stage, {**real, "d4_value_domains": "d4-value-domain-9.9.9"}
                ),
            )
            resumed = LargeRun(
                sliced,
                plan,
                model=model,
                store=BatchStore(tmp_path / "batches", "S19"),
                settings=Settings(),
            )
            progress = {stage.stage: stage for stage in resumed.execute(stages=STAGES)}

        for stage in ("normalise", "type", "classify", "retrieve", "coverage"):
            assert progress[stage].cache_hit_rate == 1.0, f"{stage} was needlessly recomputed"
        assert progress["assess"].cache_hit_rate == 0.0
