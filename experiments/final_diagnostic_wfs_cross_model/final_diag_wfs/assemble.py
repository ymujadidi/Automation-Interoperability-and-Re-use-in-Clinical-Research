"""Assemble W/F/S model inputs from frozen files. Never loads gold."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from final_diag_wfs import ARMS, CLASSIFICATION_IDS, SEMANTIC_IDS
from final_diag_wfs.gold_guard import assert_allowed_inference_files, assert_no_gold
from final_diag_wfs.hashes import sha256_text
from final_diag_wfs.paths import FROZEN_DIR, INFERENCE_FILES


def _read(name: str) -> str:
    path = FROZEN_DIR / name
    assert_allowed_inference_files([path], INFERENCE_FILES)
    text = path.read_text(encoding="utf-8")
    assert_no_gold(text, where=name)
    return text


def load_inference_assets() -> dict[str, Any]:
    files = {name: FROZEN_DIR / name for name in INFERENCE_FILES}
    assert_allowed_inference_files(files.values(), INFERENCE_FILES)
    classification_prompt = _read("final_diagnostic_classification_prompt.txt").strip()
    semantic_prompt = _read("final_diagnostic_semantic_prompt.txt").strip()
    classification_schema = json.loads(_read("final_diagnostic_classification_schema.json"))
    semantic_schema = json.loads(_read("final_diagnostic_semantic_schema.json"))
    vocab = json.loads(_read("final_diagnostic_vocabularies_frozen.json"))
    clf_rows = [
        json.loads(line)
        for line in _read("final_diagnostic_wfs_classification_inputs.jsonl").splitlines()
        if line.strip()
    ]
    sem_rows = [
        json.loads(line)
        for line in _read("final_diagnostic_wfs_semantic_inputs.jsonl").splitlines()
        if line.strip()
    ]
    clf_by_id = {row["selection_id"]: row for row in clf_rows}
    sem_by_id = {row["pair_id"]: row for row in sem_rows}
    if tuple(clf_by_id) != CLASSIFICATION_IDS:
        raise RuntimeError(f"unexpected classification IDs: {list(clf_by_id)}")
    if tuple(sem_by_id) != SEMANTIC_IDS:
        raise RuntimeError(f"unexpected semantic IDs: {list(sem_by_id)}")
    for row in clf_rows:
        for arm in ARMS:
            assert_no_gold(row[arm], where=f"{row['selection_id']}.{arm}")
    for row in sem_rows:
        for arm in ARMS:
            assert_no_gold(row[arm], where=f"{row['pair_id']}.{arm}")
    return {
        "classification_prompt": classification_prompt,
        "semantic_prompt": semantic_prompt,
        "classification_schema": classification_schema,
        "semantic_schema": semantic_schema,
        "vocab": vocab,
        "classification_rows": clf_by_id,
        "semantic_rows": sem_by_id,
    }


def _vocab_block(vocab: dict[str, Any]) -> str:
    lines = ["GOVERNED VOCABULARIES"]
    for axis, key in (("role", "roles"), ("domain", "domains"), ("intent", "intents")):
        lines.append(f"{axis}:")
        for item in vocab[key]:
            lines.append(f"- {item['value']}: {item.get('definition') or ''}")
    return "\n".join(lines)


def classification_system(assets: dict[str, Any]) -> str:
    text = assets["classification_prompt"].rstrip() + "\n\n" + _vocab_block(assets["vocab"])
    assert_no_gold(text, where="classification system prompt")
    return text


def semantic_system(assets: dict[str, Any]) -> str:
    text = assets["semantic_prompt"].rstrip()
    assert_no_gold(text, where="semantic system prompt")
    return text


def dump_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def classification_user(row: dict[str, Any], arm: str) -> str:
    if arm not in ARMS:
        raise ValueError(arm)
    text = f"Representation: {arm}\nCase: {row['selection_id']}\n\n{dump_payload(row[arm])}"
    assert_no_gold(text, where=f"classification user {row['selection_id']} {arm}")
    return text


def semantic_user(row: dict[str, Any], arm: str) -> str:
    if arm not in ARMS:
        raise ValueError(arm)
    text = f"Representation: {arm}\nPair: {row['pair_id']}\n\n{dump_payload(row[arm])}"
    assert_no_gold(text, where=f"semantic user {row['pair_id']} {arm}")
    return text


def messages(system: str, user: str) -> list[dict[str, str]]:
    payload = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    assert_no_gold(payload, where="assembled messages")
    return payload


def prompt_hash(system: str, user: str) -> str:
    return sha256_text(system + "\n---\n" + user)


def input_hash(payload: Any) -> str:
    return sha256_text(dump_payload(payload))


def frozen_source_path(name: str) -> Path:
    return FROZEN_DIR / name
