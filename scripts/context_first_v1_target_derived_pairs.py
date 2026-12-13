"""Build the supplementary target-derived semantic candidate set for Stage D (DL-097).

From the 82 development occurrences where a human selected a concrete reference item, form the
pair (source occurrence x that item). These are **target-derived candidate pairs**: a reviewer
chose to examine the item, which is not the same as the pair corresponding. Nothing here marks
them positive, and the reviewer never sees that they were target-derived.

Pairs that already exist in the independently reviewed 50-pair challenge set are **not** re-sent:
their D1-D7 results are reused. Asking a reviewer to judge the same pair twice would produce two
judgements of one case and no way to say which counts.

Blind packets are issued under fresh opaque identifiers, frozen into their own ledger the moment
they are minted (DL-092), and carry no system output of any kind.

    python scripts/context_first_v1_target_derived_pairs.py --experiment context_first_v1 \\
        --workbook <reference model .xlsx>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import secrets
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook

from ovg_crf_mapper.reference_model.loader import load_reference_model

EXPERIMENT_NAME = "context_first_v1"
CANONICAL_OCC = Path(
    "data/gold/canonical_v1_2/CONTEXT_FIRST_V1_DEVELOPMENT_OCCURRENCE_GOLD_v1_2.csv"
)
CANONICAL_SEM = Path("data/gold/canonical_v1_2/CONTEXT_FIRST_V1_DEVELOPMENT_SEMANTIC_GOLD_v1_2.csv")
EVIDENCE = Path("data/gold/first_pass_v1_0/CONTEXT_FIRST_V1_DEVELOPMENT_GOLD_PROVISIONAL_v1_0.xlsx")
OUT = Path("docs/experiments")
KEYS_OUT = Path("data/CONTEXT_FIRST_V1_TARGET_DERIVED_KEYS")

#: The reviewer-facing evidence. Source columns first, then the named reference item. Nothing
#: about retrieval, rank, score, construction rule or any system opinion appears here.
SOURCE_COLUMNS = (
    "Pair_Case_ID",
    "Platform",
    "Source_Field_Name",
    "Source_Label",
    "Source_Note_Instruction",
    "Source_Form",
    "Source_Section",
    "Source_Heading",
    "Source_Descriptive_Context",
    "Source_Branching_Parent",
    "Source_Datatype",
    "Source_Choices",
    "Source_Unit",
    "Source_Validation_Limits",
    "Source_Calculation_Derivation",
    "Source_Subject_Scope",
)
REFERENCE_COLUMNS = (
    "Reference_Item_ID",
    "Reference_Label",
    "Reference_Definition",
    "Reference_Subject",
    "Reference_Observation_Mode",
    "Reference_Datatype",
    "Reference_Value_Set",
    "Reference_Unit",
    "Reference_Temporal_Frame",
    "Reference_Temporal_Reference",
    "Reference_Applicability",
)
DIMENSIONS = ("D1", "D2", "D3", "D4", "D4q", "D5", "D6", "D7")
PER_DIMENSION = ("State", "Evidence_Source", "Rationale", "Missing_Information")
COMPLETION_COLUMNS = ("Overall_Reviewer_Comment", "Review_Status", "Reviewer_ID", "Review_Date")

#: Recorded in the manifest, never in a packet.
PAIR_CONSTRUCTION = "target_derived_candidate"

#: Anything that would tell a reviewer what the system thinks. Checked before a packet is written.
FORBIDDEN_IN_PACKET = (
    "candidate_positive",
    "pair_construction",
    "target_derived",
    "rank",
    "score",
    "similarity",
    "derived_relation",
    "relation",
    "prediction",
    "retrieval",
    "expected",
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sheet_rows(path: Path, sheet: str) -> list[dict[str, str]]:
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore", message=".*extension is not supported.*", category=UserWarning
        )
        book = load_workbook(path, read_only=True, data_only=True)
        raw = list(book[sheet].iter_rows(values_only=True))
        book.close()
    header = [str(c).strip() if c is not None else "" for c in raw[0]]
    rows = []
    for line in raw[1:]:
        record = {
            key: ("" if value is None else str(value).strip())
            for key, value in zip(header, line, strict=False)
            if key
        }
        if any(record.values()):
            rows.append(record)
    return rows


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


@dataclass(frozen=True)
class DerivedPair:
    """One (occurrence, human-selected item) pair, before anybody has judged it."""

    case_number: int
    lineage_id: str
    source_field_name: str
    reference_item_id: str
    key: tuple[str, str]


def pair_key(source_field: str, reference_item: str) -> tuple[str, str]:
    """A pair's identity: which source field, which governed item. Case-folded, nothing else."""
    return (source_field.strip().casefold(), reference_item.strip().casefold())


def case_id(reviewer: str, salt: str, case_number: int) -> str:
    digest = hashlib.sha256(f"{salt}|{reviewer}|td-pair:{case_number}".encode()).hexdigest()[:16]
    return f"TD{reviewer}-{digest}"


def build_packet_row(
    identifier: str, occurrence: dict[str, str], item: Any, model_row: dict[str, str]
) -> dict[str, str]:
    row = {
        "Pair_Case_ID": identifier,
        "Platform": occurrence.get("Platform", ""),
        "Source_Field_Name": occurrence.get("Field_Name", ""),
        "Source_Label": occurrence.get("Question_Label", ""),
        "Source_Note_Instruction": occurrence.get("Field_Note", ""),
        "Source_Form": occurrence.get("Form_Name", ""),
        "Source_Section": occurrence.get("Section_Path", ""),
        "Source_Heading": occurrence.get("Nearest_Heading", ""),
        "Source_Descriptive_Context": occurrence.get("Descriptive_Context", ""),
        "Source_Branching_Parent": occurrence.get("Branching_Parent", ""),
        "Source_Datatype": occurrence.get("Datatype", ""),
        "Source_Choices": occurrence.get("Choices_Value_Set", ""),
        "Source_Unit": occurrence.get("Unit", ""),
        "Source_Validation_Limits": occurrence.get("Validation_Limits", ""),
        "Source_Calculation_Derivation": occurrence.get("Calculation_Derivation", ""),
        "Source_Subject_Scope": occurrence.get("Subject_Scope", ""),
        "Reference_Item_ID": item.standard_id,
        "Reference_Label": item.preferred_label,
        "Reference_Definition": item.definition,
        "Reference_Subject": item.subject or "",
        "Reference_Observation_Mode": item.observation_mode or "",
        "Reference_Datatype": item.datatype or "",
        "Reference_Value_Set": item.value_set or "",
        "Reference_Unit": item.unit or "",
        "Reference_Temporal_Frame": item.temporal_frame or "",
        "Reference_Temporal_Reference": item.temporal_reference or "",
        "Reference_Applicability": item.applicability or "",
    }
    del model_row
    for dimension in DIMENSIONS:
        for field in PER_DIMENSION:
            row[f"{dimension}_{field}"] = ""
    for column in COMPLETION_COLUMNS:
        row[column] = ""
    return row


def packet_columns() -> list[str]:
    columns = [*SOURCE_COLUMNS, *REFERENCE_COLUMNS]
    for dimension in DIMENSIONS:
        columns += [f"{dimension}_{field}" for field in PER_DIMENSION]
    columns += list(COMPLETION_COLUMNS)
    return columns


def write_packet(path: Path, rows: list[dict[str, str]], reviewer: str) -> str:
    """Write one reviewer's workbook, after checking it leaks nothing."""
    columns = packet_columns()
    lowered = [column.casefold() for column in columns]
    for forbidden in FORBIDDEN_IN_PACKET:
        offending = [column for column in lowered if forbidden in column]
        # `Reference_*` columns are the named item the reviewer is asked about, not a prediction.
        offending = [column for column in offending if not column.startswith("reference_")]
        if offending:
            raise SystemExit(
                f"HARD BLOCKER: packet column {offending!r} would expose {forbidden!r} to a "
                "reviewer. A blind packet carries evidence, never a system opinion."
            )

    book = Workbook()
    sheet = book.active
    if sheet is None:  # pragma: no cover - a new Workbook always has an active sheet
        raise SystemExit("openpyxl returned a workbook with no active sheet")
    sheet.title = "Semantic_Pair_Review"
    sheet.append(columns)
    for row in rows:
        sheet.append([row.get(column, "") for column in columns])

    guide = book.create_sheet("Start_Here")
    guide.append(["OVG CRF blind semantic-pair review — supplementary set"])
    guide.append([f"Reviewer {reviewer}"])
    guide.append([""])
    for line in (
        "One row per (source field, named OVG reference item).",
        "The pairing carries no claim. You are being asked whether it holds, not to confirm it.",
        "You have not been shown any system output: no rank, no score, no similarity, no",
        "  suggested relation, and no indication of how the pair was constructed.",
        "Assess D1-D7 from the represented evidence only.",
        "D7 is aligned / different / unknown.",
        "Do not record a final relation. It is derived afterwards from your validated dimension",
        "  states through the workbook's own predicates.",
        "Leave a state blank where the evidence does not settle it, and say so in the rationale.",
    ):
        guide.append([line])

    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return sha256(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, choices=[EXPERIMENT_NAME])
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--occurrence-gold", type=Path, default=CANONICAL_OCC)
    parser.add_argument("--semantic-gold", type=Path, default=CANONICAL_SEM)
    parser.add_argument("--evidence", type=Path, default=EVIDENCE)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--keys-out", type=Path, default=KEYS_OUT)
    parser.add_argument("--expected-overlap", type=int, default=5)
    args = parser.parse_args()

    model = load_reference_model(args.workbook)
    occurrences = read_csv(args.occurrence_gold)
    existing = read_csv(args.semantic_gold)
    evidence = {
        int(row["Case_Number"]): row for row in sheet_rows(args.evidence, "Occurrence_Gold")
    }

    targets = [
        row
        for row in occurrences
        if row["reference_decision"] == "reference_item" and row["reference_item_id"]
    ]
    if len(targets) != 82:
        raise SystemExit(f"HARD BLOCKER: expected 82 target-derived pairs, found {len(targets)}")

    existing_keys = {
        pair_key(row["source_field_name"], row["reference_item_id"]): row for row in existing
    }
    derived: list[DerivedPair] = [
        DerivedPair(
            case_number=int(row["case_number"]),
            lineage_id=row["lineage_id"],
            source_field_name=row["field_name"],
            reference_item_id=row["reference_item_id"],
            key=pair_key(row["field_name"], row["reference_item_id"]),
        )
        for row in targets
    ]

    duplicates = [pair for pair in derived if pair.key in existing_keys]
    fresh = [pair for pair in derived if pair.key not in existing_keys]

    print(f"target-derived candidate pairs : {len(derived)}")
    print(f"already reviewed (exact match) : {len(duplicates)}")
    print(f"requiring human review         : {len(fresh)}")
    if len(duplicates) != args.expected_overlap:
        print(
            f"\n*** DISCREPANCY: expected {args.expected_overlap} exact overlaps with the "
            f"50-pair set, found {len(duplicates)}.",
            file=sys.stderr,
        )
        print(
            "Reporting before issuing packets, as required. Packets not written.", file=sys.stderr
        )
        for pair in duplicates:
            print(f"    overlap: {pair.source_field_name} x {pair.reference_item_id}")
        return 2

    salt = secrets.token_hex(16)
    ledger_rows = []
    packet_a: list[dict[str, str]] = []
    packet_b: list[dict[str, str]] = []
    manifest_rows = []

    for number, pair in enumerate(fresh, start=1):
        a_id = case_id("A", salt, number)
        b_id = case_id("B", salt, number)
        item = model.item(pair.reference_item_id)
        if item is None:
            raise SystemExit(f"HARD BLOCKER: {pair.reference_item_id} is not a governed item")
        occurrence = evidence[pair.case_number]
        packet_a.append(build_packet_row(a_id, occurrence, item, {}))
        packet_b.append(build_packet_row(b_id, occurrence, item, {}))
        ledger_rows.append(
            {
                "case_kind": "target_derived_pair",
                "case_number": str(number),
                "reviewer_a_case_id": a_id,
                "reviewer_b_case_id": b_id,
            }
        )
        manifest_rows.append(
            {
                "case_number": number,
                "development_occurrence_case_number": pair.case_number,
                "lineage_id": pair.lineage_id,
                "source_field_name": pair.source_field_name,
                "reference_item_id": pair.reference_item_id,
                "pair_construction": PAIR_CONSTRUCTION,
                "reuses_existing_review": "no",
                "existing_pair_case_number": "",
            }
        )

    for pair in duplicates:
        row = existing_keys[pair.key]
        manifest_rows.append(
            {
                "case_number": "",
                "development_occurrence_case_number": pair.case_number,
                "lineage_id": pair.lineage_id,
                "source_field_name": pair.source_field_name,
                "reference_item_id": pair.reference_item_id,
                "pair_construction": PAIR_CONSTRUCTION,
                "reuses_existing_review": "yes",
                "existing_pair_case_number": row["case_number"],
            }
        )

    args.out.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out / "CONTEXT_FIRST_V1_TARGET_DERIVED_SEMANTIC_MANIFEST.csv"
    with manifest_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(manifest_rows[0]))
        writer.writeheader()
        writer.writerows(manifest_rows)

    ledger_path = args.out / "CONTEXT_FIRST_V1_TARGET_DERIVED_CASE_ID_LEDGER.csv"
    with ledger_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["case_kind", "case_number", "reviewer_a_case_id", "reviewer_b_case_id"],
        )
        writer.writeheader()
        writer.writerows(ledger_rows)

    a_path = args.out / "CONTEXT_FIRST_V1_TARGET_DERIVED_REVIEWER_A.xlsx"
    b_path = args.out / "CONTEXT_FIRST_V1_TARGET_DERIVED_REVIEWER_B.xlsx"
    a_digest = write_packet(a_path, packet_a, "A")
    b_digest = write_packet(b_path, packet_b, "B")

    args.keys_out.mkdir(parents=True, exist_ok=True)
    (args.keys_out / "README.txt").write_text(
        "Withheld identity key for the supplementary target-derived semantic set.\n\n"
        "Case identifiers are frozen in "
        "docs/experiments/CONTEXT_FIRST_V1_TARGET_DERIVED_CASE_ID_LEDGER.csv and are immutable "
        "(DL-092). No salt is retained: regenerating identifiers after a packet has been issued "
        "would invalidate every returned workbook invisibly.\n",
        encoding="utf-8",
    )

    protocol = {
        "experiment": EXPERIMENT_NAME,
        "artefact": "target_derived_semantic_candidate_set",
        "purpose": "Stage D input only. Must not influence Stage C.",
        "pair_construction": PAIR_CONSTRUCTION,
        "construction_rule": (
            "source occurrence x the reference item a human selected for it. A selection is a "
            "decision to examine the item, NOT an assertion that the pair corresponds."
        ),
        "target_derived_pairs": len(derived),
        "exact_duplicates_of_existing_challenge_set": len(duplicates),
        "new_pairs_requiring_review": len(fresh),
        "existing_challenge_set_size": len(existing),
        "duplicate_policy": "reuse the existing adjudicated D1-D7; never re-review a pair",
        "blinding": {
            "separate_opaque_ids_per_reviewer": True,
            "identifier_ledger": str(ledger_path),
            "identifier_ledger_sha256": sha256(ledger_path),
            "salt_retained": False,
            "same_underlying_pair_order": True,
        },
        "packet_contains": {
            "system_prediction": False,
            "retrieval_rank": False,
            "similarity_score": False,
            "derived_relation": False,
            "candidate_positive_label": False,
            "pair_construction_field": False,
        },
        "d7_states": ["aligned", "different", "unknown"],
        "final_relation": "derived from validated D1-D7 through the frozen workbook predicates",
        "packets": {
            a_path.name: a_digest,
            b_path.name: b_digest,
        },
        "manifest": {manifest_path.name: sha256(manifest_path)},
        "reference_model_checksum": model.binding.workbook_checksum,
        "held_out_opened": False,
    }
    protocol_path = args.out / "CONTEXT_FIRST_V1_TARGET_DERIVED_PROTOCOL.json"
    protocol_path.write_text(json.dumps(protocol, indent=2) + "\n", encoding="utf-8")

    print(f"\nmanifest : {manifest_path}")
    print(f"ledger   : {ledger_path}")
    print(f"packet A : {a_path}")
    print(f"packet B : {b_path}")
    print(f"protocol : {protocol_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
