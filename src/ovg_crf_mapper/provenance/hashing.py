"""Deterministic hashing for source files, the reference workbook, config, and models.

Every hash in this module must be reproducible across processes, machines, and Python
releases. That rules out :func:`hash`, set iteration order, and any float formatting that
varies by platform.

Stage 11's provenance module must reuse these functions rather than reimplement them; two
hashing schemes would make audit records incomparable.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

__all__ = [
    "ALGORITHM",
    "RUNTIME_FIELDS",
    "canonical_json",
    "hash_bytes",
    "hash_file",
    "hash_mapping",
    "hash_text",
    "reproducible_digest",
    "strip_runtime_fields",
]

#: Field names that legitimately differ between two runs over identical inputs. They are
#: excluded from every reproducibility digest, at any depth. Everything else must be stable.
RUNTIME_FIELDS: frozenset[str] = frozenset(
    {
        "imported_at",
        "normalised_at",
        "assessed_at",
        "classified_at",
        "retrieved_at",
        "derived_at",
        "created_at",
        "registered_at",
        "decided_at",
        "reviewed_at",
        "raised_at",
        "loaded_at",
        "at",
    }
)

#: Named explicitly so a future change is a visible, versioned decision.
ALGORITHM = "sha256"

_CHUNK = 1 << 20


def hash_bytes(payload: bytes) -> str:
    """SHA-256 of raw bytes, lowercase hex."""
    return hashlib.sha256(payload).hexdigest()


def hash_file(path: str | Path) -> str:
    """SHA-256 of a file's exact bytes.

    Read in binary. Source artefacts must hash identically regardless of the platform's
    line-ending conventions; see design decision DL-004 and DL-008.
    """
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def hash_text(text: str) -> str:
    """SHA-256 of text encoded as UTF-8."""
    return hash_bytes(text.encode("utf-8"))


def _canonicalise(value: Any) -> Any:
    """Reduce a value to a deterministic, JSON-representable form.

    Rejects non-finite floats. ``NaN`` is not equal to itself, so a record containing one
    could never be reproducibly verified, and ``json`` would emit invalid JSON for it.
    """
    if value is None or isinstance(value, str | bool | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(
                f"Refusing to hash non-finite float {value!r}: it cannot be reproducibly "
                "compared or serialised as valid JSON."
            )
        return value
    if isinstance(value, Mapping):
        return {str(k): _canonicalise(value[k]) for k in sorted(value, key=str)}
    if isinstance(value, set | frozenset):
        # Sets have no inherent order; sort their canonical forms so the hash is stable.
        return sorted(
            (_canonicalise(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True)
        )
    if isinstance(value, Sequence):
        return [_canonicalise(v) for v in value]
    # Enums, Paths, datetimes, UUIDs and Pydantic models all round-trip through str/JSON.
    if hasattr(value, "model_dump"):
        return _canonicalise(value.model_dump(mode="json"))
    return str(value)


def canonical_json(value: Any) -> str:
    """Serialise ``value`` to canonical JSON: sorted keys, no incidental whitespace."""
    return json.dumps(
        _canonicalise(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def hash_mapping(value: Any) -> str:
    """SHA-256 of a structure's canonical JSON form.

    Key order, set order, and whitespace do not affect the result; values and structure do.
    """
    return hash_text(canonical_json(value))


def strip_runtime_fields(value: object, fields: frozenset[str] = RUNTIME_FIELDS) -> object:
    """Recursively remove runtime-varying fields from a dumped structure.

    Applied at every depth, because a timestamp nested inside a registry entry breaks
    reproducibility just as surely as one at the top level.
    """
    if isinstance(value, dict):
        return {
            key: strip_runtime_fields(item, fields)
            for key, item in value.items()
            if key not in fields
        }
    if isinstance(value, list):
        return [strip_runtime_fields(item, fields) for item in value]
    return value


def reproducible_digest(model: object, fields: frozenset[str] = RUNTIME_FIELDS) -> str:
    """Digest of a Pydantic model with runtime-varying fields removed.

    Two runs over identical inputs must produce the same digest.
    """
    dumped = model.model_dump(mode="json") if hasattr(model, "model_dump") else model
    return hash_mapping(strip_runtime_fields(dumped, fields))
