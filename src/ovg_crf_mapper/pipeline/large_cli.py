"""The five production-scale commands.

`run-large`, `resume`, `status`, `retry-failed`, `merge-results`.

`run-large` and `resume` are the same code path. That is deliberate: a resume that took a
different route through the pipeline would be a second implementation to keep correct, and the
one thing a recovery path must be is the one that has already been exercised.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.pipeline.batch_store import BatchStore
from ovg_crf_mapper.pipeline.batching import (
    DEFAULT_BATCH_SIZE,
    BatchPlan,
    plan_batches,
    verify_context_preserved,
)
from ovg_crf_mapper.pipeline.large_manifest import build_manifest, merge_stage
from ovg_crf_mapper.pipeline.large_run import BATCHED_STAGES, BatchOutcome, LargeRun
from ovg_crf_mapper.provenance.hashing import hash_mapping
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "run_merge_results",
    "run_retry_failed",
    "run_run_large",
    "run_status",
]

#: Where a run's plan and import are cached, so `resume` and `status` need neither re-imported
#: sources nor a re-plan that might not match.
_PLAN_FILE = "plan.json"
_IMPORT_FILE = "import.json"


def _run_id(package: SourcePackage, config_hash: str, checksum: str) -> str:
    """A deterministic run id, so re-invoking the same corpus resumes rather than forks."""
    digest = hash_mapping(
        {
            "package": package.model_dump(mode="json"),
            "config": config_hash,
            "model": checksum,
        }
    )[:16]
    return f"LRUN-{digest}"


def _prepare(
    package: SourcePackage,
    *,
    model: LoadedReferenceModel,
    settings: Settings,
    root: Path,
    batch_size: int,
    out: TextIO,
) -> tuple[LargeRun, BatchPlan]:
    """Import once, plan once, and cache both.

    A second invocation reads the cached import and plan rather than repeating them: on a
    100,000-occurrence corpus the import is minutes, and a re-plan that produced different
    batch ids would strand every existing checkpoint.
    """
    run_id = _run_id(package, settings.config_hash(), model.binding.workbook_checksum)
    store = BatchStore(root, run_id)

    import_path = store.root / _IMPORT_FILE
    plan_path = store.root / _PLAN_FILE

    if import_path.is_file() and plan_path.is_file():
        imported = CanonicalImportResult.model_validate_json(
            import_path.read_text(encoding="utf-8")
        )
        plan = BatchPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
        print(f"resuming {run_id}: {plan.summary()}", file=out)
    else:
        imported = import_source_package(package, model=model)
        plan = plan_batches(imported.occurrences, batch_size=batch_size)
        offenders = verify_context_preserved(imported.occurrences, plan)
        if offenders:
            raise ValueError(
                f"{len(offenders)} occurrence(s) would lose form or section context by being "
                f"batched: {sorted(offenders)[:5]}. Batching must not change interpretation."
            )
        import_path.write_text(imported.model_dump_json(), encoding="utf-8")
        plan_path.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
        print(f"{run_id}: imported {len(imported.occurrences):,} occurrence(s)", file=out)
        print(f"  {plan.summary()}", file=out)

    swept = store.sweep_temporaries()
    if swept:
        print(f"  swept {swept} orphaned temporary file(s) from an interrupted run", file=out)

    return (
        LargeRun(
            imported,
            plan,
            model=model,
            store=store,
            settings=settings,
            top_k=5,
        ),
        plan,
    )


def _progress_printer(out: TextIO, every: int) -> tuple[object, list[int]]:
    """A callback that reports every `every` batches, so a long run is not silent."""
    seen = [0]

    def report(outcome: BatchOutcome) -> None:
        seen[0] += 1
        if every and seen[0] % every == 0:
            print(
                f"    {seen[0]:>6} batch-stages done "
                f"(latest {outcome.stage}/{outcome.batch_id} {outcome.state.value})",
                file=out,
            )

    return report, seen


def run_run_large(
    package: SourcePackage,
    args: argparse.Namespace,
    out: TextIO,
    *,
    model: LoadedReferenceModel,
    settings: Settings,
) -> int:
    """Run a corpus in batches, checkpointing every one. Also the resume path."""
    started = datetime.now(UTC)
    root = Path(getattr(args, "work_dir", None) or ".ovg-large")
    batch_size = getattr(args, "batch_size", None) or DEFAULT_BATCH_SIZE

    run, plan = _prepare(
        package, model=model, settings=settings, root=root, batch_size=batch_size, out=out
    )
    report, _ = _progress_printer(out, getattr(args, "progress_every", 0) or 0)

    progress = run.execute(on_batch=report)  # type: ignore[arg-type]
    finished = datetime.now(UTC)

    for stage in progress:
        print(stage.line(), file=out)

    elapsed = (finished - started).total_seconds()
    rate = plan.total_occurrences / elapsed if elapsed else 0.0
    print(f"  total {elapsed:.2f}s ({rate:,.0f} occurrences/second)", file=out)

    manifest = build_manifest(
        run.store,
        plan,
        reference_model_version=model.binding.framework_version,
        reference_model_checksum=model.binding.workbook_checksum,
        config_hash=settings.config_hash(),
        code_version=getattr(args, "code_version", None),
    )
    path = run.store.root / "manifest.json"
    path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    print(f"  manifest -> {path}", file=out)

    failed = manifest.failed_batches
    if failed:
        print(f"  {failed} failed batch(es); run `ovg-crf retry-failed`", file=out)
        return 1
    return 0


def run_status(
    package: SourcePackage,
    args: argparse.Namespace,
    out: TextIO,
    *,
    model: LoadedReferenceModel,
    settings: Settings,
) -> int:
    """Report progress from disk. Computes nothing."""
    root = Path(getattr(args, "work_dir", None) or ".ovg-large")
    run_id = _run_id(package, settings.config_hash(), model.binding.workbook_checksum)
    store = BatchStore(root, run_id)

    plan_path = store.root / _PLAN_FILE
    if not plan_path.is_file():
        print(f"no run found for {run_id} under {root}", file=out)
        return 1

    plan = BatchPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    imported = CanonicalImportResult.model_validate_json(
        (store.root / _IMPORT_FILE).read_text(encoding="utf-8")
    )
    run = LargeRun(imported, plan, model=model, store=store, settings=settings)

    print(f"run {run_id}", file=out)
    print(f"  {plan.summary()}", file=out)
    for stage in run.status():
        print(stage.line(), file=out)

    failures = run.failed_batches()
    if failures:
        total = sum(len(ids) for ids in failures.values())
        print(f"  {total} failed batch(es):", file=out)
        for stage_name, ids in failures.items():
            print(
                f"    {stage_name}: {', '.join(ids[:8])}" + (" ..." if len(ids) > 8 else ""),
                file=out,
            )

    orphans = store.orphaned_temporaries()
    if orphans:
        print(
            f"  {len(orphans)} orphaned temporary file(s) from an interrupted write; "
            "harmless, and swept on the next run",
            file=out,
        )
    return 0


def run_retry_failed(
    package: SourcePackage,
    args: argparse.Namespace,
    out: TextIO,
    *,
    model: LoadedReferenceModel,
    settings: Settings,
) -> int:
    """Rerun only the batches that failed. Completed batches are not touched."""
    root = Path(getattr(args, "work_dir", None) or ".ovg-large")
    run, plan = _prepare(
        package,
        model=model,
        settings=settings,
        root=root,
        batch_size=getattr(args, "batch_size", None) or DEFAULT_BATCH_SIZE,
        out=out,
    )

    failures = run.failed_batches()
    if not failures:
        print("no failed batches", file=out)
        return 0

    total = sum(len(ids) for ids in failures.values())
    print(f"retrying {total} failed batch(es)", file=out)

    still_failing = 0
    for stage_name, batch_ids in failures.items():
        stage = next(s for s in BATCHED_STAGES if s.value == stage_name)
        # Every stage from the failed one onward, for just these batches: a later stage was
        # skipped when this one failed, so retrying only the failed stage would leave the
        # batch half-processed.
        downstream = BATCHED_STAGES[BATCHED_STAGES.index(stage) :]
        outcomes = run.execute(stages=downstream, only=batch_ids, force=True)
        for progress in outcomes:
            if progress.failed:
                still_failing += progress.failed
            print(progress.line(), file=out)

    manifest = build_manifest(
        run.store,
        plan,
        reference_model_version=model.binding.framework_version,
        reference_model_checksum=model.binding.workbook_checksum,
        config_hash=settings.config_hash(),
    )
    (run.store.root / "manifest.json").write_text(
        manifest.model_dump_json(indent=2), encoding="utf-8"
    )
    return 1 if still_failing else 0


def run_merge_results(
    package: SourcePackage,
    args: argparse.Namespace,
    out: TextIO,
    *,
    model: LoadedReferenceModel,
    settings: Settings,
) -> int:
    """Merge every stage's batches into streaming JSON Lines files."""
    root = Path(getattr(args, "work_dir", None) or ".ovg-large")
    run_id = _run_id(package, settings.config_hash(), model.binding.workbook_checksum)
    store = BatchStore(root, run_id)

    plan_path = store.root / _PLAN_FILE
    if not plan_path.is_file():
        print(f"no run found for {run_id} under {root}", file=out)
        return 1
    plan = BatchPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))

    destination = Path(getattr(args, "output", None) or (store.root / "merged"))
    destination.mkdir(parents=True, exist_ok=True)

    wanted = [s.value for s in BATCHED_STAGES]
    if getattr(args, "stage", None):
        wanted = [args.stage]

    index: dict[str, dict[str, object]] = {}
    for stage in wanted:
        target = destination / f"{stage}.jsonl"
        rows, checksum = merge_stage(store, plan, stage, target)
        index[stage] = {
            "rows": rows,
            "checksum": checksum,
            "bytes": target.stat().st_size,
            "path": str(target),
        }
        print(
            f"  {stage:<10} {rows:>8,} rows  {target.stat().st_size / 1_048_576:7.1f} MiB  "
            f"{checksum[:16]}",
            file=out,
        )

    (destination / "merge_index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(f"  index -> {destination / 'merge_index.json'}", file=out)
    return 0
