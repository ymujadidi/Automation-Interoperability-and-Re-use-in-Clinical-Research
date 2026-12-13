"""Sensitivity of one study's run to pre-retrieval scope routing (DL-083, DL-084).

Runs the **same code** over the same source package twice: once with the router returning
`clinical_candidate_search` for every occurrence, which is exactly the behaviour before this
correction, and once with the router in force. Every other input is identical, so the
difference between the two columns is the correction and nothing else.

This is a development/application sensitivity analysis, not held-out evaluation. It measures
what changed. It does not measure whether the changes are right, and a fall in the review
count is not evidence of correctness.

    python scripts/measure_scope_routing.py --crf <path> --study-id <id> --out <json>
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from ovg_crf_mapper.config.settings import Settings, use_settings
from ovg_crf_mapper.contracts.enums import (
    ClinicalScopeRoute,
    SourcePlatform,
    TypingDecision,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import DerivationRun
from ovg_crf_mapper.coverage.service import CoverageRun
from ovg_crf_mapper.governance.review import build_review_queue
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval import service as retrieval_service
from ovg_crf_mapper.retrieval.service import RetrievalRun
from ovg_crf_mapper.scope.clinical_routing import (
    SCOPE_ROUTING_VERSION,
    ScopeEvidenceView,
    ScopeRouteDecision,
    route_occurrence,
)
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from ovg_crf_mapper.transformations.engine import TransformationRun


def _all_clinical(view: ScopeEvidenceView) -> ScopeRouteDecision:
    """The pre-correction behaviour: every occurrence enters clinical candidate search."""
    return ScopeRouteDecision(
        occurrence_id=view.occurrence_id,
        route=ClinicalScopeRoute.CLINICAL_CANDIDATE_SEARCH,
        rule_id="SCOPE-DISABLED",
        rationale="scope routing disabled for the baseline arm of the sensitivity analysis",
    )


def _measure(run: PipelineRun, seconds: float) -> dict[str, Any]:
    # `PipelineRun.results` is keyed by stage and typed as the base model, so each stage's
    # concrete type is asserted here rather than assumed.
    retrieval = cast(RetrievalRun, run.results[StageId.RETRIEVE])
    coverage = cast(CoverageRun, run.results[StageId.COVERAGE])
    comparison = cast(ComparisonRun, run.results[StageId.ASSESS])
    derivation = cast(DerivationRun, run.results[StageId.DERIVE])
    transformation = cast(TransformationRun, run.results[StageId.TRANSFORM])

    routes = Counter(result.scope_route.value for result in retrieval.results)
    outcomes = Counter(decision.outcome.value for decision in coverage.decisions)
    rules = Counter(
        result.scope_rule_id
        for result in retrieval.results
        if result.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
    )
    queue = build_review_queue(run.assertions)

    linkable = sum(
        1 for result in retrieval.results if result.typing_decision is TypingDecision.LINKABLE
    )

    def linkable_on(route: ClinicalScopeRoute) -> int:
        return sum(
            1
            for result in retrieval.results
            if result.typing_decision is TypingDecision.LINKABLE and result.scope_route is route
        )

    # `uncertain` still searches the clinical catalogue: it changes no behaviour, it only
    # makes the unsettled scope visible (DL-083).
    searched = linkable_on(ClinicalScopeRoute.CLINICAL_CANDIDATE_SEARCH) + linkable_on(
        ClinicalScopeRoute.UNCERTAIN
    )
    return {
        "occurrences_imported": len(run.imported.occurrences),
        "occurrences_linkable": linkable,
        "occurrences_entering_clinical_retrieval": searched,
        "routed_workflow_or_edc_operational": routes.get("workflow_or_edc_operational", 0),
        "routed_workflow_and_linkable": linkable_on(ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL),
        "routed_uncertain": routes.get("uncertain", 0),
        "routed_uncertain_and_linkable": linkable_on(ClinicalScopeRoute.UNCERTAIN),
        "routing_rules_fired": dict(sorted(rules.items())),
        "clinical_pairs_formed": len(comparison.assessments),
        "coverage_candidate_found": outcomes.get("candidate_found", 0),
        "coverage_potential_gap": outcomes.get("potential_gap", 0),
        "coverage_uncertain": outcomes.get("uncertain", 0),
        "coverage_out_of_scope": outcomes.get("outOfScope", 0),
        "relations_resolved": len(derivation.resolved),
        "relations_abstained": len(derivation.abstained),
        "transformations_asserted": sum(
            1
            for decision in transformation.decisions
            if decision.final_transformation_outcome is not None
        ),
        "assertions": len(run.assertions),
        "review_queue_total": queue.total,
        "review_queue_by_reason": {
            reason: len(ids) for reason, ids in sorted(queue.by_reason.items())
        },
        "wall_clock_seconds": round(seconds, 2),
    }


def _examples(run: PipelineRun, limit: int = 12) -> dict[str, list[dict[str, Any]]]:
    """Representative occurrences on both sides of the decision, with their evidence."""
    retrieval = cast(RetrievalRun, run.results[StageId.RETRIEVE])
    by_id = {o.occurrence_id: o for o in run.imported.occurrences}

    def describe(result: Any) -> dict[str, Any]:
        occurrence = by_id[result.occurrence_id]
        return {
            "form": occurrence.source_form,
            "section": occurrence.source_section,
            # The normalised form, which is what the router read: the authored labels in
            # this corpus are rich text and the raw markup is unreadable in a report.
            "label": (occurrence.source_text_normalised or occurrence.source_text_original or "")[
                :90
            ],
            "route": result.scope_route.value,
            "rule": result.scope_rule_id,
            "evidence": [f"{pointer.locator}:{pointer.quote}" for pointer in result.scope_evidence],
        }

    moved = [
        describe(r)
        for r in retrieval.results
        if r.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
    ]
    unsettled = [
        describe(r) for r in retrieval.results if r.scope_route is ClinicalScopeRoute.UNCERTAIN
    ]
    retained = [
        describe(r)
        for r in retrieval.results
        if r.scope_route is ClinicalScopeRoute.CLINICAL_CANDIDATE_SEARCH
        and r.typing_decision is TypingDecision.LINKABLE
        and r.scope_evidence
    ]
    step = max(1, len(moved) // limit)
    return {
        "moved_out": moved[::step][:limit],
        "uncertain": unsettled[: limit // 2],
        "retained_despite_operational_wording": retained[: limit // 2],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crf", type=Path, required=True)
    parser.add_argument("--study-id", required=True)
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, default=Path(".ovg-runs-scope"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    model = load_reference_model(args.workbook)
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=args.crf,
        study_id=args.study_id,
        subject_scope=SubjectScope.UNKNOWN,
    )
    settings = Settings(work_dir=args.work_dir)

    arms: dict[str, dict[str, Any]] = {}
    examples: dict[str, Any] = {}

    # `resume=False` and a distinct work directory per arm: the two arms must not read each
    # other's cached stages, and the whole point is that their retrieval keys differ.
    #
    # The baseline arm substitutes the router rather than reverting the code, so both arms run
    # the *same* build. Anything else would compare two versions of the pipeline and attribute
    # the whole difference to this correction.
    for name, router in (("before", _all_clinical), ("after", route_occurrence)):
        with (
            patch.object(retrieval_service, "route_occurrence", router),
            use_settings(settings),
            use_reference_model(model),
        ):
            run = PipelineRun(
                package,
                model=model,
                settings=Settings(work_dir=args.work_dir / name),
                resume=False,
            )
            started = time.perf_counter()
            run.execute()
            arms[name] = _measure(run, time.perf_counter() - started)
            if name == "after":
                examples = _examples(run)

    report = {
        "study_id": args.study_id,
        "source_file": str(args.crf),
        "reference_model_version": model.binding.framework_version,
        "reference_model_checksum": model.binding.workbook_checksum,
        "scope_routing_version": SCOPE_ROUTING_VERSION,
        "model_assistance_enabled": False,
        "analysis_kind": "development/application sensitivity analysis, not held-out evaluation",
        "arms": arms,
        "examples": examples,
    }
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    keys = [k for k in arms["before"] if not isinstance(arms["before"][k], dict)]
    width = max(len(k) for k in keys)
    print(f"{'metric':<{width}}  {'before':>10}  {'after':>10}")
    for key in keys:
        print(f"{key:<{width}}  {arms['before'][key]!s:>10}  {arms['after'][key]!s:>10}")
    print(f"\nwritten to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
