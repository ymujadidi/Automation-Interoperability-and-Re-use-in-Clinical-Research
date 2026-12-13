"""Benchmark the batched pipeline at 1k, 10k, 50k and 100k occurrences.

Run from the repository root::

    python scripts/benchmark_scale.py --sizes 1000 10000 --out docs/overnight/benchmark.json

**The corpora are performance fixtures, not evaluation data.** They measure throughput and
memory. They say nothing about whether the pipeline is right, and no figure produced here may
appear in an evaluation.

Peak memory is measured with `tracemalloc`, which counts Python allocations. It is *not*
resident set size: interpreter overhead, C extension buffers and allocator fragmentation are
outside it. The number it gives is the pipeline's own working set, which is the one that
scales with corpus size and so the one that matters for "will this fit".
"""

from __future__ import annotations

import argparse
import json
import shutil
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.evaluation.performance_fixture import generate_performance_corpus
from ovg_crf_mapper.pipeline.batch_store import BatchStore
from ovg_crf_mapper.pipeline.batching import plan_batches, verify_context_preserved
from ovg_crf_mapper.pipeline.large_manifest import build_manifest
from ovg_crf_mapper.pipeline.large_run import BATCHED_STAGES, LargeRun
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

WORKBOOK = Path("OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx")
TEMPLATE = Path("instrument.csv")


def _directory_bytes(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def benchmark(size: int, work_root: Path, *, batch_size: int, keep: bool = False) -> dict[str, Any]:
    """One size, measured end to end: cold run, then restart."""
    corpus_dir = work_root / f"corpus_{size}"
    fixture = generate_performance_corpus(TEMPLATE, size, corpus_dir / f"perf_{size}.csv")

    model = load_reference_model(WORKBOOK)
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=Path(fixture.path),
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )
    store_root = work_root / f"store_{size}"
    # `ignore_errors` on Windows: a scanner or indexer can hold a just-written file for a
    # moment, and a benchmark that dies clearing its own scratch directory is worse than one
    # that leaves a stale file behind.
    shutil.rmtree(store_root, ignore_errors=True)

    result: dict[str, Any] = {
        "occurrences": fixture.occurrences,
        "forms": fixture.forms,
        "input_bytes": fixture.bytes_written,
        "batch_size": batch_size,
        "fixture_kind": fixture.kind,
    }

    # Timing and memory are measured in separate passes. `tracemalloc` costs roughly 4x on
    # this workload, so a single instrumented pass would report a throughput four times worse
    # than the software actually achieves.
    model_loaded = model
    with use_reference_model(model_loaded):
        # --- pass 1: memory. Decomposed, because the two parts scale differently.
        tracemalloc.start()
        imported = import_source_package(package, model=model)
        _, import_peak = tracemalloc.get_traced_memory()
        result["import_peak_mib"] = round(import_peak / 1_048_576, 1)
        tracemalloc.stop()

        plan = plan_batches(imported.occurrences, batch_size=batch_size)
        result["batches"] = len(plan.batches)
        result["form_aligned"] = plan.form_aligned
        result["split_forms"] = len(plan.split_forms)
        result["context_offenders"] = len(verify_context_preserved(imported.occurrences, plan))

        store = BatchStore(store_root, f"BENCH-{size}")
        run = LargeRun(imported, plan, model=model, store=store, settings=Settings())

        # One batch through every stage, instrumented. This is the part that must **not**
        # grow with the corpus: if it does, the batching is not doing its job.
        tracemalloc.start()
        for stage in BATCHED_STAGES:
            run.run_batch(stage, plan.batches[0], force=True)
        _, batch_peak = tracemalloc.get_traced_memory()
        result["batch_peak_mib"] = round(batch_peak / 1_048_576, 1)
        tracemalloc.stop()

        # --- pass 2: timing, uninstrumented.
        import_started = datetime.now(UTC)
        imported = import_source_package(package, model=model)
        result["import_seconds"] = round((datetime.now(UTC) - import_started).total_seconds(), 2)
        run = LargeRun(imported, plan, model=model, store=store, settings=Settings())

        cold_started = datetime.now(UTC)
        progress = run.execute(force=True)
        cold = (datetime.now(UTC) - cold_started).total_seconds()

        result["wall_clock_seconds"] = round(cold, 2)
        result["occurrences_per_second"] = round(size / cold, 1) if cold else None
        result["failed_batches"] = sum(s.failed for s in progress)
        result["retried_batches"] = 0
        result["stages"] = {
            s.stage: {
                "seconds": round(s.duration_seconds, 2),
                "rows": s.rows,
                "mib": round(s.output_bytes / 1_048_576, 1),
            }
            for s in progress
        }

        # --- restart: the whole point of the checkpoint.
        restart_started = datetime.now(UTC)
        resumed = LargeRun(imported, plan, model=model, store=store, settings=Settings())
        again = resumed.execute()
        result["restart_seconds"] = round((datetime.now(UTC) - restart_started).total_seconds(), 2)
        rates = [s.cache_hit_rate for s in again if s.cache_hit_rate is not None]
        result["cache_hit_rate"] = round(sum(rates) / len(rates), 4) if rates else None

        manifest = build_manifest(
            store,
            plan,
            reference_model_version=model.binding.framework_version,
            reference_model_checksum=model.binding.workbook_checksum,
            config_hash=Settings().config_hash(),
        )
        result["manifest_complete"] = manifest.complete

    result["output_bytes"] = _directory_bytes(store_root)
    result["output_mib"] = round(result["output_bytes"] / 1_048_576, 1)

    if not keep:
        shutil.rmtree(store_root, ignore_errors=True)
        shutil.rmtree(corpus_dir, ignore_errors=True)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 50000, 100000])
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--work-dir", type=Path, default=Path(".benchmark"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--keep", action="store_true", help="Keep corpora and stores.")
    args = parser.parse_args()

    args.work_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for size in args.sizes:
        print(f"\n=== {size:,} occurrences (batch {args.batch_size}) ===", flush=True)
        row = benchmark(size, args.work_dir, batch_size=args.batch_size, keep=args.keep)
        results.append(row)
        print(
            f"  {row['wall_clock_seconds']}s  {row['occurrences_per_second']} occ/s  "
            f"import-peak {row['import_peak_mib']} MiB  batch-peak {row['batch_peak_mib']} MiB  "
            f"output {row['output_mib']} MiB  restart {row['restart_seconds']}s  "
            f"cache {row['cache_hit_rate']}",
            flush=True,
        )

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(
                {
                    "generated_at": datetime.now(UTC).isoformat(),
                    "note": (
                        "Performance fixtures, not evaluation data. Memory is tracemalloc "
                        "Python allocations, not resident set size, and is measured in a "
                        "separate pass from the timing because tracemalloc costs about 4x. "
                        "import_peak scales with the corpus; batch_peak should not."
                    ),
                    "results": results,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\nwritten to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
