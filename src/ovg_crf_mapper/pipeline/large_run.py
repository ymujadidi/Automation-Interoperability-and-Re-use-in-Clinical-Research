"""Production-scale execution: batched, checkpointed, resumable.

The difference from :mod:`orchestrator` is memory. `PipelineRun` holds every stage's whole
output at once, which is correct for one form and untenable for 100,000 occurrences. This
module holds **one batch of one stage** at a time: each batch is computed, committed to disk,
and dropped.

Resume is the same code path as a first run. A batch whose reuse key still matches is loaded
instead of computed; anything else is computed. There is no separate "resume mode" to get
wrong, and no state held between processes except what is on disk.

A batch that fails does not stop the run. It is recorded with its error and the run continues,
so one bad form in a corpus of hundreds does not cost the other 199 batches. `retry-failed`
then reruns exactly those.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import TypeVar

from pydantic import BaseModel, Field

from ovg_crf_mapper.classification.service import ClassificationRun, classify_form
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.correspondence.deriver import DerivationRun, derive_run
from ovg_crf_mapper.coverage.gap_registry import build_gap_registry
from ovg_crf_mapper.coverage.service import CoverageRun, assess_coverage
from ovg_crf_mapper.eligibility.engine import EligibilityResult, assess_eligibility
from ovg_crf_mapper.normalisation.service import NormalisationResult, normalise_import
from ovg_crf_mapper.pipeline.batch_store import (
    BatchState,
    BatchStore,
    ReuseKey,
    rows_in,
)
from ovg_crf_mapper.pipeline.batching import Batch, BatchPlan, iter_batch_occurrences
from ovg_crf_mapper.pipeline.stages import StageId, spec_for
from ovg_crf_mapper.provenance.scientific_policy import (
    scientific_policy_hash,
    scientific_policy_hash_for,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.retrieval.service import RetrievalRun, retrieve_for_form
from ovg_crf_mapper.semantic_comparison.d1_cache import FileD1Cache
from ovg_crf_mapper.semantic_comparison.d1_generative import load_concept_generator
from ovg_crf_mapper.semantic_comparison.d1_learned import load_pair_classifier
from ovg_crf_mapper.semantic_comparison.d1_service import D1Resolver
from ovg_crf_mapper.semantic_comparison.judgement import load_judgement_provider
from ovg_crf_mapper.semantic_comparison.judgement_router import (
    AssistancePolicy,
    JudgementAssistant,
    JudgementCache,
)
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, assess_run
from ovg_crf_mapper.transformations.engine import TransformationRun, assess_transformations

_R = TypeVar("_R", bound=BaseModel)

__all__ = [
    "BATCHED_STAGES",
    "BatchOutcome",
    "LargeRun",
    "RunSummary",
    "StageProgress",
]

#: The stages that run per batch. Import is not among them: it reconstructs the canonical
#: source context that batching depends on, so it must complete first.
BATCHED_STAGES: tuple[StageId, ...] = (
    StageId.NORMALISE,
    StageId.TYPE,
    StageId.CLASSIFY,
    StageId.RETRIEVE,
    StageId.COVERAGE,
    StageId.ASSESS,
    StageId.DERIVE,
    StageId.TRANSFORM,
)

#: The contract each batched stage produces, for reading a checkpoint back.
_STAGE_RESULT: dict[StageId, type[BaseModel]] = {
    StageId.NORMALISE: NormalisationResult,
    StageId.TYPE: EligibilityResult,
    StageId.CLASSIFY: ClassificationRun,
    StageId.RETRIEVE: RetrievalRun,
    StageId.COVERAGE: CoverageRun,
    StageId.ASSESS: ComparisonRun,
    StageId.DERIVE: DerivationRun,
    StageId.TRANSFORM: TransformationRun,
}


class BatchOutcome(Contract):
    """What happened to one batch at one stage."""

    stage: str
    batch_id: str
    state: BatchState
    #: True where a stored result was used instead of recomputing. The cache-hit numerator.
    reused: bool = False
    rows: int = 0
    duration_seconds: float = 0.0
    error: str | None = None
    #: Which parts of the reuse key changed, where the batch was stale.
    stale_because: tuple[str, ...] = ()


class StageProgress(Contract):
    """One stage's progress across every batch."""

    stage: str
    total: int = 0
    completed: int = 0
    reused: int = 0
    failed: int = 0
    stale: int = 0
    rows: int = 0
    output_bytes: int = 0
    duration_seconds: float = 0.0

    @property
    def cache_hit_rate(self) -> float | None:
        """Reused over attempted. `None` where nothing was attempted."""
        attempted = self.completed + self.failed
        return self.reused / attempted if attempted else None

    @classmethod
    def from_outcomes(
        cls, stage: str, total: int, outcomes: Sequence[BatchOutcome], output_bytes: int = 0
    ) -> StageProgress:
        """Summarise one stage from its batch outcomes.

        Built once at the end rather than accumulated in place: `StageProgress` is a frozen
        contract, and a progress record that could be edited after the fact is not a record.
        """
        completed = [o for o in outcomes if o.state is BatchState.COMPLETE]
        return cls(
            stage=stage,
            total=total,
            completed=len(completed),
            reused=sum(1 for o in completed if o.reused),
            failed=sum(1 for o in outcomes if o.state is BatchState.FAILED),
            stale=sum(1 for o in outcomes if o.stale_because),
            rows=sum(o.rows for o in completed),
            output_bytes=output_bytes,
            duration_seconds=sum(o.duration_seconds for o in completed),
        )

    def line(self) -> str:
        rate = self.cache_hit_rate
        return (
            f"  {self.stage:<10} {self.completed:>5}/{self.total:<5} complete  "
            f"{self.failed:>3} failed  {self.reused:>5} reused"
            + (f" ({rate:.0%})" if rate is not None else "")
            + f"  {self.rows:>7} rows  {self.duration_seconds:7.2f}s"
        )


class LargeRun:
    """One batched, checkpointed execution over a planned corpus."""

    def __init__(
        self,
        imported: CanonicalImportResult,
        plan: BatchPlan,
        *,
        model: LoadedReferenceModel,
        store: BatchStore,
        settings: Settings | None = None,
        top_k: int = 5,
        concept_resolver: D1Resolver | None = None,
        assistant: JudgementAssistant | None = None,
    ) -> None:
        self.imported = imported
        self.plan = plan
        self.model = model
        self.store = store
        self.settings = settings or Settings()
        self.top_k = top_k

        self.config_hash = self.settings.config_hash()
        self.policy_hash = scientific_policy_hash()
        self.reference_checksum = model.binding.workbook_checksum
        # Indexed once. On a 100,000-occurrence corpus a linear scan per batch would dominate
        # the run, and the occurrences are already in memory from the import.
        self._by_id = {o.occurrence_id: o for o in imported.occurrences}
        self.outcomes: list[BatchOutcome] = []

        # D1 (Stage 16) rides the existing batching untouched: it runs inside `assess`, which
        # is already a batched stage, and its expensive layers keep their decisions in a
        # cache that lives beside the batch store rather than inside it. The two have
        # different lifetimes — a pair decision stays valid when the batch it happened to
        # fall in is re-planned — so merging them would throw away reuse for no gain.
        self.d1_cache = FileD1Cache(self.store.root.parent / "d1-cache")
        # Stage 18 model assistance keeps its calls in a store beside the batch store, for the
        # same reason the D1 cache does: a pair judgement stays valid when the batch it
        # happened to fall in is re-planned, so the two have different lifetimes.
        self.judgement_cache = JudgementCache(self.store.root.parent / "judgement-cache")
        self.assistant = assistant or JudgementAssistant(
            provider=load_judgement_provider(
                enabled=self.settings.judgement.enabled,
                provider=self.settings.judgement.provider,
                endpoint=self.settings.judgement.endpoint,
            ),
            cache=self.judgement_cache,
            policy=AssistancePolicy(
                repetitions=self.settings.judgement.repetitions,
                require_unanimous=self.settings.judgement.require_unanimous,
                max_calls_per_batch=self.settings.judgement.max_calls_per_batch,
                max_concurrent_calls=self.settings.judgement.max_concurrent_calls,
            ),
        )
        self.concept_resolver = concept_resolver or D1Resolver(
            classifier=load_pair_classifier(self.settings.d1.checkpoint),
            generator=load_concept_generator(
                enabled=self.settings.d1.generative_fallback,
                provider=self.settings.generative_model.provider,
            ),
            cache=self.d1_cache,
            scientific_policy_hash=self.policy_hash,
            routing_floor=self.settings.d1.routing_floor,
        )

    # ------------------------------------------------------------------ keys

    def reuse_key(self, stage: StageId, batch: Batch) -> ReuseKey:
        """Everything that must be unchanged for this batch's stored output to be reused.

        The policy hash is **scoped to the stage** (Stage 19). A stage carries the readings its
        own work uses plus every reading its upstream stages use, so correcting a comparator
        invalidates `assess` and what follows and leaves the import, typing, classification and
        retrieval batches alone. Before this, every policy change invalidated every stage, and
        changing one dimension meant re-retrieving a whole corpus.
        """
        return ReuseKey(
            input_checksum=batch.input_checksum,
            reference_model_checksum=self.reference_checksum,
            stage_version=spec_for(stage).version,
            config_hash=self.config_hash,
            scientific_policy_hash=scientific_policy_hash_for(stage.value),
        )

    # ------------------------------------------------------------------ compute

    def _occurrences(self, batch: Batch) -> list[SourceOccurrence]:
        return list(iter_batch_occurrences(self.imported.occurrences, batch))

    def _slice_import(self, batch: Batch) -> CanonicalImportResult:
        """The import result restricted to one batch.

        A copy rather than a rebuild: form id, artefacts, findings and the subject-scope
        declaration all travel unchanged, so a stage sees the same package-level facts it
        would have seen unbatched.
        """
        return self.imported.model_copy(update={"occurrences": tuple(self._occurrences(batch))})

    def _compute(self, stage: StageId, batch: Batch) -> BaseModel:
        """Run one stage over one batch.

        Every stage reads only what the batch supplies plus the reference model, which is what
        makes a batch a valid unit of work.
        """
        imported = self._slice_import(batch)
        occurrences = imported.occurrences

        if stage is StageId.NORMALISE:
            return normalise_import(imported)

        normalised = self._load_required(StageId.NORMALISE, batch, NormalisationResult)
        if stage is StageId.TYPE:
            return assess_eligibility(imported, normalised)

        eligibility = self._load_required(StageId.TYPE, batch, EligibilityResult)
        if stage is StageId.CLASSIFY:
            return classify_form(occurrences, eligibility, model=self.model)

        classification = self._load_required(StageId.CLASSIFY, batch, ClassificationRun)
        if stage is StageId.RETRIEVE:
            return retrieve_for_form(
                occurrences,
                normalised,
                eligibility,
                model=self.model,
                classifications=classification.results,
                top_k=self.top_k,
            )

        retrieval = self._load_required(StageId.RETRIEVE, batch, RetrievalRun)
        if stage is StageId.COVERAGE:
            return assess_coverage(occurrences, retrieval, build_gap_registry(self.model))
        if stage is StageId.ASSESS:
            # The per-batch provider call budget is per batch, so it resets here rather than
            # per run: a run of 200 batches may make 200 budgets' worth of calls, and each
            # batch is bounded on its own.
            self.assistant.start_batch()
            return assess_run(
                normalised,
                retrieval,
                model=self.model,
                imported=imported,
                classification=classification,
                concept_resolver=self.concept_resolver,
                judgement_assistant=self.assistant,
            )

        comparison = self._load_required(StageId.ASSESS, batch, ComparisonRun)
        if stage is StageId.DERIVE:
            return derive_run(comparison, model=self.model)
        if stage is StageId.TRANSFORM:
            return assess_transformations(
                comparison, model=self.model, normalised=normalised.occurrences
            )

        raise ValueError(f"{stage.value!r} is not a batched stage.")

    def _load_required(self, stage: StageId, batch: Batch, model: type[_R]) -> _R:
        """Read a prior stage's committed batch, or say plainly that it is missing.

        Generic in the result type so each caller keeps its own contract. Returning a bare
        `BaseModel` would push a cast onto every call site and lose the type check that keeps
        the stage wiring honest.
        """
        loaded = self.store.load(stage.value, batch.batch_id, model)
        if loaded is None:
            raise RuntimeError(
                f"batch {batch.batch_id!r} needs {stage.value!r}, which is not committed. "
                "Run the earlier stage, or resume the run."
            )
        return loaded

    # ------------------------------------------------------------------ execute

    def run_batch(self, stage: StageId, batch: Batch, *, force: bool = False) -> BatchOutcome:
        """Compute or reuse one batch at one stage.

        ``force`` recomputes even a valid checkpoint, which is what `retry-failed --force`
        needs and what nothing else should use.
        """
        key = self.reuse_key(stage, batch)
        state = self.store.state(stage.value, batch.batch_id, key)

        if state is BatchState.COMPLETE and not force:
            receipt = self.store.receipt(stage.value, batch.batch_id)
            return BatchOutcome(
                stage=stage.value,
                batch_id=batch.batch_id,
                state=BatchState.COMPLETE,
                reused=True,
                rows=receipt.row_count if receipt else 0,
            )

        stale_because: tuple[str, ...] = ()
        if state is BatchState.STALE:
            receipt = self.store.receipt(stage.value, batch.batch_id)
            if receipt is not None:
                stale_because = receipt.reuse_key.differs_from(key)

        previous = self.store.receipt(stage.value, batch.batch_id)
        attempts = (previous.attempts + 1) if previous else 1

        started = time.perf_counter()
        try:
            payload = self._compute(stage, batch)
        except Exception as error:
            self.store.record_failure(
                stage.value,
                batch.batch_id,
                key=key,
                error=f"{type(error).__name__}: {error}",
                attempts=attempts,
            )
            return BatchOutcome(
                stage=stage.value,
                batch_id=batch.batch_id,
                state=BatchState.FAILED,
                rows=0,
                duration_seconds=time.perf_counter() - started,
                error=f"{type(error).__name__}: {error}",
                stale_because=stale_because,
            )

        duration = time.perf_counter() - started
        receipt = self.store.commit(
            stage.value,
            batch.batch_id,
            payload,
            key=key,
            row_count=rows_in(payload),
            duration_seconds=duration,
            attempts=attempts,
        )
        return BatchOutcome(
            stage=stage.value,
            batch_id=batch.batch_id,
            state=BatchState.COMPLETE,
            reused=False,
            rows=receipt.row_count,
            duration_seconds=duration,
            stale_because=stale_because,
        )

    def execute(
        self,
        *,
        stages: Sequence[StageId] = BATCHED_STAGES,
        only: Sequence[str] | None = None,
        force: bool = False,
        on_batch: Callable[[BatchOutcome], None] | None = None,
    ) -> tuple[StageProgress, ...]:
        """Run every stage over every batch, stage by stage.

        Stage-major rather than batch-major: a later stage reads the committed output of an
        earlier one, so completing a stage across all batches keeps the dependency simple and
        lets a stage be rerun on its own.

        A failed batch is skipped in every later stage — running `assess` on a batch whose
        `retrieve` never completed would only produce a second, less informative failure.
        """
        wanted = [b for b in self.plan.batches if only is None or b.batch_id in set(only)]
        blocked: set[str] = set()
        progress: list[StageProgress] = []

        for stage in stages:
            collected: list[BatchOutcome] = []
            for batch in wanted:
                if batch.batch_id in blocked:
                    continue
                outcome = self.run_batch(stage, batch, force=force)
                self.outcomes.append(outcome)
                collected.append(outcome)
                if on_batch is not None:
                    on_batch(outcome)
                if outcome.state is BatchState.FAILED:
                    # Later stages would only fail again, less informatively.
                    blocked.add(batch.batch_id)
            progress.append(
                StageProgress.from_outcomes(
                    stage.value,
                    len(wanted),
                    collected,
                    output_bytes=sum(
                        receipt.output_bytes for receipt in self.store.receipts(stage.value)
                    ),
                )
            )
        return tuple(progress)

    # ------------------------------------------------------------------ survey

    def status(self, stages: Sequence[StageId] = BATCHED_STAGES) -> tuple[StageProgress, ...]:
        """Read progress from disk, without computing anything.

        This is what `ovg-crf status` runs, and it deliberately touches no stage: reporting on
        a run must not change it.
        """
        summaries: list[StageProgress] = []
        for stage in stages:
            completed = reused = failed = stale = rows = output_bytes = 0
            duration = 0.0
            for batch in self.plan.batches:
                key = self.reuse_key(stage, batch)
                state = self.store.state(stage.value, batch.batch_id, key)
                receipt = self.store.receipt(stage.value, batch.batch_id)
                if state is BatchState.COMPLETE:
                    completed += 1
                    # Everything already on disk counts as a hit: a resume that recomputed
                    # nothing has a hit rate of 1, which is the number a reader wants.
                    reused += 1
                    if receipt is not None:
                        rows += receipt.row_count
                        output_bytes += receipt.output_bytes
                        duration += receipt.duration_seconds or 0.0
                elif state is BatchState.FAILED:
                    failed += 1
                elif state is BatchState.STALE:
                    stale += 1
            summaries.append(
                StageProgress(
                    stage=stage.value,
                    total=len(self.plan.batches),
                    completed=completed,
                    reused=reused,
                    failed=failed,
                    stale=stale,
                    rows=rows,
                    output_bytes=output_bytes,
                    duration_seconds=duration,
                )
            )
        return tuple(summaries)

    def failed_batches(self, stages: Sequence[StageId] = BATCHED_STAGES) -> dict[str, list[str]]:
        """Which batches failed, by stage. The input to `retry-failed`."""
        failures: dict[str, list[str]] = {}
        for stage in stages:
            for receipt in self.store.receipts(stage.value):
                if receipt.state is BatchState.FAILED:
                    failures.setdefault(stage.value, []).append(receipt.batch_id)
        return {stage: sorted(ids) for stage, ids in sorted(failures.items())}

    def incomplete_batches(self, stage: StageId) -> list[Batch]:
        """Batches this stage has not committed under the current reuse key."""
        return [
            batch
            for batch in self.plan.batches
            if self.store.state(stage.value, batch.batch_id, self.reuse_key(stage, batch))
            is not BatchState.COMPLETE
        ]


class RunSummary(Contract):
    """Totals for a completed or partial large run."""

    run_id: str = Field(min_length=1)
    started_at: datetime
    finished_at: datetime | None = None
    total_occurrences: int = 0
    batch_count: int = 0
    batch_size: int = 0
    stages: tuple[StageProgress, ...] = ()

    @property
    def failed(self) -> int:
        return sum(stage.failed for stage in self.stages)

    @property
    def wall_clock_seconds(self) -> float | None:
        if self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()

    @property
    def occurrences_per_second(self) -> float | None:
        elapsed = self.wall_clock_seconds
        if not elapsed:
            return None
        return self.total_occurrences / elapsed

    def lines(self) -> tuple[str, ...]:
        out = [
            f"run {self.run_id}: {self.total_occurrences} occurrence(s) "
            f"in {self.batch_count} batch(es)"
        ]
        out.extend(stage.line() for stage in self.stages)
        elapsed = self.wall_clock_seconds
        if elapsed is not None:
            rate = self.occurrences_per_second
            out.append(
                f"  total {elapsed:.2f}s" + (f" ({rate:,.0f} occurrences/second)" if rate else "")
            )
        if self.failed:
            out.append(f"  {self.failed} failed batch(es); run `ovg-crf retry-failed`")
        return tuple(out)


def now() -> datetime:
    return datetime.now(UTC)
