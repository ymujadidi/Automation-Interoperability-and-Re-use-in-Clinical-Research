"""Import manual website JSON. Strip fences only. Do not repair labels."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from final_diag_wfs import ARMS, CLASSIFICATION_IDS, RELATIONS, SEMANTIC_IDS
from final_diag_wfs.assemble import load_inference_assets
from final_diag_wfs.paths import MANUAL_CLOUD_DIR
from final_diag_wfs.validate import classification_vocab_valid, semantic_vocab_valid, vocab_sets

FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I | re.M)
NAME_RE = re.compile(
    r"^(chatgpt|gemini|claude)_(classification|semantic)_(W|F|S)\.json$",
    re.I,
)


def strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, count=1, flags=re.I)
        stripped = re.sub(r"\s*```$", "", stripped, count=1)
    return stripped.strip()


def parse_array(text: str) -> tuple[list[Any] | None, str | None]:
    raw = strip_fences(text)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"json_error:{exc}"
    if not isinstance(payload, list):
        return None, "not_a_json_array"
    return payload, None


def expected_name(model: str, task: str, arm: str) -> str:
    return f"{model}_{task}_{arm}.json"


def import_manual_cloud(directory: Path | None = None) -> list[dict[str, Any]]:
    directory = directory or MANUAL_CLOUD_DIR
    assets = load_inference_assets()
    allowed = vocab_sets(assets["vocab"])
    reports: list[dict[str, Any]] = []
    if not directory.is_dir():
        return reports
    for model in ("chatgpt", "gemini", "claude"):
        for task in ("classification", "semantic"):
            expected_ids = CLASSIFICATION_IDS if task == "classification" else SEMANTIC_IDS
            id_field = "selection_id" if task == "classification" else "pair_id"
            for arm in ARMS:
                name = expected_name(model, task, arm)
                path = directory / name
                row = {
                    "filename": name,
                    "model": model,
                    "task": task,
                    "arm": arm,
                    "present": path.is_file(),
                    "parse_ok": False,
                    "n_records": 0,
                    "expected_ids": len(expected_ids),
                    "missing_ids": "",
                    "unexpected_ids": "",
                    "duplicate_ids": "",
                    "invalid_labels": 0,
                    "notes": "",
                }
                if not path.is_file():
                    row["notes"] = "missing"
                    reports.append(row)
                    continue
                payload, error = parse_array(path.read_text(encoding="utf-8"))
                if error:
                    row["notes"] = error
                    reports.append(row)
                    continue
                row["parse_ok"] = True
                row["n_records"] = len(payload or [])
                ids: list[str] = []
                invalid = 0
                for item in payload or []:
                    if not isinstance(item, dict):
                        invalid += 1
                        continue
                    cid = str(item.get(id_field) or "")
                    ids.append(cid)
                    if task == "classification":
                        if not classification_vocab_valid(item, allowed):
                            invalid += 1
                    elif not semantic_vocab_valid(item, allowed):
                        invalid += 1
                seen = set()
                duplicates = []
                for cid in ids:
                    if cid in seen:
                        duplicates.append(cid)
                    seen.add(cid)
                missing = [cid for cid in expected_ids if cid not in seen]
                unexpected = [cid for cid in seen if cid not in expected_ids]
                row["missing_ids"] = "|".join(missing)
                row["unexpected_ids"] = "|".join(sorted(unexpected))
                row["duplicate_ids"] = "|".join(duplicates)
                row["invalid_labels"] = invalid
                reports.append(row)
    return reports


def write_import_validation(rows: list[dict[str, Any]], path: Path) -> None:
    if not rows:
        path.write_text(
            "filename,model,task,arm,present,notes\n",
            encoding="utf-8",
        )
        return
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
