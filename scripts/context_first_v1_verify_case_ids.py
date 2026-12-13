"""Check completed reviewer workbooks against the frozen case-identifier ledger (DL-092).

The identifiers in `CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv` are the ones that were issued. A
completed workbook that came back from a reviewer must carry exactly those identifiers, for the
right reviewer, with nothing added, dropped or renumbered.

This reads the workbooks and never writes to them.

    python scripts/context_first_v1_verify_case_ids.py \\
        --reviewer A --file path/to/Reviewer_A_first_pass.xlsx \\
        --reviewer B --file path/to/Reviewer_B_first_pass.xlsx

Accepts .csv and .xlsx. Exits non-zero on any mismatch, and says which identifiers are involved
rather than only that a count differs -- a mismatch is a data-integrity finding, and the useful
part is which cases moved.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

LEDGER = Path("docs/experiments/CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv")
_CASE_ID_HEADERS = ("case_id", "Case_ID", "CaseID", "case id")


def ledger_ids(path: Path, reviewer: str) -> dict[str, set[str]]:
    """The identifiers issued to one reviewer, split by case kind."""
    issued: dict[str, set[str]] = {"occurrence": set(), "pair": set()}
    column = f"reviewer_{reviewer.lower()}_case_id"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            issued[row["case_kind"]].add(row[column])
    return issued


def read_case_ids(path: Path) -> list[str]:
    """Every `case_id` in a completed workbook, in file order, duplicates kept."""
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        found: list[str] = []
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            header = next(rows, None)
            if header is None:
                continue
            headings = [str(cell).strip() if cell is not None else "" for cell in header]
            index = next(
                (headings.index(name) for name in _CASE_ID_HEADERS if name in headings), None
            )
            if index is None:
                continue
            found += [
                str(row[index]).strip()
                for row in rows
                if index < len(row) and row[index] is not None and str(row[index]).strip()
            ]
        workbook.close()
        return found

    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        name = next((n for n in _CASE_ID_HEADERS if n in (reader.fieldnames or [])), None)
        if name is None:
            raise SystemExit(f"{path}: no case_id column found (looked for {_CASE_ID_HEADERS})")
        return [str(row[name]).strip() for row in reader if str(row.get(name) or "").strip()]


def check(reviewer: str, path: Path, issued: dict[str, set[str]]) -> bool:
    found = read_case_ids(path)
    every_issued = issued["occurrence"] | issued["pair"]
    counts = Counter(found)

    duplicates = sorted(value for value, n in counts.items() if n > 1)
    unknown = sorted(set(found) - every_issued)
    missing_occ = sorted(issued["occurrence"] - set(found))
    missing_pair = sorted(issued["pair"] - set(found))

    kinds = {kind for kind in ("occurrence", "pair") if set(found) & issued[kind]}
    expected_missing = {
        kind: sorted(issued[kind] - set(found)) for kind in ("occurrence", "pair") if kind in kinds
    }

    print(f"\n{path.name}  (reviewer {reviewer})")
    print(f"  case identifiers read      : {len(found)}  ({len(set(found))} distinct)")
    print(f"  packet kinds present       : {', '.join(sorted(kinds)) or 'none recognised'}")
    print(f"  identifiers not issued     : {len(unknown)}")
    print(f"  duplicated identifiers     : {len(duplicates)}")
    for kind, absent in expected_missing.items():
        print(f"  issued {kind:<10} missing : {len(absent)}")

    ok = not unknown and not duplicates and not any(expected_missing.values())
    if not ok:
        for label, values in (
            ("not issued to this reviewer", unknown),
            ("duplicated", duplicates),
            ("issued but absent (occurrence)", missing_occ if "occurrence" in kinds else []),
            ("issued but absent (pair)", missing_pair if "pair" in kinds else []),
        ):
            if values:
                shown = ", ".join(values[:8])
                more = f" ... and {len(values) - 8} more" if len(values) > 8 else ""
                print(f"    {label}: {shown}{more}")
    print(f"  ALIGNED: {ok}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviewer", action="append", required=True, choices=["A", "B"])
    parser.add_argument("--file", action="append", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, default=LEDGER)
    args = parser.parse_args()

    if len(args.reviewer) != len(args.file):
        raise SystemExit("pass one --file for each --reviewer, in the same order")
    if not args.ledger.exists():
        raise SystemExit(f"{args.ledger} not found; run from the repository root")

    print(f"ledger: {args.ledger}")
    aligned = True
    for reviewer, path in zip(args.reviewer, args.file, strict=True):
        if not path.exists():
            raise SystemExit(f"{path} not found")
        aligned &= check(reviewer, path, ledger_ids(args.ledger, reviewer))

    print("\nALL WORKBOOKS ALIGN WITH THE ISSUED IDENTIFIERS" if aligned else "\n*** MISMATCH ***")
    return 0 if aligned else 1


if __name__ == "__main__":
    sys.exit(main())
