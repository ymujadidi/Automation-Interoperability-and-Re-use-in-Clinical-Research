"""Local read-only Stage A preparation for the authorised primary source allowlist."""

from __future__ import annotations

import csv
import json
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ch5_llm_semantics.config import ExperimentConfig
from ch5_llm_semantics.errors import ExperimentError, UnavailableAdapterError
from ch5_llm_semantics.instrument import load_instrument
from ch5_llm_semantics.source_adapter import import_authorised_result
from ovg_crf_mapper.adapters.base import SourceImportError
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.pipeline.orchestrator import RunStore
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.provenance.hashing import hash_file
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "PREPARE_SOURCES_VERSION",
    "STAGE_A_RUN_ID",
    "extract_authorised_redcap_pack",
    "match_openclinica_packages",
    "match_redcap_cases",
    "prepare_authorised_sources",
]

PREPARE_SOURCES_VERSION = "ch5-prepare-authorised-sources-1.0.0"
STAGE_A_RUN_ID = "stage-a-primary-prep"

_REDCAP_EXTRACT_SUFFIXES = (
    "dictionaries/primary_candidates/",
    "lookup/PRIMARY_CASE_CANDIDATES.csv",
    "lookup/PRIMARY_SINGLE_CANDIDATE_LOCATIONS.csv",
    "lookup/CASE_MATCH_SUMMARY.csv",
    "provenance/STUDY_BLOCK_MANIFEST.csv",
)
_BLOCKED_EXTRACT_MARKERS = (
    "classification_only",
    "Requested_19_Forms_Corpus_Extract",
    "CLASSIFICATION_CASE_CANDIDATES",
)


def extract_authorised_redcap_pack(*, zip_path: Path, destination: Path) -> dict[str, Any]:
    """Extract only primary-candidate dictionaries and their lookup/provenance files."""
    if not zip_path.is_file():
        raise UnavailableAdapterError(
            str(zip_path),
            "redcap pack extract",
            "The authorised REDCap source pack zip was not found.",
        )
    destination.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []
    skipped: list[str] = []
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or name.endswith("/"):
                continue
            if any(marker in name for marker in _BLOCKED_EXTRACT_MARKERS):
                skipped.append(name)
                continue
            if not _is_authorised_pack_member(name):
                continue
            relative = _pack_relative_path(name)
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open("wb") as dest:
                dest.write(src.read())
            extracted.append(relative.replace("\\", "/"))
    return {
        "zip_path": str(zip_path),
        "destination": str(destination),
        "extracted_n": len(extracted),
        "skipped_blocked_n": len(skipped),
    }


def prepare_authorised_sources(config: ExperimentConfig, *, repo_root: Path) -> dict[str, Any]:
    scope = config.source_scope
    if scope is None:
        raise ExperimentError("source_scope is missing from the preparation configuration.")
    if scope.live_model_permissions or config.permissions.live_execution:
        raise ExperimentError("Live model permissions must stay false during source preparation.")
    if scope.classification_sources_included:
        raise ExperimentError("Classification-only sources are outside this primary preparation.")
    if not scope.participant_free_confirmed:
        raise ExperimentError("source_scope.participant_free_confirmed must be true.")

    work_dir = _resolve(config.work_dir, repo_root)
    work_dir.mkdir(parents=True, exist_ok=True)
    extract_report = None
    redcap_dir = _resolve(scope.redcap_primary_directory, repo_root) if scope.redcap_primary_directory else None
    if redcap_dir is not None and not redcap_dir.is_dir() and scope.redcap_source_pack_zip is not None:
        zip_path = _resolve(scope.redcap_source_pack_zip, repo_root)
        pack_root = redcap_dir.parents[1] if redcap_dir.name == "primary_candidates" else redcap_dir
        extract_report = extract_authorised_redcap_pack(zip_path=zip_path, destination=pack_root)

    allowed = tuple(_resolve(path, repo_root) for path in config.authorised_file_allowlist())
    roots = tuple(_resolve(path, repo_root) for path in config.effective_authorised_roots())
    missing = [str(path) for path in allowed if not path.is_file()]
    oc_files = tuple(_resolve(path, repo_root) for path in scope.openclinica_primary_files)
    redcap_files = tuple(
        sorted(path.resolve() for path in redcap_dir.glob("*.csv"))
        if redcap_dir is not None and redcap_dir.is_dir()
        else ()
    )
    allowed = tuple(dict.fromkeys((*oc_files, *redcap_files)))

    instrument = load_instrument(
        _resolve(config.reference_model_path, repo_root) if config.reference_model_path else None,
        d4q_trigger_state=config.d4q_trigger_state,
    )
    store = RunStore(work_dir, STAGE_A_RUN_ID)
    study_names = _study_names_by_block(_lookup_path(redcap_dir, "STUDY_BLOCK_MANIFEST.csv"))
    index: list[dict[str, Any]] = []
    planned = [("openclinica3", path, None) for path in oc_files] + [
        ("redcap", path, path.stem.split("_", 1)[0]) for path in redcap_files
    ]
    progress_path = work_dir / "stage_a_progress.json"
    with use_reference_model(instrument.model):
        for platform, path, source_block_id in planned:
            study_id = study_names.get(source_block_id) if source_block_id else None
            index.append(
                _import_one(
                    platform=platform,
                    path=path,
                    roots=roots,
                    allowed=allowed,
                    model=instrument.model,
                    store=store,
                    study_id=study_id,
                    source_block_id=source_block_id,
                )
            )
            _write_json(
                progress_path,
                {
                    "completed_n": len(index),
                    "planned_n": len(planned),
                    "imported_n": sum(1 for row in index if row["status"] == "imported"),
                    "failed_n": sum(1 for row in index if row["status"] == "import_failed"),
                    "last_status": index[-1]["status"],
                    "last_platform": platform,
                },
            )

    imported = [row for row in index if row["status"] == "imported"]
    redcap_lookup = _lookup_path(redcap_dir, "PRIMARY_CASE_CANDIDATES.csv")
    redcap_matches = match_redcap_cases(
        _load_lookup_rows(redcap_lookup) if redcap_lookup is not None else (),
        index=imported,
    )
    oc_matches = match_openclinica_packages(imported)

    report = {
        "version": PREPARE_SOURCES_VERSION,
        "permission": scope.permission,
        "live_model_permissions": False,
        "classification_sources_included": False,
        "extract": extract_report,
        "authorised_openclinica_files_n": len(oc_files),
        "authorised_redcap_files_n": len(redcap_files),
        "missing_authorised_files_n": len(missing),
        "missing_authorised_files": missing,
        "imported_n": len(imported),
        "import_failed_n": sum(1 for row in index if row["status"] == "import_failed"),
        "openclinica_occurrence_n": sum(
            int(row.get("occurrence_n") or 0)
            for row in imported
            if row.get("platform") == "openclinica3"
        ),
        "redcap_occurrence_n": sum(
            int(row.get("occurrence_n") or 0) for row in imported if row.get("platform") == "redcap"
        ),
        "unique_source_hashes_n": len({row.get("sha256") for row in index if row.get("sha256")}),
        "selected_n": 50,
        "selected_openclinica_n": 25,
        "selected_redcap_n": 25,
        "redcap_matching": redcap_matches["summary"],
        "openclinica_matching": oc_matches["summary"],
        "prepared_wfs_cohort_n": 0,
        "reviewer_fidelity": "not_run_in_cursor",
        "stage_a_run_id": STAGE_A_RUN_ID,
        "stage_a_directory": str(store.directory),
    }
    _write_json(work_dir / "source_scope_record.json", _scope_record(config, roots, allowed))
    _write_json(work_dir / "source_hashes.json", {row["path"]: row.get("sha256") for row in index})
    _write_json(
        work_dir / "stage_a_index.json",
        {
            "packages": [
                {key: value for key, value in row.items() if key != "occurrence_keys"}
                for row in index
            ]
        },
    )
    _write_json(work_dir / "case_match_report.json", {
        "redcap": redcap_matches,
        "openclinica": oc_matches,
        "prepared_wfs_cohort_n": 0,
        "reviewer_fidelity": "not_run_in_cursor",
    })
    _write_json(work_dir / "primary_preparation_report.json", report)
    return report


def match_redcap_cases(
    rows: Sequence[Mapping[str, str]],
    *,
    index: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Join lookup candidates to imported blocks without selecting the first match."""
    by_block: dict[str, Mapping[str, Any]] = {}
    for row in index:
        block_id = row.get("source_block_id")
        if block_id:
            by_block[str(block_id)] = row

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        analysis_id = _cell(row, "analysis_id")
        if analysis_id:
            grouped[analysis_id].append(dict(row))

    cases: list[dict[str, Any]] = []
    for analysis_id, candidates in sorted(grouped.items()):
        blocks = []
        seen: set[str] = set()
        for candidate in candidates:
            block_id = _cell(candidate, "source_block_id", "source_block", "block_id")
            if not block_id or block_id in seen:
                continue
            seen.add(block_id)
            imported = by_block.get(block_id)
            form = _cell(candidate, "source_form", "Form Name", "form_name")
            field = _cell(candidate, "source_field_name", "Variable / Field Name", "field_name")
            present = False
            if imported and imported.get("occurrence_keys"):
                present = any(
                    _same(form, key.get("source_form")) and _same(field, key.get("source_component_id"))
                    for key in imported["occurrence_keys"]
                )
            blocks.append({
                "source_block_id": block_id,
                "imported": imported is not None and imported.get("status") == "imported",
                "field_present": present,
                "historical_identity_verified": False,
            })
        field_hits = [item for item in blocks if item["field_present"]]
        if len(blocks) > 1:
            status = "multiple_candidates"
        elif len(blocks) == 1 and blocks[0]["field_present"]:
            status = "single_candidate_location_present_identity_unverified"
        elif len(blocks) == 1:
            status = "single_candidate_field_missing"
        else:
            status = "no_candidate"
        cases.append({
            "analysis_id": analysis_id,
            "candidate_block_n": len(blocks),
            "field_present_n": len(field_hits),
            "status": status,
            "selected_block_id": None,
            "historical_identity_verified": False,
        })

    summary = {
        "lookup_rows_n": len(rows),
        "analysis_ids_n": len(cases),
        "single_candidate_n": sum(1 for item in cases if item["candidate_block_n"] == 1),
        "multiple_candidate_n": sum(1 for item in cases if item["candidate_block_n"] > 1),
        "uniquely_resolved_n": 0,
        "ambiguous_n": sum(1 for item in cases if item["status"] == "multiple_candidates"),
        "field_missing_n": sum(1 for item in cases if item["status"] == "single_candidate_field_missing"),
        "excluded_n": 0,
        "first_match_used": False,
        "identical_dictionaries_merged": False,
    }
    return {"summary": summary, "cases": cases}


def match_openclinica_packages(index: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    packages = [row for row in index if row.get("platform") == "openclinica3"]
    imported = [row for row in packages if row.get("status") == "imported"]
    summary = {
        "authorised_packages_n": len(packages),
        "imported_packages_n": len(imported),
        "selected_pair_slots_n": 25,
        "uniquely_resolved_n": 0,
        "field_identity": "deferred_to_local_join_map",
        "first_match_used": False,
    }
    return {
        "summary": summary,
        "packages": [
            {
                "path": row["path"],
                "sha256": row.get("sha256"),
                "form_id": row.get("form_id"),
                "occurrence_n": row.get("occurrence_n"),
                "status": row.get("status"),
            }
            for row in packages
        ],
    }


def _import_one(
    *,
    platform: str,
    path: Path,
    roots: tuple[Path, ...],
    allowed: tuple[Path, ...],
    model: LoadedReferenceModel,
    store: RunStore,
    study_id: str | None,
    source_block_id: str | None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "platform": platform,
        "path": str(path),
        "source_block_id": source_block_id,
        "study_id": study_id,
        "status": "missing",
    }
    if not path.is_file():
        row["reason"] = "authorised_file_not_found"
        return row
    digest = hash_file(path)
    cache_key = digest
    persist_path = store.path_for(StageId.IMPORT, cache_key)
    row["sha256"] = digest
    row["persist_path"] = str(persist_path)
    imported: CanonicalImportResult | None = None
    if persist_path.is_file():
        try:
            imported = CanonicalImportResult.model_validate_json(
                persist_path.read_text(encoding="utf-8")
            )
        except (ValueError, OSError):
            imported = None
    if imported is None:
        try:
            notes = None
            if source_block_id:
                notes = (
                    f"source_block_id={source_block_id}; "
                    "extraction_id_is_not_native_project_id=true"
                )
            imported = import_authorised_result(
                platform=platform,
                crf_path=path,
                authorised_roots=roots,
                allowed_files=allowed,
                model=model,
                study_id=study_id,
                import_notes=notes,
            )
            store.save(StageId.IMPORT, cache_key, imported)
        except (UnavailableAdapterError, SourceImportError, ValueError) as error:
            row["status"] = "import_failed"
            row["reason"] = type(error).__name__
            return row
    row["status"] = "imported"
    row["form_id"] = imported.form_id
    row["occurrence_n"] = len(imported.occurrences)
    row["canonical_digest"] = imported.canonical_digest()
    row["occurrence_keys"] = [
        {
            "source_form": occurrence.source_form,
            "source_component_id": occurrence.source_component_id,
        }
        for occurrence in imported.occurrences
    ]
    return row


def _scope_record(
    config: ExperimentConfig,
    roots: tuple[Path, ...],
    allowed: tuple[Path, ...],
) -> dict[str, Any]:
    scope = config.source_scope
    assert scope is not None
    return {
        "permission": scope.permission,
        "approved_by": scope.approved_by,
        "approved_at_utc": scope.approved_at_utc,
        "participant_free_confirmed": scope.participant_free_confirmed,
        "classification_sources_included": scope.classification_sources_included,
        "live_model_permissions": False,
        "permissions_live_execution": config.permissions.live_execution,
        "authorised_source_roots": [str(path) for path in roots],
        "authorised_files_n": len(allowed),
        "openclinica_primary_files": [str(path) for path in scope.openclinica_primary_files],
        "redcap_primary_directory": str(scope.redcap_primary_directory)
        if scope.redcap_primary_directory
        else None,
        "note": scope.note,
    }


def _is_authorised_pack_member(name: str) -> bool:
    normalised = name.replace("\\", "/")
    return any(
        normalised.endswith(suffix) or f"/{suffix}" in normalised or normalised.endswith(suffix.rstrip("/"))
        or f"{suffix}" in normalised
        for suffix in _REDCAP_EXTRACT_SUFFIXES
    )


def _pack_relative_path(name: str) -> str:
    normalised = name.replace("\\", "/")
    for marker in (
        "dictionaries/primary_candidates/",
        "lookup/",
        "provenance/",
    ):
        idx = normalised.find(marker)
        if idx >= 0:
            return normalised[idx:]
    return Path(normalised).name


def _lookup_path(redcap_dir: Path | None, filename: str) -> Path | None:
    if redcap_dir is None:
        return None
    pack_root = redcap_dir.parents[1] if redcap_dir.name == "primary_candidates" else redcap_dir
    for candidate in (
        pack_root / "lookup" / filename,
        pack_root / "provenance" / filename,
        pack_root / filename,
    ):
        if candidate.is_file():
            return candidate
    return None


def _load_lookup_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [{key: (value or "") for key, value in row.items()} for row in csv.DictReader(handle)]


def _study_names_by_block(path: Path | None) -> dict[str, str]:
    if path is None or not path.is_file():
        return {}
    names: dict[str, str] = {}
    for row in _load_lookup_rows(path):
        block_id = _cell(row, "source_block_id", "block_id", "RCB")
        study = _cell(row, "study_name", "Study Name")
        if block_id and study:
            names[block_id] = study
    return names


def _cell(row: Mapping[str, str], *names: str) -> str:
    lowered = {key.casefold(): (value or "").strip() for key, value in row.items() if key}
    for name in names:
        value = lowered.get(name.casefold())
        if value:
            return value
    return ""


def _same(left: str, right: object) -> bool:
    return str(left or "").casefold() == str(right or "").casefold()


def _resolve(path: Path | None, repo_root: Path) -> Path:
    if path is None:
        raise ExperimentError("A required source-scope path is missing.")
    return path if path.is_absolute() else (repo_root / path).resolve()


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
