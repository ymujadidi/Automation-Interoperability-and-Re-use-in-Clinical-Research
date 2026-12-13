"""Run the pipeline end to end, resumably.

Each stage's result is written to the run directory under a **cache key** derived from the
stage's version, the configuration hash, the reference-model checksum, and the digests of the
results it depends on. Re-running with an unchanged key reuses the stored result; changing
anything a stage depended on changes its key, so the stage recomputes and so does everything
downstream.

This is what makes "resume without recomputing approved assertions against a different model"
enforceable rather than aspirational: a different workbook produces a different key for every
stage, so nothing stale is silently reused.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from ovg_crf_mapper.adapters.base import SourceImportError
from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import ClassificationRun, classify_form
from ovg_crf_mapper.config.settings import Settings, get_settings
from ovg_crf_mapper.contracts.governance import GovernedAssertion
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import DerivationRun, derive_run
from ovg_crf_mapper.coverage.gap_registry import build_gap_registry
from ovg_crf_mapper.coverage.service import CoverageRun, assess_coverage
from ovg_crf_mapper.eligibility.engine import EligibilityResult, assess_eligibility
from ovg_crf_mapper.governance.assembler import PipelineOutputs, assemble_assertions
from ovg_crf_mapper.governance.review import build_review_queue
from ovg_crf_mapper.normalisation.service import NormalisationResult, normalise_import
from ovg_crf_mapper.persistence.repository import AssertionRepository
from ovg_crf_mapper.pipeline.run_manifest import (
    RunManifest,
    RunRequest,
    StageOutcome,
    StageRecord,
)
from ovg_crf_mapper.pipeline.stages import STAGE_ORDER, StageId, spec_for
from ovg_crf_mapper.provenance.hashing import hash_mapping, hash_text, reproducible_digest
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.retrieval.service import RetrievalRun, retrieve_for_form
from ovg_crf_mapper.semantic_comparison.judgement import load_judgement_provider
from ovg_crf_mapper.semantic_comparison.judgement_router import (
    AssistancePolicy,
    JudgementAssistant,
    JudgementCache,
)
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, assess_run
from ovg_crf_mapper.transformations.engine import TransformationRun, assess_transformations

__all__ = [
    "PipelineRun",
    "RunStore",
    "StageExecutionError",
    "derive_run_id",
    "run_package",
    "run_request",
]

_T = TypeVar("_T", bound=BaseModel)


class StageExecutionError(RuntimeError):
    """A stage failed. Carries which one, so a batch can isolate it."""

    def __init__(self, stage_id: StageId, cause: Exception) -> None:
        super().__init__(f"stage {stage_id.value!r} failed: {cause}")
        self.stage_id = stage_id
        self.cause = cause


def derive_run_id(packages: tuple[SourcePackage, ...], config_hash: str, checksum: str) -> str:
    """A deterministic run id.

    The same packages, configuration, and reference model produce the same id, so a repeated
    run resumes the earlier one instead of starting a parallel history of it.
    """
    digest = hash_mapping(
        {
            "packages": [package.model_dump(mode="json") for package in packages],
            "config": config_hash,
            "model": checksum,
        }
    )[:16]
    return f"RUN-{digest}"


class RunStore:
    """Stage results on disk, addressed by cache key.

    One directory per run. Within it, ``<stage>-<key>.json`` holds a stage result and
    ``manifest.json`` holds the run record. Keying the filename by the cache key means a
    superseded result stays on disk beside its replacement rather than overwriting it.
    """

    def __init__(self, root: str | Path, run_id: str) -> None:
        self.run_id = run_id
        self.directory = Path(root) / "runs" / run_id
        self.directory.mkdir(parents=True, exist_ok=True)

    def path_for(self, stage_id: StageId, cache_key: str) -> Path:
        return self.directory / f"{stage_id.value}-{cache_key[:16]}.json"

    def load(self, stage_id: StageId, cache_key: str, result_type: type[_T]) -> _T | None:
        path = self.path_for(stage_id, cache_key)
        if not path.is_file():
            return None
        try:
            return result_type.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError:
            # A cached result that no longer satisfies its contract is not usable, and
            # silently trusting it would be worse than recomputing.
            return None

    def save(self, stage_id: StageId, cache_key: str, result: BaseModel) -> Path:
        path = self.path_for(stage_id, cache_key)
        path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        return path

    def save_assertions(self, cache_key: str, assertions: tuple[GovernedAssertion, ...]) -> Path:
        path = self.path_for(StageId.ASSEMBLE, cache_key)
        path.write_text(
            json.dumps(
                [json.loads(a.model_dump_json()) for a in assertions], indent=2, ensure_ascii=False
            ),
            encoding="utf-8",
        )
        return path

    def load_assertions(self, cache_key: str) -> tuple[GovernedAssertion, ...] | None:
        path = self.path_for(StageId.ASSEMBLE, cache_key)
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return tuple(GovernedAssertion.model_validate(entry) for entry in raw)
        except ValueError:
            return None

    def write_manifest(self, manifest: RunManifest) -> Path:
        path = self.directory / "manifest.json"
        path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        return path

    def read_manifest(self) -> RunManifest | None:
        path = self.directory / "manifest.json"
        if not path.is_file():
            return None
        return RunManifest.model_validate_json(path.read_text(encoding="utf-8"))


class PipelineRun:
    """One run of the pipeline over one source package.

    Stages are executed in declared order. Each is skipped where a cached result matches its
    cache key, and every decision is recorded in the manifest rather than inferred from
    timestamps.
    """

    def __init__(
        self,
        package: SourcePackage,
        *,
        model: LoadedReferenceModel,
        settings: Settings | None = None,
        store: RunStore | None = None,
        top_k: int = 5,
        resume: bool = True,
        code_version: str | None = None,
    ) -> None:
        self.package = package
        self.model = model
        self.settings = settings or get_settings()
        self.config_hash = self.settings.config_hash()
        self.top_k = top_k
        self.resume = resume
        self.code_version = code_version
        self.run_id = derive_run_id((package,), self.config_hash, model.binding.workbook_checksum)
        self.store = store or RunStore(self.settings.work_dir or Path(".ovg-runs"), self.run_id)

        self._digests: dict[str, str] = {}
        self._assistant: JudgementAssistant | None = None
        self._records: list[StageRecord] = []
        self.results: dict[StageId, BaseModel] = {}
        self.assertions: tuple[GovernedAssertion, ...] = ()

    def _cache_key(self, stage_id: StageId) -> str:
        """A stage's identity: its version, the config, the model, and its inputs' digests."""
        spec = spec_for(stage_id)
        return hash_mapping(
            {
                "stage": stage_id.value,
                "stage_version": spec.version,
                "config": self.config_hash,
                "model": self.model.binding.workbook_checksum,
                "top_k": self.top_k if stage_id is StageId.RETRIEVE else None,
                "inputs": {
                    dependency.value: self._digests.get(dependency.value)
                    for dependency in spec.depends_on
                },
                "package": hash_text(self.package.model_dump_json()),
            }
        )

    def _run_stage(
        self,
        stage_id: StageId,
        compute: Callable[[], _T],
        result_type: type[_T],
    ) -> _T:
        spec = spec_for(stage_id)
        cache_key = self._cache_key(stage_id)
        started = datetime.now(UTC)

        cached = self.store.load(stage_id, cache_key, result_type) if self.resume else None
        if cached is not None:
            digest = reproducible_digest(cached)
            self._digests[stage_id.value] = digest
            self._records.append(
                StageRecord(
                    stage_id=stage_id,
                    outcome=StageOutcome.REUSED,
                    stage_version=spec.version,
                    cache_key=cache_key,
                    result_digest=digest,
                    result_path=str(self.store.path_for(stage_id, cache_key)),
                    started_at=started,
                    finished_at=datetime.now(UTC),
                )
            )
            self.results[stage_id] = cached
            return cached

        try:
            result = compute()
        except Exception as error:
            self._records.append(
                StageRecord(
                    stage_id=stage_id,
                    outcome=StageOutcome.FAILED,
                    stage_version=spec.version,
                    cache_key=cache_key,
                    started_at=started,
                    finished_at=datetime.now(UTC),
                    error=f"{type(error).__name__}: {error}",
                )
            )
            raise StageExecutionError(stage_id, error) from error

        digest = reproducible_digest(result)
        self._digests[stage_id.value] = digest
        path = self.store.save(stage_id, cache_key, result)
        self._records.append(
            StageRecord(
                stage_id=stage_id,
                outcome=StageOutcome.COMPUTED,
                stage_version=spec.version,
                cache_key=cache_key,
                result_digest=digest,
                result_path=str(path),
                started_at=started,
                finished_at=datetime.now(UTC),
            )
        )
        self.results[stage_id] = result
        return result

    def execute(self, *, stop_after: StageId | None = None) -> RunManifest:
        """Run the sequence, up to and including ``stop_after`` where given."""
        started = datetime.now(UTC)
        wanted = STAGE_ORDER
        if stop_after is not None:
            wanted = STAGE_ORDER[: STAGE_ORDER.index(stop_after) + 1]

        with use_reference_model(self.model):
            for stage_id in wanted:
                self._execute_one(stage_id)

            queue_size = build_review_queue(self.assertions).total if self.assertions else 0

        imported = self.results.get(StageId.IMPORT)
        checksums: dict[str, str] = {}
        if isinstance(imported, CanonicalImportResult):
            checksums = {a.path: a.checksum for a in imported.artefacts}

        manifest = RunManifest(
            run_id=self.run_id,
            started_at=started,
            finished_at=datetime.now(UTC),
            reference_model_version=self.model.binding.framework_version,
            reference_model_checksum=self.model.binding.workbook_checksum,
            config_hash=self.config_hash,
            code_version=self.code_version,
            source_packages=(self.package,),
            source_file_checksums=checksums,
            stages=tuple(self._records),
            assertion_count=len(self.assertions),
            review_queue_size=queue_size,
            findings=self._findings(),
        )
        self.store.write_manifest(manifest)
        return manifest

    def _findings(self) -> tuple[str, ...]:
        """Import and normalisation findings, surfaced in the manifest rather than buried."""
        found: list[str] = []
        imported = self.results.get(StageId.IMPORT)
        if isinstance(imported, CanonicalImportResult):
            found.extend(f"import/{f.kind.value}: {f.message}" for f in imported.findings)
        normalised = self.results.get(StageId.NORMALISE)
        if isinstance(normalised, NormalisationResult):
            found.extend(f"normalise/{f.kind.value}: {f.message}" for f in normalised.findings)
        return tuple(found)

    def _execute_one(self, stage_id: StageId) -> None:
        """Dispatch one stage. Written out rather than table-driven so each call is typed."""
        match stage_id:
            case StageId.IMPORT:
                self._run_stage(
                    stage_id,
                    lambda: import_source_package(self.package, model=self.model),
                    CanonicalImportResult,
                )
            case StageId.NORMALISE:
                self._run_stage(
                    stage_id, lambda: normalise_import(self._imported()), NormalisationResult
                )
            case StageId.TYPE:
                self._run_stage(
                    stage_id,
                    lambda: assess_eligibility(self._imported(), self._normalised()),
                    EligibilityResult,
                )
            case StageId.CLASSIFY:
                self._run_stage(
                    stage_id,
                    lambda: classify_form(
                        self._imported().occurrences, self._typed(), model=self.model
                    ),
                    ClassificationRun,
                )
            case StageId.RETRIEVE:
                self._run_stage(
                    stage_id,
                    lambda: retrieve_for_form(
                        self._imported().occurrences,
                        self._normalised(),
                        self._typed(),
                        model=self.model,
                        classifications=self._classified().results,
                        top_k=self.top_k,
                    ),
                    RetrievalRun,
                )
            case StageId.COVERAGE:
                self._run_stage(
                    stage_id,
                    lambda: assess_coverage(
                        self._imported().occurrences,
                        self._retrieved(),
                        build_gap_registry(self.model),
                    ),
                    CoverageRun,
                )
            case StageId.ASSESS:
                self._run_stage(
                    stage_id,
                    lambda: assess_run(
                        self._normalised(),
                        self._retrieved(),
                        model=self.model,
                        imported=self._imported(),
                        classification=self._classified(),
                        judgement_assistant=self._judgement_assistant(),
                    ),
                    ComparisonRun,
                )
            case StageId.DERIVE:
                self._run_stage(
                    stage_id, lambda: derive_run(self._assessed(), model=self.model), DerivationRun
                )
            case StageId.TRANSFORM:
                self._run_stage(
                    stage_id,
                    lambda: assess_transformations(
                        self._assessed(),
                        model=self.model,
                        normalised=self._normalised().occurrences,
                    ),
                    TransformationRun,
                )
            case StageId.ASSEMBLE:
                self._assemble()

    def _assemble(self) -> None:
        """Assembly returns a tuple rather than one contract, so it is cached separately."""
        spec = spec_for(StageId.ASSEMBLE)
        cache_key = self._cache_key(StageId.ASSEMBLE)
        started = datetime.now(UTC)

        cached = self.store.load_assertions(cache_key) if self.resume else None
        if cached is not None:
            self.assertions = cached
            self._records.append(
                StageRecord(
                    stage_id=StageId.ASSEMBLE,
                    outcome=StageOutcome.REUSED,
                    stage_version=spec.version,
                    cache_key=cache_key,
                    result_digest=hash_mapping([reproducible_digest(a) for a in cached]),
                    result_path=str(self.store.path_for(StageId.ASSEMBLE, cache_key)),
                    started_at=started,
                    finished_at=datetime.now(UTC),
                )
            )
            return

        self.assertions = assemble_assertions(
            self.outputs(), model=self.model, settings=self.settings
        )
        path = self.store.save_assertions(cache_key, self.assertions)
        self._records.append(
            StageRecord(
                stage_id=StageId.ASSEMBLE,
                outcome=StageOutcome.COMPUTED,
                stage_version=spec.version,
                cache_key=cache_key,
                result_digest=hash_mapping([reproducible_digest(a) for a in self.assertions]),
                result_path=str(path),
                started_at=started,
                finished_at=datetime.now(UTC),
            )
        )

    def _judgement_assistant(self) -> JudgementAssistant:
        """Model assistance for this run, built once from settings.

        The single-form pipeline and the batched one construct this the same way, so a
        deployment that enables assistance gets it on both paths rather than on whichever one
        happened to be wired. Disabled is the default and yields the unavailable provider.
        """
        if self._assistant is None:
            self._assistant = JudgementAssistant(
                provider=load_judgement_provider(
                    enabled=self.settings.judgement.enabled,
                    provider=self.settings.judgement.provider,
                    endpoint=self.settings.judgement.endpoint,
                ),
                cache=JudgementCache(self.store.directory / "judgement-cache"),
                policy=AssistancePolicy(
                    repetitions=self.settings.judgement.repetitions,
                    require_unanimous=self.settings.judgement.require_unanimous,
                    max_calls_per_batch=self.settings.judgement.max_calls_per_batch,
                    max_concurrent_calls=self.settings.judgement.max_concurrent_calls,
                ),
            )
            self._assistant.start_batch()
        return self._assistant

    def outputs(self) -> PipelineOutputs:
        """Every stage's result, gathered. Used for assembly and for evaluation."""
        return PipelineOutputs(
            imported=self._imported(),
            eligibility=self._typed(),
            normalised=self._normalised(),
            retrieval=self._retrieved(),
            classification=self._classified(),
            coverage=self._covered(),
            comparison=self._assessed(),
            derivation=self._derived(),
            transformation=self._transformed(),
            code_version=self.code_version,
        )

    @property
    def imported(self) -> CanonicalImportResult:
        """The canonical import, for callers that need the source occurrences."""
        return self._imported()

    # Typed accessors. A missing prior stage is a programming error, not a data condition.

    def _require(self, stage_id: StageId, expected: type[_T]) -> _T:
        result = self.results.get(stage_id)
        if not isinstance(result, expected):
            raise StageExecutionError(
                stage_id,
                RuntimeError(f"{stage_id.value} has not run, so its result is unavailable"),
            )
        return result

    def _imported(self) -> CanonicalImportResult:
        return self._require(StageId.IMPORT, CanonicalImportResult)

    def _normalised(self) -> NormalisationResult:
        return self._require(StageId.NORMALISE, NormalisationResult)

    def _typed(self) -> EligibilityResult:
        return self._require(StageId.TYPE, EligibilityResult)

    def _classified(self) -> ClassificationRun:
        return self._require(StageId.CLASSIFY, ClassificationRun)

    def _retrieved(self) -> RetrievalRun:
        return self._require(StageId.RETRIEVE, RetrievalRun)

    def _covered(self) -> CoverageRun:
        return self._require(StageId.COVERAGE, CoverageRun)

    def _assessed(self) -> ComparisonRun:
        return self._require(StageId.ASSESS, ComparisonRun)

    def _derived(self) -> DerivationRun:
        return self._require(StageId.DERIVE, DerivationRun)

    def _transformed(self) -> TransformationRun:
        return self._require(StageId.TRANSFORM, TransformationRun)


def run_package(
    package: SourcePackage,
    *,
    model: LoadedReferenceModel,
    settings: Settings | None = None,
    top_k: int = 5,
    resume: bool = True,
    stop_after: StageId | None = None,
    code_version: str | None = None,
    repository: AssertionRepository | None = None,
    work_dir: str | Path | None = None,
) -> tuple[RunManifest, tuple[GovernedAssertion, ...]]:
    """Run one source package end to end.

    Persists the assertions where a repository is supplied. Because the repository is
    append-only and content-addressed, running twice over unchanged inputs stores nothing the
    second time.
    """
    active = settings or get_settings()
    run_id = derive_run_id((package,), active.config_hash(), model.binding.workbook_checksum)
    store = RunStore(work_dir or active.work_dir or Path(".ovg-runs"), run_id)
    run = PipelineRun(
        package,
        model=model,
        settings=active,
        store=store,
        top_k=top_k,
        resume=resume,
        code_version=code_version,
    )
    manifest = run.execute(stop_after=stop_after)
    if repository is not None and run.assertions:
        repository.save(run.assertions)
    return manifest, run.assertions


def run_request(
    request: RunRequest,
    *,
    model: LoadedReferenceModel,
    settings: Settings | None = None,
    code_version: str | None = None,
    repository: AssertionRepository | None = None,
    work_dir: str | Path | None = None,
) -> tuple[tuple[RunManifest, ...], tuple[GovernedAssertion, ...]]:
    """Run every package in a request, isolating a failure to the package that caused it.

    A source package that cannot be imported does not stop the others: the failure is recorded
    in that package's manifest and the batch continues. A failure that is not a source problem
    propagates, because continuing past it would produce output whose basis is unknown.
    """
    manifests: list[RunManifest] = []
    assertions: list[GovernedAssertion] = []

    for package in request.packages:
        try:
            manifest, produced = run_package(
                package,
                model=model,
                settings=settings,
                top_k=request.top_k,
                resume=request.resume,
                stop_after=request.stop_after,
                code_version=code_version,
                repository=repository,
                work_dir=work_dir,
            )
        except StageExecutionError as failure:
            if not isinstance(failure.cause, SourceImportError):
                raise
            manifests.append(_failed_manifest(package, failure, model, settings))
            continue
        manifests.append(manifest)
        assertions.extend(produced)

    return tuple(manifests), tuple(assertions)


def _failed_manifest(
    package: SourcePackage,
    failure: StageExecutionError,
    model: LoadedReferenceModel,
    settings: Settings | None,
) -> RunManifest:
    """A manifest for a package that could not be imported.

    Recorded rather than dropped: a batch summary that omits the package it failed on is a
    summary of something other than what was asked for.
    """
    active = settings or get_settings()
    now = datetime.now(UTC)
    config_hash = active.config_hash()
    return RunManifest(
        run_id=derive_run_id((package,), config_hash, model.binding.workbook_checksum),
        started_at=now,
        finished_at=now,
        reference_model_version=model.binding.framework_version,
        reference_model_checksum=model.binding.workbook_checksum,
        config_hash=config_hash,
        source_packages=(package,),
        stages=(
            StageRecord(
                stage_id=failure.stage_id,
                outcome=StageOutcome.FAILED,
                stage_version=spec_for(failure.stage_id).version,
                cache_key="not-computed",
                started_at=now,
                finished_at=now,
                error=str(failure.cause),
            ),
        ),
        findings=(f"{package.primary_crf_file}: {failure.cause}",),
    )
