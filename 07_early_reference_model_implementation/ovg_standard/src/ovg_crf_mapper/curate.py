from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from ovg_crf_mapper.store import Store

VALID_DECISIONS = frozenset({"curated", "approved", "rejected", "needs_review"})


def record_curation(
    store: Store,
    suggestion_id: int,
    *,
    decision: str,
    curator: str,
    edited_payload: dict[str, Any] | None = None,
) -> int:
    if decision not in VALID_DECISIONS:
        raise ValueError(f"Invalid decision: {decision!r}")
    return store.insert_curation(
        suggestion_id,
        decision=decision,
        curator=curator,
        edited_payload=edited_payload,
    )


def curate_cli(run_dir: Path, db_path: Path | None = None) -> None:
    """Interactive CLI curation loop grouped by form."""
    db = db_path or (run_dir / "run.db")
    store = Store(db)
    suggestions = store.list_suggestions(_run_id_from_dir(run_dir))
    if not suggestions:
        print("No suggestions found for this run.")
        store.close()
        return

    by_form: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in suggestions:
        by_form[row["form"]].append(row)

    for form_name in sorted(by_form):
        print(f"\n=== Form: {form_name} ===")
        for row in by_form[form_name]:
            payload = row["payload"]
            sf = payload.get("source_field", {})
            print(f"\n[{row['id']}] {row['variable']} — {sf.get('label', '')[:80]}")
            print(f"  link: {payload.get('suggested_link_type')}  "
                  f"action: {payload.get('recommended_action')}  "
                  f"confidence: {payload.get('confidence')}")
            cands = payload.get("candidate_standard_items") or []
            if cands:
                print(f"  candidates: {[c['standard_id'] for c in cands]}")
            checks = payload.get("disambiguation_checks") or {}
            active = [k for k, v in checks.items() if v]
            if active:
                print(f"  guard flags: {active}")

            decision = input(
                "Decision [curated/approved/rejected/needs_review/skip]: "
            ).strip().lower()
            if not decision or decision == "skip":
                continue
            if decision not in VALID_DECISIONS:
                print("  Invalid decision, skipped.")
                continue
            record_curation(store, row["id"], decision=decision, curator="cli")
            print("  Recorded.")

    store.close()
    print("\nCuration complete.")


def _run_id_from_dir(run_dir: Path) -> str:
    audit_path = run_dir / "audit.json"
    if audit_path.exists():
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        return audit["run_id"]
    return run_dir.name
