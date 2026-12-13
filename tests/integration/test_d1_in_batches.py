"""D1 inside the Stage 15 batching and checkpoint architecture.

Stage 15's design is not modified to accommodate D1. D1 runs inside `assess`, which was
already a batched stage, and its expensive layers keep their decisions in a store that lives
beside the batch store rather than inside it.

The property that matters here is the one a checkpoint alone does not give: **a restart must
not repeat completed expensive inference**. A batch checkpoint would already prevent recomputing
a whole committed batch; it would not prevent re-running a model over a pair whose batch had
not yet committed when the run died. The pair-decision cache is what covers that gap, and this
file proves it does by counting the calls.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.config.settings import ConceptComparatorPolicy, Settings
from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.contracts.enums import DimensionId, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.pipeline.batch_store import BatchStore
from ovg_crf_mapper.pipeline.batching import plan_batches
from ovg_crf_mapper.pipeline.large_run import BATCHED_STAGES, LargeRun
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.provenance.scientific_policy import (
    scientific_policy_hash,
    scientific_policy_versions,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.d1_cache import FileD1Cache
from ovg_crf_mapper.semantic_comparison.d1_learned import (
    PairClassification,
    PairClassifierCapability,
    PairClassifierUnavailableError,
    PairFeatures,
)
from ovg_crf_mapper.semantic_comparison.d1_service import D1Resolver
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

BATCH = 40

#: Everything up to and including `assess`. D1 lives in `assess`, and `assess` reads the
#: batches its upstream stages committed — running it alone would fail for want of them,
#: which is Stage 15 behaving correctly rather than anything to do with D1.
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
def plan(imported):
    return plan_batches(imported.occurrences[:120], batch_size=BATCH)


@pytest.fixture(scope="module")
def sliced(imported, plan):
    keep = {occurrence_id for batch in plan.batches for occurrence_id in batch.occurrence_ids}
    return imported.model_copy(
        update={"occurrences": tuple(o for o in imported.occurrences if o.occurrence_id in keep)}
    )


class CountingClassifier:
    """A learned comparator that answers `overlapping` and counts how often it is asked."""

    def __init__(self) -> None:
        self.calls = 0

    def capability(self) -> PairClassifierCapability:
        return PairClassifierCapability(
            available=True,
            reason="counting stub for the cache test",
            checkpoint_id="counting-stub-1",
            model_id="counting-stub-1",
        )

    def classify(self, features: PairFeatures, permitted: frozenset[str]) -> PairClassification:
        self.calls += 1
        return PairClassification(
            state="overlapping",
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="source_text_original",
                    quote=(features.source_question or "")[:80] or "no text",
                ),
            ),
            checkpoint_id="counting-stub-1",
        )


def build_run(sliced, plan, model, root: Path, *, classifier=None, settings=None):
    store = BatchStore(root / "batches", "D1-TEST")
    resolver = None
    if classifier is not None:
        resolver = D1Resolver(
            classifier=classifier,
            cache=FileD1Cache(store.root.parent / "d1-cache"),
            scientific_policy_hash=scientific_policy_hash(),
        )
    return LargeRun(
        sliced,
        plan,
        model=model,
        store=store,
        settings=settings or Settings(),
        concept_resolver=resolver,
    )


class TestD1RunsThroughTheNormalBatchPipeline:
    def test_the_assess_stage_produces_d1_for_every_pair(self, sliced, plan, model, tmp_path):
        with use_reference_model(model):
            run = build_run(sliced, plan, model, tmp_path)
            run.execute(stages=STAGES)
            for batch in plan.batches:
                comparison = run.store.load(StageId.ASSESS.value, batch.batch_id, ComparisonRun)
                assert comparison is not None
                for pair in comparison.assessments:
                    assert pair.dimensions.by_dimension(DimensionId.D1) is not None
                    assert pair.concept_resolution is not None

    def test_the_default_deployment_records_the_layers_it_had(self, sliced, plan, model, tmp_path):
        """No checkpoint and no generative fallback: one layer, and the run says so.

        Without this a coverage figure of zero for the learned layer would be unreadable —
        "the model found nothing" and "there was no model" are different facts.
        """
        with use_reference_model(model):
            run = build_run(sliced, plan, model, tmp_path)
            run.execute(stages=STAGES)
            comparison = run.store.load(
                StageId.ASSESS.value, plan.batches[0].batch_id, ComparisonRun
            )
            assert comparison is not None
            assert comparison.concept_layers_available == ("deterministic",)

    def test_a_batch_stays_the_unit_of_work(self, sliced, plan, model, tmp_path):
        """D1 does not need sibling batches: each batch's assessment is complete on its own."""
        with use_reference_model(model):
            run = build_run(sliced, plan, model, tmp_path)
            run.execute(stages=STAGES)
            total = 0
            for batch in plan.batches:
                comparison = run.store.load(StageId.ASSESS.value, batch.batch_id, ComparisonRun)
                assert comparison is not None
                total += len(comparison.assessments)
            assert total > 0


class TestExpensiveInferenceSurvivesARestart:
    def test_a_resume_does_not_re_run_the_model(self, sliced, plan, model, tmp_path):
        with use_reference_model(model):
            first = CountingClassifier()
            run = build_run(sliced, plan, model, tmp_path, classifier=first)
            run.execute(stages=STAGES)
            assert first.calls > 0

            # A fresh classifier, a fresh cache object and a fresh run over the same
            # directory: nothing is shared in memory, which is what makes this a restart.
            second = CountingClassifier()
            resumed = build_run(sliced, plan, model, tmp_path, classifier=second)
            resumed.execute(stages=STAGES, force=True)
            assert second.calls == 0

    def test_a_scientific_policy_change_makes_the_run_infer_again(
        self, sliced, plan, model, tmp_path
    ):
        """The cache component a batch reuse key does not cover.

        Nothing about the model, the prompt or the reference item changed. What changed is
        what the pipeline means by its answers, and a decision carried across that would be a
        stale scientific judgement wearing a fresh run's provenance.
        """
        with use_reference_model(model):
            first = CountingClassifier()
            run = build_run(sliced, plan, model, tmp_path, classifier=first)
            run.execute(stages=STAGES)
            assert first.calls > 0

            second = CountingClassifier()
            store = BatchStore(tmp_path / "batches", "D1-TEST")
            resolver = D1Resolver(
                classifier=second,
                cache=FileD1Cache(store.root.parent / "d1-cache"),
                scientific_policy_hash="a-different-policy-hash",
            )
            resumed = LargeRun(
                sliced,
                plan,
                model=model,
                store=store,
                settings=Settings(),
                concept_resolver=resolver,
            )
            resumed.execute(stages=STAGES, force=True)
            assert second.calls > 0

    def test_the_cache_lives_beside_the_batch_store_not_inside_it(
        self, sliced, plan, model, tmp_path
    ):
        """Different lifetimes: a pair decision stays valid when its batch is re-planned."""
        with use_reference_model(model):
            run = build_run(sliced, plan, model, tmp_path, classifier=CountingClassifier())
            run.execute(stages=STAGES)
            assert (tmp_path / "batches" / "d1-cache").exists()
            assert not list((run.store.root).glob("d1-cache"))


class TestConfigurationFailsClosed:
    def test_a_configured_but_unusable_checkpoint_stops_the_run(
        self, sliced, plan, model, tmp_path
    ):
        settings = Settings(d1=ConceptComparatorPolicy(checkpoint=tmp_path / "absent.pt"))
        store = BatchStore(tmp_path / "batches", "D1-FAIL")
        with pytest.raises(PairClassifierUnavailableError):
            LargeRun(sliced, plan, model=model, store=store, settings=settings)

    def test_the_scientific_policy_hash_covers_the_d1_comparator(self) -> None:
        """The comparator's versions are in the policy, so a rules change invalidates batches.

        The *set* version is asserted only to be present. Pinning its value would make this
        test fail every time another dimension joins the policy, which is a change it has no
        business objecting to.
        """
        policy = scientific_policy_versions()
        assert policy["d1_comparator"]
        assert policy["d1_rules"]
        assert policy["set_version"].startswith("scientific-policy-set-")
