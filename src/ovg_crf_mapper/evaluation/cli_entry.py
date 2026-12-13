"""``ovg-crf evaluate``.

Runs the pipeline over the configured source packages, evaluates every stage that ran, and
writes the report. With no gold dataset the report is still produced — the reproducibility
figures are real and worth having — and every correctness figure says why it could not be
computed.

The RQ1 mode comparison runs when asked for. Without gold targets it reports *sensitivity*:
how much the retrieved ranking changes as the representation is restricted. It never calls
that an improvement.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TextIO

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import classify_form
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split, load_gold_dataset
from ovg_crf_mapper.evaluation.modes import (
    EvaluationMode,
    ModeComparison,
    compare_modes,
    mode_recall,
    restrict_import,
)
from ovg_crf_mapper.evaluation.ovg_gold import (
    OvgGoldLoadReport,
    load_ovg_gold,
    pair_gold_rows,
)
from ovg_crf_mapper.evaluation.partitions import partition_by_lineage
from ovg_crf_mapper.evaluation.predicate_check import check_predicates
from ovg_crf_mapper.evaluation.reports import EvaluationReport, build_report
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun, RunStore
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.retrieval.service import RetrievalRun, retrieve_for_form
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

__all__ = ["evaluate_package", "run_mode_study"]


def evaluate_package(
    package: SourcePackage,
    *,
    model: LoadedReferenceModel,
    settings: Settings,
    gold_path: str | Path | None = None,
    occurrence_gold: str | Path | None = None,
    pair_gold: str | Path | None = None,
    split: Split | None = None,
    work_dir: str | Path | None = None,
    calibration_claimed: bool = False,
) -> tuple[EvaluationReport, PipelineRun, OvgGoldLoadReport | None]:
    """Run the pipeline and evaluate every stage it reached.

    Two gold shapes are accepted: the framework's own JSON/YAML via ``gold_path``, and the
    supplied OVG reference tables via ``occurrence_gold`` / ``pair_gold``. The OVG tables are
    keyed by source field, so they can only be loaded once the import has run.

    Returns the run alongside the report, because the disagreement listing needs the pipeline
    outputs and re-running to get them would be both slow and a different run.
    """
    store = RunStore(work_dir or Path(".ovg-runs"), "eval")
    run = PipelineRun(package, model=model, settings=settings, store=store)
    run.execute()

    load_report: OvgGoldLoadReport | None = None
    if occurrence_gold and pair_gold:
        gold, load_report = load_ovg_gold(occurrence_gold, pair_gold, imported=run.imported)
        checked = check_predicates(pair_gold_rows(pair_gold), model=model)
    else:
        gold = load_gold_dataset(gold_path)
        checked = None

    report = build_report(
        run.outputs(),
        gold,
        split=split,
        reference_model_version=model.binding.framework_version,
        reference_model_checksum=model.binding.workbook_checksum,
        config_hash=settings.config_hash(),
        calibration_claimed=calibration_claimed,
        predicate_check=checked,
    )
    return report, run, load_report


def run_mode_study(
    package: SourcePackage,
    *,
    model: LoadedReferenceModel,
    settings: Settings,
    gold: GoldDataset,
    split: Split | None = None,
    top_k: int = 5,
) -> tuple[dict[EvaluationMode, RetrievalRun], tuple[ModeComparison, ...]]:
    """Run retrieval under each RQ1 mode over the same source package.

    The import happens once and is then *restricted*, so the three modes see the same
    components in the same order. Re-importing per mode would let a difference in parsing
    masquerade as a difference in representation.

    **Eligibility and classification are computed once, on the full representation, and held
    fixed across modes.** They are not part of the representation under study, and letting
    them vary destroys the experiment: eligibility decides whether a component is
    value-bearing by reading its datatype and response type, so ablating structured metadata
    ablates the gate as well as the retriever. Measured directly, that left 0 of 198
    components retrievable under ``wording_only`` -- not worse retrieval, but no retrieval at
    all and no comparison to make. Holding the gate fixed asks the question the plan asks:
    given the same components, what does the extra metadata buy the retriever?
    """
    imported = import_source_package(package, model=model)
    eligibility = assess_eligibility(imported, normalise_import(imported))
    classification = classify_form(imported.occurrences, eligibility, model=model)

    runs: dict[EvaluationMode, RetrievalRun] = {}
    for mode in EvaluationMode:
        restricted = restrict_import(imported, mode)
        runs[mode] = retrieve_for_form(
            restricted.occurrences,
            # Normalisation runs on the restricted view: the canonical datatype and response
            # domain a retriever compares against are exactly what is being ablated.
            normalise_import(restricted),
            eligibility,
            model=model,
            classifications=classification.results,
            top_k=top_k,
        )

    targets = {
        case: value
        for case, value in gold.as_lookup(LabelledAxis.REFERENCE_TARGET, split).items()
        if value
    }
    pairs = (
        (EvaluationMode.WORDING_ONLY, EvaluationMode.WORDING_PLUS_CONTEXT),
        (EvaluationMode.WORDING_PLUS_CONTEXT, EvaluationMode.FULL_STRUCTURED_REPRESENTATION),
        (EvaluationMode.WORDING_ONLY, EvaluationMode.FULL_STRUCTURED_REPRESENTATION),
    )
    comparisons = tuple(
        compare_modes(runs, mode_a, mode_b, targets or None) for mode_a, mode_b in pairs
    )
    return runs, comparisons


def evaluate(args: argparse.Namespace, out: TextIO, *, model: LoadedReferenceModel) -> int:
    """The ``ovg-crf evaluate`` handler."""
    settings = Settings.from_yaml(args.settings) if getattr(args, "settings", None) else Settings()
    package = SourcePackage(
        source_platform=args.platform,
        primary_crf_file=Path(args.crf),
        study_id=getattr(args, "study_id", None),
        subject_scope=SubjectScope(getattr(args, "subject_scope", None) or "unknown"),
    )
    split = Split(args.split) if getattr(args, "split", None) else None

    with use_reference_model(model):
        report, _run, load_report = evaluate_package(
            package,
            model=model,
            settings=settings,
            gold_path=getattr(args, "gold", None),
            occurrence_gold=getattr(args, "occurrence_gold", None),
            pair_gold=getattr(args, "pair_gold", None),
            split=split,
            work_dir=getattr(args, "work_dir", None),
        )
        if load_report is not None:
            print(f"[reference tables] {load_report.summary()}", file=out)
            if load_report.unresolved_source_fields:
                print(
                    "  unresolved source fields: "
                    + ", ".join(load_report.unresolved_source_fields),
                    file=out,
                )

        if getattr(args, "rq1", False):
            runs, comparisons = run_mode_study(
                package,
                model=model,
                settings=settings,
                gold=load_gold_dataset(getattr(args, "gold", None)),
                split=split,
            )
            print(report.render(), file=out)
            print("[RQ1: input-representation modes]", file=out)
            for comparison in comparisons:
                print(f"  {comparison.summary()}", file=out)
            targets = {
                case: value
                for case, value in load_gold_dataset(getattr(args, "gold", None))
                .as_lookup(LabelledAxis.REFERENCE_TARGET, split)
                .items()
                if value
            }
            for metric in mode_recall(runs, targets):
                print(f"  {metric}", file=out)
        else:
            print(report.render(), file=out)

        if getattr(args, "output", None):
            Path(args.output).write_text(report.to_json(), encoding="utf-8")
            print(f"report written to {args.output}", file=out)

        gold = load_gold_dataset(getattr(args, "gold", None))
        if gold.labels:
            plan = partition_by_lineage(gold, seed=settings.random_seed)
            print(f"\n[partitions] seed={plan.seed} lineages={plan.counts()}", file=out)
            if plan.unassignable:
                print(
                    f"  {len(plan.unassignable)} case(s) carry no form lineage and were not "
                    "assigned to a split",
                    file=out,
                )

    return 0
