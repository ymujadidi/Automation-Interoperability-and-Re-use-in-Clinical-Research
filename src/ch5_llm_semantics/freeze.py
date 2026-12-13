"""Freeze, approval, and authorisation gates. Live calls are never authorised automatically."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_llm_semantics import PACKAGE_VERSION
from ch5_llm_semantics.config import DatasetMode, ExperimentConfig, ProviderKind
from ch5_llm_semantics.errors import AuthorisationError, FreezeError
from ovg_crf_mapper.provenance.hashing import hash_file, hash_mapping

__all__ = [
    "FROZEN_MANIFEST_VERSION",
    "REDCAP_IDENTITY_PLACEHOLDER",
    "Approval",
    "current_code_snapshot",
    "evaluate_freeze_prerequisites",
    "load_approval",
    "require_live_authorisation",
    "unresolved_freeze_prerequisites",
    "verify_freeze",
    "write_freeze",
]

FROZEN_MANIFEST_VERSION = "ch5-freeze-1.0.0"
REDCAP_IDENTITY_PLACEHOLDER = "unique_historical_identity_for_ambiguous_redcap_cases"
_ACCEPTED_FIDELITY = frozenset({"compatible", "documented_normalisation"})


class Approval:
    def __init__(self, payload: dict[str, Any], path: Path) -> None:
        self.payload = payload
        self.path = path
        self.identity = str(payload.get("identity") or "")
        self.timestamp = str(payload.get("timestamp") or "")
        self.scope = tuple(payload.get("scope") or ())
        self.live_execution = bool(payload.get("live_execution"))
        self.hosted_openai = bool(payload.get("hosted_openai"))
        self.budget_approved = bool(payload.get("budget_approved"))

    def allows(self, action: str) -> bool:
        return action in self.scope


def load_approval(path: Path) -> Approval:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not payload.get("identity") or not payload.get("timestamp"):
        raise AuthorisationError("approval files must carry a real identity and timestamp")
    if payload.get("manufactured"):
        raise AuthorisationError("manufactured sign-off is refused")
    return Approval(payload, path)


def write_freeze(
    path: Path,
    *,
    config: ExperimentConfig,
    contents: dict[str, Any],
    approval: Approval,
) -> str:
    remaining = unresolved_freeze_prerequisites(config)
    if remaining:
        raise FreezeError("unknown required values remain: " + ", ".join(remaining))
    if not approval.allows("freeze"):
        raise AuthorisationError("approval scope does not include freeze")
    manifest = {
        "manifest_version": FROZEN_MANIFEST_VERSION,
        "experiment_id": config.experiment_id,
        "dataset_mode": config.dataset_mode.value,
        "approved_by": approval.identity,
        "approved_at": approval.timestamp,
        "frozen_at": datetime.now(UTC).isoformat(),
        "contents": contents,
    }
    digest = hash_mapping(manifest)
    manifest["freeze_hash"] = digest
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)
    return digest


def verify_freeze(path: Path, expected: dict[str, Any] | None = None) -> dict[str, Any]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    stored = manifest.get("freeze_hash")
    check = dict(manifest)
    check.pop("freeze_hash", None)
    actual = hash_mapping(check)
    if stored != actual:
        raise FreezeError("frozen manifest hash does not match contents")
    if expected:
        for key, value in expected.items():
            if manifest.get("contents", {}).get(key) != value:
                raise FreezeError(f"frozen contents changed: {key}")
    return manifest


def require_live_authorisation(
    *,
    config: ExperimentConfig,
    approval: Approval,
    execute: bool,
    provider: str,
) -> None:
    if not execute:
        raise AuthorisationError("pass --execute only after freeze and local authorisation")
    if not config.permissions.live_execution or not approval.live_execution:
        raise AuthorisationError("live_execution is not approved")
    if not approval.allows("run"):
        raise AuthorisationError("approval scope does not include run")
    if provider == "openai":
        if not (
            config.permissions.hosted_openai_approved
            and approval.hosted_openai
            and config.permissions.send_research_metadata_to_hosted_model
        ):
            raise AuthorisationError(
                "hosted OpenAI requires explicit approval for provider, endpoint and payloads"
            )
        if not (config.permissions.budget_approved and approval.budget_approved):
            raise AuthorisationError("hosted execution requires an approved budget")
    if provider == "ollama" and not config.permissions.live_execution:
        raise AuthorisationError("Ollama live execution is not approved")


def current_code_snapshot(repo_root: Path) -> dict[str, Any]:
    """Digest of the current ch5_llm_semantics sources. Never substitutes an older Git HEAD."""
    package = repo_root / "src" / "ch5_llm_semantics"
    files = sorted(
        path for path in package.rglob("*.py") if path.is_file() and "__pycache__" not in path.parts
    )
    digest = hashlib.sha256()
    for path in files:
        relative = path.relative_to(repo_root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hash_file(path).encode("ascii"))
        digest.update(b"\0")
    dirty = _git_uncommitted_paths(repo_root)
    return {
        "kind": "ch5_llm_semantics_source_tree",
        "sha256": digest.hexdigest() if files else None,
        "file_n": len(files),
        "package_version": PACKAGE_VERSION,
        "git_head_used": False,
        "working_tree_dirty": bool(dirty),
        "uncommitted_n": len(dirty),
    }


def unresolved_freeze_prerequisites(
    config: ExperimentConfig, *, repo_root: Path | None = None
) -> tuple[str, ...]:
    report = evaluate_freeze_prerequisites(config, repo_root=repo_root)
    return tuple(report["blocked"])


def evaluate_freeze_prerequisites(
    config: ExperimentConfig, *, repo_root: Path | None = None
) -> dict[str, Any]:
    """Resolve freeze blockers from existing artefacts. Does not invent values."""
    root = repo_root or Path.cwd()
    if config.dataset_mode is not DatasetMode.LEGACY_REVIEWED_REANALYSIS:
        blocked = list(config.placeholders)
        if config.reference_version == "UNSET":
            blocked.append("reference_version")
        if config.framework_version == "UNSET":
            blocked.append("framework_version")
        if config.software_version == "UNSET":
            blocked.append("software_version")
        if config.pair_manifest_path is None:
            blocked.append("pair_manifest_path")
        return {"blocked": blocked, "resolved": {}, "mode": config.dataset_mode.value}

    from ch5_llm_semantics.fidelity import FIDELITY_VERSION, load_source_join_map
    from ch5_llm_semantics.providers import REQUIRED_OLLAMA_ID
    from ovg_crf_mapper.semantic_comparison.orchestrator import COMPARISON_VERSION

    work = _resolve_existing(config.work_dir, root)
    resolved: dict[str, Any] = {}
    blocked: list[str] = []

    snapshot = current_code_snapshot(root)
    if snapshot.get("sha256"):
        resolved["exact_code_snapshot"] = snapshot
    else:
        blocked.append("exact_code_snapshot")

    if config.software_version == PACKAGE_VERSION:
        resolved["software_version"] = PACKAGE_VERSION
    else:
        blocked.append("software_version")

    if config.framework_version == COMPARISON_VERSION:
        resolved["framework_version"] = COMPARISON_VERSION
    else:
        blocked.append("framework_version")

    workbook_version = _workbook_framework_version(config, root)
    if workbook_version and config.reference_version == workbook_version:
        resolved["reference_version"] = workbook_version
    elif config.reference_version != "UNSET" and workbook_version is None:
        resolved["reference_version"] = config.reference_version
    else:
        blocked.append("reference_version")

    manifest_path = _pair_manifest_path(config, work, root)
    cases: list[dict[str, Any]] = []
    if manifest_path is not None and manifest_path.is_file():
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        cases = list(payload.get("cases") or [])
        resolved["pair_manifest_path"] = str(manifest_path)
        resolved["prepared_n"] = payload.get("prepared_n", len(cases))
        resolved["prepared_platforms"] = _platform_counts(cases)
    else:
        blocked.append("pair_manifest_path")

    prepared_ids = {str(case.get("analysis_id") or "") for case in cases}
    prepared_ids.discard("")
    oc_ids = {str(case["analysis_id"]) for case in cases if _is_openclinica(case.get("platform"))}
    redcap_cases = [case for case in cases if _is_redcap(case.get("platform"))]

    unresolved_path = work / "unresolved_matches.json"
    unresolved_outside_n = 0
    if unresolved_path.is_file():
        unresolved_payload = json.loads(unresolved_path.read_text(encoding="utf-8"))
        unresolved_outside_n = int(unresolved_payload.get("n") or len(unresolved_payload.get("cases") or ()))
    resolved["unresolved_redcap_outside_cohort_n"] = unresolved_outside_n
    resolved["redcap_identity_marked_resolved"] = False

    if redcap_cases:
        blocked.append(REDCAP_IDENTITY_PLACEHOLDER)
        resolved[REDCAP_IDENTITY_PLACEHOLDER] = {
            "applies": True,
            "redcap_in_prepared_manifest_n": len(redcap_cases),
            "note": "prepared/frozen REDCap cases still lack unique historical identity",
        }
    else:
        resolved[REDCAP_IDENTITY_PLACEHOLDER] = {
            "applies": False,
            "redcap_in_prepared_manifest_n": 0,
            "unresolved_outside_cohort_n": unresolved_outside_n,
            "note": "OpenClinica-only freeze set; outside-cohort REDCap identities remain unresolved",
        }

    join_path = work / "source_join_map.csv"
    if oc_ids and join_path.is_file():
        join_ids = {
            row.get("analysis_id", "")
            for row in load_source_join_map(join_path)
            if row.get("analysis_id")
        }
        missing = sorted(oc_ids - join_ids)
        if missing:
            blocked.append("openclinica_field_join_map_outside_cursor")
        else:
            resolved["openclinica_field_join_map_outside_cursor"] = {
                "path": str(join_path),
                "prepared_openclinica_n": len(oc_ids),
                "joined_prepared_n": len(oc_ids),
            }
    elif oc_ids:
        blocked.append("openclinica_field_join_map_outside_cursor")

    fidelity_path = work / "fidelity_audit.json"
    if fidelity_path.is_file() and prepared_ids:
        fidelity = json.loads(fidelity_path.read_text(encoding="utf-8"))
        version_ok = fidelity.get("fidelity_version") == FIDELITY_VERSION
        prepared_ok = int(fidelity.get("prepared_n") or 0) == len(prepared_ids)
        if version_ok and prepared_ok:
            resolved["reviewer_fidelity_outside_cursor"] = {
                "path": str(fidelity_path),
                "fidelity_version": fidelity.get("fidelity_version"),
                "prepared_n": fidelity.get("prepared_n"),
                "checks_executed_n": fidelity.get("checks_executed_n"),
            }
        else:
            blocked.append("reviewer_fidelity_outside_cursor")
    elif prepared_ids:
        blocked.append("reviewer_fidelity_outside_cursor")

    accepted_n = sum(
        1 for case in cases if str(case.get("input_fidelity_status") or "") in _ACCEPTED_FIDELITY
    )
    bundle_path = work / "inference_bundles.json"
    bundle_ids: set[str] = set()
    if bundle_path.is_file():
        raw_bundles = json.loads(bundle_path.read_text(encoding="utf-8"))
        if isinstance(raw_bundles, list):
            bundle_ids = {
                str(item.get("pair_id") or item.get("analysis_id") or "")
                for item in raw_bundles
                if isinstance(item, dict)
            }
            bundle_ids.discard("")
    if (
        prepared_ids
        and accepted_n == len(prepared_ids)
        and (not bundle_ids or bundle_ids == prepared_ids)
    ):
        resolved["compatible_input_evidence_for_frozen_cohort"] = {
            "prepared_n": len(prepared_ids),
            "accepted_fidelity_n": accepted_n,
            "inference_bundle_n": len(bundle_ids) if bundle_ids else None,
        }
    elif prepared_ids:
        blocked.append("compatible_input_evidence_for_frozen_cohort")

    probe_path = work / "provider_synthetic_inference.json"
    ollama = next((model for model in config.models if model.provider is ProviderKind.OLLAMA), None)
    probe_ok = False
    if probe_path.is_file() and ollama is not None:
        probe = json.loads(probe_path.read_text(encoding="utf-8"))
        probe_ok = bool(
            probe.get("verified")
            and probe.get("chat_called")
            and probe.get("structured_output_valid")
            and probe.get("requested_id") == REQUIRED_OLLAMA_ID
            and ollama.requested_id == REQUIRED_OLLAMA_ID
            and ollama.local
            and ollama.verified
            and probe.get("installed_digest")
        )
        if probe_ok:
            resolved["model_synthetic_verification"] = {
                "path": str(probe_path),
                "requested_id": probe.get("requested_id"),
                "installed_digest": probe.get("installed_digest"),
                "verified": True,
            }
    if not probe_ok:
        blocked.append("model_synthetic_verification")

    approval_ok = (
        ollama is not None
        and ollama.local
        and ollama.verified
        and not config.permissions.hosted_openai_approved
        and not config.permissions.budget_approved
        and not config.permissions.send_research_metadata_to_hosted_model
        and not config.permissions.ollama_remote_endpoint_approved
    )
    if approval_ok:
        resolved["completed_approval_and_budget"] = {
            "local_ollama_authorised": True,
            "hosted_openai": False,
            "budget_approved": False,
            "permissions_live_execution": config.permissions.live_execution,
        }
    else:
        blocked.append("completed_approval_and_budget")

    outcomes_dir = work / "reviewer_outcomes"
    a_path = outcomes_dir / "reviewer_A_outcomes.jsonl"
    b_path = outcomes_dir / "reviewer_B_outcomes.jsonl"
    if prepared_ids and a_path.is_file() and b_path.is_file():
        a_ids = _jsonl_analysis_ids(a_path)
        b_ids = _jsonl_analysis_ids(b_path)
        if prepared_ids <= a_ids and prepared_ids <= b_ids:
            resolved["existing_deriver_executed_on_each_reviewer_stream"] = {
                "reviewer_a_n": len(a_ids),
                "reviewer_b_n": len(b_ids),
                "prepared_covered_n": len(prepared_ids),
            }
        else:
            blocked.append("existing_deriver_executed_on_each_reviewer_stream")
    elif prepared_ids:
        blocked.append("existing_deriver_executed_on_each_reviewer_stream")

    return {
        "blocked": blocked,
        "resolved": resolved,
        "mode": config.dataset_mode.value,
        "code_snapshot": snapshot,
    }


def _pair_manifest_path(config: ExperimentConfig, work: Path, repo_root: Path) -> Path | None:
    if config.pair_manifest_path is not None:
        path = config.pair_manifest_path
        candidates = (
            [path]
            if path.is_absolute()
            else [repo_root / path, Path.cwd() / path, work / path.name]
        )
        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()
        return path
    default = work / "prepared_case_manifest.json"
    return default if default.is_file() else None


def _resolve_existing(path: Path, repo_root: Path) -> Path:
    if path.is_absolute():
        return path
    return (repo_root / path).resolve()


def _workbook_framework_version(config: ExperimentConfig, repo_root: Path) -> str | None:
    if config.reference_model_path is None:
        return None
    workbook = config.reference_model_path
    if not workbook.is_absolute():
        workbook = repo_root / workbook
    if not workbook.is_file():
        return None
    from ch5_llm_semantics.instrument import load_instrument

    return load_instrument(
        workbook, d4q_trigger_state=config.d4q_trigger_state
    ).model.binding.framework_version


def _platform_counts(cases: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for case in cases:
        platform = str(case.get("platform") or "unknown")
        counts[platform] = counts.get(platform, 0) + 1
    return counts


def _is_redcap(platform: object) -> bool:
    text = str(platform or "").casefold().replace(" ", "").replace("_", "")
    return text.startswith("redcap")


def _is_openclinica(platform: object) -> bool:
    text = str(platform or "").casefold().replace(" ", "").replace("_", "")
    return text.startswith("openclinica")


def _jsonl_analysis_ids(path: Path) -> set[str]:
    ids: set[str] = set()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            value = row.get("analysis_id") or row.get("pair_id")
            if value:
                ids.add(str(value))
    return ids


def _git_uncommitted_paths(repo_root: Path) -> tuple[str, ...]:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return ()
    if completed.returncode != 0:
        return ()
    paths: list[str] = []
    for line in completed.stdout.splitlines():
        entry = line[3:].strip() if len(line) > 3 else line.strip()
        if entry:
            paths.append(entry)
    return tuple(paths)
