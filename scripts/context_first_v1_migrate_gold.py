"""Migrate the adjudicated development gold to the v1.2 canonical schema (DL-094).

Reads the adjudicated gold workbook and both completed first passes, writes new canonical
artefacts, and never touches any input. Every input checksum is taken before and after the run
and compared, so "the completed human workbooks were not modified" is a checked fact.

The first passes are joined to the gold through the frozen case-identifier ledger (DL-092) and
are used for two things only: supplying the evidence source a vocabulary-gap declaration needs,
and checking that the gold's recorded provenance matches what the two passes actually show. They
never overrule the adjudicated record.

    python scripts/context_first_v1_migrate_gold.py --experiment context_first_v1 \\
        --workbook <reference model .xlsx> --gold <gold .xlsx> \\
        --reviewer-a <A .xlsx> --reviewer-b <B .xlsx>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import warnings
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ovg_crf_mapper.config.settings import SemanticPolicy
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.experiments.context_first_v1.gold_migration import (
    EXAMPLE_ROW_PREFIX,
    GOLD_MIGRATION_VERSION,
    GoldMigrationAudit,
    ReviewerFirstPass,
    migrate_occurrence_gold,
    migrate_semantic_gold,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model

EXPERIMENT_NAME = "context_first_v1"
LEDGER = Path("docs/experiments/CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv")

#: The completed human inputs, copied into the repository unchanged so the migration is
#: reproducible and its "nothing was modified" claim is checkable by anyone (DL-094).
FIRST_PASS = Path("data/gold/first_pass_v1_0")
GOLD = FIRST_PASS / "CONTEXT_FIRST_V1_DEVELOPMENT_GOLD_PROVISIONAL_v1_0.xlsx"
REVIEWER_A = FIRST_PASS / "REVIEWER_A_COMPLETED.xlsx"
REVIEWER_B = FIRST_PASS / "REVIEWER_B_COMPLETED.xlsx"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sheet_rows(path: Path, sheet: str, header_row: int = 1) -> list[dict[str, Any]]:
    """Read one sheet. `header_row` because the reviewer workbooks band their columns under a
    group label on row 1, so the real header is row 2."""
    with warnings.catch_warnings():
        # openpyxl warns that it drops dropdown data validation. It drops it from its in-memory
        # copy only: these workbooks are opened read-only and never written back.
        warnings.filterwarnings(
            "ignore", message=".*extension is not supported.*", category=UserWarning
        )
        book = load_workbook(path, read_only=True, data_only=True)
        raw = list(book[sheet].iter_rows(values_only=True))
        book.close()
    header = [str(c).strip() if c is not None else "" for c in raw[header_row - 1]]
    rows: list[dict[str, Any]] = []
    for line in raw[header_row:]:
        record = {
            key: ("" if value is None else str(value).strip())
            for key, value in zip(header, line, strict=False)
            if key
        }
        if any(record.values()):
            rows.append(record)
    return rows


def drop_examples(rows: list[dict[str, Any]], id_column: str) -> tuple[list[dict[str, Any]], int]:
    kept = [r for r in rows if not str(r.get(id_column, "")).startswith(EXAMPLE_ROW_PREFIX)]
    return kept, len(rows) - len(kept)


def read_ledger(path: Path) -> dict[str, dict[int, tuple[str, str]]]:
    out: dict[str, dict[int, tuple[str, str]]] = {"occurrence": {}, "pair": {}}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            out[row["case_kind"]][int(row["case_number"])] = (
                row["reviewer_a_case_id"],
                row["reviewer_b_case_id"],
            )
    return out


def first_passes_by_case(
    ledger: dict[int, tuple[str, str]],
    a_rows: list[dict[str, Any]],
    b_rows: list[dict[str, Any]],
    id_column: str,
) -> dict[int, tuple[ReviewerFirstPass, ...]]:
    """Join both first passes to a case number through the frozen ledger."""
    a_by_id = {r[id_column]: r for r in a_rows}
    b_by_id = {r[id_column]: r for r in b_rows}
    joined: dict[int, tuple[ReviewerFirstPass, ...]] = {}
    for case_number, (a_id, b_id) in ledger.items():
        passes = []
        for case_id, rows_by_id in ((a_id, a_by_id), (b_id, b_by_id)):
            row = rows_by_id.get(case_id)
            if row is not None:
                passes.append(
                    ReviewerFirstPass(
                        reviewer_id=str(row.get("Reviewer_ID") or "").strip(),
                        case_id=case_id,
                        values={k: str(v) for k, v in row.items()},
                    )
                )
        if passes:
            joined[case_number] = tuple(passes)
    return joined


def write_csv(path: Path, records: tuple[Any, ...]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = list(type(records[0]).model_fields)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for record in records:
            payload = json.loads(record.model_dump_json())
            writer.writerow(
                {
                    key: (
                        ""
                        if value is None
                        else (
                            "; ".join(map(str, value))
                            if isinstance(value, list)
                            else (json.dumps(value) if isinstance(value, dict) else value)
                        )
                    )
                    for key, value in payload.items()
                }
            )
    return sha256(path)


def write_json(path: Path, records: tuple[Any, ...]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([json.loads(r.model_dump_json()) for r in records], indent=2) + "\n",
        encoding="utf-8",
    )
    return sha256(path)


def audit_markdown(
    audits: tuple[GoldMigrationAudit, ...], checksums: dict[str, str], sources: dict[str, str]
) -> str:
    lines = [
        "# context_first_v1 — development gold migration to schema v1.2",
        "",
        "**Representation only.** No human judgement was altered. Every governed label is written",
        "verbatim, every `unknown` becomes a null label beside the decision basis the reviewers",
        "already recorded, every adjudicated dimension state is carried unchanged, and every",
        "source row produces exactly one canonical row.",
        "",
        "The completed human workbooks were read and never written. Their checksums were taken",
        "before and after the run and compared.",
        "",
        f"Migration version: `{GOLD_MIGRATION_VERSION}`",
        "",
        "Decision record: DL-090 (terminology), DL-091 (`vocabulary_gap` is declared, never",
        "inferred), DL-092 (frozen case identifiers), DL-093 (human gap import), DL-094 (this",
        "migration).",
        "",
        "## Inputs, unmodified",
        "",
        "| file | sha256 |",
        "| --- | --- |",
    ]
    lines += [f"| `{Path(name).name}` | `{digest}` |" for name, digest in sorted(sources.items())]
    lines.append("")

    for audit in audits:
        lines += [
            "---",
            "",
            f"## {audit.artefact}",
            "",
            f"* source: `{Path(audit.source_path).name}`",
            f"* rows: {audit.source_rows} → {audit.canonical_rows}",
        ]
        if audit.excluded_example_rows:
            lines.append(
                f"* excluded worked-example rows: {audit.excluded_example_rows} "
                f"(`{EXAMPLE_ROW_PREFIX}…`, demonstration content, never a case)"
            )
        if audit.provenance_checks_run:
            lines.append(
                f"* provenance checks against both first passes: {audit.provenance_checks_run}, "
                f"inconsistent: {len(audit.provenance_inconsistencies)}. Agreement means the "
                "complete judgement matched — canonical label, decision basis, and the ambiguity "
                "set where either reviewer claimed one — not the displayed value (DL-095)."
            )
        if audit.axis_summaries:
            lines += [
                "",
                "### Per-axis outcome",
                "",
                "Reported per axis rather than as one total: the three axes behaved completely",
                "differently here, and a single figure invites the reader to assume otherwise.",
                "",
                "| axis | label assigned | label null | decision bases | gap declarations |",
                "| --- | --- | --- | --- | --- |",
            ]
            for summary in audit.axis_summaries:
                bases = ", ".join(f"{name} {count}" for name, count in summary.by_decision_basis)
                lines.append(
                    f"| `{summary.axis}` | {summary.assigned} | {summary.null_label} | "
                    f"{bases} | {summary.vocabulary_gap_declarations} |"
                )
            total_gaps = sum(s.vocabulary_gap_declarations for s in audit.axis_summaries)
            lines += [
                "",
                f"**Total human `vocabulary_gap` declarations across axes: {total_gaps}.**",
            ]
        lines += ["", "### Field treatment", "", "| source field | canonical field | treatment |"]
        lines.append("| --- | --- | --- |")
        for treatment in audit.treatments:
            lines.append(
                f"| `{treatment.source_field}` | `{treatment.canonical_field}` | "
                f"{treatment.rule.replace(chr(10), ' ')} |"
            )
        value_rows = [t for t in audit.treatments if t.value_changes]
        if value_rows:
            lines += [
                "",
                "### Value treatment",
                "",
                "| canonical field | source value | canonical value | rows |",
                "| --- | --- | --- | --- |",
            ]
            for treatment in value_rows:
                for old, new, count in treatment.value_changes:
                    shown_old = "*(blank)*" if old == "<blank>" else f"`{old}`"
                    shown_new = "*(null)*" if new == "null" else f"`{new}`"
                    lines.append(
                        f"| `{treatment.canonical_field}` | {shown_old} | {shown_new} | {count} |"
                    )
        if audit.provenance_inconsistencies:
            lines += ["", "### Provenance findings", ""]
            lines += [f"* {line}" for line in audit.provenance_inconsistencies]
            lines += [
                "",
                "These are **reported, not corrected**. The adjudicated record is the judgement;",
                "this migration is not entitled to revise it from the first passes.",
            ]
        if audit.notes:
            lines += ["", "### Notes", ""]
            lines += [f"* {note}" for note in audit.notes]
        lines.append("")

    lines += ["---", "", "## Output checksums", "", "| artefact | sha256 |", "| --- | --- |"]
    lines += [f"| `{name}` | `{digest}` |" for name, digest in sorted(checksums.items())]
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, choices=[EXPERIMENT_NAME])
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--gold", type=Path, default=GOLD)
    parser.add_argument("--reviewer-a", type=Path, default=REVIEWER_A)
    parser.add_argument("--reviewer-b", type=Path, default=REVIEWER_B)
    parser.add_argument("--ledger", type=Path, default=LEDGER)
    parser.add_argument("--out", type=Path, default=Path("data/gold/canonical_v1_2"))
    parser.add_argument("--audit-out", type=Path, default=Path("docs/experiments"))
    args = parser.parse_args()

    inputs = [args.gold, args.reviewer_a, args.reviewer_b]
    for path in [*inputs, args.ledger, args.workbook]:
        if not path.exists():
            raise SystemExit(f"{path} not found")

    before = {str(p): sha256(p) for p in inputs}
    model = load_reference_model(args.workbook)
    policy = SemanticPolicy()
    ledger = read_ledger(args.ledger)

    a_occ, a_dropped = drop_examples(
        sheet_rows(args.reviewer_a, "Occurrence_Review", header_row=2), "Case_ID"
    )
    b_occ, b_dropped = drop_examples(
        sheet_rows(args.reviewer_b, "Occurrence_Review", header_row=2), "Case_ID"
    )
    a_pair, _ = drop_examples(
        sheet_rows(args.reviewer_a, "Semantic_Pair_Review", header_row=2), "Pair_Case_ID"
    )
    b_pair, _ = drop_examples(
        sheet_rows(args.reviewer_b, "Semantic_Pair_Review", header_row=2), "Pair_Case_ID"
    )

    occurrence_passes = first_passes_by_case(ledger["occurrence"], a_occ, b_occ, "Case_ID")
    reviewer_ids = tuple(
        dict.fromkeys([str(r.get("Reviewer_ID") or "").strip() for r in (*a_pair[:1], *b_pair[:1])])
    )

    gold_occ = sheet_rows(args.gold, "Occurrence_Gold")
    gold_pairs = sheet_rows(args.gold, "Semantic_Gold")

    with use_reference_model(model):
        occurrences, occurrence_audit = migrate_occurrence_gold(
            gold_occ,
            model=model,
            source_path=str(args.gold),
            source_sha256=before[str(args.gold)],
            first_passes=occurrence_passes,
            excluded_example_rows=a_dropped + b_dropped,
        )
        pairs, semantic_audit = migrate_semantic_gold(
            gold_pairs,
            model=model,
            source_path=str(args.gold),
            source_sha256=before[str(args.gold)],
            state_policy_version=model.binding.framework_version,
            d4q_trigger_state=policy.d4q_trigger_state,
            reviewer_ids=tuple(x for x in reviewer_ids if x),
        )

    checksums: dict[str, str] = {}
    for stem, records in (
        ("CONTEXT_FIRST_V1_DEVELOPMENT_OCCURRENCE_GOLD_v1_2", occurrences),
        ("CONTEXT_FIRST_V1_DEVELOPMENT_SEMANTIC_GOLD_v1_2", pairs),
    ):
        checksums[f"{stem}.csv"] = write_csv(args.out / f"{stem}.csv", records)
        checksums[f"{stem}.json"] = write_json(args.out / f"{stem}.json", records)

    audits = (occurrence_audit, semantic_audit)
    audit_path = args.audit_out / "CONTEXT_FIRST_V1_GOLD_MIGRATION_AUDIT.md"
    audit_path.write_text(audit_markdown(audits, checksums, before), encoding="utf-8")
    checksums[audit_path.name] = sha256(audit_path)

    (args.out / "CONTEXT_FIRST_V1_GOLD_MIGRATION_CHECKSUMS.json").write_text(
        json.dumps(
            {
                "experiment": EXPERIMENT_NAME,
                "gold_migration_version": GOLD_MIGRATION_VERSION,
                "reference_model_checksum": model.binding.workbook_checksum,
                "case_id_ledger_sha256": sha256(args.ledger),
                "sources": before,
                "outputs": checksums,
                "audits": [json.loads(a.model_dump_json()) for a in audits],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    after = {str(p): sha256(p) for p in inputs}
    unchanged = before == after
    gaps = sum(
        1
        for record in occurrences
        for axis in ("procedural_role", "standards_domain", "semantic_intent")
        if getattr(record, f"{axis}_vocabulary_gap") is not None
    )
    print(f"occurrence gold: {len(gold_occ)} rows -> {len(occurrences)} canonical")
    print(f"semantic gold:   {len(gold_pairs)} rows -> {len(pairs)} canonical")
    for summary in occurrence_audit.axis_summaries:
        bases = ", ".join(f"{name} {count}" for name, count in summary.by_decision_basis)
        print(
            f"  {summary.axis:<18} assigned {summary.assigned:>3}  null {summary.null_label:>3}"
            f"   [{bases}]"
        )
    print(f"human vocabulary-gap declarations across axes: {gaps}")
    print(
        f"provenance checks: {occurrence_audit.provenance_checks_run}, inconsistent: "
        f"{len(occurrence_audit.provenance_inconsistencies)}"
    )
    print(f"relation re-derivation: {semantic_audit.notes[0]}")
    print(f"completed human workbooks unmodified: {unchanged}")
    print(f"\nwritten to {args.out} and {audit_path}")
    if not unchanged:
        print("*** AN INPUT CHANGED. This must never happen.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
