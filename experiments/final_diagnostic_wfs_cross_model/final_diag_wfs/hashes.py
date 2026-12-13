from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from final_diag_wfs.paths import FROZEN_DIR, MANIFEST


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def verify_frozen_hashes() -> dict[str, str]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    expected: dict[str, str] = dict(manifest["files"])
    checked: dict[str, str] = {}
    mismatches: list[str] = []
    for name, digest in expected.items():
        path = FROZEN_DIR / name
        if not path.is_file():
            mismatches.append(f"{name}: missing")
            continue
        actual = sha256_file(path)
        checked[name] = actual
        if actual != digest:
            mismatches.append(f"{name}: expected {digest} got {actual}")
    if mismatches:
        raise RuntimeError("frozen hash verification failed: " + "; ".join(mismatches))
    return checked
