"""Build corrected model-visible W/F/S inputs from the traced pipeline. No LLM."""

from __future__ import annotations

import csv
import inspect
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_llm_semantics.projections import wording_from_occurrence
from ovg_crf_mapper.adapters.openclinica3 import adapter as oc_adapter
from ovg_crf_mapper.adapters.openclinica3 import response_labels as oc_response_labels
from ovg_crf_mapper.adapters.redcap import adapter as rc_adapter
from ovg_crf_mapper.adapters.redcap import choices as rc_choices
from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import ExternalRulesExpected, SourcePlatform
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.experiments.context_first_v1 import context as context_mod
from ovg_crf_mapper.experiments.context_first_v1.context import CONTEXT_BUILDER_VERSION, build_contexts
from ovg_crf_mapper.normalisation import constraints as constraints_mod
from ovg_crf_mapper.normalisation.service import NORMALISER_VERSION, normalise_import
from ovg_crf_mapper.provenance.hashing import hash_file
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ch5_llm_semantics import projections as projections_mod

def _repo_root() -> Path:
    """Repository root, resolved from this file rather than hard-coded."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    raise RuntimeError("Could not locate the repository root from " + str(here))


def _external_source(variable: str) -> Path:
    """A source dictionary that is not redistributed with this repository."""
    value = os.environ.get(variable)
    if not value:
        raise SystemExit(
            f"Set {variable} to the source data dictionary. It is a study instrument "
            "and is not included in this repository. See DATA_AVAILABILITY.md."
        )
    path = Path(value)
    if not path.is_file():
        raise SystemExit(f"{variable} is set but does not name a file: {path}")
    return path


OUT = _repo_root() / "experiments" / "corrected_model_visible_projection_v1"
sys.path.insert(0, str(OUT))

from corrected_proj import (
    EXPERIMENT_ID,
    INVENTORY_VERSION,
    PROJECTION_VERSION,
    S_REPOSITORY_MODEL_EXPORT,
    S_REPRESENTATION_KIND,
)
from corrected_proj.inventory import (
    DEPENDENCY_PROPERTY_WHITELIST,
    EXCLUDED_FROM_MODEL_VISIBLE,
    NORMALISED_PROPERTY_WHITELIST,
    PROFILE_KEY_WHITELIST,
    RESPONSE_PROPERTY_WHITELIST,
    SOURCE_PROPERTY_WHITELIST,
    build_corrected_inventory,
)
from corrected_proj.render import (
    assert_w_restricted,
    dump_payload,
    parity,
    payload_hash,
    render_f,
    render_s,
    render_w,
)

REPO = _repo_root()
FROZEN = REPO / "experiments" / "final_diagnostic_wfs_cross_model" / "frozen"
OC_SRC = REPO / "openclinica_crf_a.xls"
VAC_SRC = REPO / "openclinica_crf_b.xls"
RC_SRC = _external_source("OVG_SOURCE_DICTIONARY")
# Study identifiers enter the occurrence identifiers. Neutral values are used by default. To
# reproduce the original identifiers, set these variables to the values used in the study.
STUDY_A = os.environ.get("OVG_STUDY_A_ID", "STUDY_A")
STUDY_B = os.environ.get("OVG_STUDY_B_ID", "STUDY_B")
STUDY_C = os.environ.get("OVG_STUDY_C_ID", "STUDY_C")
WORKBOOK = REPO / "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx"

CLASSIFICATION_IDS = tuple(f"Q{i:02d}" for i in range(1, 37))
SEMANTIC_IDS = tuple(f"P{i:02d}" for i in range(1, 13))


def _git() -> dict[str, Any]:
    def run(args: list[str]) -> str:
        return subprocess.check_output(args, cwd=REPO, text=True).strip()

    tracked = [
        "src/ovg_crf_mapper/adapters/openclinica3/adapter.py",
        "src/ovg_crf_mapper/adapters/openclinica3/response_labels.py",
        "src/ovg_crf_mapper/adapters/redcap/adapter.py",
        "src/ovg_crf_mapper/adapters/redcap/choices.py",
        "src/ovg_crf_mapper/normalisation/service.py",
        "src/ovg_crf_mapper/normalisation/constraints.py",
        "src/ovg_crf_mapper/experiments/context_first_v1/context.py",
        "src/ch5_llm_semantics/projections.py",
    ]
    dirty_tracked = run(["git", "status", "--porcelain", "--", *tracked])
    return {
        "commit": run(["git", "rev-parse", "HEAD"]),
        "commit_time": run(["git", "log", "-1", "--format=%cI"]),
        "subject": run(["git", "log", "-1", "--format=%s"]),
        "worktree_dirty": bool(run(["git", "status", "--porcelain"])),
        "executed_pipeline_paths_dirty": bool(dirty_tracked),
        "executed_pipeline_porcelain": dirty_tracked,
        "note": "HEAD is recorded. Executed module SHA-256 hashes are the exact version used.",
    }


def _module_record(name: str, module: Any) -> dict[str, str]:
    path = Path(inspect.getfile(module)).resolve()
    return {"name": name, "path": str(path), "sha256": hash_file(path)}


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _old_field_map(payload: Any) -> dict[str, Any]:
    if isinstance(payload, list):
        out: dict[str, Any] = {}
        for item in payload:
            if isinstance(item, dict) and "field" in item:
                out[str(item["field"])] = item.get("value")
        return out
    if isinstance(payload, dict) and isinstance(payload.get("facts"), list):
        out = {}
        for item in payload["facts"]:
            key = item.get("field") or item.get("property")
            if key:
                out[str(key)] = item.get("value")
        return out
    if isinstance(payload, dict) and "repository_occurrence" in payload:
        return _flatten_repository(payload["repository_occurrence"])
    if isinstance(payload, dict):
        return dict(payload)
    return {}


def _flatten_repository(node: Any, prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    if not isinstance(node, dict):
        return flat
    for key, value in node.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten_repository(value, path))
        else:
            flat[path] = value
    return flat


def _old_wording(payload: Any) -> str | None:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        if "wording" in payload:
            return payload.get("wording")
        if "question_text" in payload:
            return payload.get("question_text")
    return None


def _find_occurrence(
    occurrences: list[SourceOccurrence],
    *,
    component_id: str,
    form_name: str | None,
) -> SourceOccurrence:
    matches = [occ for occ in occurrences if occ.source_component_id == component_id]
    if form_name:
        form_matches = [occ for occ in matches if occ.source_form == form_name]
        if form_matches:
            matches = form_matches
    if len(matches) != 1:
        raise SystemExit(
            f"expected one occurrence for {component_id} form={form_name!r}, found {len(matches)}"
        )
    return matches[0]


def _response_definition(imported: Any, occurrence: SourceOccurrence) -> dict[str, Any] | None:
    registry = (imported.platform_profile or {}).get("response_labels") or {}
    label = (occurrence.platform_profile or {}).get("response_label")
    if not label:
        domain = occurrence.source_response_domain
        label = None if domain is None else domain.response_label_ref
    if not label:
        return None
    for definition in registry.get("definitions") or []:
        if definition.get("label") == label:
            return definition
    return None


def _bundle_for(
    occurrence: SourceOccurrence,
    imported: Any,
    norm_by: dict[str, Any],
    ctx_by: dict[str, Any],
) -> dict[str, Any]:
    by_component = {occ.source_component_id.casefold(): occ for occ in imported.occurrences}
    facts = build_corrected_inventory(
        occurrence,
        normalised=norm_by.get(occurrence.occurrence_id),
        context=ctx_by.get(occurrence.occurrence_id),
        response_definition=_response_definition(imported, occurrence),
        parent_occurrences=by_component,
    )
    wording_payload = render_w(occurrence)
    leaked = assert_w_restricted(wording_payload)
    if leaked:
        raise RuntimeError(f"W leaked properties: {leaked}")
    flat = render_f(facts)
    structured = render_s(facts)
    report = parity(facts, flat, structured)
    return {
        "occurrence": occurrence,
        "facts": facts,
        "W": wording_payload,
        "F": flat,
        "S": structured,
        "parity": report,
        "wording": wording_payload["wording"],
        "wording_availability": wording_payload["availability"],
        "limitations": next(
            (fact.value for fact in facts if fact.property == "normalisation_limitations"),
            [],
        ),
    }


def _identity(occurrence: SourceOccurrence) -> dict[str, Any]:
    return {
        "source_platform": occurrence.source_platform.value,
        "source_form": occurrence.source_form,
        "source_component_id": occurrence.source_component_id,
        "source_file": None if occurrence.source_provenance is None else occurrence.source_provenance.source_file,
    }


def _reason_codes(
    *,
    case_id: str,
    old_w: str | None,
    new_w: str | None,
    old_f: dict[str, Any],
    bundle: dict[str, Any],
    occurrence: SourceOccurrence,
) -> list[str]:
    reasons: list[str] = []
    if (old_w or "") != (new_w or ""):
        reasons.append("displayed_wording_changed")
    if case_id == "Q34":
        reasons.append("q34_text_properties_must_be_distinguished")
    if occurrence.source_description and (old_w or "") == occurrence.source_description and (new_w or "") != (old_w or ""):
        reasons.append("previous_w_used_internal_description")
    old_options = str(old_f.get("response_options") or "").strip()
    new_options = next((fact.value for fact in bundle["facts"] if fact.property == "response_options"), [])
    if not old_options and new_options:
        reasons.append("newly_exposed_response_options")
    defined = next((fact.value for fact in bundle["facts"] if fact.property == "response_defined_by_items"), [])
    if defined and "aegrade" in str(old_f.get("other_source_annotation") or "") and not old_options:
        reasons.append("newly_exposed_response_provenance")
    elif defined and not old_options:
        reasons.append("newly_exposed_response_provenance")
    if occurrence.source_applicability_raw and not any(
        fact.property == "parent_response_options" and fact.availability == "present"
        for fact in bundle["facts"]
    ):
        pass
    if occurrence.source_applicability_raw:
        old_branch = str(old_f.get("branching_or_conditional_display") or "")
        has_parent_codes = any(
            fact.property == "parent_response_options" and fact.availability == "present"
            for fact in bundle["facts"]
        )
        if old_branch and has_parent_codes:
            reasons.append("newly_exposed_direct_parent_definitions")
    old_type = str(old_f.get("validation_type") or "")
    if "func:range" in old_type or "func:range" in str((occurrence.source_validation or {}).get("validation") or ""):
        reasons.append("newly_exposed_validation_limitations")
    if occurrence.source_description and (old_f.get("question_text") == occurrence.source_description):
        if (new_w or "") != occurrence.source_description:
            reasons.append("question_text_was_description_now_displayed_wording")
    return list(dict.fromkeys(reasons))


def _change_rows(
    case_id: str,
    side: str,
    old_w: str | None,
    new_w: str | None,
    old_f: dict[str, Any],
    bundle: dict[str, Any],
    occurrence: SourceOccurrence,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def add(family: str, prop: str, before: Any, after: Any) -> None:
        if before == after:
            return
        rows.append(
            {
                "case_id": case_id,
                "side": side,
                "fact_family": family,
                "property": prop,
                "before": "" if before is None else json.dumps(before, ensure_ascii=False, default=str),
                "after": "" if after is None else json.dumps(after, ensure_ascii=False, default=str),
                "change_kind": "changed" if before not in (None, "", []) and after not in (None, "", []) else "newly_exposed_or_cleared",
            }
        )

    add("wording", "displayed_wording", old_w, new_w)
    add("text_properties", "source_description", old_f.get("question_text") if old_f.get("question_text") == occurrence.source_description else None, occurrence.source_description)
    add("text_properties", "source_instruction", old_f.get("instructions_right") or None, occurrence.source_instruction)
    add("response", "response_options", old_f.get("response_options") or None, next((f.value for f in bundle["facts"] if f.property == "response_options"), None))
    add(
        "response",
        "response_defined_by_items",
        None,
        next((f.value for f in bundle["facts"] if f.property == "response_defined_by_items"), None),
    )
    add("normalisation", "numeric_range", old_f.get("validation_min") or old_f.get("validation_max") or None, None)
    add(
        "normalisation",
        "source_validation",
        {
            "type": old_f.get("validation_type"),
            "minimum": old_f.get("validation_min"),
            "maximum": old_f.get("validation_max"),
        },
        dict(occurrence.source_validation or {}),
    )
    parents = [f.value for f in bundle["facts"] if f.property == "parent_component_id"]
    parent_options = [f.value for f in bundle["facts"] if f.property == "parent_response_options"]
    add("dependency", "parent_component_ids", None if not parents else parents, parents or None)
    add("dependency", "parent_response_options", None, parent_options or None)
    return rows


def main() -> None:
    sys.path.insert(0, str(OUT))
    OUT.mkdir(parents=True, exist_ok=True)
    git = _git()
    model = load_reference_model(WORKBOOK)
    clf_old = {row["selection_id"]: row for row in _load_jsonl(FROZEN / "final_diagnostic_wfs_classification_inputs.jsonl")}
    sem_old = {row["pair_id"]: row for row in _load_jsonl(FROZEN / "final_diagnostic_wfs_semantic_inputs.jsonl")}
    if tuple(clf_old) != CLASSIFICATION_IDS:
        raise SystemExit(f"unexpected classification ids: {list(clf_old)}")
    if tuple(sem_old) != SEMANTIC_IDS:
        raise SystemExit(f"unexpected semantic ids: {list(sem_old)}")

    with use_reference_model(model):
        oc_imported = import_source_package(
            SourcePackage(
                source_platform=SourcePlatform.OPENCLINICA3,
                study_id=STUDY_A,
                primary_crf_file=OC_SRC,
                external_rules_expected=ExternalRulesExpected.UNKNOWN,
            ),
            model=model,
        )
        vac_imported = import_source_package(
            SourcePackage(
                source_platform=SourcePlatform.OPENCLINICA3,
                study_id=STUDY_B,
                primary_crf_file=VAC_SRC,
                external_rules_expected=ExternalRulesExpected.UNKNOWN,
            ),
            model=model,
        )
        rc_imported = import_source_package(
            SourcePackage(
                source_platform=SourcePlatform.REDCAP,
                study_id=STUDY_C,
                primary_crf_file=RC_SRC,
                external_rules_expected=ExternalRulesExpected.FALSE,
            ),
            model=model,
        )
    packages = {
        f"openclinica3:{STUDY_A}": oc_imported,
        f"openclinica3:{STUDY_B}": vac_imported,
        f"redcap:{STUDY_C}": rc_imported,
    }
    norms = {key: normalise_import(imported) for key, imported in packages.items()}
    contexts = {
        key: {ctx.occurrence_id: ctx for ctx in build_contexts(packages[key], norms[key])}
        for key in packages
    }
    norms_by = {key: {item.occurrence_id: item for item in norms[key].occurrences} for key in packages}

    def package_for(platform: str, form_name: str) -> tuple[str, Any]:
        if platform.lower().startswith("redcap"):
            return f"redcap:{STUDY_C}", packages[f"redcap:{STUDY_C}"]
        vac_forms = {occ.source_form for occ in vac_imported.occurrences}
        oc_forms = {occ.source_form for occ in oc_imported.occurrences}
        if form_name in vac_forms:
            return f"openclinica3:{STUDY_B}", vac_imported
        if form_name in oc_forms:
            return f"openclinica3:{STUDY_A}", oc_imported
        if STUDY_B.upper() in form_name.upper():
            return f"openclinica3:{STUDY_B}", vac_imported
        if STUDY_A.upper() in form_name.upper() or "DIAG" in form_name.upper():
            return f"openclinica3:{STUDY_A}", oc_imported
        raise SystemExit(f"cannot assign form {form_name!r} platform={platform}")

    records: list[dict[str, Any]] = []
    check_rows: list[dict[str, Any]] = []
    parity_rows: list[dict[str, Any]] = []
    change_rows: list[dict[str, Any]] = []
    review_rows: list[dict[str, Any]] = []
    unresolved: list[str] = [
        "graph.projection.project consumes governed assertions, not SourceOccurrence; no repository_occurrence materialiser exists in src.",
        "S is the existing ch5_llm_semantics.projections structured adapter shape plus whitelist fields; it is not a repository-model export.",
        "OpenClinica func:range is retained verbatim and not parsed into numeric_range.",
        "No dependency-cycle detector exists.",
        "Semantic pair inputs are retained for inspection only and are not released for replication.",
    ]

    def add_checks(case_id: str, side: str, bundle: dict[str, Any], payload_w: Any, payload_f: Any, payload_s: Any) -> None:
        leaked = assert_w_restricted(payload_w)
        report = bundle["parity"]
        checks = [
            ("w_only_wording", not leaked, "" if not leaked else str(leaked)),
            ("w_uses_wording_from_occurrence", payload_w.get("wording") == bundle["wording"], ""),
            ("f_matches_inventory", report["f_matches_inventory"], json.dumps(report["inventory_not_in_F"][:5])),
            ("s_matches_inventory", report["s_matches_inventory"], json.dumps(report["only_in_S"][:5])),
            ("fs_fact_parity", report["fs_equal"], json.dumps({"only_F": report["only_in_F"][:5], "only_S": report["only_in_S"][:5]})),
            ("s_is_adapter_projection", payload_s.get("representation_kind") == S_REPRESENTATION_KIND, ""),
            ("s_not_repository_export", payload_s.get("repository_model_export") is False, ""),
            ("no_gold_keys", "gold" not in dump_payload(payload_f).lower() and "gold" not in dump_payload(payload_s).lower(), ""),
            ("no_ovg_keys", "ovg" not in dump_payload(payload_f).lower() and "selected_id" not in dump_payload(payload_f), ""),
        ]
        for name, passed, detail in checks:
            check_rows.append(
                {
                    "case_id": case_id,
                    "side": side,
                    "arm": name.split("_")[0] if name.startswith(("w_", "f_", "s_")) else "all",
                    "check": name,
                    "passed": str(bool(passed)).lower(),
                    "detail": detail,
                }
            )
        parity_rows.append(
            {
                "case_id": case_id,
                "side": side,
                "fs_equal": str(report["fs_equal"]).lower(),
                "f_matches_inventory": str(report["f_matches_inventory"]).lower(),
                "s_matches_inventory": str(report["s_matches_inventory"]).lower(),
                "only_in_F_n": len(report["only_in_F"]),
                "only_in_S_n": len(report["only_in_S"]),
            }
        )

    for selection_id in CLASSIFICATION_IDS:
        old = clf_old[selection_id]
        key, imported = package_for(old["source_platform"], old["form_name"])
        occurrence = _find_occurrence(
            list(imported.occurrences),
            component_id=old["question_name"],
            form_name=old["form_name"],
        )
        bundle = _bundle_for(occurrence, imported, norms_by[key], contexts[key])
        old_w = _old_wording(old.get("W"))
        old_f = _old_field_map(old.get("F"))
        reasons = _reason_codes(
            case_id=selection_id,
            old_w=old_w,
            new_w=bundle["wording"],
            old_f=old_f,
            bundle=bundle,
            occurrence=occurrence,
        )
        change_rows.extend(
            _change_rows(selection_id, "classification", old_w, bundle["wording"], old_f, bundle, occurrence)
        )
        if reasons:
            review_rows.append(
                {
                    "case_id": selection_id,
                    "record_type": "classification",
                    "side": "",
                    "relabelled": "false",
                    "reason_codes": "|".join(reasons),
                    "wording_before": old_w or "",
                    "wording_after": bundle["wording"] or "",
                    "newly_exposed_evidence": "|".join(
                        code for code in reasons if code.startswith("newly_exposed") or "distinguished" in code or "description" in code
                    ),
                }
            )
        add_checks(selection_id, "classification", bundle, bundle["W"], bundle["F"], bundle["S"])
        records.append(
            {
                "record_type": "classification",
                "selection_id": selection_id,
                "replication_status": "classification_inputs_only",
                "source_identity": _identity(occurrence),
                "W": bundle["W"],
                "F": bundle["F"],
                "S": bundle["S"],
                "s_representation_kind": S_REPRESENTATION_KIND,
                "s_repository_model_export": S_REPOSITORY_MODEL_EXPORT,
                "limitations": bundle["limitations"],
                "payload_hashes": {
                    "W": payload_hash(bundle["W"]),
                    "F": payload_hash(bundle["F"]),
                    "S": payload_hash(bundle["S"]),
                },
            }
        )

    for pair_id in SEMANTIC_IDS:
        old = sem_old[pair_id]
        pair_payload = {"W": {}, "F": {}, "S": {}}
        pair_limitations: dict[str, Any] = {}
        identities: dict[str, Any] = {}
        for side in ("A", "B"):
            old_f = _old_field_map(old.get("F", {}).get(side) if isinstance(old.get("F"), dict) else None)
            question = old_f.get("question_name") or old_f.get("question_id")
            form_name = old_f.get("form_name") or old_f.get("form_id")
            platform = old_f.get("source_platform") or ""
            if not question:
                raise SystemExit(f"{pair_id} {side}: missing question_name in frozen F")
            key, imported = package_for(str(platform), str(form_name))
            occurrence = _find_occurrence(list(imported.occurrences), component_id=str(question), form_name=str(form_name))
            bundle = _bundle_for(occurrence, imported, norms_by[key], contexts[key])
            old_w = None
            if isinstance(old.get("W"), dict):
                old_w = old["W"].get(side)
            reasons = _reason_codes(
                case_id=pair_id,
                old_w=old_w,
                new_w=bundle["wording"],
                old_f=old_f,
                bundle=bundle,
                occurrence=occurrence,
            )
            change_rows.extend(_change_rows(pair_id, side, old_w, bundle["wording"], old_f, bundle, occurrence))
            if reasons:
                review_rows.append(
                    {
                        "case_id": pair_id,
                        "record_type": "semantic_inspection_only",
                        "side": side,
                        "relabelled": "false",
                        "reason_codes": "|".join(reasons),
                        "wording_before": old_w or "",
                        "wording_after": bundle["wording"] or "",
                        "newly_exposed_evidence": "|".join(
                            code
                            for code in reasons
                            if code.startswith("newly_exposed") or "distinguished" in code or "description" in code
                        ),
                    }
                )
            add_checks(pair_id, side, bundle, bundle["W"], bundle["F"], bundle["S"])
            pair_payload["W"][side] = bundle["W"]
            pair_payload["F"][side] = bundle["F"]
            pair_payload["S"][side] = bundle["S"]
            pair_limitations[side] = bundle["limitations"]
            identities[side] = _identity(occurrence)
        records.append(
            {
                "record_type": "semantic_inspection_only",
                "pair_id": pair_id,
                "replication_status": "retained_for_inspection_not_released_for_replication",
                "source_identity": identities,
                "W": pair_payload["W"],
                "F": pair_payload["F"],
                "S": pair_payload["S"],
                "s_representation_kind": S_REPRESENTATION_KIND,
                "s_repository_model_export": S_REPOSITORY_MODEL_EXPORT,
                "limitations": pair_limitations,
                "payload_hashes": {
                    "W": payload_hash(pair_payload["W"]),
                    "F": payload_hash(pair_payload["F"]),
                    "S": payload_hash(pair_payload["S"]),
                },
            }
        )

    modules = [
        _module_record("openclinica3.adapter", oc_adapter),
        _module_record("openclinica3.response_labels", oc_response_labels),
        _module_record("redcap.adapter", rc_adapter),
        _module_record("redcap.choices", rc_choices),
        _module_record("normalisation.service", inspect.getmodule(normalise_import)),
        _module_record("normalisation.constraints", constraints_mod),
        _module_record("context_first_v1.context", context_mod),
        _module_record("ch5_llm_semantics.projections", projections_mod),
        _module_record("corrected_proj.inventory", inspect.getmodule(build_corrected_inventory)),
        _module_record("corrected_proj.render", inspect.getmodule(render_s)),
    ]
    manifest = {
        "experiment_id": EXPERIMENT_ID,
        "generated_at": datetime.now(UTC).isoformat(),
        "git": git,
        "python": sys.version,
        "version_labels": {
            "openclinica3_adapter": oc_adapter.ADAPTER_VERSION,
            "redcap_adapter": rc_adapter.ADAPTER_VERSION,
            "normaliser": NORMALISER_VERSION,
            "context_builder": CONTEXT_BUILDER_VERSION,
            "inventory": INVENTORY_VERSION,
            "projection": PROJECTION_VERSION,
        },
        "executed_modules": modules,
        "authorised_source_crfs": {
            OC_SRC.name: {"path": str(OC_SRC), "sha256": hash_file(OC_SRC)},
            VAC_SRC.name: {"path": str(VAC_SRC), "sha256": hash_file(VAC_SRC)},
            RC_SRC.name: {"path": str(RC_SRC), "sha256": hash_file(RC_SRC)},
        },
        "reference_workbook": {"path": str(WORKBOOK), "sha256": hash_file(WORKBOOK)},
        "representation_boundary": {
            "source_occurrence_feeds_repository_materialiser": False,
            "graph_projection_input": "GovernedAssertion store via ovg_crf_mapper.graph.projection.project",
            "existing_structured_representation": "ch5_llm_semantics.projections._structured_payload / render_arm(Condition.S)",
            "s_representation_kind": S_REPRESENTATION_KIND,
            "s_repository_model_export": S_REPOSITORY_MODEL_EXPORT,
            "frozen_pack_repository_occurrence": "present in frozen inputs; no matching materialiser in src/",
        },
        "whitelist": {
            "source_occurrence": list(SOURCE_PROPERTY_WHITELIST),
            "normalised": list(NORMALISED_PROPERTY_WHITELIST),
            "response_definition": list(RESPONSE_PROPERTY_WHITELIST),
            "platform_profile": list(PROFILE_KEY_WHITELIST),
            "dependency": list(DEPENDENCY_PROPERTY_WHITELIST),
            "excluded": list(EXCLUDED_FROM_MODEL_VISIBLE),
        },
        "case_counts": {
            "classification": 36,
            "semantic_inspection_only": 12,
        },
        "unresolved": unresolved,
        "privacy": (
            "Thesis chapters, UML, supervisor comments and manuscript drafts were not opened. "
            "Previous experiment outputs were read only as the before-state for projection_changes "
            "and were not overwritten."
        ),
    }

    jsonl_path = OUT / "corrected_model_visible_inputs.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for row in records:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    _write_csv(OUT / "implementation_to_prompt_checks.csv", check_rows)
    _write_csv(OUT / "corrected_fs_parity.csv", parity_rows)
    _write_csv(OUT / "projection_changes.csv", change_rows)
    _write_csv(OUT / "reference_review_delta.csv", review_rows)
    (OUT / "execution_source_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


    failed = [row for row in check_rows if row["passed"] != "true"]
    print("WROTE", jsonl_path)
    print("RECORDS", len(records))
    print("CHECKS_FAILED", len(failed))
    if failed:
        print(json.dumps(failed[:12], indent=2)[:4000])
        raise SystemExit("payload checks failed")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
