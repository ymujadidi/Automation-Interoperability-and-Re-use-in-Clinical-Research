#!/usr/bin/env python3
"""Verify the prepared restricted archive; no model calls or workbook edits.

This checks integrity and internal consistency of the exports. Original-file
hash checks identify the input workbooks; they are not a new human review.
Only standard-library modules are used.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
from pathlib import Path
from typing import Any


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        result = hashlib.sha256()
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(block)
        return result.hexdigest()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if line.strip():
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise ValueError(f"Invalid JSON in {path.name}:{line_number}") from exc
    return records


def grouped(records: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    result: dict[str, dict[str, dict[str, Any]]] = {}
    for record in records:
        case = result.setdefault(record["analysis_id"], {})
        reviewer = record["reviewer_stream"]
        if reviewer not in {"A", "B"} or reviewer in case:
            raise ValueError("Unexpected or duplicate reviewer record")
        case[reviewer] = record
    if any(set(case) != {"A", "B"} for case in result.values()):
        raise ValueError("Each extracted case must preserve both reviewer streams")
    return result


def verify(archive: Path, originals: Path | None = None) -> dict[str, Any]:
    archive = archive.resolve()
    manifest = json.loads((archive / "CONTENT_MANIFEST.json").read_text(encoding="utf-8"))
    for item in manifest["files"]:
        candidate = (archive / item["path"]).resolve()
        if archive not in candidate.parents:
            raise ValueError("Manifest path escapes archive")
        if not candidate.is_file() or digest(candidate) != item["sha256"]:
            raise ValueError(f"Integrity check failed: {item['path']}")

    provenance = json.loads((archive / "SOURCE_PROVENANCE.json").read_text(encoding="utf-8"))
    original_status = "not_checked"
    if originals is not None:
        for item in provenance["source_files"]:
            path = originals / item["file"]
            if not path.is_file() or digest(path) != item["sha256"]:
                raise ValueError(f"Original source hash mismatch/missing: {item['file']}")
        original_status = "all_original_hashes_match"

    pairs = grouped(read_jsonl(archive / "pair_annotations_by_reviewer.jsonl"))
    occurrences = grouped(read_jsonl(archive / "occurrence_annotations_by_reviewer.jsonl"))
    if len(pairs) != 125 or len(occurrences) != 350:
        raise ValueError("Unexpected exported assessment populations")
    dimensions = ["D1", "D2", "D3", "D4", "D4q", "D5", "D6"]
    agreements: dict[str, int] = {}
    for dimension in dimensions + ["D7"]:
        agreements[dimension] = sum(
            row["A"]["dimensions"][dimension]["state"] ==
            row["B"]["dimensions"][dimension]["state"] for row in pairs.values()
        )
    full_agreement = sum(all(
        row["A"]["dimensions"][dimension]["state"] ==
        row["B"]["dimensions"][dimension]["state"] for dimension in dimensions
    ) for row in pairs.values())
    if full_agreement != 43:
        raise ValueError("Complete-vector agreement differs from extraction audit")

    triggers: collections.Counter[tuple[bool, bool]] = collections.Counter()
    for row in pairs.values():
        triggers[(row["A"]["d4q_invoked"], row["B"]["d4q_invoked"])] += 1
        for rec in row.values():
            dim = rec["dimensions"]
            if rec["d4q_invoked"] != (dim["D4"]["state"] == "incompatible"):
                raise ValueError("D4q trigger mismatch")
            if (not rec["d4q_invoked"]) and dim["D4q"]["state"] != "not_applicable":
                raise ValueError("Historical non-invocation state is inconsistent")
            if rec["derived_outcome"] is not None:
                raise ValueError("Preparation pack unexpectedly contains derived outcomes")
            if rec["new_ai_semantic_label"] or rec["new_human_adjudication"]:
                raise ValueError("Unexpected new reference-label assertion")
    reference_decision_agree = sum(
        row["A"]["reference_decision"] == row["B"]["reference_decision"]
        for row in occurrences.values()
    )
    if reference_decision_agree != 273:
        raise ValueError("Reference-decision agreement differs from audit")

    selected = json.loads((archive / "retrospective_selection_manifest.json").read_text(encoding="utf-8"))
    if selected["mode"] != "legacy_reviewed_reanalysis":
        raise ValueError("Unexpected dataset mode")
    if len(selected["core_pair_ids"]) != 50 or len(set(selected["core_pair_ids"])) != 50:
        raise ValueError("Invalid core selection")
    if len(selected["secondary_occurrence_ids"]) != 50:
        raise ValueError("Invalid secondary selection")
    if not set(selected["core_pair_ids"]).issubset(pairs):
        raise ValueError("Selected pair missing from reference")
    if not set(selected["secondary_occurrence_ids"]).issubset(occurrences):
        raise ValueError("Selected occurrence missing from reference")

    # Reproduce the label-independent selection from the full restricted ledger.
    for task, filename, id_list in [
        ("pair", "pair_source_requests.csv", selected["core_pair_ids"]),
        ("occ", "occurrence_source_requests.csv", selected["secondary_occurrence_ids"]),
    ]:
        with (archive / filename).open(encoding="utf-8", newline="") as handle:
            source_rows = list(csv.DictReader(handle))
        reconstructed = set()
        for platform in ("redcap", "openclinica3"):
            eligible = [row for row in source_rows if row["platform"] == platform]
            ranked = sorted(eligible, key=lambda row: hashlib.sha256(
                f'{selected["selection_seed"]}|{task}|{row["analysis_id"]}'.encode()
            ).hexdigest())
            reconstructed.update(row["analysis_id"] for row in ranked[:25])
        if reconstructed != set(id_list):
            raise ValueError("Selection is not reproducible from the stated rule")

    return {
        "status": "verified_preparation_archive",
        "original_files": original_status,
        "pair_records": len(pairs),
        "occurrence_records": len(occurrences),
        "primary_vectors_agree": full_agreement,
        "per_dimension_exact_agreement_n": agreements,
        "d4q_triggers": {
            "both": triggers[(True, True)],
            "a_only": triggers[(True, False)],
            "b_only": triggers[(False, True)],
            "neither": triggers[(False, False)],
        },
        "reference_decision_agreement": {"n": reference_decision_agree, "N": 350},
        "core_pairs": len(selected["core_pair_ids"]),
        "secondary_occurrences": len(selected["secondary_occurrence_ids"]),
        "new_semantic_annotations": 0,
        "live_model_calls": 0,
        "native_source_joins": "not_verified_by_this_script",
        "historical_partition_membership": "not_verified_by_this_script",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restricted-dir", required=True, type=Path)
    parser.add_argument("--original-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None, help="Optional aggregate JSON output")
    args = parser.parse_args()
    try:
        result = verify(args.restricted_dir, args.original_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Verification failed: {exc}\n")
    encoded = json.dumps(result, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(encoded, encoding="utf-8")
    print(encoded)


if __name__ == "__main__":
    main()
