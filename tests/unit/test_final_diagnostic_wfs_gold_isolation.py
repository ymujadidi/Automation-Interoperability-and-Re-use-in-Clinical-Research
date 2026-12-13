from __future__ import annotations

import json
import sys
from pathlib import Path

EXPERIMENT_DIR = Path(__file__).resolve().parents[2] / "experiments" / "final_diagnostic_wfs_cross_model"
sys.path.insert(0, str(EXPERIMENT_DIR))

from final_diag_wfs.assemble import (  # noqa: E402
    classification_system,
    classification_user,
    load_inference_assets,
    messages,
    semantic_system,
    semantic_user,
)
from final_diag_wfs.gold_guard import GOLD_PATH_FRAGMENTS, GOLD_TOKENS, find_gold_contamination  # noqa: E402
from final_diag_wfs.hashes import verify_frozen_hashes  # noqa: E402
from final_diag_wfs.paths import FROZEN_DIR, INFERENCE_FILES  # noqa: E402

INFERENCE_MODULES = (
    EXPERIMENT_DIR / "final_diag_wfs" / "assemble.py",
    EXPERIMENT_DIR / "final_diag_wfs" / "llm.py",
)


def test_frozen_hashes_match_manifest() -> None:
    verify_frozen_hashes()


def test_assembled_model_input_contains_no_gold() -> None:
    assets = load_inference_assets()
    clf_sys = classification_system(assets)
    sem_sys = semantic_system(assets)
    assembled: list[str] = [clf_sys, sem_sys]
    for row in assets["classification_rows"].values():
        for arm in ("W", "F", "S"):
            user = classification_user(row, arm)
            assembled.append(user)
            packed = messages(clf_sys, user)
            assembled.append(json.dumps(packed))
    for row in assets["semantic_rows"].values():
        for arm in ("W", "F", "S"):
            user = semantic_user(row, arm)
            assembled.append(user)
            packed = messages(sem_sys, user)
            assembled.append(json.dumps(packed))
    blob = "\n".join(assembled)
    hits = find_gold_contamination(blob)
    assert hits == []
    folded = blob.casefold()
    for token in GOLD_TOKENS:
        assert token not in folded
    for fragment in GOLD_PATH_FRAGMENTS:
        assert fragment not in folded


def test_inference_assets_are_allowlisted() -> None:
    for name in INFERENCE_FILES:
        assert (FROZEN_DIR / name).is_file()
    assets = load_inference_assets()
    assert "classification_gold" not in json.dumps(assets)


def test_inference_modules_do_not_read_gold_files() -> None:
    for path in INFERENCE_MODULES:
        text = path.read_text(encoding="utf-8")
        assert "classification_gold_frozen" not in text
        assert "semantic_gold_frozen" not in text
        assert "load_gold" not in text
