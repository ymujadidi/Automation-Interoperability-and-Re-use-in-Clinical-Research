from __future__ import annotations

import hashlib
import json
import platform
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

from ovg_crf_mapper.config import Settings
from ovg_crf_mapper.standard import OVGStandard


def prompt_hash(system_prompt: str) -> str:
    return hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()


def library_versions() -> dict[str, str]:
    packages = [
        "ovg-crf-mapper",
        "pydantic",
        "jsonschema",
        "pandas",
        "numpy",
        "sentence-transformers",
        "pyyaml",
    ]
    versions: dict[str, str] = {
        "python": sys.version,
        "platform": platform.platform(),
    }
    for name in packages:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return versions


def build_audit_record(
    *,
    run_id: str,
    settings: Settings,
    standard: OVGStandard,
    system_prompt: str,
    provider_name: str,
    model_id: str,
    dictionary_path: str | None = None,
    field_count: int | None = None,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "standard_version": standard.standard_version,
        "provider": provider_name,
        "model_id": model_id,
        "params": {
            "temperature": settings.temperature,
            "top_k_candidates": settings.top_k_candidates,
            "embedding_model": settings.embedding_model,
            "pii_guard": settings.pii_guard,
            "base_url": settings.base_url,
            "num_ctx": settings.num_ctx,
            "disable_thinking": settings.disable_thinking,
            "concurrency": settings.concurrency,
            "llm_timeout_seconds": settings.llm_timeout_seconds,
            "llm_max_retries": settings.llm_max_retries,
            "two_pass": settings.two_pass,
        },
        "prompt_hash": prompt_hash(system_prompt),
        "libraries": library_versions(),
        "dictionary_path": dictionary_path,
        "field_count": field_count,
    }


def write_audit_json(run_dir: Path, record: dict[str, Any]) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "audit.json"
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return path
