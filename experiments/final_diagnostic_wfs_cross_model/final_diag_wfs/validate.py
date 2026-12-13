from __future__ import annotations

from collections import Counter
from typing import Any

from final_diag_wfs import (
    ARMS,
    CLASSIFICATION_IDS,
    INSUFFICIENCY,
    N_CLASSIFICATION_CALLS,
    N_SEMANTIC_CALLS,
    N_TOTAL_CALLS,
    RELATIONS,
    SEMANTIC_IDS,
)
from final_diag_wfs.gold_guard import find_gold_contamination


def vocab_sets(vocab: dict[str, Any]) -> dict[str, set[str]]:
    return {
        "role": {item["value"] for item in vocab["roles"]} | set(INSUFFICIENCY),
        "domain": {item["value"] for item in vocab["domains"]} | set(INSUFFICIENCY),
        "intent": {item["value"] for item in vocab["intents"]} | set(INSUFFICIENCY),
        "relation": set(RELATIONS),
        "direction": {"symmetric", "A_to_B", "B_to_A", "none"},
    }


def classification_vocab_valid(parsed: dict[str, Any] | None, allowed: dict[str, set[str]]) -> bool:
    if not isinstance(parsed, dict):
        return False
    for axis in ("role", "domain", "intent"):
        value = parsed.get(axis)
        if not isinstance(value, str) or value not in allowed[axis]:
            return False
    return True


def semantic_vocab_valid(parsed: dict[str, Any] | None, allowed: dict[str, set[str]]) -> bool:
    if not isinstance(parsed, dict):
        return False
    relation = parsed.get("relation")
    direction = parsed.get("direction")
    if relation not in allowed["relation"] or direction not in allowed["direction"]:
        return False
    return True


def direction_rule_valid(parsed: dict[str, Any] | None) -> bool:
    if not isinstance(parsed, dict):
        return False
    relation = parsed.get("relation")
    direction = parsed.get("direction")
    if relation == "conformsTo":
        return direction == "symmetric"
    if relation == "refines":
        return direction in {"A_to_B", "B_to_A"}
    if relation in {"closeMatch", "doesNotMatch"}:
        return direction == "none"
    return False


def call_key(row: dict[str, Any]) -> tuple[str, str, str]:
    return (str(row["task"]), str(row["case_id"]), str(row["arm"]))


def mechanical_validation(rows: list[dict[str, Any]]) -> dict[str, Any]:
    clf = [row for row in rows if row.get("task") == "classification"]
    sem = [row for row in rows if row.get("task") == "semantic"]
    keys = [call_key(row) for row in rows]
    key_counts = Counter(keys)
    duplicates = [list(key) for key, n in key_counts.items() if n > 1]
    expected_clf = {( "classification", cid, arm) for cid in CLASSIFICATION_IDS for arm in ARMS}
    expected_sem = {("semantic", pid, arm) for pid in SEMANTIC_IDS for arm in ARMS}
    present = set(keys)
    missing = sorted(
        [list(item) for item in (expected_clf | expected_sem) - present],
        key=lambda item: (item[0], item[1], item[2]),
    )
    gold_hits = []
    for row in rows:
        hits = find_gold_contamination(
            [
                row.get("prompt_text"),
                row.get("system_prompt"),
                row.get("user_prompt"),
                row.get("input_payload"),
                row.get("raw_response"),
            ]
        )
        # gold tokens in the model *output* are not contamination of the input;
        # still flag if they appear in stored prompt fields.
        prompt_hits = find_gold_contamination(
            [row.get("prompt_text"), row.get("system_prompt"), row.get("user_prompt")]
        )
        if prompt_hits:
            gold_hits.append({"call_id": row.get("call_id"), "hits": prompt_hits})
        _ = hits
    return {
        "n_rows": len(rows),
        "n_classification": len(clf),
        "n_semantic": len(sem),
        "expected_classification": N_CLASSIFICATION_CALLS,
        "expected_semantic": N_SEMANTIC_CALLS,
        "expected_total": N_TOTAL_CALLS,
        "missing_ids": missing,
        "duplicate_ids": duplicates,
        "schema_valid_n": sum(1 for row in rows if row.get("schema_valid")),
        "schema_invalid_n": sum(1 for row in rows if not row.get("schema_valid")),
        "vocab_valid_n": sum(1 for row in rows if row.get("vocab_valid")),
        "vocab_invalid_n": sum(1 for row in rows if not row.get("vocab_valid")),
        "truncated_n": sum(1 for row in rows if row.get("truncation_status") is True),
        "retry_n": sum(1 for row in rows if row.get("retry_status") == "retried_once"),
        "gold_contamination_n": len(gold_hits),
        "gold_contamination": gold_hits,
        "complete": (
            len(rows) == N_TOTAL_CALLS
            and len(clf) == N_CLASSIFICATION_CALLS
            and len(sem) == N_SEMANTIC_CALLS
            and not missing
            and not duplicates
            and not gold_hits
        ),
    }
