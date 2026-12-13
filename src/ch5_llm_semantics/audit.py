"""Authorised artefact audit. Prints structural summaries only — never case text or labels."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

from ch5_llm_semantics import PACKAGE_VERSION
from ch5_llm_semantics.config import ExperimentConfig
from ch5_llm_semantics.errors import UnavailableAdapterError
from ch5_llm_semantics.instrument import load_instrument
from ch5_llm_semantics.projections import CHAPTER3_MAPPING, CHAPTER4_MAPPING, WORDING_COMPOSITION
from ovg_crf_mapper import __file__ as mapper_file
from ovg_crf_mapper.config.settings import get_settings
from ovg_crf_mapper.correspondence.deriver import DERIVER_VERSION
from ovg_crf_mapper.correspondence.flags import FLAG_POLICY_VERSION
from ovg_crf_mapper.experiments.context_first_v1.context import CONTEXT_BUILDER_VERSION
from ovg_crf_mapper.graph.projection import PROJECTION_VERSION as GRAPH_PROJECTION_VERSION
from ovg_crf_mapper.provenance.hashing import hash_file
from ovg_crf_mapper.semantic_comparison.d4q_decisive import D4Q_COMPARATOR_VERSION
from ovg_crf_mapper.semantic_comparison.orchestrator import COMPARISON_VERSION
from ovg_crf_mapper.semantic_comparison.states import DimensionStatePolicy

__all__ = ["run_audit"]


def _file_digest(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hash_file(path)


def run_audit(config: ExperimentConfig, *, repo_root: Path) -> dict[str, Any]:
    settings = get_settings()
    workbook = config.reference_model_path or settings.reference_model.workbook_path
    if workbook is not None:
        workbook = Path(workbook)
        if not workbook.is_absolute():
            workbook = repo_root / workbook

    report: dict[str, Any] = {
        "package_version": PACKAGE_VERSION,
        "software": {
            "ovg_crf_mapper_path": str(Path(mapper_file).resolve()),
            "python": sys.version.split()[0],
            "requires_python": ">=3.12,<3.13",
        },
        "versions": {
            "reference_model": "unverified",
            "form_representation_profile": CONTEXT_BUILDER_VERSION,
            "comparison_framework": COMPARISON_VERSION,
            "software_package": PACKAGE_VERSION,
            "deriver": DERIVER_VERSION,
            "flag_policy": FLAG_POLICY_VERSION,
            "d4q_comparator": D4Q_COMPARATOR_VERSION,
            "graph_projection": GRAPH_PROJECTION_VERSION,
            "dimension_state_policy": DimensionStatePolicy().version,
        },
        "wording_composition": WORDING_COMPOSITION,
        "chapter3_mapping": CHAPTER3_MAPPING,
        "chapter4_mapping": CHAPTER4_MAPPING,
        "authorised_source_roots": [str(p) for p in config.authorised_source_roots],
        "source_scope": {
            "permission": config.source_scope.permission if config.source_scope else None,
            "live_model_permissions": (
                config.source_scope.live_model_permissions if config.source_scope else False
            ),
            "classification_sources_included": (
                config.source_scope.classification_sources_included if config.source_scope else False
            ),
            "openclinica_primary_files_n": (
                len(config.source_scope.openclinica_primary_files) if config.source_scope else 0
            ),
            "redcap_primary_directory": (
                str(config.source_scope.redcap_primary_directory)
                if config.source_scope and config.source_scope.redcap_primary_directory
                else None
            ),
        },
        "restricted_boundary_roots": [str(p) for p in config.restricted_boundary_roots],
        "artefacts": {},
        "dimensions": {},
        "correspondence_rules": [],
        "conflicts": [],
        "blockers": [],
        "populations_exposed_during_development": [
            {
                "name": "context_first_v1 Stage D development set",
                "claim": "legacy_development mode only; never merge into new_challenge or legacy_reviewed_reanalysis",
                "independence": "unknown unless the case ledger records otherwise",
            },
            {
                "name": "legacy_reviewed_reanalysis selected pairs",
                "claim": "ch5_llm_retrospective_reviewed_v1 only; not the original Stage D cohort and not new_challenge",
                "independence": "selected after inspection of existing reviewer files; not a blinded new challenge",
            },
        ],
        "dataset_mode": config.dataset_mode.value,
        "experiment_id": config.experiment_id,
        "reusable_without_labels_or_network": [
            "SourceOccurrence / Stage A adapters",
            "OccurrenceContext builder",
            "correspondence.deriver.derive_for_pair",
            "DimensionStatePolicy",
            "hashing / scientific_policy_hash",
            "Ollama/OpenAI infrastructure adapters (wrapped; live disabled)",
        ],
    }

    if workbook is None or not workbook.is_file():
        report["blockers"].append(
            {
                "artefact": "authorised reference workbook",
                "why": "D4q question, permitted states, and correspondence predicates are workbook-owned",
                "operation": "real correspondence evaluation and freeze",
                "resolve": "Set reference_model_path to the authorised workbook and run audit locally",
            }
        )
        return report

    digest = _file_digest(workbook)
    report["artefacts"]["reference_workbook"] = {
        "path": str(workbook),
        "sha256": digest,
        "filename": workbook.name,
    }
    try:
        instrument = load_instrument(workbook, d4q_trigger_state=config.d4q_trigger_state)
    except UnavailableAdapterError as error:
        report["blockers"].append(
            {
                "artefact": error.artefact,
                "why": str(error),
                "operation": error.operation,
                "resolve": error.resolution,
            }
        )
        return report

    binding = instrument.model.binding
    report["versions"]["reference_model"] = binding.framework_version
    report["versions"]["framework_status"] = binding.framework_status
    report["versions"]["framework_frozen"] = binding.framework_frozen
    report["dimensions"] = {
        key: {
            "name": value["name"],
            "states": list(value["permitted_states"]),
            "role": value["role_in_correspondence"],
            "has_verdict_meaning": bool(
                value["verdict_meaning"] and value["verdict_meaning"] not in {"…", "..."}
            ),
        }
        for key, value in instrument.dimensions.items()
    }
    d4q = instrument.dimensions.get("D4q", {})
    report["d4q"] = {
        "question": instrument.d4q_question(),
        "states": list(d4q.get("permitted_states") or ()),
        "invocation_rule": (
            f"D4q is assessed if and only if D4 == {config.d4q_trigger_state!r} "
            "(SemanticPolicy.d4q_trigger_state, enforced by DimensionAssessmentSet)."
        ),
        "not_applicable": (
            "Workbook-permitted D4q state. In flags.py, D4q in {no, not_applicable} makes "
            "D4=incompatible count as KNOWN_MISMATCH_OR_OVERLAP rather than a decisive doesNotMatch."
        ),
        "not_defining": (
            "Workbook observation_mode on Standard_Items, used by the D3 comparator. "
            "It is not a D1-D6 output state."
        ),
    }
    report["correspondence_rules"] = [
        {
            "relation_or_outcome": row["relation_or_outcome"],
            "rule_type": row["rule_type"],
            "has_logic_expression": bool(row["logic_expression"]),
            "logic_expression_sha256": (
                hashlib.sha256(row["logic_expression"].encode()).hexdigest()
                if row["logic_expression"]
                else None
            ),
        }
        for row in instrument.correspondence_rule_summaries()
    ]
    report["conflicts"] = instrument.conflicts
    if instrument.conflicts:
        report["blockers"].append(
            {
                "artefact": "instrument vs chapter/code cross-check",
                "why": "; ".join(instrument.conflicts),
                "operation": "freeze of live evaluation",
                "resolve": "Do not silently choose. Record the conflict and obtain an explicit decision.",
            }
        )
    report["item_count"] = len(instrument.model.items)
    report["predicate_direction"] = "source-to-reference, via derive_for_pair over workbook rules"
    return report
