"""Run Stage C on the frozen development gold (DL-096).

Reads the frozen gold and its evidence workbook, runs the pre-specified arms, and writes the
method note, the machine-readable results and the Chapter 5 tables. Reads only development
material: the held-out half is not opened, and no held-out claim is made.

    python scripts/context_first_v1_stage_c.py --experiment context_first_v1 \\
        --workbook <reference model .xlsx>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import warnings
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.experiments.context_first_v1.classification import classify_context
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext, build_contexts
from ovg_crf_mapper.experiments.context_first_v1.retrieval import (
    CLASSIFICATION_ARMS,
    REPRESENTATION_ARMS,
    STAGE_C_VERSION,
    ClassificationCondition,
    RetrievalArm,
    RetrievalResult,
    RetrievalWeights,
    query_text,
    retrieve,
)
from ovg_crf_mapper.experiments.context_first_v1.stage_c import (
    ROUTING_CLASSES,
    paired_difference,
    score_axis_classification,
    score_coverage,
    score_retrieval,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import ClassificationAxis
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.documents import build_documents
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

EXPERIMENT_NAME = "context_first_v1"
CANONICAL = Path("data/gold/canonical_v1_2/CONTEXT_FIRST_V1_DEVELOPMENT_OCCURRENCE_GOLD_v1_2.csv")
SOURCES = Path("config/context_first_v1_sources.json")
OUT = Path("docs/experiments")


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


def stage_a_contexts(declaration: dict[str, Any], *, model: Any) -> dict[str, OccurrenceContext]:
    """The frozen Stage A path for one declared source package, keyed by field name.

    This is the experimental evidence. The human gold supplies `reference_decision`,
    `reference_item_id` and the three human axis labels -- the target judgement -- and nothing
    about the occurrence's structure or context. Reconstructing the representation from a
    reviewer-facing workbook is the defect DL-100 found in Stage D and DL-101 corrects here.
    """
    package = SourcePackage(
        source_platform=SourcePlatform(declaration["platform"]),
        primary_crf_file=Path(declaration["path"]),
        study_id=declaration.get("study_id"),
        # The source owner declared no subject scope. Represented fact, not a harness gap.
        subject_scope=SubjectScope.UNKNOWN,
    )
    imported = import_source_package(package, model=model)
    normalised = normalise_import(imported)
    eligibility = assess_eligibility(imported, normalised)
    contexts = build_contexts(imported, normalised, eligibility)

    by_name: dict[str, OccurrenceContext] = {}
    ambiguous: set[str] = set()
    for context in contexts:
        if context.field_name in by_name:
            ambiguous.add(context.field_name)
        by_name[context.field_name] = context
    if ambiguous:
        raise SystemExit(
            f"HARD BLOCKER: {len(ambiguous)} ambiguous field names in "
            f"{declaration['lineage_id']}: {sorted(ambiguous)[:5]}. A join that could match two "
            "occurrences cannot say which one was evaluated."
        )
    return by_name


#: The frozen scopes of the three representation arms, read off the arm definitions so this
#: report cannot drift from what actually ran.
ARM_SCOPES = {arm.name: (arm.context_scope, arm.structure_scope) for arm in REPRESENTATION_ARMS}

#: What each arm is permitted to read off the occurrence, for the fidelity report. These mirror
#: `query_text`; they are documentation of the frozen scopes, not a second implementation of them.
ARM_PERMITTED_FIELDS: dict[str, tuple[str, ...]] = {
    "R1": ("cleaned_label",),
    "R2": ("cleaned_label", "field_name", "form", "section_path", "nearest_heading"),
    "R3": (
        "cleaned_label",
        "field_name",
        "form",
        "section_path",
        "nearest_heading",
        "descriptive_context",
        "field_note",
        "parent_wording",
        "datatype",
        "choices_value_set",
        "unit",
        "validation_limits",
        "calculation_expression",
    ),
}

#: Every represented field the fidelity report accounts for.
FIDELITY_READERS: dict[str, Any] = {
    "cleaned_label": lambda c: c.cleaned_field_label,
    "field_name": lambda c: c.field_name,
    "form": lambda c: c.form_name,
    "section_path": lambda c: "; ".join(c.section_path) or None,
    "nearest_heading": lambda c: c.nearest_preceding_heading,
    "descriptive_context": lambda c: "; ".join(c.preceding_descriptive_text) or None,
    "field_note": lambda c: c.field_note,
    "branching_expression": lambda c: c.branching_expression,
    "parsed_branching_ast": lambda c: c.branching_expression_normalised,
    "resolved_parent": lambda c: "; ".join(p.component_id for p in c.parent_fields) or None,
    "parent_wording": lambda c: (
        "; ".join(p.label or "" for p in c.parent_fields).strip("; ") or None
    ),
    "datatype": lambda c: c.datatype,
    "choices_value_set": lambda c: "; ".join(f"{a}={b}" for a, b in c.choices) or None,
    "unit": lambda c: c.unit,
    "validation_limits": lambda c: "; ".join(f"{a}={b}" for a, b in c.validation_limits) or None,
    "calculation_expression": lambda c: c.calculation_expression,
    "derived_from": lambda c: "; ".join(getattr(c, "derived_from", ()) or ()) or None,
    "event_visit": lambda c: c.event_or_visit,
    "subject_scope": lambda c: getattr(c, "subject_scope", None),
    "clinical_scope_route": lambda c: c.clinical_scope_route,
}


def fidelity_report(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """What each arm may read, what is populated, and what the arm excludes."""
    retrieval = [case for case in cases if case["reference_decision"] == "reference_item"]
    populated = {
        name: sum(1 for case in retrieval if _present(reader(case["context"])))
        for name, reader in FIDELITY_READERS.items()
    }
    report: dict[str, Any] = {
        "retrieval_cases": len(retrieval),
        "represented_in_stage_a": populated,
        "arms": {},
    }
    for arm_name, permitted in ARM_PERMITTED_FIELDS.items():
        excluded = [name for name in FIDELITY_READERS if name not in permitted]
        report["arms"][arm_name] = {
            "fields_permitted": list(permitted),
            "fields_populated": {name: populated[name] for name in permitted},
            "fields_excluded_by_the_arm": excluded,
            "serialised_input_sha256": hashlib.sha256(
                json.dumps(
                    [
                        {
                            "occurrence_id": case["context"].occurrence_id,
                            "query": list(
                                query_text(
                                    case["context"],
                                    ARM_SCOPES[arm_name][0],
                                    ARM_SCOPES[arm_name][1],
                                )
                            ),
                        }
                        for case in retrieval
                    ],
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest(),
        }
    return report


def _present(value: Any) -> bool:
    return bool(value is not None and str(value).strip())


def run_arm(
    arm: RetrievalArm,
    cases: list[dict[str, Any]],
    *,
    model: Any,
    documents: Any,
    weights: RetrievalWeights,
) -> list[RetrievalResult]:
    return [
        retrieve(
            case["context"],
            model=model,
            arm=arm,
            documents=documents,
            weights=weights,
            human_classification=case["human_labels"],
            automated_classification=case["automated"],
            target_reference_item_id=case["target"],
            case_number=case["case_number"],
            lineage_id=case["lineage_id"],
        )
        for case in cases
    ]


def per_lineage(results: list[RetrievalResult], *, arm: str) -> list[dict[str, Any]]:
    grouped: dict[str, list[RetrievalResult]] = defaultdict(list)
    for result in results:
        if result.target_reference_item_id:
            grouped[result.lineage_id or "unknown"].append(result)
    rows = []
    for lineage, group in sorted(grouped.items()):
        score = score_retrieval(group, arm=arm, population=lineage)
        rows.append(
            {
                "lineage_id": lineage,
                "cases": score.cases,
                "recall_at_1": score.recall_at_1,
                "recall_at_5": score.recall_at_5,
                "recall_at_10": score.recall_at_10,
                "mrr": score.mrr,
                "median_target_rank": score.median_target_rank,
            }
        )
    return rows


def macro_lineage(rows: list[dict[str, Any]], metric: str) -> float:
    """Unweighted mean over lineages, so one large lineage cannot carry the figure."""
    values = [row[metric] for row in rows if row["cases"]]
    return sum(values) / len(values) if values else 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, choices=[EXPERIMENT_NAME])
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--gold", type=Path, default=CANONICAL)
    parser.add_argument("--sources", type=Path, default=SOURCES)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument(
        "--full-factorial",
        action="store_true",
        help="Also run the 15-arm ContextScope x StructureScope sweep as a sensitivity analysis.",
    )
    args = parser.parse_args()

    for path in (args.gold, args.sources, args.workbook):
        if not path.exists():
            raise SystemExit(f"{path} not found")

    model = load_reference_model(args.workbook)
    documents = build_documents(model)
    weights = RetrievalWeights()

    with args.gold.open(encoding="utf-8-sig", newline="") as handle:
        gold = {int(row["case_number"]): row for row in csv.DictReader(handle)}
    if len(gold) != 140:
        raise SystemExit(
            f"HARD BLOCKER: expected 140 development cases, found {len(gold)} canonical rows"
        )

    # The experimental evidence, from the declared source packages through the frozen Stage A
    # import. The gold contributes the target judgement only (DL-101).
    declarations = {
        entry["lineage_id"]: entry
        for entry in json.loads(args.sources.read_text(encoding="utf-8"))["sources"]
    }
    stage_a: dict[str, dict[str, Any]] = {}
    with use_reference_model(model):
        for lineage in sorted({row["lineage_id"] for row in gold.values()}):
            stage_a[lineage] = stage_a_contexts(declarations[lineage], model=model)

    missing = [
        row["field_name"]
        for row in gold.values()
        if row["field_name"] not in stage_a[row["lineage_id"]]
    ]
    if missing:
        raise SystemExit(
            f"HARD BLOCKER: {len(missing)} occurrence-gold rows do not join to Stage A: "
            f"{missing[:5]}"
        )

    cases: list[dict[str, Any]] = []
    with use_reference_model(model):
        for case_number in sorted(gold):
            row = gold[case_number]
            context = stage_a[row["lineage_id"]][row["field_name"]]
            cases.append(
                {
                    "case_number": case_number,
                    "lineage_id": row["lineage_id"],
                    "context": context,
                    "target": row["reference_item_id"] or None,
                    "reference_decision": row["reference_decision"],
                    "human_labels": {
                        axis.value: (row[axis.value] or None) for axis in ClassificationAxis
                    },
                    "human_bases": {
                        axis.value: row[f"{axis.value}_decision_basis"]
                        for axis in ClassificationAxis
                    },
                    "automated": classify_context(context, model=model),
                }
            )

        retrieval_cases = [case for case in cases if case["reference_decision"] == "reference_item"]
        if len(retrieval_cases) != 82:
            raise SystemExit(
                f"HARD BLOCKER: expected 82 reference_item cases, found {len(retrieval_cases)}"
            )

        runs: dict[str, list[RetrievalResult]] = {}
        for arm in (*REPRESENTATION_ARMS, *CLASSIFICATION_ARMS):
            runs[arm.name] = run_arm(
                arm, retrieval_cases, model=model, documents=documents, weights=weights
            )

        factorial: list[dict[str, Any]] = []
        if args.full_factorial:
            from ovg_crf_mapper.experiments.context_first_v1.scopes import (
                ContextScope,
                StructureScope,
            )

            for context_scope in ContextScope:
                for structure_scope in StructureScope:
                    name = f"{context_scope.value}+{structure_scope.value}"
                    arm = RetrievalArm(
                        name=name,
                        context_scope=context_scope,
                        structure_scope=structure_scope,
                        classification=ClassificationCondition.NONE,
                    )
                    results = run_arm(
                        arm, retrieval_cases, model=model, documents=documents, weights=weights
                    )
                    score = score_retrieval(results, arm=name, population="reference_item")
                    factorial.append(json.loads(score.model_dump_json()))

    # ---- retrieval -------------------------------------------------------------------
    scores = {
        name: score_retrieval(results, arm=name, population="reference_item")
        for name, results in runs.items()
    }
    contrasts = [
        paired_difference(runs["R1"], runs["R3"], contrast="R3 - R1", metric=metric)
        for metric in ("reciprocal_rank", "recall_at_1", "recall_at_5", "recall_at_10")
    ]
    contrasts += [
        paired_difference(runs["R1"], runs["R2"], contrast="R2 - R1", metric=metric)
        for metric in ("reciprocal_rank", "recall_at_1", "recall_at_5", "recall_at_10")
    ]
    contrasts += [
        paired_difference(runs["R2"], runs["R3"], contrast="R3 - R2", metric=metric)
        for metric in ("reciprocal_rank", "recall_at_1", "recall_at_5", "recall_at_10")
    ]
    contrasts += [
        paired_difference(runs["C0"], runs["CH"], contrast="CH - C0", metric=metric)
        for metric in ("reciprocal_rank", "recall_at_1", "recall_at_5", "recall_at_10")
    ]
    contrasts += [
        paired_difference(runs["C0"], runs["CA"], contrast="CA - C0", metric=metric)
        for metric in ("reciprocal_rank", "recall_at_1", "recall_at_5", "recall_at_10")
    ]
    contrasts += [
        paired_difference(runs["CA"], runs["CH"], contrast="CH - CA", metric=metric)
        for metric in ("reciprocal_rank", "recall_at_1", "recall_at_5", "recall_at_10")
    ]

    lineage_tables = {name: per_lineage(results, arm=name) for name, results in runs.items()}

    # ---- coverage / routing ----------------------------------------------------------
    # Routing reads the R3 representation, so the score it thresholds is the one the full
    # representation produces. Scored over all 140, never mixed into the retrieval figures.
    with use_reference_model(model):
        routing_arm = REPRESENTATION_ARMS[2]
        routing_runs = run_arm(
            routing_arm, cases, model=model, documents=documents, weights=weights
        )
    top_scores = {
        result.case_number or 0: (result.candidates[0].score if result.candidates else 0.0)
        for result in routing_runs
    }
    threshold, folds = tune_threshold(cases, top_scores)
    expected = [case["reference_decision"] for case in cases]
    predicted = [route(case, top_scores[case["case_number"]], threshold) for case in cases]
    coverage = score_coverage(expected, predicted, population="all_development_occurrences")

    # ---- classification against the human gold ---------------------------------------
    axis_scores = [
        score_axis_classification(
            axis.value,
            [case["human_labels"][axis.value] for case in cases],
            [case["human_bases"][axis.value] for case in cases],
            [getattr(case["automated"], axis.value).label for case in cases],
        )
        for axis in ClassificationAxis
    ]

    payload = {
        "experiment": EXPERIMENT_NAME,
        "stage": "C",
        "stage_c_version": STAGE_C_VERSION,
        "reference_model_checksum": model.binding.workbook_checksum,
        "gold_sha256": sha256(args.gold),
        "sources_sha256": sha256(args.sources),
        "representation_source": (
            "the declared source packages through the frozen Stage A import. The human gold "
            "supplies reference_decision, reference_item_id and the three human axis labels "
            "only -- never the occurrence structure or context (DL-101)."
        ),
        "representation_fidelity": fidelity_report(cases),
        "held_out_opened": False,
        "claim": (
            "Development-only. The target is the human-selected reference item and is a "
            "RETRIEVAL target, not a confirmed semantic relation. No held-out performance is "
            "claimed."
        ),
        "weights": json.loads(weights.model_dump_json()),
        "populations": {
            "retrieval": len(retrieval_cases),
            "coverage": len(cases),
            "by_reference_decision": dict(Counter(expected)),
        },
        "retrieval": {name: json.loads(score.model_dump_json()) for name, score in scores.items()},
        "paired_differences": [json.loads(c.model_dump_json()) for c in contrasts],
        "per_lineage": lineage_tables,
        "macro_lineage": {
            name: {
                metric: macro_lineage(rows, metric)
                for metric in ("recall_at_1", "recall_at_5", "recall_at_10", "mrr")
            }
            for name, rows in lineage_tables.items()
        },
        "routing": {
            "rule": (
                "scope router operational -> out_of_scope; else top R3 candidate score >= "
                "threshold -> reference_item; else potential_reference_model_gap"
            ),
            "threshold": threshold,
            "threshold_selection": "leave-one-development-lineage-out, frozen",
            "folds": folds,
        },
        "coverage_routing": json.loads(coverage.model_dump_json()),
        "classification_vs_human_gold": [json.loads(s.model_dump_json()) for s in axis_scores],
        "sensitivity_full_factorial": factorial,
    }

    args.out.mkdir(parents=True, exist_ok=True)
    results_json = args.out / "CONTEXT_FIRST_V1_STAGE_C_RESULTS.json"
    results_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    report = args.out / "CONTEXT_FIRST_V1_STAGE_C_RESULTS.md"
    report.write_text(render_report(payload), encoding="utf-8")

    print(f"retrieval population : {len(retrieval_cases)}")
    print(f"coverage population  : {len(cases)}")
    for name in ("R1", "R2", "R3", "C0", "CH", "CA"):
        score = scores[name]
        print(
            f"  {name:<3} R@1 {score.recall_at_1:.3f}  R@5 {score.recall_at_5:.3f}  "
            f"R@10 {score.recall_at_10:.3f}  MRR {score.mrr:.3f}  median rank "
            f"{score.median_target_rank}"
        )
    print(f"routing accuracy     : {coverage.accuracy:.3f}  macro F1 {coverage.macro_f1:.3f}")
    for axis_score in axis_scores:
        print(
            f"  {axis_score.axis:<18} human assigned {axis_score.human_assigned:>3}  "
            f"machine coverage {axis_score.coverage_on_assigned:.3f}  "
            f"accuracy {axis_score.accuracy_on_assigned:.3f}"
        )
    print(f"\nwritten to {results_json} and {report}")
    return 0


OPERATIONAL_ROUTE = "workflow_or_edc_operational"

#: The thresholds the tuner is allowed to consider. A coarse grid on purpose: a finer one would
#: fit the 140 development cases more closely without being any more defensible.
THRESHOLD_GRID = tuple(round(0.1 * step, 2) for step in range(0, 21))


def route(case: dict[str, Any], top_score: float, threshold: float) -> str:
    """The routing decision for one occurrence.

    A declared rule with exactly one free parameter:

    * the scope router calls it operational -> `out_of_scope`;
    * otherwise a top candidate at or above the threshold -> `reference_item`;
    * otherwise -> `potential_reference_model_gap`.

    The order matters. Scope is checked first because an occurrence that is not about a
    participant at all cannot be a reference-model gap however well it retrieves -- the model is
    right not to contain it.
    """
    if case["context"].clinical_scope_route == OPERATIONAL_ROUTE:
        return "out_of_scope"
    return "reference_item" if top_score >= threshold else "potential_reference_model_gap"


def tune_threshold(
    cases: list[dict[str, Any]], top_scores: dict[int, float]
) -> tuple[float, list[dict[str, Any]]]:
    """Choose the routing threshold leave-one-development-lineage-out.

    Held out by **lineage**, not by case: cases from one form share wording, so a case-wise split
    would let the tuner see near-copies of what it is scored on and report an optimism that will
    not survive a new form.

    The value selected is the one most often best across the folds, and it is frozen here. No
    held-out data is involved at any point.
    """
    lineages = sorted({case["lineage_id"] for case in cases})
    folds: list[dict[str, Any]] = []
    votes: Counter[float] = Counter()

    for held_out in lineages:
        train = [case for case in cases if case["lineage_id"] != held_out]
        if not train:
            continue
        best_threshold, best_f1 = THRESHOLD_GRID[0], -1.0
        for threshold in THRESHOLD_GRID:
            expected = [case["reference_decision"] for case in train]
            predicted = [route(case, top_scores[case["case_number"]], threshold) for case in train]
            macro = score_coverage(expected, predicted, population="fold").macro_f1
            if macro > best_f1:
                best_threshold, best_f1 = threshold, macro
        votes[best_threshold] += 1
        folds.append(
            {
                "held_out_lineage": held_out,
                "selected_threshold": best_threshold,
                "macro_f1": best_f1,
            }
        )

    selected = votes.most_common(1)[0][0] if votes else 1.0
    return selected, folds


def _table(rows: list[list[str]], header: list[str]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def _pct(value: float) -> str:
    return f"{value:.3f}"


def render_report(payload: dict[str, Any]) -> str:
    """The Chapter 5 tables, with retrieval, routing and classification kept apart."""
    retrieval = payload["retrieval"]
    lines = [
        "# context_first_v1 Stage C — results",
        "",
        "**Development only. No held-out claim.** Every figure below is measured on the frozen",
        "140-case development gold, which informed the method and is not lineage-separated from",
        "it. Nothing here licenses a statement about unseen forms.",
        "",
        "**The target is a retrieval target.** It is the reference item a human reviewer selected",
        "to examine. Whether the pair actually corresponds is Stage D's question, decided by the",
        "D1-D7 predicates on independently reviewed dimensions. A rank is not a relation.",
        "",
        f"Stage C version: `{payload['stage_c_version']}`  ",
        f"Reference model: `{payload['reference_model_checksum'][:16]}…`  ",
        f"Held-out opened: **{payload['held_out_opened']}**",
        "",
        "| population | cases |",
        "| --- | --- |",
        "| retrieval (`reference_decision == reference_item`) | "
        f"{payload['populations']['retrieval']} |",
        "| coverage / routing (all development occurrences) | "
        f"{payload['populations']['coverage']} |",
        "",
        "---",
        "",
        "## 1. Retrieval — representation ablations",
        "",
        "R1 wording only · R2 wording + identifier + form/section · R3 full Chapter 3",
        "representation. Classification signals are disabled in all three, so the only thing",
        "varying is how much of the occurrence the retriever may read.",
        "",
    ]

    header = [
        "arm",
        "cases",
        "Recall@1",
        "Recall@5",
        "Recall@10",
        "MRR",
        "median rank",
        "not retrieved",
    ]
    rows = []
    for name in ("R1", "R2", "R3"):
        score = retrieval[name]
        rows.append(
            [
                f"**{name}**",
                str(score["cases"]),
                _pct(score["recall_at_1"]),
                _pct(score["recall_at_5"]),
                _pct(score["recall_at_10"]),
                _pct(score["mrr"]),
                str(score["median_target_rank"]),
                str(score["not_retrieved"]),
            ]
        )
    lines += _table(rows, header)

    lines += ["", "### Target-rank distribution", ""]
    buckets = ["1", "2-5", "6-10", ">10", "not_retrieved"]
    rows = []
    for name in ("R1", "R2", "R3", "C0", "CH", "CA"):
        distribution = dict(tuple(pair) for pair in retrieval[name]["target_rank_distribution"])
        rows.append([f"**{name}**"] + [str(distribution.get(bucket, 0)) for bucket in buckets])
    lines += _table(rows, ["arm", *buckets])

    lines += [
        "",
        "### Paired differences",
        "",
        "Paired case by case, so the contrast cannot be moved by a differing denominator.",
        "",
    ]
    rows = []
    for entry in payload["paired_differences"]:
        rows.append(
            [
                entry["contrast"],
                entry["metric"],
                _pct(entry["baseline"]),
                _pct(entry["comparison"]),
                f"{entry['difference']:+.3f}",
                str(entry["cases"]),
                f"{entry['improved']}/{entry['unchanged']}/{entry['worsened']}",
            ]
        )
    lines += _table(
        rows,
        [
            "contrast",
            "metric",
            "baseline",
            "comparison",
            "difference",
            "cases",
            "better/same/worse",
        ],
    )

    lines += [
        "",
        "### Per lineage",
        "",
        "Macro-lineage means are unweighted, so one large lineage cannot carry the figure.",
        "",
    ]
    rows = []
    for name in ("R1", "R2", "R3", "C0", "CH", "CA"):
        macro = payload["macro_lineage"][name]
        rows.append(
            [
                f"**{name}**",
                _pct(macro["recall_at_1"]),
                _pct(macro["recall_at_5"]),
                _pct(macro["recall_at_10"]),
                _pct(macro["mrr"]),
            ]
        )
    lines += _table(rows, ["arm", "macro R@1", "macro R@5", "macro R@10", "macro MRR"])

    lines += ["", "Per-lineage detail for R3:", ""]
    rows = [
        [
            row["lineage_id"],
            str(row["cases"]),
            _pct(row["recall_at_1"]),
            _pct(row["recall_at_5"]),
            _pct(row["recall_at_10"]),
            _pct(row["mrr"]),
            str(row["median_target_rank"]),
        ]
        for row in payload["per_lineage"]["R3"]
    ]
    lines += _table(rows, ["lineage", "cases", "R@1", "R@5", "R@10", "MRR", "median rank"])

    lines += [
        "",
        "---",
        "",
        "## 2. Retrieval — classification contribution",
        "",
        "All three use the R3 representation; only the classification signal varies. Human nulls",
        "stay null: a `vocabulary_gap` or `insufficient_evidence` axis contributes no signal",
        "rather than a guessed one, and an `ambiguous_between` axis is not collapsed to one label.",
        "",
    ]
    rows = []
    for name in ("C0", "CH", "CA"):
        score = retrieval[name]
        rows.append(
            [
                f"**{name}**",
                str(score["cases"]),
                _pct(score["recall_at_1"]),
                _pct(score["recall_at_5"]),
                _pct(score["recall_at_10"]),
                _pct(score["mrr"]),
                str(score["median_target_rank"]),
            ]
        )
    lines += _table(
        rows, ["arm", "cases", "Recall@1", "Recall@5", "Recall@10", "MRR", "median rank"]
    )

    coverage = payload["coverage_routing"]
    lines += [
        "",
        "---",
        "",
        "## 3. Coverage / routing",
        "",
        "A different question from retrieval, reported separately and never averaged into it:",
        "does an occurrence reach the right *kind* of outcome?",
        "",
        f"* cases: **{coverage['cases']}**",
        f"* accuracy: **{_pct(coverage['accuracy'])}**",
        f"* macro F1: **{_pct(coverage['macro_f1'])}**",
        f"* routing threshold (leave-one-development-lineage-out, frozen): "
        f"**{payload['routing']['threshold']}**",
        "",
    ]
    rows = [
        [f"`{name}`", _pct(precision), _pct(recall), _pct(f1), str(support)]
        for name, precision, recall, f1, support in coverage["per_class"]
    ]
    lines += _table(rows, ["class", "precision", "recall", "F1", "support"])

    lines += [
        "",
        "### Confusion matrix",
        "",
        "Rows are the human decision, columns the routing.",
        "",
    ]
    predicted_classes = list(ROUTING_CLASSES)
    confusion = {(want, got): count for want, got, count in coverage["confusion"]}
    rows = [
        [f"`{want}`"] + [str(confusion.get((want, got), 0)) for got in predicted_classes]
        for want in ROUTING_CLASSES
    ]
    lines += _table(rows, ["human \\ routed", *[f"`{name}`" for name in predicted_classes]])

    lines += [
        "",
        "### Threshold selection",
        "",
        "Held out by lineage rather than by case: cases from one form share wording, so a",
        "case-wise split would let the tuner see near-copies of what it is scored on.",
        "",
    ]
    rows = [
        [fold["held_out_lineage"], str(fold["selected_threshold"]), _pct(fold["macro_f1"])]
        for fold in payload["routing"]["folds"]
    ]
    lines += _table(rows, ["held-out lineage", "selected threshold", "fold macro F1"])

    lines += [
        "",
        "---",
        "",
        "## 4. Contextual classification against the human development gold",
        "",
        "Scored only where the human assigned a label. A human null is **not** a class: it",
        "records that the axis was unavailable, and counting it as an error would invent a ground",
        "truth nobody supplied.",
        "",
    ]
    rows = []
    for score in payload["classification_vs_human_gold"]:
        bases = ", ".join(f"{name} {count}" for name, count in score["human_null_by_basis"])
        rows.append(
            [
                f"`{score['axis']}`",
                str(score["human_assigned"]),
                str(score["human_null"]),
                _pct(score["coverage_on_assigned"]),
                _pct(score["accuracy_on_assigned"]),
                str(score["machine_assigned_where_human_null"]),
                bases or "—",
            ]
        )
    lines += _table(
        rows,
        [
            "axis",
            "human assigned",
            "human null",
            "machine coverage",
            "accuracy on assigned",
            "machine labelled a human null",
            "human null bases",
        ],
    )

    lines += [
        "",
        "The last two columns are reported, not scored. Where the human recorded no label there",
        "is nothing for the machine to be right or wrong against, and a machine label there is a",
        "candidate for review rather than an error.",
        "",
    ]

    if payload.get("sensitivity_full_factorial"):
        lines += [
            "---",
            "",
            "## 5. Sensitivity — the full ContextScope x StructureScope factorial",
            "",
            "Secondary. The pre-specified contrasts are R1/R2/R3 above.",
            "",
        ]
        rows = [
            [
                f"`{entry['arm']}`",
                _pct(entry["recall_at_1"]),
                _pct(entry["recall_at_5"]),
                _pct(entry["mrr"]),
            ]
            for entry in payload["sensitivity_full_factorial"]
        ]
        lines += _table(rows, ["arm", "Recall@1", "Recall@5", "MRR"])
        lines.append("")

    lines += [
        "---",
        "",
        "## What these numbers do not say",
        "",
        "* Nothing about held-out performance. This is development material.",
        "* Nothing about whether a retrieved pair *corresponds*. The target is what a human chose",
        "  to examine, and Stage D decides correspondence from independently reviewed D1-D7",
        "  states through the frozen predicates.",
        "* Nothing about the role vocabulary. The 45 `vocabulary_gap` findings are an observed",
        "  result carried into the retrieval as an absent signal, not a defect to be patched.",
        "",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
