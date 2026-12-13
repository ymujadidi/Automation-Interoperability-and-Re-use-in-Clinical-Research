"""Sensitivity of one study's run to the transformation-outcome correction (DL-085, DL-086).

Runs the **same build** over the same source package twice: once with the pre-correction
behaviour restored — the outcome implied by a candidate rule's `transform_kind`, whatever the
preconditions — and once with the corrected policy in force. Reverting the code instead would
compare two versions of the pipeline and attribute the whole difference to this correction.

A development sensitivity check, not held-out evaluation. It measures what changed.

    python scripts/measure_transformation_outcomes.py --crf <path> --study-id <id> --out <json>
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from ovg_crf_mapper.config.settings import Settings, use_settings
from ovg_crf_mapper.contracts.enums import (
    ComponentKind,
    PreconditionState,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import DerivationRun
from ovg_crf_mapper.eligibility.engine import EligibilityResult
from ovg_crf_mapper.normalisation.service import NormalisationResult
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.provenance.derived_from import build_derived_from_links
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from ovg_crf_mapper.transformations import outcomes as outcomes_module
from ovg_crf_mapper.transformations.engine import TransformationRun
from ovg_crf_mapper.transformations.outcomes import OutcomeDecision, PreconditionAssessment

#: The pre-correction mapping: a rule's kind decided the outcome on its own.
_KIND_TO_OUTCOME = {
    "normalisation": "normalisesTo",
    "derivation": "canDerive",
    "no_safe_transform": "noSafeTransform",
}


def _pre_correction(
    *, model: Any, item: Any, candidates: Any, normalised: Any, dimensions: Any
) -> tuple[OutcomeDecision, PreconditionAssessment, Any]:
    """What the engine did before DL-085: kind implied the outcome, preconditions unknown."""
    unknown = PreconditionAssessment(
        status=PreconditionState.UNKNOWN,
        missing=("the rule's preconditions are stated in prose and were not verified",),
    )
    if not candidates or len(candidates) > 1:
        return (
            OutcomeDecision(
                outcome="unknown",
                rule_id="TX-BASELINE",
                rationale="no single named rule",
            ),
            unknown,
            None,
        )
    rule = candidates[0]
    kind = rule.transform_kind.strip().casefold()
    implied = _KIND_TO_OUTCOME.get(kind, "unknown")
    return (
        OutcomeDecision(
            outcome=implied,
            rule_id="TX-BASELINE",
            rationale="the candidate rule's transform_kind, applied directly",
        ),
        unknown,
        rule,
    )


def _measure(run: PipelineRun) -> dict[str, Any]:
    transformation = cast(TransformationRun, run.results[StageId.TRANSFORM])
    derivation = cast(DerivationRun, run.results[StageId.DERIVE])
    comparison = cast(ComparisonRun, run.results[StageId.ASSESS])
    normalised = cast(NormalisationResult, run.results[StageId.NORMALISE])
    eligibility = cast(EligibilityResult, run.results[StageId.TYPE])

    decisions = transformation.decisions
    outcomes = Counter(d.final_transformation_outcome for d in decisions)
    preconditions = Counter(d.precondition_status.value for d in decisions)
    positive_with_established = sum(
        1
        for d in decisions
        if d.final_transformation_outcome in ("normalisesTo", "canDerive")
        and d.precondition_status is PreconditionState.YES
    )
    candidates_unknown = sum(
        1
        for d in decisions
        if d.candidate_rule_id is not None and d.precondition_status is PreconditionState.UNKNOWN
    )

    links = build_derived_from_links(run.imported.occurrences, normalised.occurrences)
    link_status = Counter(link.evidence_status.value for link in links)
    derived_value = sum(
        1
        for assessment in eligibility.assessments
        if assessment.typing.component_kind is ComponentKind.DERIVED_VALUE
    )

    return {
        "transformation_decisions": len(decisions),
        "outcome_normalisesTo": outcomes.get("normalisesTo", 0),
        "outcome_canDerive": outcomes.get("canDerive", 0),
        "outcome_none": outcomes.get("none", 0),
        "outcome_noSafeTransform": outcomes.get("noSafeTransform", 0),
        "outcome_unknown": outcomes.get("unknown", 0),
        "positive_with_preconditions_yes": positive_with_established,
        "preconditions_yes": preconditions.get("yes", 0),
        "preconditions_not_applicable": preconditions.get("not_applicable", 0),
        "preconditions_unknown": preconditions.get("unknown", 0),
        "candidate_rules_with_unknown_preconditions": candidates_unknown,
        "decisions_carrying_a_candidate_rule": len(transformation.with_a_named_rule),
        "distinct_candidate_rules": len(
            {d.candidate_rule_id for d in decisions if d.candidate_rule_id}
        ),
        "derived_value_occurrences": derived_value,
        "derived_from_links": len(links),
        "derived_from_resolved": link_status.get("resolved", 0),
        "derived_from_partially_resolved": link_status.get("partially_resolved", 0),
        "derived_from_unresolved": link_status.get("unresolved", 0),
        "relations_resolved": len(derivation.resolved),
        "relations_abstained": len(derivation.abstained),
        "relation_distribution": dict(
            sorted(
                Counter(
                    d.correspondence.relation or "abstained" for d in derivation.derivations
                ).items()
            )
        ),
        "clinical_pairs": len(comparison.assessments),
        "assertions": len(run.assertions),
    }


def _examples(run: PipelineRun, limit: int = 10) -> dict[str, list[dict[str, Any]]]:
    transformation = cast(TransformationRun, run.results[StageId.TRANSFORM])
    normalised = cast(NormalisationResult, run.results[StageId.NORMALISE])
    by_id = {o.occurrence_id: o for o in run.imported.occurrences}

    preserved: list[dict[str, Any]] = []
    seen: set[str] = set()
    for (occurrence_id, target), decision in zip(
        transformation.pair_keys, transformation.decisions, strict=True
    ):
        if decision.candidate_rule_id is None or decision.candidate_rule_id in seen:
            continue
        seen.add(decision.candidate_rule_id)
        occurrence = by_id.get(occurrence_id)
        preserved.append(
            {
                "label": (
                    occurrence.source_text_normalised or occurrence.source_text_original or ""
                    if occurrence
                    else ""
                )[:70],
                "target": target,
                "candidate_rule_id": decision.candidate_rule_id,
                "candidate_transform_kind": decision.candidate_transform_kind,
                "precondition_status": decision.precondition_status.value,
                "final_transformation_outcome": decision.final_transformation_outcome,
                "outcome_rule_id": decision.outcome_rule_id,
            }
        )

    links = build_derived_from_links(run.imported.occurrences, normalised.occurrences)
    described = [
        {
            "derived_component_id": link.derived_component_id,
            "source_component_ids": list(link.source_component_ids),
            "unresolved_references": list(link.unresolved_references),
            "original_expression": link.original_expression[:110],
            "normalised_expression": (link.normalised_expression or "")[:110],
            "evidence_status": link.evidence_status.value,
            "parse_status": link.parse_status.value,
        }
        for link in links
    ]
    unresolved = [d for d in described if d["evidence_status"] != "resolved"]
    return {
        "preserved_candidates": preserved[:limit],
        "derived_from": described[:limit],
        "unresolved_derivations": unresolved[:limit],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crf", type=Path, required=True)
    parser.add_argument("--study-id", required=True)
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, default=Path(".ovg-runs-tx"))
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

    for name, decider in (
        ("before", _pre_correction),
        ("after", outcomes_module.decide_outcome),
    ):
        # The baseline arm cannot write a positive outcome through the corrected contract, so
        # its decisions are measured from the policy directly rather than persisted. Only the
        # `after` arm runs the whole pipeline to assembly.
        with (
            patch.object(outcomes_module, "decide_outcome", decider),
            patch(
                "ovg_crf_mapper.transformations.engine.decide_outcome",
                decider,
            ),
            patch(
                "ovg_crf_mapper.contracts.transformation.POSITIVE_OUTCOMES",
                frozenset() if name == "before" else frozenset({"normalisesTo", "canDerive"}),
            ),
            use_settings(settings),
            use_reference_model(model),
        ):
            run = PipelineRun(
                package,
                model=model,
                settings=Settings(work_dir=args.work_dir / name),
                resume=False,
            )
            run.execute()
            arms[name] = _measure(run)
            if name == "after":
                examples = _examples(run)

    report = {
        "study_id": args.study_id,
        "source_file": str(args.crf),
        "reference_model_version": model.binding.framework_version,
        "reference_model_checksum": model.binding.workbook_checksum,
        "analysis_kind": "development sensitivity check, not held-out evaluation",
        "arms": arms,
        "examples": examples,
    }
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    keys = [k for k in arms["before"] if not isinstance(arms["before"][k], dict)]
    width = max(len(k) for k in keys)
    print(f"{'metric':<{width}}  {'before':>10}  {'after':>10}")
    for key in keys:
        print(f"{key:<{width}}  {arms['before'][key]!s:>10}  {arms['after'][key]!s:>10}")
    print(f"\nrelations before: {arms['before']['relation_distribution']}")
    print(f"relations after:  {arms['after']['relation_distribution']}")
    print(f"\nwritten to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
