"""Paired W/F/S analysis for the supplementary challenge set."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_llm_semantics.config import Condition
from ch5_llm_semantics.projections import FactInventory, build_inventory, render_arm
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.provenance.hashing import hash_file, hash_mapping, hash_text
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

from ch5_supp_wfs import (
    ALIGNMENT_SCHEMA_VERSION,
    CLASSIFICATION_SCHEMA_VERSION,
    LINK_SCHEMA_VERSION,
    PROMPT_VERSION,
    REQUIRED_DIGEST,
    REQUIRED_MODEL,
    RUN_ID,
    SELECTION_SEED,
)
from ch5_supp_wfs.paths import EXPERIMENT_DIR, REPO_ROOT, WORKBOOK

ARMS = ("W", "F", "S")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def latest_by_unit(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        out[str(row["unit_id"])] = row
    return out


def macro_f1(pairs: list[tuple[str, str]]) -> float | None:
    labels = sorted({gold for gold, _pred in pairs} | {pred for _gold, pred in pairs})
    if len(labels) < 2 or not pairs:
        return None
    scores = []
    for label in labels:
        tp = sum(1 for gold, pred in pairs if gold == label and pred == label)
        fp = sum(1 for gold, pred in pairs if gold != label and pred == label)
        fn = sum(1 for gold, pred in pairs if gold == label and pred != label)
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        scores.append(0.0 if prec + rec == 0 else 2 * prec * rec / (prec + rec))
    return sum(scores) / len(scores)


def classification_metrics(built: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_unit = latest_by_unit(rows)
    humans = {item["source_occurrence_id"]: item for item in built}
    report: dict[str, Any] = {}
    assignments: dict[str, dict[str, dict[str, str | None]]] = defaultdict(dict)
    for arm in ARMS:
        n = len(built)
        valid = 0
        exact = {"role": 0, "domain": 0, "intent": 0}
        determinate = {"role": 0, "domain": 0, "intent": 0}
        cond_ok = {"role": 0, "domain": 0, "intent": 0}
        f1_pairs: dict[str, list[tuple[str, str]]] = {"role": [], "domain": [], "intent": []}
        for item in built:
            rec = by_unit.get(f"classify:{item['source_occurrence_id']}:{arm}")
            parsed = (rec or {}).get("parsed_response") or {}
            ok = rec is not None and rec.get("final_execution_status") == "completed"
            valid += int(ok)
            for axis in ("role", "domain", "intent"):
                pred = None
                det = False
                if ok:
                    block = parsed.get(axis) or {}
                    det = bool((rec.get("determinate") or {}).get(axis))
                    pred = block.get("value") if det else None
                assignments[item["source_occurrence_id"]].setdefault(axis, {})
                assignments[item["source_occurrence_id"]][axis][arm] = pred
                gold = humans[item["source_occurrence_id"]][f"human_{axis}"]
                if ok and pred == gold:
                    exact[axis] += 1
                if ok and det:
                    determinate[axis] += 1
                    if pred == gold:
                        cond_ok[axis] += 1
                    if pred and gold:
                        f1_pairs[axis].append((str(gold), str(pred)))
        report[arm] = {
            "n": n,
            "valid_executions": valid,
            "by_axis": {
                axis: {
                    "determinate": determinate[axis],
                    "coverage": determinate[axis] / n if n else 0,
                    "exact_agreement": exact[axis] / n if n else 0,
                    "conditional_agreement": (
                        cond_ok[axis] / determinate[axis] if determinate[axis] else None
                    ),
                    "macro_f1": macro_f1(f1_pairs[axis]),
                }
                for axis in ("role", "domain", "intent")
            },
        }
    deltas = {}
    for left, right, name in (("W", "F", "F-W"), ("F", "S", "S-F"), ("W", "S", "S-W")):
        improved = regressed = unchanged = 0
        for occ, axes in assignments.items():
            for axis, arms in axes.items():
                gold = humans[occ][f"human_{axis}"]
                a = arms.get(left)
                b = arms.get(right)
                a_ok = a == gold
                b_ok = b == gold
                if b_ok and not a_ok:
                    improved += 1
                elif a_ok and not b_ok:
                    regressed += 1
                else:
                    unchanged += 1
        deltas[name] = {
            "improved": improved,
            "regressed": regressed,
            "unchanged": unchanged,
        }
    report["paired_deltas"] = deltas
    report["assignments"] = assignments
    return report


def ovg_metrics(built: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_unit = latest_by_unit(rows)
    humans = {item["source_occurrence_id"]: item for item in built}
    report: dict[str, Any] = {}
    routes: dict[str, dict[str, str | None]] = defaultdict(dict)
    for arm in ARMS:
        n = len(built)
        valid = 0
        exact = 0
        item_ok = 0
        item_n = 0
        abstain = 0
        per_class: dict[str, Counter[str]] = defaultdict(Counter)
        for item in built:
            rec = by_unit.get(f"ovg:{item['source_occurrence_id']}:{arm}")
            gold = item["human_reference_decision"]
            pred = None
            ok = rec is not None and rec.get("final_execution_status") == "completed"
            valid += int(ok)
            if ok:
                pred = rec.get("routing")
                if pred in {None, "uncertain", "insufficient_information"}:
                    abstain += 1
                if pred == gold:
                    exact += 1
                if gold == "reference_item":
                    item_n += 1
                    if rec.get("selected_reference_item_id") == item.get("human_reference_item_id"):
                        item_ok += 1
                if pred:
                    key = "tp" if pred == gold else "fp"
                    per_class[pred][key] += 1
                    if pred != gold:
                        per_class[gold]["fn"] += 1
                else:
                    per_class[gold]["fn"] += 1
            routes[item["source_occurrence_id"]][arm] = pred
        class_rows = {}
        for label, counts in per_class.items():
            tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
            prec = tp / (tp + fp) if (tp + fp) else None
            rec_v = tp / (tp + fn) if (tp + fn) else None
            f1 = None
            if prec is not None and rec_v is not None and prec + rec_v:
                f1 = 2 * prec * rec_v / (prec + rec_v)
            class_rows[label] = {"precision": prec, "recall": rec_v, "f1": f1}
        report[arm] = {
            "n": n,
            "valid_executions": valid,
            "routing_accuracy": exact / n if n else 0,
            "reference_item_selection_accuracy": item_ok / item_n if item_n else None,
            "abstention_or_nondecision": abstain,
            "per_class": class_rows,
        }
    deltas = {}
    for left, right, name in (("W", "F", "F-W"), ("F", "S", "S-F"), ("W", "S", "S-W")):
        improved = regressed = unchanged = 0
        for occ, arms in routes.items():
            gold = humans[occ]["human_reference_decision"]
            a_ok = arms.get(left) == gold
            b_ok = arms.get(right) == gold
            if b_ok and not a_ok:
                improved += 1
            elif a_ok and not b_ok:
                regressed += 1
            else:
                unchanged += 1
        deltas[name] = {"improved": improved, "regressed": regressed, "unchanged": unchanged}
    report["paired_deltas"] = deltas
    report["routes"] = routes
    return report


def link_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_unit = latest_by_unit(rows)
    proposed = {"same_upload": 0, "cross_repository": 0}
    asserted = {"W": 0, "F": 0, "S": 0}
    abstained = {"W": 0, "F": 0, "S": 0}
    triples: dict[tuple[str, str, str], dict[str, str | None]] = defaultdict(dict)
    for rec in by_unit.values():
        scope = rec.get("candidate_scope")
        arm = rec.get("arm")
        if scope in proposed and arm == "W":
            proposed[scope] += len(rec.get("derived") or [])
        for item in rec.get("derived") or []:
            relation = None
            derived = item.get("derived") or {}
            relation = derived.get("relation")
            decision = derived.get("decision_outcome")
            key = (rec["source_occurrence_id"], item.get("candidate_occurrence_id"), scope)
            triples[key][arm] = relation or decision
            if relation:
                asserted[arm] += 1
            elif decision == "abstain" or relation is None:
                abstained[arm] += 1
    disagree = 0
    for arms in triples.values():
        vals = {arms.get(arm) for arm in ARMS}
        if len(vals) > 1:
            disagree += 1
    return {
        "candidates_proposed": proposed,
        "relations_asserted": asserted,
        "abstained": abstained,
        "triples_disagreement_n": disagree,
        "human_pairwise_gold": "unavailable",
        "triples": {f"{a}|{b}|{c}": v for (a, b, c), v in triples.items()},
    }


def write_review_file(
    built: list[dict[str, Any]],
    pools: list[dict[str, Any]],
    link_rows: list[dict[str, Any]],
    ovg_rows: list[dict[str, Any]],
) -> Path:
    humans = {item["source_occurrence_id"]: item for item in built}
    pool_by = {item["source_occurrence_id"]: item for item in pools}
    links = link_metrics(link_rows)
    ovg = latest_by_unit(ovg_rows)
    scored: list[dict[str, Any]] = []
    for key, arms in links["triples"].items():
        source_id, cand_id, scope = key.split("|")
        source = humans[source_id]
        pool = pool_by[source_id]
        meta = next(
            (
                item
                for item in (pool.get(scope) or [])
                if item.get("occurrence_id") == cand_id
            ),
            {},
        )
        ovg_w = (ovg.get(f"ovg:{source_id}:W") or {}).get("routing")
        no_ovg = ovg_w not in {"reference_item"}
        disagree = len({arms.get(arm) for arm in ARMS}) > 1
        wording_score = meta.get("score") or 0
        score = (
            4 * int(disagree)
            + 3 * int(no_ovg and any(arms.get(arm) not in {None, "abstain", "doesNotMatch"} for arm in ("F", "S")))
            + 2 * int(wording_score >= 0.35 and disagree)
            + int(wording_score < 0.15 and any(arms.get(arm) not in {None, "abstain", "doesNotMatch"} for arm in ("F", "S")))
        )
        scored.append(
            {
                "source_occurrence_id": source_id,
                "source_form": source["form_name"],
                "source_section": source["section_name"],
                "source_question": source["question_text"],
                "candidate_occurrence_id": cand_id,
                "candidate_form": meta.get("form"),
                "candidate_section": meta.get("section"),
                "candidate_question": meta.get("wording"),
                "candidate_scope": scope,
                "W_relation": arms.get("W") or "",
                "F_relation": arms.get("F") or "",
                "S_relation": arms.get("S") or "",
                "W_evidence": "",
                "F_evidence": "",
                "S_evidence": "",
                "human_relation": "",
                "human_notes": "",
                "_score": score,
            }
        )
    scored.sort(key=lambda item: (-item["_score"], item["source_occurrence_id"], item["candidate_occurrence_id"]))
    path = EXPERIMENT_DIR / "repository_link_manual_review_10.csv"
    fields = [
        "source_occurrence_id",
        "source_form",
        "source_section",
        "source_question",
        "candidate_occurrence_id",
        "candidate_form",
        "candidate_section",
        "candidate_question",
        "candidate_scope",
        "W_relation",
        "F_relation",
        "S_relation",
        "W_evidence",
        "F_evidence",
        "S_evidence",
        "human_relation",
        "human_notes",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in scored[:10]:
            writer.writerow({key: row.get(key, "") for key in fields})
    return path


def write_tables(
    built: list[dict[str, Any]],
    clf: dict[str, Any],
    ovg: dict[str, Any],
    links: dict[str, Any],
) -> None:
    summary_path = EXPERIMENT_DIR / "results_summary.csv"
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["task", "arm", "metric", "value", "note"],
        )
        writer.writeheader()
        for arm in ARMS:
            writer.writerow(
                {
                    "task": "classification",
                    "arm": arm,
                    "metric": "valid_executions",
                    "value": clf[arm]["valid_executions"],
                    "note": f"n={clf[arm]['n']}",
                }
            )
            for axis, metrics in clf[arm]["by_axis"].items():
                for key, value in metrics.items():
                    writer.writerow(
                        {
                            "task": "classification",
                            "arm": arm,
                            "metric": f"{axis}.{key}",
                            "value": value,
                            "note": "challenge set; not a population estimate",
                        }
                    )
            for key, value in ovg[arm].items():
                if key == "per_class":
                    continue
                writer.writerow(
                    {
                        "task": "ovg_routing",
                        "arm": arm,
                        "metric": key,
                        "value": value if not isinstance(value, dict) else json.dumps(value),
                        "note": "challenge set",
                    }
                )
        for name, delta in clf["paired_deltas"].items():
            for key, value in delta.items():
                writer.writerow(
                    {
                        "task": "classification_paired",
                        "arm": name,
                        "metric": key,
                        "value": value,
                        "note": "axis-level pairs (role+domain+intent)",
                    }
                )
        for name, delta in ovg["paired_deltas"].items():
            for key, value in delta.items():
                writer.writerow(
                    {
                        "task": "ovg_paired",
                        "arm": name,
                        "metric": key,
                        "value": value,
                        "note": "occurrence-level routing",
                    }
                )
    paired_path = EXPERIMENT_DIR / "paired_wfs_changes.csv"
    with paired_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "source_occurrence_id",
                "task",
                "axis_or_scope",
                "comparison",
                "change",
                "left",
                "right",
                "human",
            ],
        )
        writer.writeheader()
        humans = {item["source_occurrence_id"]: item for item in built}
        for occ, axes in clf["assignments"].items():
            for axis, arms in axes.items():
                gold = humans[occ][f"human_{axis}"]
                for left, right, name in (("W", "F", "F-W"), ("F", "S", "S-F"), ("W", "S", "S-W")):
                    a_ok = arms.get(left) == gold
                    b_ok = arms.get(right) == gold
                    change = "unchanged"
                    if b_ok and not a_ok:
                        change = "improved"
                    elif a_ok and not b_ok:
                        change = "regressed"
                    writer.writerow(
                        {
                            "source_occurrence_id": occ,
                            "task": "classification",
                            "axis_or_scope": axis,
                            "comparison": name,
                            "change": change,
                            "left": arms.get(left),
                            "right": arms.get(right),
                            "human": gold,
                        }
                    )
        for occ, arms in ovg["routes"].items():
            gold = humans[occ]["human_reference_decision"]
            for left, right, name in (("W", "F", "F-W"), ("F", "S", "S-F"), ("W", "S", "S-W")):
                a_ok = arms.get(left) == gold
                b_ok = arms.get(right) == gold
                change = "unchanged"
                if b_ok and not a_ok:
                    change = "improved"
                elif a_ok and not b_ok:
                    change = "regressed"
                writer.writerow(
                    {
                        "source_occurrence_id": occ,
                        "task": "ovg_routing",
                        "axis_or_scope": "routing",
                        "comparison": name,
                        "change": change,
                        "left": arms.get(left),
                        "right": arms.get(right),
                        "human": gold,
                    }
                )
    case_path = EXPERIMENT_DIR / "case_level_results.csv"
    with case_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "source_occurrence_id",
                "human_role",
                "human_domain",
                "human_intent",
                "human_reference_decision",
                "W_role",
                "F_role",
                "S_role",
                "W_domain",
                "F_domain",
                "S_domain",
                "W_intent",
                "F_intent",
                "S_intent",
                "W_routing",
                "F_routing",
                "S_routing",
            ],
        )
        writer.writeheader()
        for item in built:
            occ = item["source_occurrence_id"]
            writer.writerow(
                {
                    "source_occurrence_id": occ,
                    "human_role": item["human_role"],
                    "human_domain": item["human_domain"],
                    "human_intent": item["human_intent"],
                    "human_reference_decision": item["human_reference_decision"],
                    "W_role": clf["assignments"][occ]["role"].get("W"),
                    "F_role": clf["assignments"][occ]["role"].get("F"),
                    "S_role": clf["assignments"][occ]["role"].get("S"),
                    "W_domain": clf["assignments"][occ]["domain"].get("W"),
                    "F_domain": clf["assignments"][occ]["domain"].get("F"),
                    "S_domain": clf["assignments"][occ]["domain"].get("S"),
                    "W_intent": clf["assignments"][occ]["intent"].get("W"),
                    "F_intent": clf["assignments"][occ]["intent"].get("F"),
                    "S_intent": clf["assignments"][occ]["intent"].get("S"),
                    "W_routing": ovg["routes"][occ].get("W"),
                    "F_routing": ovg["routes"][occ].get("F"),
                    "S_routing": ovg["routes"][occ].get("S"),
                }
            )


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
    except Exception:
        return "unavailable"


def write_manifest(
    built: list[dict[str, Any]],
    model: LoadedReferenceModel,
    pools: list[dict[str, Any]],
) -> Path:
    cohort_path = EXPERIMENT_DIR / "cohort.csv"
    pool_path = EXPERIMENT_DIR / "candidate_pools.jsonl"
    payload = {
        "run_id": RUN_ID,
        "timestamp": datetime.now(UTC).isoformat(),
        "git_commit": git_commit(),
        "model_name": REQUIRED_MODEL,
        "model_digest": REQUIRED_DIGEST,
        "temperature": 0,
        "think": False,
        "max_output_tokens": 3000,
        "context_length": 8192,
        "prompt_version": PROMPT_VERSION,
        "schema_versions": {
            "classification": CLASSIFICATION_SCHEMA_VERSION,
            "ovg_alignment": ALIGNMENT_SCHEMA_VERSION,
            "repository_link": LINK_SCHEMA_VERSION,
        },
        "ovg_reference_model_version": model.binding.framework_version,
        "ovg_reference_model_hash": model.binding.workbook_checksum,
        "classification_vocabulary": {
            "roles": sorted(model.roles),
            "domains": sorted(model.domains),
            "intents": sorted(model.intents),
            "role_hash": hash_mapping({"roles": sorted(model.roles)}),
            "domain_hash": hash_mapping({"domains": sorted(model.domains)}),
            "intent_hash": hash_mapping({"intents": sorted(model.intents)}),
        },
        "cohort_hash": hash_file(cohort_path) if cohort_path.is_file() else None,
        "candidate_pool_hash": hash_file(pool_path) if pool_path.is_file() else None,
        "selection_seed": SELECTION_SEED,
        "software": {
            "package": "ch5_llm_semantics",
            "supplement": "ch5_supp_wfs",
            "workbook_path": str(WORKBOOK),
            "python": sys.version.split()[0],
            "platform": sys.platform,
        },
        "n_cases": len(built),
        "n_candidate_pools": len(pools),
    }
    path = EXPERIMENT_DIR / "run_manifest.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def write_reports(built: list[dict[str, Any]], clf: dict[str, Any], ovg: dict[str, Any], links: dict[str, Any]) -> None:
    composition = Counter(item["human_reference_decision"] for item in built)
    tech = [
        "# Technical report — supplementary W/F/S repository experiment",
        "",
        f"Run ID: `{RUN_ID}`",
        "",
        "## Scope",
        "",
        "This is a compact supplementary challenge set. It does not replace historical Stage A–D "
        "work and does not validate the superseded run "
        "`ch5_llm_retrospective_reviewed_v1-ollama-qwen3.6-27b`.",
        "",
        "## Cohort",
        "",
        f"n={len(built)}. OpenClinica only. All cases are outside the failed 22-pair field set.",
        f"Reviewer A routing composition: {dict(composition)}.",
        "Labels were not altered to balance the routing outcomes.",
        "Reviewer A is the scored human reference.",
        "",
        "## Representations",
        "",
        "W/F/S reuse `ch5-projections-1.0.0`. F and S are serialisations of one canonical fact "
        "inventory. The run is blocked if any selected case fails `facts(F)==facts(S)`.",
        "",
        "## Model",
        "",
        f"`{REQUIRED_MODEL}` digest `{REQUIRED_DIGEST}`, temperature 0, think false, "
        "structured JSON, max_output_tokens=3000.",
        "",
        "## Tasks",
        "",
        "Classification uses Classification_Vocab only. OVG candidate pools are wording-TF-IDF "
        "and identical across W/F/S. Repository candidate pools are likewise fixed before "
        "assessment. Correspondence relations are derived from frozen D1–D6/D4q predicates, "
        "not taken from free-text relation tokens.",
        "",
        "## Classification",
        "",
        json.dumps({arm: clf[arm] for arm in ARMS}, indent=2),
        "",
        f"Paired deltas (axis-level): {json.dumps(clf['paired_deltas'])}",
        "",
        "## OVG routing",
        "",
        json.dumps({arm: ovg[arm] for arm in ARMS}, indent=2),
        "",
        f"Paired deltas: {json.dumps(ovg['paired_deltas'])}",
        "",
        "## Repository links",
        "",
        "No independently adjudicated question-to-question gold was located for these pairs. "
        "Outputs are descriptive. `repository_link_manual_review_10.csv` is for later human review.",
        json.dumps({k: v for k, v in links.items() if k != "triples"}, indent=2),
        "",
        "## Limitations",
        "",
        "- Not a population sample; no prevalence claims.",
        "- LLM-declared `vocabulary_gap` is recorded but is not a governed gap finding (DL-091).",
        "- Dimensions lacking reference-side evidence are not scored against the LLM.",
        "- The failed 22-pair run remains superseded technical evidence only.",
    ]
    (EXPERIMENT_DIR / "technical_report.md").write_text("\n".join(tech) + "\n", encoding="utf-8")


def terminal_summary(
    built: list[dict[str, Any]],
    clf: dict[str, Any],
    ovg: dict[str, Any],
    links: dict[str, Any],
    parity_ok: bool,
) -> str:
    composition = Counter(item["human_reference_decision"] for item in built)
    valid = {arm: clf[arm]["valid_executions"] for arm in ARMS}
    lines = [
        "=== ch5 supplementary W/F/S summary ===",
        f"cohort n={len(built)} composition={dict(composition)}",
        f"F/S parity={'PASS' if parity_ok else 'FAIL'}",
        f"valid executions classification W/F/S={valid}",
        f"valid executions OVG W/F/S={{'W': {ovg['W']['valid_executions']}, 'F': {ovg['F']['valid_executions']}, 'S': {ovg['S']['valid_executions']}}}",
        f"classification exact agreement role W/F/S="
        f"{[clf[arm]['by_axis']['role']['exact_agreement'] for arm in ARMS]}",
        f"OVG routing accuracy W/F/S={[ovg[arm]['routing_accuracy'] for arm in ARMS]}",
        f"same-upload candidates proposed={links['candidates_proposed']['same_upload']}",
        f"cross-repository candidates proposed={links['candidates_proposed']['cross_repository']}",
        f"W->F classification improved/regressed="
        f"{clf['paired_deltas']['F-W']['improved']}/{clf['paired_deltas']['F-W']['regressed']}",
        f"F->S classification improved/regressed="
        f"{clf['paired_deltas']['S-F']['improved']}/{clf['paired_deltas']['S-F']['regressed']}",
        f"W->F OVG improved/regressed="
        f"{ovg['paired_deltas']['F-W']['improved']}/{ovg['paired_deltas']['F-W']['regressed']}",
        f"F->S OVG improved/regressed="
        f"{ovg['paired_deltas']['S-F']['improved']}/{ovg['paired_deltas']['S-F']['regressed']}",
        f"technical_report={EXPERIMENT_DIR / 'technical_report.md'}",
        "limitations: compact challenge set; no population claims; no Q-Q human gold; "
        "failed 22-pair run not reused; LLM vocabulary_gap is not a governed finding.",
    ]
    return "\n".join(lines)


def build_candidate_renderings(
    pools: list[dict[str, Any]],
    oc_index: dict[tuple[str, str], list[dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    by_occ: dict[str, SourceOccurrence] = {}
    for hits in oc_index.values():
        for hit in hits:
            occ = hit["occurrence"]
            by_occ[occ.occurrence_id] = occ
    renderings: dict[str, dict[str, Any]] = {}
    wanted: set[str] = set()
    for pool in pools:
        for scope in ("same_upload", "cross_repository"):
            for item in pool.get(scope) or []:
                wanted.add(item["occurrence_id"])
    for occ_id in wanted:
        occ = by_occ.get(occ_id)
        if occ is None:
            continue
        inventory = FactInventory(build_inventory(occ))
        renderings[occ_id] = {
            "W": render_arm(inventory, Condition.W),
            "F": render_arm(inventory, Condition.F),
            "S": render_arm(inventory, Condition.S),
        }
    return renderings
