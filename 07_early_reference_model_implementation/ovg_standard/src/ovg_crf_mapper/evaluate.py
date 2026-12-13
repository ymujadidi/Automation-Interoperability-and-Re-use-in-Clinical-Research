from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ovg_crf_mapper.store import Store

GOLD_DECISIONS = frozenset({"curated", "approved", "rejected"})
ACCEPT_DECISIONS = frozenset({"curated", "approved"})


def cohens_kappa(labels_a: list[str], labels_b: list[str]) -> float:
    if not labels_a or len(labels_a) != len(labels_b):
        return 0.0
    categories = sorted(set(labels_a) | set(labels_b))
    n = len(labels_a)
    po = sum(1 for a, b in zip(labels_a, labels_b) if a == b) / n
    counts_a = {c: labels_a.count(c) for c in categories}
    counts_b = {c: labels_b.count(c) for c in categories}
    pe = sum((counts_a[c] / n) * (counts_b[c] / n) for c in categories)
    if pe >= 1.0:
        return 1.0
    return (po - pe) / (1.0 - pe)


def _proposed_standard_id(payload: dict[str, Any]) -> str | None:
    if payload.get("suggested_link_type") == "doesNotMatch":
        return None
    items = payload.get("candidate_standard_items") or []
    if not items:
        return None
    ranked = sorted(items, key=lambda x: x.get("rank", 999))
    return ranked[0].get("standard_id")


def _curator_standard_id(
    payload: dict[str, Any], edited: dict[str, Any] | None
) -> str | None:
    effective = edited if edited else payload
    return _proposed_standard_id(effective)


def _suggester_accept_label(payload: dict[str, Any]) -> str:
    action = payload.get("recommended_action", "review")
    if action == "accept":
        return "accept"
    if action == "reject":
        return "reject"
    return "review"


def _curator_accept_label(decision: str) -> str:
    if decision in ACCEPT_DECISIONS:
        return "accept"
    if decision == "rejected":
        return "reject"
    return "review"


def evaluate_run(
    store: Store,
    run_id: str,
) -> dict[str, Any]:
    """Compute metrics vs curated gold for a run."""
    gold = store.list_gold_curations(run_id)
    if not gold:
        return {
            "run_id": run_id,
            "gold_count": 0,
            "link": {"precision": 0.0, "recall": 0.0, "f1": 0.0},
            "classification": {},
            "kappa_action": 0.0,
        }

    tp = fp = fn = 0
    role_ok = domain_ok = intent_ok = 0
    accepted = 0
    suggester_actions: list[str] = []
    curator_actions: list[str] = []

    for row in gold:
        payload = row["payload"]
        edited = row["edited_payload"]
        proposed = _proposed_standard_id(payload)
        curator_id = _curator_standard_id(payload, edited)
        decision = row["decision"]

        suggester_actions.append(_suggester_accept_label(payload))
        curator_actions.append(_curator_accept_label(decision))

        curator_wants_link = decision in ACCEPT_DECISIONS and curator_id is not None
        suggester_proposed = proposed is not None

        if curator_wants_link and suggester_proposed and proposed == curator_id:
            tp += 1
        elif suggester_proposed and not (
            curator_wants_link and proposed == curator_id
        ):
            if curator_wants_link and proposed != curator_id:
                fp += 1
            elif not curator_wants_link:
                fp += 1
        if curator_wants_link and (not suggester_proposed or proposed != curator_id):
            fn += 1

        if decision in ACCEPT_DECISIONS:
            accepted += 1
            cls = payload.get("classification") or {}
            eff = (edited or {}).get("classification") or cls
            if cls.get("role") == eff.get("role"):
                role_ok += 1
            if cls.get("domain") == eff.get("domain"):
                domain_ok += 1
            if cls.get("intent") == eff.get("intent"):
                intent_ok += 1

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if (precision + recall)
        else 0.0
    )

    classification = {}
    if accepted:
        classification = {
            "role_accuracy": role_ok / accepted,
            "domain_accuracy": domain_ok / accepted,
            "intent_accuracy": intent_ok / accepted,
            "accepted_count": accepted,
        }

    return {
        "run_id": run_id,
        "gold_count": len(gold),
        "link": {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "tp": tp,
            "fp": fp,
            "fn": fn,
        },
        "classification": classification,
        "kappa_action": round(cohens_kappa(suggester_actions, curator_actions), 4),
    }


def write_evaluation(run_dir: Path, metrics: dict[str, Any]) -> tuple[Path, Path]:
    run_dir.mkdir(parents=True, exist_ok=True)
    json_path = run_dir / "metrics.json"
    json_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    md_lines = [
        f"# Evaluation report — run `{metrics['run_id']}`",
        "",
        f"Gold curation rows: **{metrics['gold_count']}**",
        "",
        "## Link decision",
        f"- Precision: {metrics['link']['precision']}",
        f"- Recall: {metrics['link']['recall']}",
        f"- F1: {metrics['link']['f1']}",
        "",
        "## Agreement (Cohen's κ, recommended_action vs curator decision)",
        f"- κ: {metrics['kappa_action']}",
        "",
    ]
    if metrics.get("classification"):
        cls = metrics["classification"]
        md_lines.extend(
            [
                "## Classification accuracy (accepted links)",
                f"- Role: {cls.get('role_accuracy', 0)}",
                f"- Domain: {cls.get('domain_accuracy', 0)}",
                f"- Intent: {cls.get('intent_accuracy', 0)}",
                "",
            ]
        )
    md_path = run_dir / "evaluation_report.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    return json_path, md_path


def evaluate_and_write(run_dir: Path, db_path: Path | None = None) -> dict[str, Any]:
    db = db_path or (run_dir / "run.db")
    store = Store(db)
    audit_path = run_dir / "audit.json"
    run_id = run_dir.name
    if audit_path.exists():
        run_id = json.loads(audit_path.read_text(encoding="utf-8"))["run_id"]
    metrics = evaluate_run(store, run_id)
    write_evaluation(run_dir, metrics)
    store.close()
    return metrics
