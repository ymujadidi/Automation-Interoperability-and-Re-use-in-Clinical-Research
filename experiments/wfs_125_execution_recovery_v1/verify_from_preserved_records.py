"""Recalculate the scores of the 125-record W/F/S study from its case records.

The script reads the case-level workbooks of the study, which are not distributed, and
calculates the classification and retrieval measures for each evidence condition. It does
not run a model or a retrieval method and does not change its inputs. The required files
and columns are described in README.md.

This script was written after the study, to check its scores. It is not the original scorer.
The checks of the private source files that it once contained have been removed for publication.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import load_workbook

AUDIT = Path(__file__).resolve().parent
ORIG = AUDIT / "originals"
EXTRACT = AUDIT / "extracted"
REPO = AUDIT.parents[1]


def load_sheet_rows(workbook_path: Path, sheet: str) -> list[list]:
    wb = load_workbook(workbook_path, data_only=True, read_only=True)
    ws = wb[sheet]
    rows = [[None if v is None else v for v in row] for row in ws.iter_rows(values_only=True)]
    wb.close()
    return rows


def rows_to_dicts(rows: list[list]) -> list[dict]:
    header = rows[0]
    out = []
    for row in rows[1:]:
        if row[0] is None:
            continue
        out.append({header[i]: (row[i] if i < len(row) else None) for i in range(len(header))})
    return out


def is_true(v) -> bool:
    return v is True or v == "True" or v == 1


def is_false(v) -> bool:
    return v is False or v == "False" or v == 0


def present(v) -> bool:
    return v is not None and str(v).strip() != ""


def frac(n: int, d: int):
    return None if d == 0 else n / d


def load_ledger_pairs(path: Path) -> dict[int, dict]:
    out = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.reader(fh):
            if len(row) >= 4 and row[0] == "pair":
                out[int(row[1])] = {"pair_number": int(row[1]), "id_a": row[2], "id_b": row[3]}
    return out


def load_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def main() -> None:
    llm_path = ORIG / "WFS_125_LLM_Run_Results.xlsx"
    sem_path = ORIG / "Semantic_Link_WFS_125_Experiment.xlsx"
    blinded_path = ORIG / "WFS_125_blinded_source_cases.csv"
    audit_csv_path = ORIG / "WFS_125_case_reference_audit.csv"
    ledger_path = REPO / "docs" / "experiments" / "CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv"

    llm_cases = rows_to_dicts(load_sheet_rows(llm_path, "Case Results"))
    sem_cases = rows_to_dicts(load_sheet_rows(sem_path, "Case Results"))
    top5 = rows_to_dicts(load_sheet_rows(sem_path, "Top 5 Candidates"))
    blinded = load_csv(blinded_path) if blinded_path.exists() else []
    ref_audit = load_csv(audit_csv_path) if audit_csv_path.exists() else []
    ledger = load_ledger_pairs(ledger_path)

    blinded_by_i = {int(r["i"]): r for r in blinded if r.get("i")}
    audit_by_case = {int(r["Case_Number"]): r for r in ref_audit if r.get("Case_Number")}
    llm_by_case = {int(r["Case"]): r for r in llm_cases}
    sem_by_case = {int(r["Case"]): r for r in sem_cases}

    # Classification scores from Case Results
    axes = ("role", "domain", "intent")
    conds = ("W", "F", "S")
    class_counts = {}
    for cond in conds:
        axis_ok = {a: 0 for a in axes}
        axis_n = {a: 0 for a in axes}
        exact_ok = exact_n = 0
        gold50_axis_ok = gold50_axis_n = gold50_exact_ok = gold50_exact_n = 0
        for rec in llm_cases:
            complete = all(present(rec.get(f"Reference {a}")) for a in axes)
            if complete:
                exact_n += 1
                if is_true(rec.get(f"{cond} exact3")):
                    exact_ok += 1
            src = rec.get("Reference source")
            is_gold50 = isinstance(src, str) and "adjudicat" in src.lower()
            for a in axes:
                ref = rec.get(f"Reference {a}")
                flag = rec.get(f"{cond} {a} correct")
                if present(ref) and (is_true(flag) or is_false(flag)):
                    axis_n[a] += 1
                    if is_true(flag):
                        axis_ok[a] += 1
                    if is_gold50:
                        gold50_axis_n += 1
                        if is_true(flag):
                            gold50_axis_ok += 1
            if is_gold50 and complete:
                gold50_exact_n += 1
                if is_true(rec.get(f"{cond} exact3")):
                    gold50_exact_ok += 1
        micro_ok = sum(axis_ok.values())
        micro_n = sum(axis_n.values())
        class_counts[cond] = {
            "role": {"ok": axis_ok["role"], "n": axis_n["role"], "rate": frac(axis_ok["role"], axis_n["role"])},
            "domain": {"ok": axis_ok["domain"], "n": axis_n["domain"], "rate": frac(axis_ok["domain"], axis_n["domain"])},
            "intent": {"ok": axis_ok["intent"], "n": axis_n["intent"], "rate": frac(axis_ok["intent"], axis_n["intent"])},
            "micro": {"ok": micro_ok, "n": micro_n, "rate": frac(micro_ok, micro_n)},
            "exact3": {"ok": exact_ok, "n": exact_n, "rate": frac(exact_ok, exact_n)},
            "adjudicated_gold_subset": {
                "micro": {"ok": gold50_axis_ok, "n": gold50_axis_n, "rate": frac(gold50_axis_ok, gold50_axis_n)},
                "exact3": {"ok": gold50_exact_ok, "n": gold50_exact_n, "rate": frac(gold50_exact_ok, gold50_exact_n)},
            },
        }

    ref_role_n = sum(1 for r in llm_cases if present(r.get("Reference role")))
    ref_domain_n = sum(1 for r in llm_cases if present(r.get("Reference domain")))
    ref_intent_n = sum(1 for r in llm_cases if present(r.get("Reference intent")))
    complete_triples = sum(1 for r in llm_cases if all(present(r.get(f"Reference {a}")) for a in axes))
    source_basis = Counter(str(r.get("Reference source") or "") for r in llm_cases)

    # Retrieval
    retrieval = {}
    target_cases = []
    for rec in sem_cases:
        if present(rec.get("Reference item")):
            target_cases.append(int(rec["Case"]))
    for cond in conds:
        n = len(target_cases)
        top1 = top3 = top5_ok = 0
        ranks = []
        for cid in target_cases:
            rec = sem_by_case[cid]
            if is_true(rec.get(f"{cond} Top-1 correct")):
                top1 += 1
            if is_true(rec.get(f"{cond} Top-3 correct")):
                top3 += 1
            if is_true(rec.get(f"{cond} Top-5 correct")):
                top5_ok += 1
            rank = rec.get(f"{cond} truth rank")
            if isinstance(rank, (int, float)):
                ranks.append(1.0 / rank)
        retrieval[cond] = {
            "n_targets": n,
            "top1": {"ok": top1, "n": n, "rate": frac(top1, n)},
            "top3": {"ok": top3, "n": n, "rate": frac(top3, n)},
            "top5": {"ok": top5_ok, "n": n, "rate": frac(top5_ok, n)},
            "mrr_from_truth_rank_where_numeric": {
                "sum_reciprocal": sum(ranks),
                "n_numeric_ranks": len(ranks),
                "mrr_if_missing_rank_is_excluded": frac(sum(ranks), len(ranks)) if ranks else None,
                "note": "MRR is also reported with unranked targets scored as zero.",
            },
        }
        # MRR treating missing rank as 0
        recip = []
        for cid in target_cases:
            rank = sem_by_case[cid].get(f"{cond} truth rank")
            recip.append(1.0 / rank if isinstance(rank, (int, float)) and rank > 0 else 0.0)
        retrieval[cond]["mrr_missing_rank_as_zero"] = {"sum": sum(recip), "n": n, "rate": frac(sum(recip), n)}

    decisions = Counter(str(r.get("Reference decision") or "") for r in sem_cases)
    truth_basis = Counter(str(r.get("Truth basis") or "") for r in sem_cases)
    named_rel = Counter(str(r.get("Named pair relation truth") or "") for r in sem_cases)
    resolved = sum(1 for r in sem_cases if present(r.get("Reference decision")))
    unresolved_dec = sum(1 for r in sem_cases if not present(r.get("Reference decision")))

    # Targets identical to named-pair reference
    identical_named = []
    different_named = []
    no_named = []
    for rec in sem_cases:
        rid = rec.get("Reference item")
        named = rec.get("Named pair ref")
        if not present(rid):
            continue
        if not present(named):
            no_named.append(int(rec["Case"]))
            continue
        item = {
            "case": int(rec["Case"]),
            "pair_id": rec.get("Pair ID"),
            "reference_item": rid,
            "named_pair_ref": named,
            "named_pair_relation_truth": rec.get("Named pair relation truth"),
            "reference_decision": rec.get("Reference decision"),
        }
        if str(rid) == str(named):
            identical_named.append(item)
        else:
            different_named.append(item)

    # Repeated source identities
    field_counts = Counter((str(r.get("Pair ID")), str(r.get("Field name"))) for r in llm_cases)
    pair_id_counts = Counter(str(r.get("Pair ID")) for r in llm_cases)
    field_name_counts = Counter(str(r.get("Field name")) for r in llm_cases)
    repeated_fields = {k: v for k, v in field_name_counts.items() if v > 1}
    repeated_pair_ids = {k: v for k, v in pair_id_counts.items() if v > 1}

    # Sensitivity subsets from Truth basis on target cases
    sens = {}
    for basis in ("gold", "consensus", "reviewer consensus", "adjudicated gold"):
        subset = [sem_by_case[c] for c in target_cases if str(sem_by_case[c].get("Truth basis") or "").lower() == basis]
        if not subset:
            continue
        sens[basis] = {"n": len(subset)}
        for cond in conds:
            sens[basis][cond] = {
                "top1": sum(1 for r in subset if is_true(r.get(f"{cond} Top-1 correct"))),
                "top3": sum(1 for r in subset if is_true(r.get(f"{cond} Top-3 correct"))),
                "top5": sum(1 for r in subset if is_true(r.get(f"{cond} Top-5 correct"))),
            }

    # Join map
    map_rows = []
    for i in sorted(llm_by_case):
        llm = llm_by_case.get(i, {})
        sem = sem_by_case.get(i, {})
        led = ledger.get(i, {})
        blind = blinded_by_i.get(i, {})
        aud = audit_by_case.get(i, {})
        pair_id = llm.get("Pair ID") or sem.get("Pair ID") or aud.get("Pair_Case_ID_A") or blind.get("pair_id")
        ledger_match = led.get("id_a") == pair_id if led else False
        map_rows.append(
            {
                "case_number": i,
                "pair_id_a": pair_id,
                "ledger_pair_id_b": led.get("id_b"),
                "ledger_match_pair_id_a": ledger_match,
                "platform_blinded": blind.get("platform"),
                "field_name": llm.get("Field name") or sem.get("Field name") or blind.get("field_name"),
                "question_label": llm.get("Question label") or sem.get("Question label") or blind.get("label"),
                "form": sem.get("Form") or blind.get("form"),
                "section": sem.get("Section") or blind.get("section"),
                "source_package_hint": blind.get("event_visit"),
                "classification_reference_source": llm.get("Reference source"),
                "classification_reference_role": llm.get("Reference role"),
                "classification_reference_domain": llm.get("Reference domain"),
                "classification_reference_intent": llm.get("Reference intent"),
                "complete_three_axis_reference_llm": all(present(llm.get(f"Reference {a}")) for a in axes),
                "w_role": llm.get("W role"),
                "f_role": llm.get("F role"),
                "s_role": llm.get("S role"),
                "w_domain": llm.get("W domain"),
                "f_domain": llm.get("F domain"),
                "s_domain": llm.get("S domain"),
                "w_intent": llm.get("W intent"),
                "f_intent": llm.get("F intent"),
                "s_intent": llm.get("S intent"),
                "w_exact3": llm.get("W exact3"),
                "f_exact3": llm.get("F exact3"),
                "s_exact3": llm.get("S exact3"),
                "retrieval_truth_basis": sem.get("Truth basis"),
                "retrieval_reference_decision": sem.get("Reference decision"),
                "retrieval_reference_item": sem.get("Reference item"),
                "retrieval_reference_label": sem.get("Reference label"),
                "named_pair_ref": sem.get("Named pair ref"),
                "named_pair_relation_truth": sem.get("Named pair relation truth"),
                "target_equals_named_pair_ref": (
                    present(sem.get("Reference item"))
                    and present(sem.get("Named pair ref"))
                    and str(sem.get("Reference item")) == str(sem.get("Named pair ref"))
                ),
                "audit_adjudicated_gold_available": aud.get("Adjudicated_Gold_Available"),
                "audit_reference_basis_role": aud.get("Reference_Basis_Role"),
                "audit_complete_three_axis": aud.get("Complete_Three_Axis_Reference"),
                "blinded_subject_scope": blind.get("subject_scope"),
            }
        )

    map_path = AUDIT / "case_input_output_reference_map.csv"
    with map_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(map_rows[0].keys()))
        w.writeheader()
        w.writerows(map_rows)

    # Top5 batch structure
    top5_by_case_cond = defaultdict(int)
    for r in top5:
        top5_by_case_cond[(int(r["Case"]), str(r["Condition"]))] += 1
    top5_rank_span = Counter(top5_by_case_cond.values())

    # Paired W->F top5 among targets
    w_ok = [is_true(sem_by_case[c].get("W Top-5 correct")) for c in target_cases]
    f_ok = [is_true(sem_by_case[c].get("F Top-5 correct")) for c in target_cases]
    wf_both = sum(1 for a, b in zip(w_ok, f_ok) if a and b)
    wf_w_only = sum(1 for a, b in zip(w_ok, f_ok) if a and not b)
    wf_f_only = sum(1 for a, b in zip(w_ok, f_ok) if b and not a)
    wf_neither = sum(1 for a, b in zip(w_ok, f_ok) if not a and not b)

    audit_complete_counts = Counter(r.get("Complete_Three_Axis_Reference") for r in ref_audit)

    verification = {
        "populations": {
            "llm_case_n": len(llm_cases),
            "semantic_case_n": len(sem_cases),
            "complete_recorded_triples": complete_triples,
            "referenceable_axes": {
                "role": ref_role_n,
                "domain": ref_domain_n,
                "intent": ref_intent_n,
                "sum": ref_role_n + ref_domain_n + ref_intent_n,
            },
            "selected_retrieval_targets": len(target_cases),
            "target_case_numbers": target_cases,
            "resolved_reference_decisions_semantic_sheet": resolved,
            "unresolved_reference_decisions_semantic_sheet": unresolved_dec,
            "semantic_reference_decision_counts": dict(decisions),
            "named_pair_relation_counts": dict(named_rel),
            "truth_basis_counts_all_125": dict(truth_basis),
            "classification_reference_source_counts": dict(source_basis),
        },
        "classification_recomputed": class_counts,
        "retrieval_recomputed": retrieval,
        "sensitivity_from_truth_basis": sens,
        "paired_w_to_f_top5": {
            "w_ok": sum(w_ok),
            "f_ok": sum(f_ok),
            "both": wf_both,
            "w_only": wf_w_only,
            "f_only": wf_f_only,
            "neither": wf_neither,
        },
        "targets_identical_to_named_pair_ref": {
            "n_identical": len(identical_named),
            "n_different": len(different_named),
            "n_target_without_named_ref": len(no_named),
            "identical": identical_named,
        },
        "repeated_source_identities": {
            "repeated_pair_ids": repeated_pair_ids,
            "repeated_field_names": repeated_fields,
            "unique_pair_ids": len(pair_id_counts),
            "unique_field_names": len(field_name_counts),
        },
        "top5_rows": {
            "n_rows": len(top5),
            "ranks_per_case_condition": dict(top5_rank_span),
        },
        "reference_audit_complete_flag_counts": dict(audit_complete_counts),
        "join_to_ledger": {
            "ledger_pairs": len(ledger),
            "pair_id_a_matches": sum(1 for r in map_rows if r["ledger_match_pair_id_a"]),
        },
        "map_csv": map_path.name,
    }

    EXTRACT.mkdir(exist_ok=True)
    out = EXTRACT / "verification_recompute.json"
    out.write_text(json.dumps(verification, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "llm_n": len(llm_cases),
        "sem_n": len(sem_cases),
        "complete_triples": complete_triples,
        "axis_denoms": [ref_role_n, ref_domain_n, ref_intent_n, ref_role_n + ref_domain_n + ref_intent_n],
        "targets": len(target_cases),
        "resolved_decisions": resolved,
        "unresolved_decisions": unresolved_dec,
        "decisions": dict(decisions),
        "named_rel": dict(named_rel),
        "source_basis": dict(source_basis),
        "truth_basis": dict(truth_basis),
        "identical_named_targets": len(identical_named),
        "identical_relations": Counter(x["named_pair_relation_truth"] for x in identical_named),
        "class": {c: {"exact": class_counts[c]["exact3"], "micro": class_counts[c]["micro"]} for c in conds},
        "retr": {c: {k: retrieval[c][k] for k in ("top1", "top3", "top5")} for c in conds},
        "sens": sens,
        "paired_wf_top5": {"w": sum(w_ok), "f": sum(f_ok), "w_only": wf_w_only, "f_only": wf_f_only},
        "ledger_matches": sum(1 for r in map_rows if r["ledger_match_pair_id_a"]),
        "repeated_fields_n": len(repeated_fields),
        "top5_n": len(top5),
        "wrote": str(out),
        "map": str(map_path),
    }, indent=2, default=str))


if __name__ == "__main__":
    main()
