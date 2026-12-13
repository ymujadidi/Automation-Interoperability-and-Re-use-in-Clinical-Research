"""Stage A persist/load boundary. Uses CanonicalImportResult.model_validate_json."""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from typing import Any

from ch5_llm_semantics.errors import UnavailableAdapterError
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.validation import ReferenceModelNotLoadedError

__all__ = [
    "PERSIST_LOAD_VERSION",
    "PersistLoadStatus",
    "diagnose_persisted_import",
    "load_indexed_stage_a_packages",
    "load_persisted_import",
    "write_persist_diagnostics",
]

PERSIST_LOAD_VERSION = "ch5-stage-a-persist-load-1.0.0"


class PersistLoadStatus(StrEnum):
    ON_DISK = "on_disk"
    MISSING_INDEXED_PATH = "missing_indexed_path"
    INCORRECT_RELATIVE_PATH_RESOLUTION = "incorrect_relative_path_resolution"
    INACCESSIBLE_OR_EMPTY = "inaccessible_or_empty"
    INVALID_JSON = "invalid_json"
    WRONG_JSON_ENVELOPE_OR_SCHEMA = "wrong_json_envelope_or_schema"
    REFERENCE_MODEL_NOT_BOUND = "reference_model_not_bound"
    CANONICAL_IMPORT_RESULT_VALIDATION_FAILURE = "canonical_import_result_validation_failure"


_RESULT_KEYS = frozenset(
    {"package", "occurrences", "adapter_version", "source_platform", "form_id"}
)


def load_persisted_import(path: Path) -> CanonicalImportResult:
    """Load a Stage A result written by RunStore.save / model_dump_json.

    The reference model must already be bound with ``use_reference_model``.
    """
    if not path.is_file():
        raise UnavailableAdapterError(
            str(path),
            "persisted Stage A load",
            "No CanonicalImportResult was persisted. Re-run the existing importer on authorised native files.",
        )
    return CanonicalImportResult.model_validate_json(path.read_text(encoding="utf-8"))


def diagnose_persisted_import(
    persist_path: str | None,
    *,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Classify one indexed persist path. Never returns source or reviewer text."""
    record: dict[str, Any] = {
        "indexed_persist_path": persist_path,
        "resolved_path": None,
        "status": PersistLoadStatus.MISSING_INDEXED_PATH.value,
        "exception_type": None,
        "exception_detail": None,
        "file_bytes": None,
    }
    if not persist_path:
        return record
    raw = Path(persist_path)
    resolved = raw
    if not resolved.is_file() and not raw.is_absolute() and work_dir is not None:
        candidate = (work_dir / raw).resolve()
        if candidate.is_file():
            record["status"] = PersistLoadStatus.INCORRECT_RELATIVE_PATH_RESOLUTION.value
            record["resolved_path"] = str(candidate)
            record["exception_detail"] = (
                "indexed persist_path is relative; the file exists only after resolving "
                "against the preparation work directory"
            )
            resolved = candidate
        else:
            record["resolved_path"] = str(raw)
            record["status"] = PersistLoadStatus.INACCESSIBLE_OR_EMPTY.value
            record["exception_detail"] = "indexed persist_path is not an existing file"
            return record
    elif not resolved.is_file():
        record["resolved_path"] = str(raw)
        record["status"] = PersistLoadStatus.INACCESSIBLE_OR_EMPTY.value
        record["exception_detail"] = "indexed persist_path is not an existing file"
        return record
    else:
        record["resolved_path"] = str(resolved.resolve())

    try:
        size = resolved.stat().st_size
    except OSError as error:
        record["status"] = PersistLoadStatus.INACCESSIBLE_OR_EMPTY.value
        record["exception_type"] = type(error).__name__
        record["exception_detail"] = "file exists in the index but could not be stat'd"
        return record
    record["file_bytes"] = size
    if size == 0:
        record["status"] = PersistLoadStatus.INACCESSIBLE_OR_EMPTY.value
        record["exception_detail"] = "persisted file is empty"
        return record

    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        record["status"] = PersistLoadStatus.INVALID_JSON.value
        record["exception_type"] = type(error).__name__
        record["exception_detail"] = f"JSON decode failed at line {error.lineno}"
        return record
    except OSError as error:
        record["status"] = PersistLoadStatus.INACCESSIBLE_OR_EMPTY.value
        record["exception_type"] = type(error).__name__
        record["exception_detail"] = "file could not be read"
        return record

    if not isinstance(payload, dict) or not _RESULT_KEYS.issubset(payload):
        record["status"] = PersistLoadStatus.WRONG_JSON_ENVELOPE_OR_SCHEMA.value
        record["exception_detail"] = "JSON is not a CanonicalImportResult envelope"
        return record

    record["status"] = PersistLoadStatus.ON_DISK.value
    return record


def load_indexed_stage_a_packages(
    packages: list[dict[str, Any]],
    *,
    work_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Load each indexed persist file. Bind the reference model before calling."""
    loaded: list[dict[str, Any]] = []
    for row in packages:
        item = dict(row)
        diagnosis = diagnose_persisted_import(row.get("persist_path"), work_dir=work_dir)
        item["imported"] = None
        resolved = diagnosis.get("resolved_path")
        if diagnosis["status"] == PersistLoadStatus.ON_DISK.value and resolved:
            try:
                imported = load_persisted_import(Path(resolved))
            except ReferenceModelNotLoadedError:
                diagnosis["status"] = PersistLoadStatus.REFERENCE_MODEL_NOT_BOUND.value
                diagnosis["exception_type"] = "ReferenceModelNotLoadedError"
                diagnosis["exception_detail"] = (
                    "CanonicalImportResult.model_validate_json requires use_reference_model"
                )
            except Exception as error:
                diagnosis["status"] = (
                    PersistLoadStatus.CANONICAL_IMPORT_RESULT_VALIDATION_FAILURE.value
                )
                diagnosis["exception_type"] = type(error).__name__
                diagnosis["exception_detail"] = "validation failed; input values omitted"
            else:
                item["imported"] = imported
                item["persist_path"] = resolved
                item["representation_version"] = (
                    f"{imported.adapter_version}:{imported.canonical_digest()}"
                )
        item["persist_status"] = diagnosis["status"]
        item["persist_diagnosis"] = diagnosis
        loaded.append(item)
    return loaded


def write_persist_diagnostics(path: Path, packages: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    for item in packages:
        diagnosis = dict(item.get("persist_diagnosis") or {})
        status = str(item.get("persist_status") or PersistLoadStatus.MISSING_INDEXED_PATH.value)
        counts[status] = counts.get(status, 0) + 1
        rows.append(
            {
                "platform": item.get("platform"),
                "source_block_id": item.get("source_block_id"),
                "sha256": item.get("sha256"),
                "status": item.get("status"),
                **diagnosis,
            }
        )
    payload = {
        "version": PERSIST_LOAD_VERSION,
        "packages_n": len(packages),
        "readable_n": counts.get(PersistLoadStatus.ON_DISK.value, 0),
        "counts": counts,
        "packages": rows,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload
