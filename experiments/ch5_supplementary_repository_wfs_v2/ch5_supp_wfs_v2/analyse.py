"""Analyse combined W/F/S outputs for the v2 supplementary run."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ovg_crf_mapper.provenance.hashing import hash_file, hash_mapping

from ch5_supp_wfs_v2 import (
    NUM_CTX,
    NUM_PREDICT,
    PROMPT_VERSION,
    REQUIRED_MODEL,
    RUN_ID,
    SCHEMA_VERSION,
    SELECTION_SEED,
    TEMPERATURE,
)
from ch5_supp_wfs_v2.paths import REPO_ROOT, V1_DIR, V2_DIR, WORKBOOK

ARMS = ("W", "F", "S")
DIM_SUPPORT = {
    "D1": ("preferred_label", "definition"),
    "D2": ("subject",),
    "D3": ("observation_mode",),
    "D4": ("datatype",),
    "D5": ("temporal_frame",),
    "D6": ("applicability",),
}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def latest_by_key(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        out[(row["source_occurrence_id"], row["arm"])] = row
    return out


def load_audit() -> dict[str, dict[str, str]]:
    path = V2_DIR / "ovg_reference_information_audit.csv"
    if not path.is_file():
        path = V1_DIR / "ovg_reference_information_audit.csv"
    rows: dict[str, dict[str, str]] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows[row["reference_item_id"]] = row
    return rows


def classification_metrics(built: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    by = latest_by_key(rows)
    humans = {item["source_occurrence_id"]: item for item in built}
    report: dict[str, Any] = {}
    assignments: dict[str, dict[str, dict[str, str | None]]] = defaultdict(dict)
    for arm in ARMS:
        n = len(built)
        valid = 0
        exact = {"role": 0, "domain": 0, "intent": 0}
        determinate = {"role": 0, "domain": 0, "intent": 0}
        cond_ok = {"role": 0, "domain": 0, "intent": 0}
        for item in built:
            rec = by.get((item["source_occurrence_id"], arm))
            parsed = ((rec or {}).get("parsed_response") or {}).get("classification") or {}
            ok = rec is not None and rec.get("final_execution_status") == "completed"
            valid += int(ok)
            for axis in ("role", "domain", "intent"):
                pred = None
                det = False
                if ok:
                    det = bool((rec.get("determinate") or {}).get(axis))
                    raw = parsed.get(axis)
                    if isinstance(raw, dict):
                        pred = raw.get("value") if det else None
                    else:
                        pred = raw if det else None
                assignments[item["source_occurrence_id"]].setdefault(axis, {})
                assignments[item["source_occurrence_id"]][axis][arm] = pred
                gold = humans[item["source_occurrence_id"]][f"human_{axis}"]
                if ok and pred == gold:
                    exact[axis] += 1
                if ok and det:
                    determinate[axis] += 1
                    if pred == gold:
                        cond_ok[axis] += 1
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
    report["assignments"] = assignments
    return report


def ovg_metrics(built: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    by = latest_by_key(rows)
    humans = {item["source_occurrence_id"]: item for item in built}
    audit = load_audit()
    report: dict[str, Any] = {}
    routes: dict[str, dict[str, str | None]] = defaultdict(dict)
    dim_supported: dict[str, dict[str, int]] = {arm: Counter() for arm in ARMS}
    for arm in ARMS:
        n = len(built)
        valid = exact = item_ok = item_n = abstain = 0
        for item in built:
            rec = by.get((item["source_occurrence_id"], arm))
            gold = item["human_reference_decision"]
            pred = None
            ok = rec is not None and rec.get("final_execution_status") == "completed"
            valid += int(ok)
            ovg = ((rec or {}).get("parsed_response") or {}).get("ovg") or {}
            if ok:
                pred = ovg.get("routing")
                if pred in {None, "uncertain"}:
                    abstain += 1
                if pred == gold:
                    exact += 1
                if gold == "reference_item":
                    item_n += 1
                    if ovg.get("selected_id") == item.get("human_reference_item_id"):
                        item_ok += 1
                if pred == "reference_item" and ovg.get("selected_id"):
                    status = audit.get(ovg["selected_id"]) or {}
                    for dim, fields in DIM_SUPPORT.items():
                        if all(status.get(field) in {"explicit", "derivable"} for field in fields):
                            dim_supported[arm][f"{dim}:{ovg.get(dim.lower())}"] += 1
            routes[item["source_occurrence_id"]][arm] = pred
        report[arm] = {
            "n": n,
            "valid_executions": valid,
            "routing_accuracy": exact / n if n else 0,
            "reference_item_selection_accuracy": item_ok / item_n if item_n else None,
            "abstention_or_uncertain": abstain,
            "supported_dimension_states": dict(dim_supported[arm]),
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


def link_metrics(built: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    by = latest_by_key(rows)
    selected = {"same_form": Counter(), "cross_repository": Counter()}
    relations = {"same_form": Counter(), "cross_repository": Counter()}
    abstained = {"same_form": Counter(), "cross_repository": Counter()}
    disagreements = {"same_form": 0, "cross_repository": 0}
    no_ovg_but_repo: list[str] = []
    triples: dict[tuple[str, str], dict[str, str | None]] = defaultdict(dict)
    for item in built:
        occ = item["source_occurrence_id"]
        ovg_none = True
        for arm in ARMS:
            rec = by.get((occ, arm))
            parsed = (rec or {}).get("parsed_response") or {}
            routing = (parsed.get("ovg") or {}).get("routing")
            if routing == "reference_item":
                ovg_none = False
            for scope in ("same_form", "cross_repository"):
                block = parsed.get(scope) or {}
                action = block.get("action")
                relation = block.get("relation")
                triples[(occ, scope)][arm] = relation if action == "select" else "abstain"
                if rec and rec.get("final_execution_status") == "completed":
                    if action == "select":
                        selected[scope][arm] += 1
                        relations[scope][str(relation)] += 1
                    else:
                        abstained[scope][arm] += 1
        if ovg_none:
            for scope in ("same_form", "cross_repository"):
                vals = {triples[(occ, scope)].get(arm) for arm in ARMS}
                if any(val not in {None, "abstain", "doesNotMatch"} for val in vals):
                    no_ovg_but_repo.append(occ)
                    break
    for scope in ("same_form", "cross_repository"):
        for occ_scope, arms in triples.items():
            if occ_scope[1] != scope:
                continue
            if len({arms.get(arm) for arm in ARMS}) > 1:
                disagreements[scope] += 1
    return {
        "selected": {k: dict(v) for k, v in selected.items()},
        "relations_asserted": {k: dict(v) for k, v in relations.items()},
        "abstained": {k: dict(v) for k, v in abstained.items()},
        "wfs_disagreements": disagreements,
        "no_ovg_match_but_plausible_repository": sorted(set(no_ovg_but_repo)),
        "human_pairwise_gold": "unavailable",
        "triples": {f"{a}|{b}": v for (a, b), v in triples.items()},
    }


def write_review_file(built: list[dict[str, Any]], pools: dict[str, Any], rows: list[dict[str, Any]]) -> Path:
    humans = {item["source_occurrence_id"]: item for item in built}
    by = latest_by_key(rows)
    scored: list[dict[str, Any]] = []
    for item in built:
        occ = item["source_occurrence_id"]
        pool = pools[occ]
        recs = {arm: by.get((occ, arm)) for arm in ARMS}
        ovg_none = all(
            ((recs[arm] or {}).get("parsed_response") or {}).get("ovg", {}).get("routing") != "reference_item"
            for arm in ARMS
        )
        for scope, pool_key in (("same_form", "same_upload"), ("cross_repository", "cross_repository")):
            blocks = {
                arm: ((recs[arm] or {}).get("parsed_response") or {}).get(scope) or {}
                for arm in ARMS
            }
            ids = {blocks[arm].get("candidate_id") for arm in ARMS if blocks[arm].get("action") == "select"}
            if not ids:
                continue
            for cand_id in ids:
                meta = next((row for row in pool.get(pool_key) or [] if row.get("occurrence_id") == cand_id), {})
                rels = {arm: (blocks[arm].get("relation") if blocks[arm].get("candidate_id") == cand_id else "abstain") for arm in ARMS}
                disagree = len(set(rels.values())) > 1
                score = (
                    4 * int(disagree)
                    + 3 * int(ovg_none and any(rels[arm] not in {"abstain", "doesNotMatch", None} for arm in ("F", "S")))
                    + 2 * int((meta.get("score") or 0) >= 0.35 and disagree)
                )
                scored.append(
                    {
                        "source_occurrence_id": occ,
                        "source_form": item["form_name"],
                        "source_section": item["section_name"],
                        "source_question": item["question_text"],
                        "candidate_occurrence_id": cand_id,
                        "candidate_form": meta.get("form"),
                        "candidate_section": meta.get("section"),
                        "candidate_question": meta.get("wording"),
                        "candidate_scope": scope,
                        "W_relation": rels.get("W") or "",
                        "F_relation": rels.get("F") or "",
                        "S_relation": rels.get("S") or "",
                        "W_evidence": json.dumps(((recs["W"] or {}).get("parsed_response") or {}).get(scope, {}).get("evidence") or []),
                        "F_evidence": json.dumps(((recs["F"] or {}).get("parsed_response") or {}).get(scope, {}).get("evidence") or []),
                        "S_evidence": json.dumps(((recs["S"] or {}).get("parsed_response") or {}).get(scope, {}).get("evidence") or []),
                        "human_relation": "",
                        "human_notes": "",
                        "_score": score,
                    }
                )
    if len(scored) < 10:
        seen = {(row["source_occurrence_id"], row["candidate_occurrence_id"], row["candidate_scope"]) for row in scored}
        extras: list[dict[str, Any]] = []
        for item in built:
            occ = item["source_occurrence_id"]
            pool = pools[occ]
            recs = {arm: by.get((occ, arm)) for arm in ARMS}
            human_no_ovg = item.get("human_reference_decision") != "reference_item"
            model_no_ovg = all(
                ((recs[arm] or {}).get("parsed_response") or {}).get("ovg", {}).get("routing") != "reference_item"
                for arm in ARMS
            )
            for scope, pool_key in (("same_form", "same_upload"), ("cross_repository", "cross_repository")):
                for meta in pool.get(pool_key) or []:
                    cand_id = meta.get("occurrence_id")
                    key = (occ, cand_id, scope)
                    if cand_id is None or key in seen:
                        continue
                    blocks = {
                        arm: ((recs[arm] or {}).get("parsed_response") or {}).get(scope) or {}
                        for arm in ARMS
                    }
                    extras.append(
                        {
                            "source_occurrence_id": occ,
                            "source_form": item["form_name"],
                            "source_section": item["section_name"],
                            "source_question": item["question_text"],
                            "candidate_occurrence_id": cand_id,
                            "candidate_form": meta.get("form"),
                            "candidate_section": meta.get("section"),
                            "candidate_question": meta.get("wording"),
                            "candidate_scope": scope,
                            "W_relation": blocks["W"].get("relation") or "abstain",
                            "F_relation": blocks["F"].get("relation") or "abstain",
                            "S_relation": blocks["S"].get("relation") or "abstain",
                            "W_evidence": json.dumps(blocks["W"].get("evidence") or []),
                            "F_evidence": json.dumps(blocks["F"].get("evidence") or []),
                            "S_evidence": json.dumps(blocks["S"].get("evidence") or []),
                            "human_relation": "",
                            "human_notes": "",
                            "_score": (
                                5 * int(human_no_ovg)
                                + 3 * int(model_no_ovg)
                                + 2 * float(meta.get("score") or 0)
                                + int(scope == "same_form")
                            ),
                        }
                    )
                    seen.add(key)
        extras.sort(key=lambda row: (-row["_score"], row["source_occurrence_id"]))
        scored.extend(extras)
    scored.sort(key=lambda row: (-row["_score"], row["source_occurrence_id"]))
    path = V2_DIR / "repository_link_manual_review_10.csv"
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


def write_tables(built: list[dict[str, Any]], clf: dict[str, Any], ovg: dict[str, Any], links: dict[str, Any]) -> None:
    with (V2_DIR / "results_summary.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["task", "arm", "metric", "value", "note"])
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
                if key == "supported_dimension_states":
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
    with (V2_DIR / "paired_wfs_changes.csv").open("w", encoding="utf-8", newline="") as handle:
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
    with (V2_DIR / "case_level_results.csv").open("w", encoding="utf-8", newline="") as handle:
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
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
    except Exception:
        return "unavailable"


def write_manifest(
    built: list[dict[str, Any]],
    model: Any,
    pools: dict[str, Any],
    digest: str,
    gpu: dict[str, Any],
    n_cases: int,
) -> Path:
    cohort_path = V2_DIR / "cohort.csv"
    pool_path = V2_DIR / "candidate_pools.jsonl"
    payload = {
        "run_id": RUN_ID,
        "timestamp": datetime.now(UTC).isoformat(),
        "git_commit": git_commit(),
        "model_name": REQUIRED_MODEL,
        "model_digest": digest,
        "scientific_status": "primary_supplementary_run",
        "superseded_runs": {
            "ch5_supplementary_repository_wfs_v1-ollama-qwen3.6-27b": "superseded_technical_run",
            "ch5_supplementary_repository_wfs_v1-ollama-qwen3.8b": "superseded_technical_run",
        },
        "temperature": TEMPERATURE,
        "think": False,
        "num_ctx": NUM_CTX,
        "num_predict": NUM_PREDICT,
        "num_parallel": 1,
        "keep_alive": -1,
        "flash_attention": "requested_via_OLLAMA_FLASH_ATTENTION",
        "prompt_version": PROMPT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "gpu": gpu,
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
        "n_cases": n_cases,
        "n_calls": n_cases * 3,
        "software": {
            "package": "ch5_llm_semantics",
            "supplement": "ch5_supp_wfs_v2",
            "workbook_path": str(WORKBOOK),
            "python": sys.version.split()[0],
            "platform": sys.platform,
        },
        "n_candidate_pools": len(pools),
    }
    path = V2_DIR / "run_manifest.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def write_reports(
    built: list[dict[str, Any]],
    clf: dict[str, Any],
    ovg: dict[str, Any],
    links: dict[str, Any],
    digest: str,
    n_cases: int,
) -> None:
    composition = Counter(item["human_reference_decision"] for item in built)
    compact_note = (
        "This is a compact supplementary challenge set."
        if n_cases < 30
        else "This is a 30-occurrence supplementary challenge set."
    )
    tech = [
        "# Technical report — supplementary W/F/S repository experiment v2",
        "",
        f"Run ID: `{RUN_ID}`",
        "",
        "## Scope",
        "",
        "This experiment tests whether a practical local LLM can use W/F/S representations "
        "for CRF classification, OVG alignment, and repository semantic discovery. "
        "It is not a model-comparison study. The 27B and 8B v1 executions remain "
        "`scientific_status = superseded_technical_run` and are not compared here.",
        "",
        "## Cohort",
        "",
        f"n={n_cases}. OpenClinica only. All cases are outside the failed 22-pair field set. "
        f"{compact_note} Reviewer A routing composition: {dict(composition)}.",
        "Reviewer A is the scored human reference. Labels were not altered to force balance.",
        "",
        "## Representations",
        "",
        "W/F/S reuse `ch5-projections-1.0.0`. F and S are serialisations of one canonical fact "
        "inventory. The run is blocked if any selected case fails `facts(F)==facts(S)`.",
        "",
        "## Model",
        "",
        f"`{REQUIRED_MODEL}` digest `{digest}` recorded from local `/api/tags` immediately "
        f"before inference. temperature={TEMPERATURE}, think=false, num_ctx={NUM_CTX}, "
        f"num_predict={NUM_PREDICT}, one request at a time, keep_alive=-1.",
        "",
        "## Call design",
        "",
        "Exactly one combined structured JSON call per occurrence per arm "
        f"({n_cases} × 3 = {n_cases * 3} calls). Candidate pools were trimmed to ≤3 OVG, "
        "≤3 same-form, and ≤3 cross-repository items, generated before the LLM, with "
        "identical IDs across W/F/S.",
        "",
        "## Classification",
        "",
        json.dumps({arm: clf[arm] for arm in ARMS}, indent=2),
        "",
        f"Paired deltas (axis-level): {json.dumps(clf['paired_deltas'])}",
        "",
        "## OVG routing",
        "",
        json.dumps({arm: {k: v for k, v in ovg[arm].items()} for arm in ARMS}, indent=2),
        "",
        f"Paired deltas: {json.dumps(ovg['paired_deltas'])}",
        "",
        "Semantic-dimension states are reported only where the OVG reference-side audit "
        "supports scoring. They are not treated as accuracy against a human D1–D6 gold set.",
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
        "- No model-to-model performance comparison.",
        "- Dimensions lacking reference-side evidence are not scored against the LLM.",
        "- The failed 22-pair run and the superseded 27B/8B technical runs remain unused.",
        "- A response that uses a state not permitted for a dimension is recorded as invalid and is not repaired.",
    ]
    (V2_DIR / "technical_report.md").write_text("\n".join(tech) + "\n", encoding="utf-8")


def terminal_summary(
    built: list[dict[str, Any]],
    clf: dict[str, Any],
    ovg: dict[str, Any],
    links: dict[str, Any],
    parity_ok: bool,
) -> str:
    composition = Counter(item["human_reference_decision"] for item in built)
    valid = {arm: clf[arm]["valid_executions"] for arm in ARMS}
    return "\n".join(
        [
            "=== ch5 supplementary W/F/S v2 summary ===",
            f"cohort n={len(built)} composition={dict(composition)}",
            f"F/S parity={'PASS' if parity_ok else 'FAIL'}",
            f"valid executions classification W/F/S={valid}",
            f"valid executions OVG W/F/S={{'W': {ovg['W']['valid_executions']}, 'F': {ovg['F']['valid_executions']}, 'S': {ovg['S']['valid_executions']}}}",
            f"classification exact agreement role W/F/S="
            f"{[clf[arm]['by_axis']['role']['exact_agreement'] for arm in ARMS]}",
            f"OVG routing accuracy W/F/S={[ovg[arm]['routing_accuracy'] for arm in ARMS]}",
            f"W->F classification improved/regressed="
            f"{clf['paired_deltas']['F-W']['improved']}/{clf['paired_deltas']['F-W']['regressed']}",
            f"F->S classification improved/regressed="
            f"{clf['paired_deltas']['S-F']['improved']}/{clf['paired_deltas']['S-F']['regressed']}",
            f"W->F OVG improved/regressed="
            f"{ovg['paired_deltas']['F-W']['improved']}/{ovg['paired_deltas']['F-W']['regressed']}",
            f"F->S OVG improved/regressed="
            f"{ovg['paired_deltas']['S-F']['improved']}/{ovg['paired_deltas']['S-F']['regressed']}",
            f"no-OVG-but-plausible-repository n={len(links['no_ovg_match_but_plausible_repository'])}",
            f"technical_report={V2_DIR / 'technical_report.md'}",
            "limitations: compact challenge set; no population claims; no Q-Q human gold; "
            "no model comparison; superseded 27B/8B runs unused.",
        ]
    )
