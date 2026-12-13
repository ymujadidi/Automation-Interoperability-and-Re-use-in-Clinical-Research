"""The run manifest for a large run, and streaming merge of its batch outputs.

Two jobs that share a constraint: neither may hold the corpus in memory.

The manifest records counts and checksums for every stage and every batch, so a completed run
can be audited without re-reading its outputs — and so a reader can tell, batch by batch, what
was computed, what was reused, and what failed.

`merge_results` streams. A 100,000-occurrence run's assertions are hundreds of megabytes; the
merge reads one batch, writes its rows, and drops it. The output is JSON Lines rather than a
JSON array for the same reason: a consumer can stream it back.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.pipeline.batch_store import BatchState, BatchStore
from ovg_crf_mapper.pipeline.batching import BatchPlan
from ovg_crf_mapper.pipeline.large_run import BATCHED_STAGES
from ovg_crf_mapper.provenance.hashing import hash_text
from ovg_crf_mapper.provenance.scientific_policy import scientific_policy_versions

__all__ = [
    "LARGE_MANIFEST_VERSION",
    "LargeRunManifest",
    "StageManifest",
    "build_manifest",
    "merge_stage",
]

LARGE_MANIFEST_VERSION = "large-run-manifest-1.0.0"


class StageManifest(Contract):
    """One stage's counts and checksums, batch by batch."""

    stage: str = Field(min_length=1)
    stage_version: str = Field(min_length=1)
    batches_total: int = 0
    batches_complete: int = 0
    batches_failed: int = 0
    rows: int = 0
    output_bytes: int = 0
    duration_seconds: float = 0.0
    #: batch id -> checksum of the bytes on disk. Detects corruption of a stored batch.
    batch_checksums: dict[str, str] = Field(default_factory=dict)
    #: batch id -> content digest with runtime fields stripped. This is what two runs are
    #: compared by: a byte checksum changes on every rerun because payloads carry timestamps.
    batch_content_digests: dict[str, str] = Field(default_factory=dict)
    #: batch id -> error, for the ones that did not complete.
    batch_errors: dict[str, str] = Field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.batches_complete == self.batches_total and not self.batches_failed


class LargeRunManifest(Contract):
    """Everything needed to audit a large run without re-reading its outputs."""

    manifest_version: str = LARGE_MANIFEST_VERSION
    run_id: str = Field(min_length=1)
    generated_at: datetime

    reference_model_version: str | None = None
    reference_model_checksum: str | None = None
    config_hash: str | None = None
    #: Recorded in full, not only as a hash: a reader comparing two runs needs to see *which*
    #: reading differed, and a hash cannot tell them that.
    scientific_policy: dict[str, str] = Field(default_factory=dict)
    code_version: str | None = None

    batch_size: int = 0
    batches_total: int = 0
    total_occurrences: int = 0
    form_aligned: bool = True
    split_forms: dict[str, int] = Field(default_factory=dict)

    stages: tuple[StageManifest, ...] = ()

    @property
    def complete(self) -> bool:
        return all(stage.complete for stage in self.stages)

    @property
    def failed_batches(self) -> int:
        return sum(stage.batches_failed for stage in self.stages)

    def lines(self) -> tuple[str, ...]:
        out = [
            f"run {self.run_id}",
            f"  reference model : {self.reference_model_version} "
            f"({(self.reference_model_checksum or '')[:16]})",
            f"  config          : {(self.config_hash or '')[:16]}",
            f"  policy set      : {self.scientific_policy.get('set_version', '?')}",
            f"  corpus          : {self.total_occurrences:,} occurrence(s) in "
            f"{self.batches_total} batch(es) of {self.batch_size}",
            f"  form aligned    : {self.form_aligned}",
        ]
        for stage in self.stages:
            marker = "ok " if stage.complete else "!! "
            out.append(
                f"  {marker}{stage.stage:<10} {stage.batches_complete:>4}/"
                f"{stage.batches_total:<4} {stage.rows:>8,} rows  "
                f"{stage.output_bytes / 1_048_576:7.1f} MiB  {stage.duration_seconds:8.2f}s"
                + (f"  {stage.batches_failed} FAILED" if stage.batches_failed else "")
            )
        return tuple(out)


def build_manifest(
    store: BatchStore,
    plan: BatchPlan,
    *,
    reference_model_version: str | None = None,
    reference_model_checksum: str | None = None,
    config_hash: str | None = None,
    code_version: str | None = None,
    stage_versions: dict[str, str] | None = None,
) -> LargeRunManifest:
    """Assemble the manifest from what is on disk.

    Reads receipts, never outputs: a manifest that had to load every batch would cost as much
    as the run it describes.
    """
    stages: list[StageManifest] = []
    for stage in BATCHED_STAGES:
        receipts = store.receipts(stage.value)
        complete = [r for r in receipts if r.state is BatchState.COMPLETE]
        failed = [r for r in receipts if r.state is BatchState.FAILED]
        stages.append(
            StageManifest(
                stage=stage.value,
                stage_version=(stage_versions or {}).get(stage.value)
                or (complete[0].reuse_key.stage_version if complete else "unknown"),
                batches_total=len(plan.batches),
                batches_complete=len(complete),
                batches_failed=len(failed),
                rows=sum(r.row_count for r in complete),
                output_bytes=sum(r.output_bytes for r in complete),
                duration_seconds=sum(r.duration_seconds or 0.0 for r in complete),
                batch_checksums={
                    r.batch_id: r.output_checksum for r in complete if r.output_checksum
                },
                batch_content_digests={
                    r.batch_id: r.content_digest for r in complete if r.content_digest
                },
                batch_errors={r.batch_id: r.error or "" for r in failed},
            )
        )

    return LargeRunManifest(
        run_id=store.run_id,
        generated_at=datetime.now(UTC),
        reference_model_version=reference_model_version,
        reference_model_checksum=reference_model_checksum,
        config_hash=config_hash,
        scientific_policy=scientific_policy_versions(),
        code_version=code_version,
        batch_size=plan.batch_size,
        batches_total=len(plan.batches),
        total_occurrences=plan.total_occurrences,
        form_aligned=plan.form_aligned,
        split_forms=dict(plan.split_forms),
        stages=tuple(stages),
    )


#: Which field of each stage's payload holds the rows worth merging.
_ROW_FIELD: dict[str, str] = {
    "normalise": "occurrences",
    "type": "assessments",
    "classify": "results",
    "retrieve": "results",
    "coverage": "decisions",
    "assess": "assessments",
    "derive": "derivations",
    "transform": "decisions",
}


def _iter_rows(store: BatchStore, stage: str, plan: BatchPlan) -> Iterator[dict[str, object]]:
    """Yield every committed row of one stage, one batch at a time.

    Reads the committed JSON directly rather than validating into a contract. Validation would
    double the memory and the time for a merge whose only job is to concatenate; the batch was
    already validated when it was committed, and its checksum is checked here.
    """
    field = _ROW_FIELD.get(stage)
    if field is None:
        return

    for batch in plan.batches:
        path = store.output_path(stage, batch.batch_id)
        receipt = store.receipt(stage, batch.batch_id)
        if not path.is_file() or receipt is None or receipt.state is not BatchState.COMPLETE:
            continue
        text = path.read_text(encoding="utf-8")
        if receipt.output_checksum and hash_text(text) != receipt.output_checksum:
            raise ValueError(
                f"{stage}/{batch.batch_id}: checksum mismatch during merge; the batch is "
                "corrupt and the merged output would be wrong."
            )
        payload = json.loads(text)
        rows = payload.get(field) or []
        for row in rows:
            if isinstance(row, dict):
                row["batch_id"] = batch.batch_id
                yield row
        del payload, text


def merge_stage(
    store: BatchStore,
    plan: BatchPlan,
    stage: str,
    destination: str | Path,
) -> tuple[int, str]:
    """Merge one stage's batches into a JSON Lines file, streaming.

    Returns the row count and the checksum of the merged file. JSON Lines rather than a JSON
    array so a consumer can stream it back: a 100,000-occurrence stage does not fit comfortably
    in a parser's memory either.
    """
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)

    written = 0
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        for row in _iter_rows(store, stage, plan):
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")
            written += 1

    # Hashed by streaming too: reading the merged file back whole would undo the point.
    from ovg_crf_mapper.provenance.hashing import hash_file

    return written, hash_file(target)
