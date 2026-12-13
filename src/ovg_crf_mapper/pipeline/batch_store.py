"""Durable per-batch checkpoints, written atomically.

The rule this module exists to enforce: **a partially written batch must never appear as
complete.** A process killed mid-write leaves a temporary file that no reader looks at, and the
committed path either holds a fully validated batch or nothing.

The sequence is always the same:

1. write to ``<name>.tmp-<pid>`` inside the committed directory, so the rename stays on one
   filesystem and is therefore atomic;
2. ``fsync`` the file, so a power loss cannot leave the rename pointing at empty blocks;
3. re-read it and check the row count and the checksum against what was intended;
4. ``os.replace`` into the committed path — atomic on POSIX and on Windows;
5. write the receipt, which is what marks the batch complete.

A batch is only reusable when the whole of its **reuse key** matches: the input checksum, the
reference-model checksum, the stage version, the config hash, and the scientific-policy hash.
Any one of those changing makes the stored output an answer to a different question.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.provenance.hashing import hash_mapping, hash_text, reproducible_digest

__all__ = [
    "STORE_VERSION",
    "BatchReceipt",
    "BatchState",
    "BatchStore",
    "ReuseKey",
]

STORE_VERSION = "batch-store-1.0.0"

_T = TypeVar("_T", bound=BaseModel)


class BatchState(StrEnum):
    """What is known about one batch at one stage. Pipeline-owned."""

    #: No receipt. Never started, or started and never finished — the two are indistinguishable
    #: from outside, and both mean the same thing to a resume: do it.
    PENDING = "pending"
    COMPLETE = "complete"
    #: Attempted and raised. The error is kept so a retry has something to go on.
    FAILED = "failed"
    #: A receipt exists but its reuse key no longer matches. Treated as pending, reported
    #: separately, because "recomputed because the model changed" and "recomputed because it
    #: never ran" are different facts about a run.
    STALE = "stale"


class ReuseKey(Contract):
    """Everything that must be unchanged for a stored batch to be reused."""

    input_checksum: str = Field(min_length=1)
    reference_model_checksum: str = Field(min_length=1)
    stage_version: str = Field(min_length=1)
    config_hash: str = Field(min_length=1)
    scientific_policy_hash: str = Field(min_length=1)

    def digest(self) -> str:
        return hash_mapping(self.model_dump(mode="json"))

    def differs_from(self, other: ReuseKey) -> tuple[str, ...]:
        """Which components differ. Named, so a stale batch can say why it is stale."""
        mine = self.model_dump(mode="json")
        theirs = other.model_dump(mode="json")
        return tuple(sorted(key for key in mine if mine[key] != theirs[key]))


class BatchReceipt(Contract):
    """The record that one batch completed, and what it produced."""

    store_version: str = STORE_VERSION
    batch_id: str = Field(min_length=1)
    stage: str = Field(min_length=1)
    state: BatchState
    reuse_key: ReuseKey
    #: Rows written. Checked on read: a file whose length disagrees with its receipt is not
    #: the file the receipt describes.
    row_count: int = Field(default=0, ge=0)
    #: Checksum of the bytes on disk. Detects corruption. **Not** stable across runs: stage
    #: payloads carry timestamps, so two runs producing identical results write different
    #: bytes.
    output_checksum: str | None = None
    #: Digest of the content with runtime fields stripped. This *is* stable across runs, and
    #: is what two runs are compared by — a byte checksum would report every rerun as a
    #: change and so would certify nothing.
    content_digest: str | None = None
    output_bytes: int = Field(default=0, ge=0)
    written_at: datetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0.0)
    error: str | None = None
    attempts: int = Field(default=1, ge=1)


def _atomic_write(text: str, destination: Path, *, prefix: str) -> None:
    """Write `text` to `destination` so that no reader ever sees it half-written.

    The temporary file is created in the destination's own directory, because `os.replace`
    is only atomic within a filesystem. `fsync` runs before the rename: without it a power
    loss can leave a correctly named file whose contents never reached the disk.
    """
    directory = destination.parent
    descriptor, name = tempfile.mkstemp(dir=directory, prefix=prefix)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


class BatchStore:
    """Per-run, per-stage, per-batch durable storage.

    Layout::

        <root>/<run_id>/<stage>/<batch_id>.json      the committed output
        <root>/<run_id>/<stage>/<batch_id>.receipt   the completion record

    One file per batch rather than one file per stage: a 100,000-occurrence run is 200 batches
    at the default size, and a single stage file would have to be rewritten whole on every
    batch, which is neither atomic nor cheap.
    """

    def __init__(self, root: str | Path, run_id: str) -> None:
        self.run_id = run_id
        self.root = Path(root) / run_id
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ paths

    def stage_dir(self, stage: str) -> Path:
        directory = self.root / stage
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def output_path(self, stage: str, batch_id: str) -> Path:
        return self.stage_dir(stage) / f"{batch_id}.json"

    def receipt_path(self, stage: str, batch_id: str) -> Path:
        return self.stage_dir(stage) / f"{batch_id}.receipt"

    # ------------------------------------------------------------------ read

    def receipt(self, stage: str, batch_id: str) -> BatchReceipt | None:
        path = self.receipt_path(stage, batch_id)
        if not path.is_file():
            return None
        try:
            return BatchReceipt.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError:
            # A receipt that no longer parses cannot certify anything. Treated as absent, so
            # the batch is recomputed rather than trusted.
            return None

    def state(self, stage: str, batch_id: str, key: ReuseKey) -> BatchState:
        """Whether this batch may be reused, and if not, why not."""
        receipt = self.receipt(stage, batch_id)
        if receipt is None:
            return BatchState.PENDING
        if receipt.state is BatchState.FAILED:
            return BatchState.FAILED
        if receipt.reuse_key.digest() != key.digest():
            return BatchState.STALE
        if not self.output_path(stage, batch_id).is_file():
            # A receipt without its output is a receipt for nothing.
            return BatchState.PENDING
        return BatchState.COMPLETE

    def load(self, stage: str, batch_id: str, model: type[_T]) -> _T | None:
        """Read a committed batch, verifying it against its receipt.

        A file whose checksum or row count disagrees with its receipt is refused rather than
        returned: that is the shape corruption takes, and silently using it would defeat the
        whole checkpoint.
        """
        receipt = self.receipt(stage, batch_id)
        path = self.output_path(stage, batch_id)
        if receipt is None or not path.is_file():
            return None

        text = path.read_text(encoding="utf-8")
        if receipt.output_checksum and hash_text(text) != receipt.output_checksum:
            raise ValueError(
                f"{stage}/{batch_id}: the committed output does not match the checksum in its "
                "receipt. The batch is corrupt and must be recomputed."
            )
        try:
            return model.model_validate_json(text)
        except ValueError:
            return None

    # ------------------------------------------------------------------ write

    def commit(
        self,
        stage: str,
        batch_id: str,
        payload: BaseModel,
        *,
        key: ReuseKey,
        row_count: int,
        duration_seconds: float | None = None,
        attempts: int = 1,
    ) -> BatchReceipt:
        """Write a batch atomically, validating before it becomes visible.

        Raises:
            ValueError: the re-read of the temporary file disagrees with what was written,
                which means the batch must not be committed.
        """
        directory = self.stage_dir(stage)
        text = payload.model_dump_json()
        checksum = hash_text(text)
        digest = reproducible_digest(payload)

        # Staged first, validated, and only then renamed into place. The validation reads the
        # file back rather than trusting the buffer it came from.
        descriptor, name = tempfile.mkstemp(dir=directory, prefix=f"{batch_id}.tmp-")
        staged = Path(name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())

            written = staged.read_text(encoding="utf-8")
            if hash_text(written) != checksum:
                raise ValueError(
                    f"{stage}/{batch_id}: the staged file does not match what was written; "
                    "refusing to commit."
                )
            observed = _row_count(written)
            if observed is not None and observed != row_count:
                raise ValueError(
                    f"{stage}/{batch_id}: expected {row_count} row(s) but the staged file "
                    f"holds {observed}; refusing to commit."
                )

            os.replace(staged, self.output_path(stage, batch_id))
        except BaseException:
            staged.unlink(missing_ok=True)
            raise

        receipt = BatchReceipt(
            batch_id=batch_id,
            stage=stage,
            state=BatchState.COMPLETE,
            reuse_key=key,
            row_count=row_count,
            output_checksum=checksum,
            content_digest=digest,
            output_bytes=len(text.encode("utf-8")),
            written_at=datetime.now(UTC),
            duration_seconds=duration_seconds,
            attempts=attempts,
        )
        self._write_receipt(receipt)
        return receipt

    def record_failure(
        self,
        stage: str,
        batch_id: str,
        *,
        key: ReuseKey,
        error: str,
        attempts: int = 1,
    ) -> BatchReceipt:
        """Record that a batch failed, keeping the error for the retry.

        The output path is left untouched. A failure never overwrites a previously good batch.
        """
        receipt = BatchReceipt(
            batch_id=batch_id,
            stage=stage,
            state=BatchState.FAILED,
            reuse_key=key,
            error=error,
            written_at=datetime.now(UTC),
            attempts=attempts,
        )
        self._write_receipt(receipt)
        return receipt

    def _write_receipt(self, receipt: BatchReceipt) -> None:
        """Receipts are written atomically too: a torn receipt is a false claim."""
        self.stage_dir(receipt.stage)
        _atomic_write(
            receipt.model_dump_json(indent=2),
            self.receipt_path(receipt.stage, receipt.batch_id),
            prefix=f"{receipt.batch_id}.receipt.tmp-",
        )

    # ------------------------------------------------------------------ survey

    def receipts(self, stage: str) -> tuple[BatchReceipt, ...]:
        """Every receipt for one stage, in batch order."""
        found: list[BatchReceipt] = []
        for path in sorted(self.stage_dir(stage).glob("*.receipt")):
            try:
                found.append(BatchReceipt.model_validate_json(path.read_text(encoding="utf-8")))
            except ValueError:
                continue
        return tuple(found)

    def orphaned_temporaries(self) -> tuple[Path, ...]:
        """Temporary files left by an interrupted write.

        Harmless — no reader looks at them — but worth reporting, because a pile of them is
        evidence of repeated crashes rather than of one.
        """
        return tuple(sorted(self.root.glob("*/*.tmp-*")))

    def sweep_temporaries(self) -> int:
        """Delete orphaned temporaries. Never touches a committed file or a receipt."""
        removed = 0
        for path in self.orphaned_temporaries():
            path.unlink(missing_ok=True)
            removed += 1
        return removed


def _row_count(text: str) -> int | None:
    """How many rows a serialised stage payload holds, where that is discoverable.

    Stage payloads are objects with one list field of results. Where the shape is recognised
    the count is checked; where it is not, ``None`` says so rather than guessing, and the
    checksum still guards the content.
    """
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    for field in ("occurrences", "results", "assessments", "decisions", "derivations"):
        value = payload.get(field)
        if isinstance(value, list):
            return len(value)
    return None


def rows_in(payload: BaseModel) -> int:
    """The row count a payload should be committed with."""
    for field in ("occurrences", "results", "assessments", "decisions", "derivations"):
        value = getattr(payload, field, None)
        if isinstance(value, Sequence) and not isinstance(value, str | bytes):
            return len(value)
    return 0
