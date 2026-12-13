"""Score frozen gold against saved predictions. Gold is loaded only here."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from final_diag_wfs import ARMS, DOMAIN_SCOREABLE, INTENT_SCOREABLE, RELATIONS, ROLE_SCOREABLE
from final_diag_wfs.paths import ANALYSIS_DIR, FROZEN_DIR, GOLD_FILES


def _read_csv(name: str) -> list[dict[str, str]]:
    if name not in GOLD_FILES:
        raise RuntimeError(f"scoring may load gold files only; refused {name}")
    path = FROZEN_DIR / name
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_gold() -> dict[str, Any]:
    clf = {row["selection_id"]: row for row in _read_csv("final_diagnostic_classification_gold_frozen.csv")}
    sem = {row["pair_id"]: row for row in _read_csv("final_diagnostic_semantic_gold_frozen.csv")}
    return {"classification": clf, "semantic": sem}


def _axis_scoreable(row: dict[str, str], axis: str) -> bool:
    return (row.get(f"score_{axis}") or "").strip().casefold() == "yes"


def _correct(pred: str | None, gold: str, *, valid: bool) -> bool | None:
    if not valid:
        return None
    return (pred or "") == gold


def _pair_change(before: bool | None, after: bool | None) -> str:
    if before is None or after is None:
        return "excluded_invalid_execution"
    if before is False and after is True:
        return "improved"
    if before is True and after is False:
        return "regressed"
    return "unchanged"


def score_qwen(rows: list[dict[str, Any]], gold: dict[str, Any]) -> dict[str, Any]:
    clf_gold = gold["classification"]
    sem_gold = gold["semantic"]
    clf_rows = [row for row in rows if row["task"] == "classification"]
    sem_rows = [row for row in rows if row["task"] == "semantic"]
    by_clf: dict[tuple[str, str], dict[str, Any]] = {
        (row["case_id"], row["arm"]): row for row in clf_rows
    }
    by_sem: dict[tuple[str, str], dict[str, Any]] = {
        (row["case_id"], row["arm"]): row for row in sem_rows
    }

    clf_table: list[dict[str, Any]] = []
    case_rows: list[dict[str, Any]] = []
    for arm in ARMS:
        counts = {
            axis: {"valid": 0, "correct": 0, "scoreable": 0}
            for axis in ("role", "domain", "intent")
        }
        all_three_n = 0
        all_three_correct = 0
        for case_id, grow in clf_gold.items():
            rec = by_clf[(case_id, arm)]
            parsed = rec.get("parsed_response") if rec.get("schema_valid") else None
            valid = bool(rec.get("schema_valid") and rec.get("vocab_valid") and isinstance(parsed, dict))
            case_record = {
                "model": rec.get("exact_model"),
                "case_id": case_id,
                "arm": arm,
                "schema_valid": rec.get("schema_valid"),
                "vocab_valid": rec.get("vocab_valid"),
            }
            axis_ok = []
            all_scoreable = True
            for axis in ("role", "domain", "intent"):
                scoreable = _axis_scoreable(grow, axis)
                gold_value = (grow.get(f"gold_{axis}") or "").strip()
                pred = parsed.get(axis) if isinstance(parsed, dict) else None
                ok = _correct(pred, gold_value, valid=valid) if scoreable else None
                if scoreable:
                    counts[axis]["scoreable"] += 1
                    if valid:
                        counts[axis]["valid"] += 1
                        if ok:
                            counts[axis]["correct"] += 1
                    axis_ok.append(bool(ok))
                else:
                    all_scoreable = False
                case_record[f"gold_{axis}"] = gold_value if scoreable else ""
                case_record[f"pred_{axis}"] = pred or ""
                case_record[f"{axis}_scoreable"] = scoreable
                case_record[f"{axis}_correct"] = ok
            if all_scoreable:
                all_three_n += 1
                if valid and all(axis_ok):
                    all_three_correct += 1
            case_record["all_three_scoreable"] = all_scoreable
            case_record["all_three_correct"] = (
                bool(valid and all(axis_ok)) if all_scoreable else None
            )
            case_rows.append(case_record)
        for axis in ("role", "domain", "intent"):
            denom = {"role": ROLE_SCOREABLE, "domain": DOMAIN_SCOREABLE, "intent": INTENT_SCOREABLE}[axis]
            valid_n = counts[axis]["valid"]
            correct = counts[axis]["correct"]
            clf_table.append(
                {
                    "model": "qwen3.5:4b",
                    "arm": arm,
                    "axis": axis,
                    "scoreable": denom,
                    "valid_outputs": valid_n,
                    "correct": correct,
                    "accuracy": round(correct / denom, 6) if denom else None,
                }
            )
        clf_table.append(
            {
                "model": "qwen3.5:4b",
                "arm": arm,
                "axis": "all_three",
                "scoreable": all_three_n,
                "valid_outputs": all_three_n,
                "correct": all_three_correct,
                "accuracy": round(all_three_correct / all_three_n, 6) if all_three_n else None,
            }
        )

    paired: list[dict[str, Any]] = []
    for metric in ("role", "domain", "intent", "all_three"):
        for left, right, label in (("W", "F", "W_to_F"), ("F", "S", "F_to_S"), ("W", "S", "W_to_S")):
            tallies = Counter()
            for case_id in clf_gold:
                a = next(r for r in case_rows if r["case_id"] == case_id and r["arm"] == left)
                b = next(r for r in case_rows if r["case_id"] == case_id and r["arm"] == right)
                if metric == "all_three":
                    tallies[_pair_change(a["all_three_correct"], b["all_three_correct"])] += 1
                else:
                    tallies[_pair_change(a[f"{metric}_correct"], b[f"{metric}_correct"])] += 1
            paired.append(
                {
                    "model": "qwen3.5:4b",
                    "task": "classification",
                    "metric": metric,
                    "transition": label,
                    "improved": tallies["improved"],
                    "regressed": tallies["regressed"],
                    "unchanged": tallies["unchanged"],
                    "excluded_invalid_execution": tallies["excluded_invalid_execution"],
                }
            )

    sem_table: list[dict[str, Any]] = []
    sem_case: list[dict[str, Any]] = []
    confusion: list[dict[str, Any]] = []
    by_class: list[dict[str, Any]] = []
    for arm in ARMS:
        rel_correct = 0
        dir_correct = 0
        both_correct = 0
        valid_n = 0
        conf: dict[tuple[str, str], int] = defaultdict(int)
        class_n = Counter()
        class_rel = Counter()
        class_both = Counter()
        for pair_id, grow in sem_gold.items():
            rec = by_sem[(pair_id, arm)]
            parsed = rec.get("parsed_response") if rec.get("schema_valid") else None
            valid = bool(rec.get("schema_valid") and rec.get("vocab_valid") and isinstance(parsed, dict))
            gold_rel = grow["gold_relation"]
            gold_dir = grow["gold_direction"]
            pred_rel = parsed.get("relation") if isinstance(parsed, dict) else None
            pred_dir = parsed.get("direction") if isinstance(parsed, dict) else None
            if valid:
                valid_n += 1
                conf[(gold_rel, pred_rel or "")] += 1
                class_n[gold_rel] += 1
                if pred_rel == gold_rel:
                    rel_correct += 1
                    class_rel[gold_rel] += 1
                if pred_rel == gold_rel and pred_dir == gold_dir:
                    dir_correct += 1
                    both_correct += 1
                    class_both[gold_rel] += 1
                elif pred_dir == gold_dir:
                    dir_correct += 1
            sem_case.append(
                {
                    "model": "qwen3.5:4b",
                    "pair_id": pair_id,
                    "arm": arm,
                    "gold_relation": gold_rel,
                    "gold_direction": gold_dir,
                    "pred_relation": pred_rel or "",
                    "pred_direction": pred_dir or "",
                    "schema_valid": rec.get("schema_valid"),
                    "vocab_valid": rec.get("vocab_valid"),
                    "relation_correct": (pred_rel == gold_rel) if valid else None,
                    "direction_correct": (pred_dir == gold_dir) if valid else None,
                    "relation_and_direction_correct": (
                        pred_rel == gold_rel and pred_dir == gold_dir
                    )
                    if valid
                    else None,
                }
            )
        sem_table.append(
            {
                "model": "qwen3.5:4b",
                "arm": arm,
                "n_pairs": 12,
                "valid_outputs": valid_n,
                "relation_correct": rel_correct,
                "relation_accuracy": round(rel_correct / 12, 6),
                "direction_correct": dir_correct,
                "relation_and_direction_correct": both_correct,
                "relation_and_direction_accuracy": round(both_correct / 12, 6),
            }
        )
        for gold_rel in RELATIONS:
            for pred_rel in list(RELATIONS) + [""]:
                n = conf.get((gold_rel, pred_rel), 0)
                if n:
                    confusion.append(
                        {
                            "model": "qwen3.5:4b",
                            "arm": arm,
                            "gold_relation": gold_rel,
                            "predicted_relation": pred_rel,
                            "n": n,
                        }
                    )
            by_class.append(
                {
                    "model": "qwen3.5:4b",
                    "arm": arm,
                    "gold_relation": gold_rel,
                    "n": class_n[gold_rel],
                    "relation_correct": class_rel[gold_rel],
                    "relation_and_direction_correct": class_both[gold_rel],
                }
            )
    for left, right, label in (("W", "F", "W_to_F"), ("F", "S", "F_to_S"), ("W", "S", "W_to_S")):
        tallies = Counter()
        for pair_id in sem_gold:
            a = next(r for r in sem_case if r["pair_id"] == pair_id and r["arm"] == left)
            b = next(r for r in sem_case if r["pair_id"] == pair_id and r["arm"] == right)
            tallies[_pair_change(a["relation_and_direction_correct"], b["relation_and_direction_correct"])] += 1
        paired.append(
            {
                "model": "qwen3.5:4b",
                "task": "semantic",
                "metric": "relation_and_direction",
                "transition": label,
                "improved": tallies["improved"],
                "regressed": tallies["regressed"],
                "unchanged": tallies["unchanged"],
                "excluded_invalid_execution": tallies["excluded_invalid_execution"],
            }
        )

    return {
        "classification_results": clf_table,
        "semantic_results": sem_table,
        "paired_representation_changes": paired,
        "classification_confusion_tables": _classification_confusion(case_rows),
        "semantic_confusion_tables": confusion,
        "semantic_by_class": by_class,
        "case_level_comparison": case_rows + sem_case,
    }


def _classification_confusion(case_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for axis in ("role", "domain", "intent"):
        for arm in ARMS:
            conf: dict[tuple[str, str], int] = defaultdict(int)
            for row in case_rows:
                if row["arm"] != arm or not row[f"{axis}_scoreable"]:
                    continue
                if row[f"{axis}_correct"] is None:
                    continue
                conf[(row[f"gold_{axis}"], row[f"pred_{axis}"])] += 1
            for (gold, pred), n in sorted(conf.items()):
                out.append(
                    {
                        "model": "qwen3.5:4b",
                        "arm": arm,
                        "axis": axis,
                        "gold": gold,
                        "predicted": pred,
                        "n": n,
                    }
                )
    return out


def write_tables(scored: dict[str, Any], directory: Path | None = None) -> None:
    directory = directory or ANALYSIS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    mapping = {
        "classification_results.csv": scored["classification_results"],
        "semantic_results.csv": scored["semantic_results"],
        "paired_representation_changes.csv": scored["paired_representation_changes"],
        "classification_confusion_tables.csv": scored["classification_confusion_tables"],
        "semantic_confusion_tables.csv": scored["semantic_confusion_tables"],
        "case_level_comparison.csv": scored["case_level_comparison"],
    }
    extra = directory / "semantic_by_relation_class.csv"
    _write_csv(extra, scored["semantic_by_class"])
    for name, rows in mapping.items():
        _write_csv(directory / name, rows)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
