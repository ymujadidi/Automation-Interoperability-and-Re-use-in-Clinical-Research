"""CLI for the `context_first_v1` experiment. Stages A, B and B2 (DL-087, DL-088).

Nothing here is reachable from the production CLI. The `--experiment` flag is required and
accepts only `context_first_v1`, so an invocation that reaches this code has said so.

    python scripts/context_first_v1.py --experiment context_first_v1 \\
        --crf instrument.csv --workbook <path> --out results.json

Modes:

    --factorial          run all 15 ContextScope x StructureScope arms
    --bound-sweep        measure preceding_descriptive_rows in {1,3,5}
    --audit              audit every labelled dataset in the repository
    --llm-dry-run        project the cost of an LLM benchmark; never runs one
    --blind-packet DIR   write a blind adjudication packet and its manifest
    --compare-production run the production classifier over the same occurrences
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import classify_form
from ovg_crf_mapper.contracts.enums import ClassificationStatus, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.experiments.context_first_v1 import (
    AUDIT_VERSION,
    CLASSIFIER_VERSION,
    CONTEXT_BUILDER_VERSION,
    EXPERIMENT_NAME,
    LLM_BENCHMARK_ARMS,
    PROVIDERS_VERSION,
    SCOPE_VERSION,
    TARGETS_VERSION,
    VIEW_VERSION,
    BioClinicalBertProvider,
    ClassificationPolicy,
    ContextBounds,
    ContextScope,
    MethodLadder,
    OllamaClassificationProvider,
    StructureScope,
    arm_name,
    audit_repository,
    build_blind_packet,
    build_contexts,
    classification_targets,
    classify_contexts,
    describe_population,
    dry_run_llm_benchmark,
    factorial_arms,
    sweep_descriptive_rows,
)
from ovg_crf_mapper.experiments.context_first_v1.providers import load_declarations
from ovg_crf_mapper.experiments.context_first_v1.sensitivity import write_packet_manifest
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

ROOT = Path(__file__).resolve().parents[1]
# Canonical v1.2 axis names. Production's own axes keep their names and are read via the
# legacy layer where the two are compared (schema v1.2 §5).
AXES = ("procedural_role", "standards_domain", "semantic_intent")
PRODUCTION_AXES = {
    "procedural_role": "role",
    "standards_domain": "domain",
    "semantic_intent": "intent",
}


def _axis_summary(classifications: Any, axis_name: str) -> dict[str, Any]:
    total = len(classifications)
    axes = [getattr(result, axis_name) for result in classifications]
    assigned = [axis for axis in axes if axis.label is not None]
    return {
        "targets": total,
        "assigned": len(assigned),
        "abstained": total - len(assigned),
        "coverage": round(len(assigned) / total, 4) if total else 0.0,
        "disagreements": sum(1 for axis in axes if axis.disagreement),
        "needs_review": sum(1 for axis in axes if axis.needs_review),
        "by_method": dict(sorted(Counter(axis.method.value for axis in axes).items())),
        "labels": dict(
            sorted(Counter(axis.label for axis in assigned).items(), key=lambda kv: -kv[1])
        ),
        "mean_evidence_strength_where_assigned": (
            round(sum(axis.evidence_strength for axis in assigned) / len(assigned), 4)
            if assigned
            else None
        ),
        "by_decision_basis": dict(
            sorted(Counter(axis.decision_basis.value for axis in axes).items())
        ),
        "calibrated": any(axis.calibrated for axis in assigned),
        "intended_use": "routing_only",
    }


def _context_usage(targets: Any) -> dict[str, Any]:
    return {
        "with_a_heading": sum(1 for c in targets if c.nearest_preceding_heading),
        "with_preceding_descriptive_text": sum(1 for c in targets if c.preceding_descriptive_text),
        "with_a_previous_question": sum(1 for c in targets if c.previous_question),
        "with_a_next_question": sum(1 for c in targets if c.next_question),
        "with_a_resolved_parent": sum(
            1 for c in targets if any(p.occurrence_id for p in c.parent_fields)
        ),
        "generic_labels": sum(1 for c in targets if c.is_generic_label),
        "generic_labels_with_a_resolved_parent": sum(
            1
            for c in targets
            if c.is_generic_label and any(p.occurrence_id for p in c.parent_fields)
        ),
        "operational_scope_route": sum(
            1 for c in targets if c.clinical_scope_route == "workflow_or_edc_operational"
        ),
        "uncertain_scope_route": sum(1 for c in targets if c.clinical_scope_route == "uncertain"),
        "unresolved_references": sum(len(c.provenance.unresolved_references) for c in targets),
        "contexts_truncated": sum(1 for c in targets if c.provenance.truncated),
        "mean_components_read": (
            round(sum(len(c.provenance.read_component_ids) for c in targets) / len(targets), 3)
            if targets
            else 0.0
        ),
        "max_components_read": max(
            (len(c.provenance.read_component_ids) for c in targets), default=0
        ),
    }


def _production_summary(classification: Any, target_ids: set[str]) -> dict[str, Any]:
    """The production classifier restricted to the same target population."""
    results = [r for r in classification.results if r.occurrence_id in target_ids]
    summary: dict[str, Any] = {"targets": len(results)}
    for axis_name in AXES:
        axes = [getattr(result, PRODUCTION_AXES[axis_name]) for result in results]
        assigned = [axis for axis in axes if axis.label is not None]
        summary[axis_name] = {
            "assigned": len(assigned),
            "abstained": len(axes) - len(assigned),
            "coverage": round(len(assigned) / len(axes), 4) if axes else 0.0,
            "needs_review": sum(
                1 for axis in axes if axis.status is ClassificationStatus.NEEDS_REVIEW
            ),
            "labels": dict(
                sorted(Counter(axis.label for axis in assigned).items(), key=lambda kv: -kv[1])
            ),
        }
    return summary


def _agreement(experiment: Any, production: Any, target_ids: set[str]) -> dict[str, Any]:
    production_by_id = {
        r.occurrence_id: r for r in production.results if r.occurrence_id in target_ids
    }
    out: dict[str, Any] = {}
    for axis_name in AXES:
        both = agree = differ = only_experiment = only_production = neither = 0
        examples: list[dict[str, Any]] = []
        for result in experiment:
            other = production_by_id.get(result.occurrence_id)
            if other is None:
                continue
            mine = getattr(result, axis_name).label
            theirs = getattr(other, PRODUCTION_AXES[axis_name]).label
            if mine is not None and theirs is not None:
                both += 1
                if mine == theirs:
                    agree += 1
                else:
                    differ += 1
                    if len(examples) < 12:
                        examples.append(
                            {
                                "occurrence_id": result.occurrence_id,
                                "experiment": mine,
                                "production": theirs,
                            }
                        )
            elif mine is not None:
                only_experiment += 1
            elif theirs is not None:
                only_production += 1
            else:
                neither += 1
        out[axis_name] = {
            "both_assigned": both,
            "agree": agree,
            "differ": differ,
            "agreement_where_both_assigned": round(agree / both, 4) if both else None,
            "only_experiment_assigned": only_experiment,
            "only_production_assigned": only_production,
            "neither_assigned": neither,
            "disagreement_examples": examples,
            "interpretation": (
                "agreement between two methods, not accuracy. Neither column is gold. The "
                "production column is read under its own pre-v1.2 axis name via the "
                "migration layer."
            ),
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, choices=[EXPERIMENT_NAME])
    parser.add_argument("--crf", type=Path)
    parser.add_argument("--workbook", type=Path)
    parser.add_argument("--study-id")
    parser.add_argument("--corpus-name")
    parser.add_argument(
        "--platform",
        default=SourcePlatform.REDCAP.value,
        choices=[p.value for p in SourcePlatform],
    )
    parser.add_argument(
        "--context-scope",
        default=ContextScope.FULL_LOCAL_CONTEXT.value,
        choices=[s.value for s in ContextScope],
    )
    parser.add_argument(
        "--structure-scope",
        default=StructureScope.FULL_STRUCTURED_OCCURRENCE.value,
        choices=[s.value for s in StructureScope],
    )
    parser.add_argument("--declarations", type=Path, help="Explicit provider declarations.")
    parser.add_argument("--factorial", action="store_true")
    parser.add_argument("--bound-sweep", action="store_true")
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--llm-dry-run", action="store_true")
    parser.add_argument("--blind-packet", type=Path)
    parser.add_argument("--compare-production", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    report: dict[str, Any] = {
        "experiment": EXPERIMENT_NAME,
        "stage": "B2",
        "schema_version": "1.2",
        "versions": {
            "context_builder": CONTEXT_BUILDER_VERSION,
            "views": VIEW_VERSION,
            "scopes": SCOPE_VERSION,
            "classifier": CLASSIFIER_VERSION,
            "targets": TARGETS_VERSION,
            "providers": PROVIDERS_VERSION,
            "audit": AUDIT_VERSION,
        },
    }

    encoder_declaration, llm_declaration = load_declarations(args.declarations)
    encoder = BioClinicalBertProvider(encoder_declaration)
    llm = OllamaClassificationProvider(llm_declaration)
    report["providers"] = {
        "classifier": {
            "name": encoder.name,
            "available": encoder.available,
            "unavailable_reason": encoder.unavailable_reason,
        },
        "llm": {
            "name": llm.name,
            "available": llm.available,
            "unavailable_reason": llm.unavailable_reason,
        },
    }

    if args.audit:
        audit = audit_repository(ROOT)
        may_train, reason = audit.may_train()
        report["data_audit"] = {
            "datasets": [json.loads(d.model_dump_json()) for d in audit.datasets],
            "lineages": list(audit.lineages),
            "may_train": may_train,
            "reason": reason,
        }

    if args.crf and args.workbook:
        model = load_reference_model(args.workbook)
        package = SourcePackage(
            source_platform=SourcePlatform(args.platform),
            primary_crf_file=args.crf,
            study_id=args.study_id,
            subject_scope=SubjectScope.UNKNOWN,
        )
        with use_reference_model(model):
            imported = import_source_package(package, model=model)
            normalised = normalise_import(imported)
            eligibility = assess_eligibility(imported, normalised)
            contexts = build_contexts(imported, normalised, eligibility)
            population = describe_population(contexts)
            targets = classification_targets(contexts)
            target_ids = {c.occurrence_id for c in targets}

            report["corpus"] = args.corpus_name or args.crf.stem
            report["reference_model_version"] = model.binding.framework_version
            report["reference_model_checksum"] = model.binding.workbook_checksum
            report["bounds"] = ContextBounds().model_dump()
            report["population"] = json.loads(population.model_dump_json())
            report["context_usage"] = _context_usage(targets)

            arms = (
                factorial_arms()
                if args.factorial
                else ((ContextScope(args.context_scope), StructureScope(args.structure_scope)),)
            )
            report["arms"] = {}
            for arm in arms:
                policy = ClassificationPolicy(
                    context_scope=arm[0],
                    structure_scope=arm[1],
                    ladder=MethodLadder.RULES_ONLY,
                )
                classifications = classify_contexts(targets, model=model, policy=policy)
                report["arms"][arm_name(arm)] = {
                    "context_scope": arm[0].value,
                    "structure_scope": arm[1].value,
                    "ladder": MethodLadder.RULES_ONLY.value,
                    **{axis: _axis_summary(classifications, axis) for axis in AXES},
                }

            if args.bound_sweep:
                report["bound_sweep"] = [
                    json.loads(m.model_dump_json())
                    for m in sweep_descriptive_rows(imported, normalised, eligibility, model=model)
                ]

            if args.compare_production:
                production = classify_form(imported.occurrences, eligibility, model=model)
                default_policy = ClassificationPolicy(
                    context_scope=ContextScope(args.context_scope),
                    structure_scope=StructureScope(args.structure_scope),
                )
                experiment = classify_contexts(targets, model=model, policy=default_policy)
                report["production_summary"] = _production_summary(production, target_ids)
                report["agreement"] = _agreement(experiment, production, target_ids)

            if args.llm_dry_run:
                report["llm_dry_run"] = json.loads(
                    dry_run_llm_benchmark(
                        llm_declaration, arms=LLM_BENCHMARK_ARMS, targets=len(targets)
                    ).model_dump_json()
                )

            if args.blind_packet:
                arm = (ContextScope(args.context_scope), StructureScope(args.structure_scope))
                corpus = args.corpus_name or args.crf.stem
                packet = build_blind_packet(
                    targets,
                    arm=arm,
                    corpus=corpus,
                    output=args.blind_packet / f"blind-{corpus}-{arm_name(arm)}.csv",
                    salt=model.binding.workbook_checksum,
                )
                write_packet_manifest(
                    packet, args.blind_packet / f"manifest-{packet.packet_id}.json"
                )
                report["blind_packet"] = json.loads(packet.model_dump_json())

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if "population" in report:
        pop = report["population"]
        print(
            f"{report['corpus']}: imported={pop['imported_components']} "
            f"targets={pop['linkable_targets']} "
            f"context_only={pop['context_only_components']} "
            f"review={pop['eligibility_review_components']} "
            f"forms={pop['forms']}"
        )
        if pop["form_effect_note"]:
            print(f"  NOTE {pop['form_effect_note']}")
        for name, arm in report.get("arms", {}).items():
            print(f"  {name:56} " + " ".join(f"{axis}={arm[axis]['assigned']:>5}" for axis in AXES))
    print(f"\nwritten to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
