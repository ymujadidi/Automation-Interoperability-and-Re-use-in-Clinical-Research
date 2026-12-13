"""Run the compact three-call pilot, then the cohort if the runtime gate passes."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_supp_wfs_v2 import (
    ETA_STOP_SECONDS,
    MAX_PROJECTED_SECONDS,
    PILOT_OCCURRENCE_ID,
    REQUIRED_MODEL,
    RUN_ID,
)
from ch5_supp_wfs_v2.analyse import (
    classification_metrics,
    link_metrics,
    ovg_metrics,
    read_jsonl,
    terminal_summary,
    write_manifest,
    write_reports,
    write_review_file,
    write_tables,
)
from ch5_supp_wfs_v2.engine import (
    ARMS,
    append_jsonl,
    combined_schema,
    compact_system,
    copy_reused_static_artefacts,
    load_model_and_check_gpu,
    load_reused_assets,
    one_call,
    record_digest,
    wait_for_api,
    write_superseded_note,
)
from ch5_supp_wfs_v2.paths import V2_DIR

OUTPUTS = V2_DIR / "combined_outputs.jsonl"
PILOT_PATH = V2_DIR / "pilot_timings.json"
VALIDATION = V2_DIR / "execution_validation_report.md"


def _fmt(seconds: float) -> str:
    total = int(round(seconds))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    return f"{minutes}m{secs:02d}s"


def write_trimmed_pools(pools: dict[str, Any]) -> None:
    path = V2_DIR / "candidate_pools.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for occ_id in sorted(pools):
            handle.write(json.dumps(pools[occ_id], ensure_ascii=False, sort_keys=True) + "\n")


def write_validation_report(*, digest: dict[str, Any], gpu: dict[str, Any], pilot: list[dict[str, Any]], gate: dict[str, Any]) -> None:
    lines = [
        "# Execution validation report",
        "",
        f"Run ID: `{RUN_ID}`",
        f"Model: `{REQUIRED_MODEL}`",
        f"Local digest from `/api/tags`: `{digest['digest']}`",
        f"Recorded at: {digest['recorded_at']}",
        "",
        "## GPU residency",
        "",
        f"```json\n{json.dumps(gpu, indent=2)}\n```",
        "",
        "## Pilot (exactly three calls)",
        "",
    ]
    for rec in pilot:
        lines.append(
            f"- `{rec['arm']}`: {rec['elapsed_s']:.2f}s status={rec['final_execution_status']} "
            f"schema={rec['schema_valid']} truncated={rec['truncated']} issues={rec.get('issues')}"
        )
    lines.extend(
        [
            "",
            "## Runtime gate",
            "",
            f"```json\n{json.dumps(gate, indent=2)}\n```",
            "",
        ]
    )
    VALIDATION.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_pilot(built: list[dict[str, Any]], assets: dict[str, Any]) -> list[dict[str, Any]]:
    row = next(item for item in built if item["source_occurrence_id"] == PILOT_OCCURRENCE_ID)
    pool = assets["pools"][PILOT_OCCURRENCE_ID]
    results = []
    OUTPUTS.write_text("", encoding="utf-8")
    for arm in ARMS:
        rec = one_call(
            row=row,
            arm=arm,
            pool=pool,
            model=assets["model"],
            instrument=assets["instrument"],
            schema=assets["schema"],
            system=assets["system"],
            cand_renderings=assets["cand_renderings"],
            pointers_valid=assets["pointers_valid"],
            audit=assets["audit"],
        )
        rec["phase"] = "pilot"
        append_jsonl(OUTPUTS, rec)
        results.append(rec)
        print(
            f"pilot {arm} {rec['elapsed_s']:.2f}s status={rec['final_execution_status']} "
            f"issues={rec.get('issues')}",
            flush=True,
        )
    return results


def pilot_passed(pilot: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    reasons = []
    if len(pilot) != 3:
        reasons.append(f"expected 3 calls, got {len(pilot)}")
    for rec in pilot:
        if rec.get("final_execution_status") != "completed":
            reasons.append(f"{rec['arm']} status={rec.get('final_execution_status')} issues={rec.get('issues')}")
        if rec.get("truncated"):
            reasons.append(f"{rec['arm']} truncated")
        if not rec.get("schema_valid"):
            reasons.append(f"{rec['arm']} schema invalid")
        if rec.get("gold_in_prompt"):
            reasons.append(f"{rec['arm']} gold leakage")
    return not reasons, reasons


def run_remaining(
    built: list[dict[str, Any]],
    assets: dict[str, Any],
    *,
    skip_ids: set[str],
    prior_elapsed: float = 0.0,
) -> str | None:
    remaining = [item for item in built if item["source_occurrence_id"] not in skip_ids]
    n_total = len(built)
    completed = len(skip_ids)
    started = time.perf_counter()
    for item in remaining:
        occ_times = []
        for arm in ARMS:
            rec = one_call(
                row=item,
                arm=arm,
                pool=assets["pools"][item["source_occurrence_id"]],
                model=assets["model"],
                instrument=assets["instrument"],
                schema=assets["schema"],
                system=assets["system"],
                cand_renderings=assets["cand_renderings"],
                pointers_valid=assets["pointers_valid"],
                audit=assets["audit"],
            )
            rec["phase"] = "cohort"
            append_jsonl(OUTPUTS, rec)
            occ_times.append(rec["elapsed_s"])
        completed += 1
        session = time.perf_counter() - started
        elapsed = prior_elapsed + session
        done_this = completed - len(skip_ids)
        rate = session / max(1, done_this)
        remaining_n = n_total - completed
        eta = rate * remaining_n
        print(
            f"case {completed}/{n_total} complete | elapsed {_fmt(elapsed)} | ETA {_fmt(eta)} | "
            f"{item['source_occurrence_id']} W/F/S={[round(x, 1) for x in occ_times]}",
            flush=True,
        )
        if eta > ETA_STOP_SECONDS:
            return (
                f"ETA {_fmt(eta)} exceeded 45-minute stop gate after "
                f"{completed}/{n_total} cases"
            )
    return None


def analyse_and_write(assets: dict[str, Any], digest: str, gpu: dict[str, Any]) -> str:
    built = assets["built"]
    rows = read_jsonl(OUTPUTS)
    clf = classification_metrics(built, rows)
    ovg = ovg_metrics(built, rows)
    links = link_metrics(built, rows)
    write_tables(built, clf, ovg, links)
    write_review_file(built, assets["pools"], rows)
    write_manifest(built, assets["model"], assets["pools"], digest, gpu, n_cases=len(built))
    write_reports(built, clf, ovg, links, digest, n_cases=len(built))
    return terminal_summary(built, clf, ovg, links, parity_ok=True)


def main() -> int:
    V2_DIR.mkdir(parents=True, exist_ok=True)
    print("waiting for Ollama API", flush=True)
    wait_for_api()
    digest = record_digest()
    print(f"local digest={digest['digest']} size={digest['size']}", flush=True)
    print("loading qwen3.5:4b and checking GPU residency", flush=True)
    gpu = load_model_and_check_gpu()
    print(json.dumps(gpu, indent=2), flush=True)
    if not gpu["fully_on_gpu"]:
        print("STOP: significant CPU offload; not continuing", flush=True)
        return 3
    print("loading reused cohort, representations, and candidate pools", flush=True)
    model, instrument, built, pools, cand_renderings, pointers_valid, audit = load_reused_assets()
    copy_reused_static_artefacts()
    write_trimmed_pools(pools)
    write_superseded_note()
    assets = {
        "model": model,
        "instrument": instrument,
        "built": built,
        "pools": pools,
        "cand_renderings": cand_renderings,
        "pointers_valid": pointers_valid,
        "audit": audit,
        "schema": combined_schema(instrument),
        "system": compact_system(instrument),
    }
    print(f"pilot start occurrence={PILOT_OCCURRENCE_ID}", flush=True)
    pilot = run_pilot(built, assets)
    times = {rec["arm"]: rec["elapsed_s"] for rec in pilot}
    mean_s = sum(times.values()) / 3
    projected = mean_s * 90
    gate = {
        "W_seconds": times.get("W"),
        "F_seconds": times.get("F"),
        "S_seconds": times.get("S"),
        "mean_seconds_per_call": mean_s,
        "projected_90_call_seconds": projected,
        "projected_90_call_minutes": projected / 60,
        "gate_seconds": MAX_PROJECTED_SECONDS,
        "proceed": projected <= MAX_PROJECTED_SECONDS,
        "timestamp": datetime.now(UTC).isoformat(),
        "digest": digest["digest"],
    }
    PILOT_PATH.write_text(json.dumps({"pilot": pilot, "gate": gate, "digest": digest, "gpu": gpu}, indent=2) + "\n", encoding="utf-8")
    write_validation_report(digest=digest, gpu=gpu, pilot=pilot, gate=gate)
    print(
        f"PILOT TIMING W={times['W']:.2f}s F={times['F']:.2f}s S={times['S']:.2f}s "
        f"mean={mean_s:.2f}s/call projected_90={_fmt(projected)}",
        flush=True,
    )
    ok, reasons = pilot_passed(pilot)
    if not ok:
        print("pilot failed technical validation; not launching cohort", flush=True)
        print("\n".join(reasons), flush=True)
        print(analyse_and_write(assets, digest["digest"], gpu), flush=True)
        return 2
    if projected > MAX_PROJECTED_SECONDS:
        print(
            "HARD RUNTIME GATE: projected 90-call inference exceeds 30 minutes. "
            "Stopping before the cohort. Do not automatically switch models.",
            flush=True,
        )
        print(json.dumps(gate, indent=2), flush=True)
        return 4
    print("pilot passed; projected duration <= 30 minutes; starting remaining 29 cases", flush=True)
    stop = run_remaining(
        built,
        assets,
        skip_ids={PILOT_OCCURRENCE_ID},
        prior_elapsed=sum(times.values()),
    )
    if stop:
        print(f"STOPPED: {stop}", flush=True)
        print(analyse_and_write(assets, digest["digest"], gpu), flush=True)
        return 5
    print(analyse_and_write(assets, digest["digest"], gpu), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
