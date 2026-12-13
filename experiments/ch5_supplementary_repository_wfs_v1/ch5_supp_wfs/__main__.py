"""Prepare, validate, execute, and analyse the supplementary W/F/S experiment."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

EXPERIMENT_DIR = Path(__file__).resolve().parents[1]
if str(EXPERIMENT_DIR) not in sys.path:
    sys.path.insert(0, str(EXPERIMENT_DIR))

from ch5_supp_wfs.analyse import (
    build_candidate_renderings,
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
from ch5_supp_wfs.execute import run_full, run_pilot, write_validation_report
from ch5_supp_wfs.llm import REQUIRED_DIGEST, run_synthetic_verification, verify_digest
from ch5_supp_wfs.pipeline import (
    audit_ovg_items,
    build_candidate_pools,
    build_representations,
    index_stage_a_openclinica,
    load_workbook,
    select_cohort,
    write_artefact_inventory,
    write_cohort,
    write_ovg_audit,
    write_parity,
)
from ch5_supp_wfs.paths import EXPERIMENT_DIR as OUT

SYNTHETIC_STAMP = OUT / "synthetic_verification_ok.json"


def prepare(*, reuse: bool = False):
    model = load_workbook()
    if not reuse:
        write_artefact_inventory(model)
    selected, _pool = select_cohort(model)
    if len(selected) != 30:
        raise SystemExit(f"cohort size {len(selected)} != 30")
    built = build_representations(selected)
    if any(not row["parity"]["equal"] for row in built):
        raise SystemExit("F/S factual parity failed; experiment must not run")
    oc_index = index_stage_a_openclinica(model)
    if reuse and (OUT / "candidate_pools.jsonl").is_file() and (OUT / "cohort.csv").is_file():
        pools = [
            json.loads(line)
            for line in (OUT / "candidate_pools.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        print(f"reusing existing cohort and candidate pools n={len(built)}", flush=True)
        return model, selected, built, pools, oc_index
    write_cohort(selected)
    write_parity(built)
    pools = build_candidate_pools(built, model, oc_index)
    item_ids = {
        item["reference_item_id"]
        for pool in pools
        for item in pool["ovg_candidates"]
    }
    item_ids.update(
        row["human_reference_item_id"]
        for row in selected
        if row.get("human_reference_item_id")
    )
    write_ovg_audit(audit_ovg_items(model, item_ids), model)
    write_manifest(built, model, pools)
    return model, selected, built, pools, oc_index


def analyse(model, built, pools, parity_ok: bool) -> str:
    clf_rows = read_jsonl(OUT / "classification_outputs.jsonl")
    ovg_rows = read_jsonl(OUT / "ovg_alignment_outputs.jsonl")
    link_rows = read_jsonl(OUT / "repository_link_outputs.jsonl")
    clf = classification_metrics(built, clf_rows)
    ovg = ovg_metrics(built, ovg_rows)
    links = link_metrics(link_rows)
    write_tables(built, clf, ovg, links)
    write_review_file(built, pools, link_rows, ovg_rows)
    write_reports(built, clf, ovg, links)
    return terminal_summary(built, clf, ovg, links, parity_ok)


def main() -> int:
    parser = argparse.ArgumentParser(description="Supplementary Chapter 5 W/F/S experiment")
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="Write inventory, cohort, parity, pools, and OVG audit only",
    )
    parser.add_argument(
        "--analyse-only",
        action="store_true",
        help="Analyse existing outputs without calling the model",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Run synthetic verification, one-case pilot, then the 30-case cohort",
    )
    args = parser.parse_args()
    reuse = (OUT / "cohort.csv").is_file() and (OUT / "candidate_pools.jsonl").is_file()
    model, selected, built, pools, oc_index = prepare(reuse=reuse and not args.prepare_only)
    parity_ok = all(row["parity"]["equal"] for row in built)
    if args.prepare_only:
        print(f"prepared n={len(built)} parity={'PASS' if parity_ok else 'FAIL'}")
        print(f"outputs in {OUT}")
        return 0
    if args.analyse_only:
        print(analyse(model, built, pools, parity_ok))
        return 0
    if not args.execute:
        print("prepared; pass --execute to run the model or --analyse-only for existing outputs")
        return 0
    print("verifying model digest", flush=True)
    tags = verify_digest()
    synthetic = None
    if SYNTHETIC_STAMP.is_file():
        synthetic = json.loads(SYNTHETIC_STAMP.read_text(encoding="utf-8"))
    if (
        isinstance(synthetic, dict)
        and synthetic.get("digest_verified")
        and synthetic.get("inference_completed")
        and synthetic.get("required_digest") == REQUIRED_DIGEST
    ):
        print("reusing prior synthetic structured-output verification", flush=True)
    else:
        print("running synthetic structured-output verification", flush=True)
        synthetic = run_synthetic_verification()
        SYNTHETIC_STAMP.write_text(json.dumps(synthetic, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"digest={tags.get('digest')} synthetic_ok={synthetic.get('inference_completed')}",
        flush=True,
    )
    if not synthetic.get("inference_completed") and not synthetic.get("digest_verified"):
        raise SystemExit(f"synthetic verification failed: {synthetic}")
    first_id = built[0]["source_occurrence_id"]
    newly = run_pilot(built, model, pools)
    pilot_by = {}
    for rec in read_jsonl(OUT / "classification_outputs.jsonl") + read_jsonl(OUT / "ovg_alignment_outputs.jsonl"):
        unit = str(rec.get("unit_id") or "")
        if unit.startswith(f"classify:{first_id}:") or unit.startswith(f"ovg:{first_id}:"):
            pilot_by[unit] = rec
    for rec in newly:
        pilot_by[rec["unit_id"]] = rec
    pilot = list(pilot_by.values())
    present = {rec["unit_id"] for rec in pilot}
    gold_free = not any(rec.get("gold_in_prompt") for rec in pilot)
    truncated = any(rec.get("done_reason") == "length" for rec in pilot)
    classify = [rec for rec in pilot if str(rec.get("unit_id", "")).startswith("classify:")]
    ovg = [rec for rec in pilot if str(rec.get("unit_id", "")).startswith("ovg:")]
    classify_ok = {f"classify:{first_id}:{arm}" for arm in ("W", "F", "S")}.issubset(
        {rec["unit_id"] for rec in classify if rec.get("final_execution_status") == "completed"}
    )
    ovg_present = {f"ovg:{first_id}:{arm}" for arm in ("W", "F", "S")}.issubset(present)
    ovg_json_ok = all(
        rec.get("schema_valid") and rec.get("done_reason") != "length" for rec in ovg
    )
    write_validation_report(
        synthetic=synthetic,
        pilot=pilot,
        parity_ok=parity_ok,
        gold_free=gold_free,
    )
    if not (
        parity_ok
        and gold_free
        and not truncated
        and classify_ok
        and ovg_present
        and ovg_json_ok
    ):
        print("pilot validation failed; see execution_validation_report.md")
        print(analyse(model, built, pools, parity_ok))
        return 2
    print(
        f"pilot passed for {first_id}; starting remaining cohort "
        f"(OVG instrument-valid={[rec.get('instrument_valid') for rec in ovg]})",
        flush=True,
    )
    candidate_renderings = build_candidate_renderings(pools, oc_index)
    run_full(built, model, pools, candidate_renderings)
    print(analyse(model, built, pools, parity_ok))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
