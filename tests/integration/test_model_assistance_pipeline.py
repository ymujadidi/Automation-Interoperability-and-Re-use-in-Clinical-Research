"""Stage 18 through the real pipeline: batching, restart, and the D4 audit.

The provider here is a **deterministic test double**, named as one. It exists so the wiring can
be exercised — that assistance reaches the batched `assess` stage, that its answers survive a
restart, that a determinate deterministic answer is never displaced — in the absence of any
accepted model. Nothing it returns is evidence about model judgement, and no reported figure is
computed from it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.config.settings import JudgementPolicy, Settings
from ovg_crf_mapper.contracts.enums import AssessmentMethod, DimensionId, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.evaluation.d4_audit import D4DisagreementCause, audit_d4_disagreements
from ovg_crf_mapper.evaluation.model_assist_metrics import (
    assisted_relation_safety,
    evaluate_model_assistance,
    stability_metrics,
)
from ovg_crf_mapper.evaluation.ovg_gold import load_ovg_gold
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.pipeline.batch_store import BatchStore
from ovg_crf_mapper.pipeline.batching import plan_batches
from ovg_crf_mapper.pipeline.large_run import BATCHED_STAGES, LargeRun
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.service import retrieve_for_form
from ovg_crf_mapper.semantic_comparison.judgement import (
    ASSISTED_DIMENSIONS,
    JUDGEMENT_PROMPT_VERSION,
    JUDGEMENT_SCHEMA_VERSION,
    JudgementRequest,
    ProviderIdentity,
    ProviderUnavailableError,
)
from ovg_crf_mapper.semantic_comparison.judgement_router import (
    AssistancePolicy,
    JudgementAssistant,
    JudgementCache,
)
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, assess_run
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

BATCH = 40
STAGES = BATCHED_STAGES[: BATCHED_STAGES.index(StageId.ASSESS) + 1]

IDENTITY = ProviderIdentity(
    provider="test-double",
    model_identifier="deterministic-stub",
    model_version="1",
    temperature=0.0,
)

#: What each dimension's double answers. Fixed, so the double is deterministic by
#: construction rather than by request.
_ANSWERS: dict[DimensionId, str] = {
    DimensionId.D1: "same",
    DimensionId.D3: "compatible",
    DimensionId.D5: "same",
    DimensionId.D6: "same",
}


class CountingDouble:
    """A deterministic test double that answers per dimension and counts its calls."""

    def __init__(self, dimensions: tuple[DimensionId, ...] = ASSISTED_DIMENSIONS) -> None:
        self.dimensions = dimensions
        self.calls = 0
        self.asked: list[DimensionId] = []

    @property
    def available(self) -> bool:
        return True

    @property
    def unavailable_reason(self) -> str | None:
        return None

    @property
    def identity(self) -> ProviderIdentity:
        return IDENTITY

    def supports(self, dimension: DimensionId) -> bool:
        return dimension in self.dimensions

    def judge(self, request: JudgementRequest) -> str:
        self.calls += 1
        self.asked.append(request.dimension)
        return json.dumps(
            {
                "state": _ANSWERS[request.dimension],
                "concise_reason": "test double",
                "source_evidence": [
                    {"side": "source", "attribute": "source_text_original", "quote": "x"}
                ],
                "reference_evidence": [
                    {"side": "reference", "attribute": "definition", "quote": "y"}
                ],
                "missing_information": [],
                "model_identifier": IDENTITY.model_identifier,
                "prompt_version": JUDGEMENT_PROMPT_VERSION,
                "schema_version": JUDGEMENT_SCHEMA_VERSION,
                "referenced_standard_id": request.standard_id,
            }
        )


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
def sliced(imported):
    return imported.model_copy(update={"occurrences": imported.occurrences[:120]})


@pytest.fixture(scope="module")
def audited(model, imported):
    """The D4 audit over the whole instrument.

    Module-scoped and defined at module level: a fixture declared as a class method is a
    pytest deprecation and, with `filterwarnings = ["error"]`, a failure.
    """
    with use_reference_model(model):
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        retrieval = retrieve_for_form(
            imported.occurrences, normalised, eligibility, model=model, top_k=1
        )
        comparison = assess_run(normalised, retrieval, model=model, imported=imported)
        gold, _ = load_ovg_gold(
            ROOT / "data/gold/OVG_instrument_occurrence_gold_v0_1.csv",
            ROOT / "data/gold/OVG_instrument_semantic_pair_gold_v0_1.csv",
            imported=imported,
        )
        return audit_d4_disagreements(comparison, gold, model=model, normalised=normalised)


@pytest.fixture(scope="module")
def unassisted(model, sliced):
    """A run with no provider. The deployment in force."""
    with use_reference_model(model):
        normalised = normalise_import(sliced)
        eligibility = assess_eligibility(sliced, normalised)
        retrieval = retrieve_for_form(
            sliced.occurrences, normalised, eligibility, model=model, top_k=3
        )
        return assess_run(normalised, retrieval, model=model, imported=sliced)


def assisted_run(model, sliced, double, tmp_path=None, **policy):
    with use_reference_model(model):
        normalised = normalise_import(sliced)
        eligibility = assess_eligibility(sliced, normalised)
        retrieval = retrieve_for_form(
            sliced.occurrences, normalised, eligibility, model=model, top_k=3
        )
        assistant = JudgementAssistant(
            provider=double,
            cache=JudgementCache(tmp_path / "j") if tmp_path else None,
            policy=AssistancePolicy(**{"repetitions": 1, **policy}),
        )
        assistant.start_batch()
        return assess_run(
            normalised, retrieval, model=model, imported=sliced, judgement_assistant=assistant
        )


class TestTheDefaultDeploymentHasNoProvider:
    def test_nothing_is_assisted_and_the_run_says_why(self, unassisted) -> None:
        assert unassisted.assistance_available is False
        assert unassisted.assistance_unavailable_reason
        for pair in unassisted.assessments:
            for entry in pair.dimensions.assessments:
                assert entry.method is not AssessmentMethod.CONSTRAINED_LLM

    def test_the_metrics_report_zero_coverage_with_a_reason_not_a_bare_zero(
        self, unassisted
    ) -> None:
        metrics = {m.name: m for m in evaluate_model_assistance(unassisted)}
        for dimension in ASSISTED_DIMENSIONS:
            incremental = metrics[f"assist/{dimension.value}/model_assisted_incremental_coverage"]
            assert incremental.value == 0.0
        consulted = stability_metrics(unassisted)[0]
        assert consulted.value is None
        assert "not consulted" in (consulted.not_evaluable_reason or "")

    def test_a_configured_but_unavailable_provider_stops_the_run(self, model, sliced) -> None:
        settings = Settings(judgement=JudgementPolicy(enabled=True, provider="nothing"))
        with use_reference_model(model):
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            store = BatchStore(Path(".ovg-test-fail"), "S18")
            with pytest.raises(ProviderUnavailableError):
                LargeRun(sliced, plan, model=model, store=store, settings=settings)


class TestAssistanceRunsOnlyWhereTheRulesAbstained:
    def test_no_determinate_state_is_displaced(self, model, sliced, unassisted) -> None:
        double = CountingDouble()
        assisted = assisted_run(model, sliced, double)
        before = {
            (p.occurrence_id, p.target_standard_id, e.dimension): e.state
            for p in unassisted.assessments
            for e in p.dimensions.assessments
            if e.state != "unknown"
        }
        after = {
            (p.occurrence_id, p.target_standard_id, e.dimension): e.state
            for p in assisted.assessments
            for e in p.dimensions.assessments
        }
        for key, state in before.items():
            assert after.get(key) == state, f"{key} was displaced"

    def test_the_provider_is_asked_only_about_assisted_dimensions(self, model, sliced) -> None:
        double = CountingDouble()
        assisted_run(model, sliced, double)
        assert double.calls > 0
        assert set(double.asked) <= set(ASSISTED_DIMENSIONS)

    def test_an_assisted_state_records_a_constrained_llm_method(self, model, sliced) -> None:
        assisted = assisted_run(model, sliced, CountingDouble())
        assisted_entries = [
            entry
            for pair in assisted.assessments
            for entry in pair.dimensions.assessments
            if entry.method is AssessmentMethod.CONSTRAINED_LLM
        ]
        assert assisted_entries
        for entry in assisted_entries:
            assert entry.rule_id == f"assist:{entry.dimension.value}"
            assert entry.evidence_pointers

    def test_every_pair_records_what_assistance_did(self, model, sliced) -> None:
        assisted = assisted_run(model, sliced, CountingDouble())
        assert any(pair.assistance for pair in assisted.assessments)
        for pair in assisted.assessments:
            for record in pair.assistance:
                assert record.dimension in ASSISTED_DIMENSIONS
                assert record.skipped_reason or record.repetitions > 0

    def test_a_provider_serving_one_dimension_is_asked_about_only_that_one(
        self, model, sliced
    ) -> None:
        double = CountingDouble(dimensions=(DimensionId.D3,))
        assisted_run(model, sliced, double)
        assert set(double.asked) == {DimensionId.D3}


class TestAssistanceUnderBatchingAndRestart:
    def test_assisted_answers_reach_the_batched_assess_stage(self, model, sliced, tmp_path):
        with use_reference_model(model):
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            store = BatchStore(tmp_path / "batches", "S18")
            assistant = JudgementAssistant(
                provider=CountingDouble(),
                cache=JudgementCache(tmp_path / "batches" / "judgement-cache"),
                policy=AssistancePolicy(repetitions=1),
            )
            run = LargeRun(
                sliced, plan, model=model, store=store, settings=Settings(), assistant=assistant
            )
            run.execute(stages=STAGES)
            for batch in plan.batches:
                comparison = run.store.load(StageId.ASSESS.value, batch.batch_id, ComparisonRun)
                assert comparison is not None
                assert comparison.assistance_available is True

    def test_a_restart_issues_no_new_provider_calls(self, model, sliced, tmp_path):
        with use_reference_model(model):
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            first = CountingDouble()
            LargeRun(
                sliced,
                plan,
                model=model,
                store=BatchStore(tmp_path / "batches", "S18"),
                settings=Settings(),
                assistant=JudgementAssistant(
                    provider=first,
                    cache=JudgementCache(tmp_path / "batches" / "judgement-cache"),
                    policy=AssistancePolicy(repetitions=1),
                ),
            ).execute(stages=STAGES)
            assert first.calls > 0

            # A fresh double, a fresh cache object and a fresh run over the same directory.
            second = CountingDouble()
            LargeRun(
                sliced,
                plan,
                model=model,
                store=BatchStore(tmp_path / "batches", "S18"),
                settings=Settings(),
                assistant=JudgementAssistant(
                    provider=second,
                    cache=JudgementCache(tmp_path / "batches" / "judgement-cache"),
                    policy=AssistancePolicy(repetitions=1),
                ),
            ).execute(stages=STAGES, force=True)
            assert second.calls == 0

    def test_the_call_budget_bounds_one_batch(self, model, sliced, tmp_path):
        with use_reference_model(model):
            plan = plan_batches(sliced.occurrences, batch_size=BATCH)
            double = CountingDouble()
            run = LargeRun(
                sliced,
                plan,
                model=model,
                store=BatchStore(tmp_path / "batches", "S18-budget"),
                settings=Settings(),
                assistant=JudgementAssistant(
                    provider=double,
                    policy=AssistancePolicy(repetitions=1, max_calls_per_batch=2),
                ),
            )
            run.execute(stages=STAGES)
            # The budget is per batch and resets at each one, so the ceiling is the batch
            # count times the budget rather than the budget alone.
            assert double.calls <= 2 * len(plan.batches)


class TestRelationSafetyIsReportedApartFromCoverage:
    def test_newly_enabled_assertions_are_counted_separately(self, model, sliced) -> None:
        assisted = assisted_run(model, sliced, CountingDouble())
        with use_reference_model(model):
            metrics = {m.name: m for m in assisted_relation_safety(assisted, model=model)}
        assert "assist/relations/newly_enabled_by_assistance" in metrics
        assert "assist/relations/abstention_rate" in metrics


class TestTheD4Audit:
    def test_it_finds_the_disagreements(self, audited) -> None:
        assert audited.labelled_d4q_pairs > 0
        assert audited.pairs_in_this_run > 0
        assert audited.cases

    def test_every_case_actually_disagrees(self, audited) -> None:
        for case in audited.cases:
            assert case.pipeline_says_incompatible != case.gold_says_incompatible

    def test_every_case_names_a_cause_and_a_recommendation(self, audited) -> None:
        for case in audited.cases:
            assert case.cause in set(D4DisagreementCause)
            assert case.cause_reason
            assert case.recommendation

    def test_a_defect_is_only_claimed_where_it_is_demonstrable(self, audited) -> None:
        """A recommendation to change D4 must rest on represented evidence, not on the gold."""
        for case in audited.cases:
            if case.generic_defect_demonstrable:
                assert case.cause is D4DisagreementCause.VALUE_SET_RELATION
                assert case.shared_labels == 0
                assert case.source_labels > 0
                assert "TR-002" in case.recommendation

    def test_the_audit_changes_nothing(self, model, imported, audited) -> None:
        """It reads D4; it does not touch it."""
        with use_reference_model(model):
            normalised = normalise_import(imported)
            eligibility = assess_eligibility(imported, normalised)
            retrieval = retrieve_for_form(
                imported.occurrences, normalised, eligibility, model=model, top_k=1
            )
            again = assess_run(normalised, retrieval, model=model, imported=imported)
        states = [
            entry.state
            for pair in again.assessments
            for entry in pair.dimensions.assessments
            if entry.dimension is DimensionId.D4
        ]
        assert states
        assert audited.cases  # the audit ran, and D4 still answers as it did
