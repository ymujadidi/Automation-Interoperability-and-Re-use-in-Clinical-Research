"""Run manifests: what was asked for, and what happened.

Two shapes live here.

:class:`RunRequest` is the *input* manifest — the YAML a user hands to ``ovg-crf run``. It
names the source packages, the workbook, and the run options.

:class:`RunManifest` is the *output* record — one machine-readable file per run, naming every
stage that ran, its cache key, its result digest, and whether it was computed or reused. It is
what makes a run reproducible by inspection rather than by assertion.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, field_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.pipeline.stages import StageId

__all__ = [
    "MANIFEST_VERSION",
    "RunManifest",
    "RunRequest",
    "StageOutcome",
    "StageRecord",
    "load_run_request",
]

#: Bumped when the manifest shape changes in a way a reader must know about.
MANIFEST_VERSION = "run-manifest-1.0.0"

#: The documented YAML spells some fields differently from the contract. The example manifest
#: in ``config/source_package.example.yaml`` predates the contract, and the documented names
#: are the ones users have. Both spellings are accepted; neither is guessed at.
_PACKAGE_ALIASES = {
    "crf_file": "primary_crf_file",
    "rule_files": "optional_rule_files",
    "notes": "import_notes",
}


class StageOutcome(StrEnum):
    """What happened to one stage in one run."""

    COMPUTED = "computed"
    REUSED = "reused"
    SKIPPED = "skipped"
    FAILED = "failed"


class StageRecord(Contract):
    """One stage's entry in the run manifest."""

    stage_id: StageId
    outcome: StageOutcome
    stage_version: str
    cache_key: str = Field(min_length=1)
    result_digest: str | None = Field(
        default=None, description="Reproducible digest of the stage result; None when it failed."
    )
    result_path: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = Field(
        default=None, description="The failure, preserved rather than reduced to a status."
    )
    notes: tuple[str, ...] = ()


class RunRequest(Contract):
    """The input manifest for one run."""

    run_id: str | None = Field(
        default=None,
        description="Omit to derive a deterministic id from the packages and configuration.",
    )
    workbook: Path | None = Field(
        default=None, description="Overrides the configured reference workbook."
    )
    packages: tuple[SourcePackage, ...] = Field(min_length=1)
    top_k: int = Field(default=5, ge=1)
    settings_file: Path | None = None
    stop_after: StageId | None = Field(
        default=None, description="Run the sequence up to and including this stage."
    )
    resume: bool = Field(
        default=True,
        description="Reuse cached stage results whose inputs, config, and model are unchanged.",
    )

    @field_validator("packages", mode="before")
    @classmethod
    def _accept_documented_field_names(cls, value: Any) -> Any:
        """Map the documented YAML spellings onto the contract's field names."""
        if not isinstance(value, list):
            return value
        mapped: list[Any] = []
        for entry in value:
            if not isinstance(entry, dict):
                mapped.append(entry)
                continue
            renamed = dict(entry)
            for documented, field in _PACKAGE_ALIASES.items():
                if documented in renamed:
                    if field in renamed:
                        raise ValueError(
                            f"package names both {documented!r} and {field!r}; they are the "
                            "same field and the intended value is ambiguous."
                        )
                    renamed[field] = renamed.pop(documented)
            mapped.append(renamed)
        return mapped


class RunManifest(Contract):
    """The machine-readable record of one run."""

    manifest_version: str = MANIFEST_VERSION
    run_id: str = Field(min_length=1)
    started_at: datetime
    finished_at: datetime | None = None

    reference_model_version: str | None = None
    reference_model_checksum: str | None = None
    config_hash: str = Field(min_length=1)
    code_version: str | None = None

    source_packages: tuple[SourcePackage, ...] = ()
    source_file_checksums: dict[str, str] = Field(default_factory=dict)

    stages: tuple[StageRecord, ...] = ()
    assertion_count: int = 0
    review_queue_size: int = 0
    findings: tuple[str, ...] = ()

    def record_for(self, stage_id: StageId) -> StageRecord | None:
        """The record for one stage, if it has one."""
        return next((record for record in self.stages if record.stage_id is stage_id), None)

    def summary_lines(self) -> tuple[str, ...]:
        """A concise human summary, one line per stage plus totals."""
        lines = [f"run {self.run_id}"]
        for record in self.stages:
            detail = record.error or (record.result_digest[:12] if record.result_digest else "-")
            lines.append(f"  {record.stage_id.value:<10} {record.outcome.value:<8} {detail}")
        lines.append(f"  assertions: {self.assertion_count}")
        lines.append(f"  review queue: {self.review_queue_size}")
        return tuple(lines)


def load_run_request(path: str | Path) -> RunRequest:
    """Read a run manifest from YAML.

    A single-package manifest may be written flat, matching
    ``config/source_package.example.yaml``, rather than wrapped in a ``packages`` list.
    """
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: a run manifest must be a YAML mapping.")
    if "packages" not in raw:
        # A flat, single-package manifest. The run-level keys are lifted out first so the
        # remainder can be read as one package.
        run_keys = {"run_id", "workbook", "top_k", "settings_file", "stop_after", "resume"}
        package = {key: value for key, value in raw.items() if key not in run_keys}
        run = {key: value for key, value in raw.items() if key in run_keys}
        return RunRequest(packages=[package], **run)
    return RunRequest(**raw)
