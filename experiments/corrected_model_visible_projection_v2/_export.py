"""v2 exporter. Does not modify v1. No LLM."""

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

from ovg_crf_mapper.adapters.openclinica3 import adapter as oc_adapter
from ovg_crf_mapper.adapters.openclinica3 import response_labels as oc_response_labels
from ovg_crf_mapper.adapters.redcap import adapter as rc_adapter
from ovg_crf_mapper.adapters.redcap import choices as rc_choices
from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import ExternalRulesExpected, SourcePlatform
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.normalisation import constraints as constraints_mod
from ovg_crf_mapper.normalisation.service import NORMALISER_VERSION, normalise_import
from ovg_crf_mapper.provenance.hashing import hash_file, hash_text
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ch5_llm_semantics import projections as projections_mod
from ch5_llm_semantics.projections import wording_from_occurrence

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


OUT = _repo_root() / "experiments" / "corrected_model_visible_projection_v2"
sys.path.insert(0, str(OUT))

from corrected_proj_v2 import EXPERIMENT_ID, INVENTORY_VERSION, PROJECTION_VERSION
from corrected_proj_v2.inventory import build_inventory, dump_parsed_expression, first_hop_names
from corrected_proj_v2.render import (
    assert_w_restricted,
    dump_payload,
    parity,
    payload_hash,
    render_f,
    render_s,
    render_w,
    s_prose_hits,
)

REPO = _repo_root()
V1 = REPO / "experiments" / "corrected_model_visible_projection_v1"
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
        "src/ovg_crf_mapper/expressions/parser_base.py",
        "src/ovg_crf_mapper/expressions/redcap_parser.py",
        "src/ch5_llm_semantics/projections.py",
    ]
    dirty = run(["git", "status", "--porcelain", "--", *tracked])
    return {
        "commit": run(["git", "rev-parse", "HEAD"]),
        "commit_time": run(["git", "log", "-1", "--format=%cI"]),
        "subject": run(["git", "log", "-1", "--format=%s"]),
        "worktree_dirty": bool(run(["git", "status", "--porcelain"])),
        "executed_pipeline_paths_dirty": bool(dirty),
        "note": "HEAD recorded. Executed module hashes are the exact version used. v1 was not modified.",
    }


def _module_record(name: str, module: Any) -> dict[str, str]:
    path = Path(inspect.getfile(module)).resolve()
    return {"name": name, "path": str(path), "sha256": hash_file(path)}


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _find_occurrence(occurrences: list[SourceOccurrence], component_id: str, form_name: str | None) -> SourceOccurrence:
    matches = [occ for occ in occurrences if occ.source_component_id == component_id]
    if form_name:
        form_matches = [occ for occ in matches if occ.source_form == form_name]
        if form_matches:
            matches = form_matches
    if len(matches) != 1:
        raise SystemExit(f"expected one occurrence for {component_id} form={form_name!r}, found {len(matches)}")
    return matches[0]


def _response_definition(imported: Any, occurrence: SourceOccurrence) -> dict[str, Any] | None:
    registry = (imported.platform_profile or {}).get("response_labels") or {}
    label = (occurrence.platform_profile or {}).get("response_label")
    if not label and occurrence.source_response_domain is not None:
        label = occurrence.source_response_domain.response_label_ref
    if not label:
        return None
    for definition in registry.get("definitions") or []:
        if definition.get("label") == label:
            return definition
    return None


def _v1_parent_count(row: dict[str, Any]) -> int:
    facts = ((row.get("F") or {}).get("facts")) or []
    return sum(1 for item in facts if item.get("property") == "parent_component_id")


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    return hash_file(path)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return hash_file(path)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return hash_file(path)


def main() -> None:
    visible = OUT / "model_visible"
    checks_dir = OUT / "checks"
    review_dir = OUT / "review"
    for folder in (visible, checks_dir, review_dir):
        folder.mkdir(parents=True, exist_ok=True)

    git = _git()
    model = load_reference_model(WORKBOOK)
    clf_old = {row["selection_id"]: row for row in _load_jsonl(FROZEN / "final_diagnostic_wfs_classification_inputs.jsonl")}
    sem_old = {row["pair_id"]: row for row in _load_jsonl(FROZEN / "final_diagnostic_wfs_semantic_inputs.jsonl")}
    v1_rows = _load_jsonl(V1 / "corrected_model_visible_inputs.jsonl")
    v1_clf = {row["selection_id"]: row for row in v1_rows if row.get("record_type") == "classification"}
    v1_sem = {row["pair_id"]: row for row in v1_rows if row.get("record_type") == "semantic_inspection_only"}

    with use_reference_model(model):
        oc_imported = import_source_package(
            SourcePackage(source_platform=SourcePlatform.OPENCLINICA3, study_id=STUDY_A, primary_crf_file=OC_SRC, external_rules_expected=ExternalRulesExpected.UNKNOWN),
            model=model,
        )
        vac_imported = import_source_package(
            SourcePackage(source_platform=SourcePlatform.OPENCLINICA3, study_id=STUDY_B, primary_crf_file=VAC_SRC, external_rules_expected=ExternalRulesExpected.UNKNOWN),
            model=model,
        )
        rc_imported = import_source_package(
            SourcePackage(source_platform=SourcePlatform.REDCAP, study_id=STUDY_C, primary_crf_file=RC_SRC, external_rules_expected=ExternalRulesExpected.FALSE),
            model=model,
        )
    packages = {f"openclinica3:{STUDY_A}": oc_imported, f"openclinica3:{STUDY_B}": vac_imported, f"redcap:{STUDY_C}": rc_imported}
    norms = {key: normalise_import(imported) for key, imported in packages.items()}
    norms_by = {key: {item.occurrence_id: item for item in norms[key].occurrences} for key in packages}

    def package_for(platform: str, form_name: str) -> tuple[str, Any]:
        if platform.lower().startswith("redcap"):
            return f"redcap:{STUDY_C}", rc_imported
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

    def bundle(occurrence: SourceOccurrence, imported: Any, key: str) -> dict[str, Any]:
        by_component = {occ.source_component_id.casefold(): occ for occ in imported.occurrences}
        normalised = norms_by[key].get(occurrence.occurrence_id)
        facts = build_inventory(
            occurrence,
            normalised=normalised,
            response_definition=_response_definition(imported, occurrence),
            parent_occurrences=by_component,
        )
        w_payload = render_w(occurrence)
        leaked = assert_w_restricted(w_payload)
        if leaked:
            raise RuntimeError(f"W leaked {leaked}")
        flat = render_f(facts)
        structured = render_s(facts)
        report = parity(facts, flat, structured)
        producer = {
            "wording": wording_from_occurrence(occurrence),
            "referenced_fields": list(first_hop_names(normalised)),
            "applicability_expression": dump_parsed_expression(
                None if normalised is None or normalised.applicability is None else normalised.applicability.expression
            ),
            "derivation_expression": dump_parsed_expression(None if normalised is None else normalised.derivation),
            "numeric_range": None
            if normalised is None or normalised.constraints.numeric_range is None
            else normalised.constraints.numeric_range.model_dump(mode="json"),
        }
        return {
            "occurrence": occurrence,
            "facts": facts,
            "W": w_payload,
            "F": flat,
            "S": structured,
            "parity": report,
            "producer": producer,
        }

    clf_w: list[dict[str, Any]] = []
    clf_f: list[dict[str, Any]] = []
    clf_s: list[dict[str, Any]] = []
    sem_w: list[dict[str, Any]] = []
    sem_f: list[dict[str, Any]] = []
    sem_s: list[dict[str, Any]] = []
    check_rows: list[dict[str, Any]] = []
    parity_rows: list[dict[str, Any]] = []
    size_rows: list[dict[str, Any]] = []
    diff_rows: list[dict[str, Any]] = []

    def record_side(case_id: str, side: str, task: str, item: dict[str, Any]) -> None:
        report = item["parity"]
        prose = report["s_prose_hits"]
        producer_w, producer_avail = item["producer"]["wording"]
        appl = next((f.value for f in item["facts"] if f.object == "normalised" and f.property == "applicability_expression"), None)
        producer_appl = item["producer"]["applicability_expression"]
        checks = [
            ("w_only_wording", not assert_w_restricted(item["W"]), ""),
            ("w_matches_producer", item["W"]["wording"] == producer_w and item["W"]["availability"] == producer_avail, ""),
            ("fs_complete_payload_parity", report["fs_equal"], json.dumps({"F": report["only_in_F"][:3], "S": report["only_in_S"][:3]})),
            ("f_matches_inventory", report["f_matches_inventory"], ""),
            ("s_matches_inventory", report["s_matches_inventory"], ""),
            ("parent_subject_binding", report["parent_bindings_equal"], ""),
            ("s_has_no_instructional_prose", not prose, json.dumps(prose)),
            ("expression_tree_matches_producer", appl == producer_appl, ""),
        ]
        for name, passed, detail in checks:
            check_rows.append({"case_id": case_id, "side": side, "task": task, "check": name, "passed": str(bool(passed)).lower(), "detail": detail})
        branching = {f.property: f.value for f in item["facts"] if f.object == "direct_branching"}
        parity_rows.append(
            {
                "case_id": case_id,
                "side": side,
                "fs_equal": str(report["fs_equal"]).lower(),
                "parent_bindings_equal": str(report["parent_bindings_equal"]).lower(),
                "referenced_count": branching.get("referenced_count"),
                "exposed_count": branching.get("exposed_count"),
                "omitted_n": len(branching.get("omitted_by_projection") or []),
                "unresolved_n": len(branching.get("unresolved_source_reference") or []),
                "prompt_exposure_complete": str(branching.get("prompt_exposure_complete")).lower(),
                "s_prose_hits": len(prose),
            }
        )
        for arm, payload in (("W", item["W"]), ("F", item["F"]), ("S", item["S"])):
            text = dump_payload(payload)
            size_rows.append(
                {
                    "case_id": case_id,
                    "side": side,
                    "task": task,
                    "arm": arm,
                    "characters": len(text),
                    "fact_count": 0 if arm == "W" else len(payload.get("facts") or payload.get("direct_parents") or []),
                    "payload_sha256": payload_hash(payload),
                    "context_fit_claim": "not_made",
                }
            )

    for selection_id in CLASSIFICATION_IDS:
        old = clf_old[selection_id]
        key, imported = package_for(old["source_platform"], old["form_name"])
        occurrence = _find_occurrence(list(imported.occurrences), old["question_name"], old["form_name"])
        item = bundle(occurrence, imported, key)
        record_side(selection_id, "classification", "classification", item)
        clf_w.append({"selection_id": selection_id, "representation": "W", **item["W"]})
        clf_f.append({"selection_id": selection_id, "representation": "F", **item["F"]})
        clf_s.append({"selection_id": selection_id, "representation": "S", **item["S"]})
        v1 = v1_clf.get(selection_id, {})
        v1_n = _v1_parent_count(v1)
        v2_n = next(f.value for f in item["facts"] if f.object == "direct_branching" and f.property == "exposed_count")
        v1_w = (v1.get("W") or {}).get("wording")
        diff_rows.append(
            {
                "case_id": selection_id,
                "side": "classification",
                "v1_wording": v1_w,
                "v2_wording": item["W"]["wording"],
                "wording_changed": str(v1_w != item["W"]["wording"]).lower(),
                "v1_parent_facts": v1_n,
                "v2_exposed_parents": v2_n,
                "v1_had_parsed_ast": str("parsed_ast" in dump_payload(v1.get("F") or {})).lower(),
                "v2_has_parsed_ast": str(bool((item["producer"]["applicability_expression"] or {}).get("parsed_ast"))).lower(),
                "relabelled": "false",
            }
        )

    def _old_field_map(payload: Any) -> dict[str, Any]:
        if isinstance(payload, list):
            return {str(item.get("field")): item.get("value") for item in payload if isinstance(item, dict)}
        return {}

    for pair_id in SEMANTIC_IDS:
        old = sem_old[pair_id]
        for side in ("A", "B"):
            old_f = _old_field_map((old.get("F") or {}).get(side))
            question = old_f.get("question_name") or old_f.get("question_id")
            form_name = old_f.get("form_name") or old_f.get("form_id")
            platform = old_f.get("source_platform") or ""
            key, imported = package_for(str(platform), str(form_name))
            occurrence = _find_occurrence(list(imported.occurrences), str(question), str(form_name))
            item = bundle(occurrence, imported, key)
            record_side(pair_id, side, "semantic_inspection_only", item)
            sem_w.append({"pair_id": pair_id, "side": side, "representation": "W", **item["W"]})
            sem_f.append({"pair_id": pair_id, "side": side, "representation": "F", **item["F"]})
            sem_s.append({"pair_id": pair_id, "side": side, "representation": "S", **item["S"]})
            v1_side = ((v1_sem.get(pair_id) or {}).get("F") or {}).get(side) or {}
            v1_n = sum(1 for fact in (v1_side.get("facts") or []) if fact.get("property") == "parent_component_id")
            v2_n = next(f.value for f in item["facts"] if f.object == "direct_branching" and f.property == "exposed_count")
            v1_w = ((v1_sem.get(pair_id) or {}).get("W") or {}).get(side, {})
            if isinstance(v1_w, dict):
                v1_w = v1_w.get("wording")
            diff_rows.append(
                {
                    "case_id": pair_id,
                    "side": side,
                    "v1_wording": v1_w,
                    "v2_wording": item["W"]["wording"],
                    "wording_changed": str(v1_w != item["W"]["wording"]).lower(),
                    "v1_parent_facts": v1_n,
                    "v2_exposed_parents": v2_n,
                    "v1_had_parsed_ast": str("parsed_ast" in dump_payload(v1_side)).lower(),
                    "v2_has_parsed_ast": str(bool((item["producer"]["applicability_expression"] or {}).get("parsed_ast"))).lower(),
                    "relabelled": "false",
                }
            )


    hashes = {
        "classification_W.jsonl": _write_jsonl(visible / "classification_W.jsonl", clf_w),
        "classification_F.jsonl": _write_jsonl(visible / "classification_F.jsonl", clf_f),
        "classification_S.jsonl": _write_jsonl(visible / "classification_S.jsonl", clf_s),
        "semantic_inspection_W.jsonl": _write_jsonl(visible / "semantic_inspection_W.jsonl", sem_w),
        "semantic_inspection_F.jsonl": _write_jsonl(visible / "semantic_inspection_F.jsonl", sem_f),
        "semantic_inspection_S.jsonl": _write_jsonl(visible / "semantic_inspection_S.jsonl", sem_s),
        "implementation_to_prompt_checks.csv": _write_csv(checks_dir / "implementation_to_prompt_checks.csv", check_rows),
        "fs_parity.csv": _write_csv(checks_dir / "fs_parity.csv", parity_rows),
        "payload_sizes.csv": _write_csv(checks_dir / "payload_sizes.csv", size_rows),
        "v1_diff.csv": _write_csv(review_dir / "v1_diff.csv", diff_rows),
    }

    q03 = next(row for row in clf_f if row["selection_id"] == "Q03")
    q03_ref = next(f["value"] for f in q03["facts"] if f["object"] == "direct_branching" and f["property"] == "referenced_count")
    q03_exp = next(f["value"] for f in q03["facts"] if f["object"] == "direct_branching" and f["property"] == "exposed_count")
    p05 = next(row for row in sem_f if row["pair_id"] == "P05" and row["side"] == "A")
    p05_ref = next(f["value"] for f in p05["facts"] if f["object"] == "direct_branching" and f["property"] == "referenced_count")
    p10 = next(row for row in sem_f if row["pair_id"] == "P10" and row["side"] == "A")
    p10_ref = next(f["value"] for f in p10["facts"] if f["object"] == "direct_branching" and f["property"] == "referenced_count")
    q10 = next(row for row in clf_f if row["selection_id"] == "Q10")
    q10_ast = next(f["value"] for f in q10["facts"] if f["object"] == "normalised" and f["property"] == "applicability_expression")
    q30 = next(row for row in clf_f if row["selection_id"] == "Q30")
    q30_range = next(f["value"] for f in q30["facts"] if f["object"] == "normalised" and f["property"] == "numeric_range")

    diff_md = [
        "# Brief diff against corrected_model_visible_projection_v1",
        "",
        "v1 files were not modified. This version changes the exporter only.",
        "",
        "- S no longer contains chapter3_mapping, chapter4_mapping, chapter3_contract, representation/version labels or repository-export status. Those live in the audit manifest.",
        "- Direct branching parents are taken from the existing normaliser ParsedExpression.referenced_fields, not from context_first_v1 ContextBounds.parent_fields (default 4, maximum 16).",
        f"- Q03 referenced/exposed parents: v1=4, v2 referenced={q03_ref} exposed={q03_exp}.",
        f"- P05.A referenced parents: v2={p05_ref}.",
        f"- P10.A referenced parents: v2={p10_ref}.",
        "- F parent facts use object=`parent:<component_id>` so subject binding is explicit.",
        "- Parsed applicability/derivation trees, parse_status and findings are in both F and S. Enforcement semantics are not inferred from the tree.",
        f"- Q10 applicability parse_status={q10_ast.get('parse_status') if isinstance(q10_ast, dict) else None}; parsed_ast present={bool(isinstance(q10_ast, dict) and q10_ast.get('parsed_ast'))}.",
        f"- Q30 numeric_range remains {q30_range}.",
        "- Model-visible files are separate task/arm JSONL files. W files have no F/S or source_identity envelope.",
        "- Semantic records remain inspection-only. Q32, Q33 and Q34 were not relabelled.",
        "- Payload character counts are in checks/payload_sizes.csv. No context-fit claim is made.",
        "",
    ]
    (review_dir / "v1_diff.md").write_text("\n".join(diff_md), encoding="utf-8")
    hashes["v1_diff.md"] = hash_file(review_dir / "v1_diff.md")

    projection_files = [
        OUT / "corrected_proj_v2" / "__init__.py",
        OUT / "corrected_proj_v2" / "inventory.py",
        OUT / "corrected_proj_v2" / "render.py",
        OUT / "_export.py",
    ]
    manifest = {
        "experiment_id": EXPERIMENT_ID,
        "generated_at": datetime.now(UTC).isoformat(),
        "preserves": str(V1),
        "git": git,
        "python": sys.version,
        "version_labels": {
            "openclinica3_adapter": oc_adapter.ADAPTER_VERSION,
            "redcap_adapter": rc_adapter.ADAPTER_VERSION,
            "normaliser": NORMALISER_VERSION,
            "inventory": INVENTORY_VERSION,
            "projection": PROJECTION_VERSION,
        },
        "instructional_metadata_in_manifest_not_prompt": {
            "s_representation_kind": "adapter_projection",
            "s_repository_model_export": False,
            "existing_structured_representation": "v2 source-property tree; chapter mapping strings removed from S",
            "v1_parent_cap": "context_first_v1.ContextBounds.parent_fields default 4, le=16",
            "v2_parent_source": "NormalisedOccurrence.applicability.expression.referenced_fields first-hop only",
        },
        "executed_modules": [
            _module_record("openclinica3.adapter", oc_adapter),
            _module_record("openclinica3.response_labels", oc_response_labels),
            _module_record("redcap.adapter", rc_adapter),
            _module_record("redcap.choices", rc_choices),
            _module_record("normalisation.service", inspect.getmodule(normalise_import)),
            _module_record("normalisation.constraints", constraints_mod),
            _module_record("ch5_llm_semantics.projections", projections_mod),
            _module_record("corrected_proj_v2.inventory", inspect.getmodule(build_inventory)),
            _module_record("corrected_proj_v2.render", inspect.getmodule(render_s)),
        ],
        "projection_code_sha256": hash_text("".join(hash_file(path) for path in projection_files)),
        "projection_code_files": {path.name: hash_file(path) for path in projection_files},
        "authorised_source_crfs": {
            OC_SRC.name: {"path": str(OC_SRC), "sha256": hash_file(OC_SRC)},
            VAC_SRC.name: {"path": str(VAC_SRC), "sha256": hash_file(VAC_SRC)},
            RC_SRC.name: {"path": str(RC_SRC), "sha256": hash_file(RC_SRC)},
        },
        "output_hashes": hashes,
        "selected_producer_checks": {
            "Q03_referenced_count": q03_ref,
            "Q03_exposed_count": q03_exp,
            "P05A_referenced_count": p05_ref,
            "P10A_referenced_count": p10_ref,
            "Q10_parse_status": None if not isinstance(q10_ast, dict) else q10_ast.get("parse_status"),
            "Q30_numeric_range": q30_range,
        },
        "semantic_status": "inspection_only_not_released_for_replication",
        "relabelled_cases": [],
        "unresolved": [
            "No SourceOccurrence repository materialiser exists.",
            "OpenClinica func:range is not parsed into numeric_range.",
            "No dependency-cycle detector. First-hop names only.",
            "Payload sizes are character counts of arm payloads only; planned request+vocabulary size was not measured.",
        ],
    }
    manifest_path = OUT / "execution_source_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    failed = [row for row in check_rows if row["passed"] != "true"]
    print("Q03", q03_ref, q03_exp, "P05A", p05_ref, "P10A", p10_ref, "Q10", None if not isinstance(q10_ast, dict) else q10_ast.get("parse_status"))
    print("CHECKS_FAILED", len(failed))
    if failed:
        print(json.dumps(failed[:8], indent=2)[:4000])
        raise SystemExit("payload checks failed")
    print("WROTE", manifest_path)


if __name__ == "__main__":
    main()
