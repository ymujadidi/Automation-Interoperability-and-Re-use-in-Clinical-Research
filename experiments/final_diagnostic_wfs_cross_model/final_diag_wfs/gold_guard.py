"""Reject gold contamination in inference assets and assembled model input."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

GOLD_TOKENS = (
    "gold_role",
    "gold_domain",
    "gold_intent",
    "gold_relation",
    "gold_direction",
)
GOLD_PATH_FRAGMENTS = (
    "final_diagnostic_classification_gold_frozen.csv",
    "final_diagnostic_semantic_gold_frozen.csv",
    "final_diagnostic_classification_gold_frozen.xlsx",
    "final_diagnostic_semantic_gold_frozen.xlsx",
)


class GoldContaminationError(RuntimeError):
    pass


def _blob(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "\n".join(_blob(item) for item in value)
    if isinstance(value, dict):
        return "\n".join(f"{key}\n{_blob(child)}" for key, child in value.items())
    return str(value)


def find_gold_contamination(value: Any) -> list[str]:
    text = _blob(value).casefold().replace("\\", "/")
    hits: list[str] = []
    for token in GOLD_TOKENS:
        if token in text:
            hits.append(token)
    for fragment in GOLD_PATH_FRAGMENTS:
        if fragment in text:
            hits.append(fragment)
    return hits


def assert_no_gold(value: Any, *, where: str) -> None:
    hits = find_gold_contamination(value)
    if hits:
        raise GoldContaminationError(f"{where} contains gold material: {hits}")


def assert_allowed_inference_files(paths: Iterable[Path], allowed: Iterable[str]) -> None:
    allowed_names = {name.casefold() for name in allowed}
    for path in paths:
        name = path.name.casefold()
        if name not in allowed_names:
            raise GoldContaminationError(f"inference must not load {path.name}")
        assert_no_gold(path.name, where=f"inference filename {path.name}")
