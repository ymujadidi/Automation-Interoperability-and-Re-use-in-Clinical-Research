"""Synthetic fixtures for software tests. Not empirical CRF evidence."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from ch5_llm_semantics.config import Condition
from ch5_llm_semantics.projections import FactInventory, build_inventory, render_arm
from ch5_llm_semantics.schemas import InferenceBundle
from ovg_crf_mapper.contracts.enums import ApplicabilityEvidenceStatus, SourcePlatform
from ovg_crf_mapper.contracts.source_occurrence import ResponseOption, SourceOccurrence, ValueDomain

__all__ = [
    "SYNTHETIC_CANDIDATE",
    "make_occurrence",
    "synthetic_bundle",
    "write_synthetic_restricted_archive",
]

SYNTHETIC_CANDIDATE = {
    "standard_id": "SYN-VS-001",
    "preferred_label": "Synthetic temperature",
    "definition": "A fixture item used only to test software.",
    "datatype": "decimal",
    "value_set": "open_decimal",
}


def make_occurrence(
    *,
    occurrence_id: str = "syn-occ-1",
    wording: str = "Temperature",
    form: str = "synthetic_form",
    section: str | None = "Vitals",
    datatype: str | None = "number",
    options: tuple[tuple[str, str], ...] = (),
    applicability: str | None = None,
    applicability_status: ApplicabilityEvidenceStatus = ApplicabilityEvidenceStatus.NOT_AVAILABLE,
    display_status: str | None = None,
    component_id: str = "temp",
    order: int = 3,
    extra_in_wording: str | None = None,
    instruction: str | None = None,
    description: str | None = None,
    unit: str | None = "degC",
    derivation: str | None = None,
    field_type: str = "text",
    platform: SourcePlatform = SourcePlatform.REDCAP,
    group: str | None = None,
    validation: dict[str, str] | None = None,
) -> SourceOccurrence:
    text = wording if extra_in_wording is None else f"{wording} {extra_in_wording}"
    domain = None
    if options:
        domain = ValueDomain(
            options=tuple(
                ResponseOption(code=code, label=label, order=i)
                for i, (code, label) in enumerate(options, start=1)
            )
        )
    status = applicability_status
    if applicability and status is ApplicabilityEvidenceStatus.NOT_AVAILABLE:
        status = ApplicabilityEvidenceStatus.REPRESENTED_INLINE
    return SourceOccurrence(
        occurrence_id=occurrence_id,
        source_platform=platform,
        source_form=form,
        source_section=section,
        source_group=group,
        source_order=order,
        source_component_id=component_id,
        source_text_original=text,
        source_text_normalised=text,
        source_instruction=instruction,
        source_description=description,
        source_datatype=datatype,
        source_native_field_type=field_type,
        source_response_domain=domain,
        source_applicability_raw=applicability,
        source_derivation_raw=derivation,
        applicability_evidence_status=status,
        source_display_status=display_status,
        source_unit_original=unit,
        source_validation=validation
        if validation is not None
        else ({"min": "35", "max": "42"} if datatype == "number" else {}),
    )


def synthetic_bundle(
    occurrence: SourceOccurrence,
    *,
    pair_id: str,
    parents: dict[str, str] | None = None,
    gold_notes: dict[str, str] | None = None,
) -> tuple[InferenceBundle, FactInventory]:
    """Build an inference bundle. Gold notes are ignored on purpose."""
    _ = gold_notes
    inventory = FactInventory(build_inventory(occurrence, parent_wording_by_component=parents or {}))
    renderings = {
        condition.value: render_arm(inventory, condition)
        for condition in (Condition.W, Condition.F, Condition.S)
    }
    bundle = InferenceBundle(
        pair_id=pair_id,
        source_version="synthetic-1",
        reference_version="synthetic-1",
        candidate=dict(SYNTHETIC_CANDIDATE),
        inventory_hash=inventory.hash(),
        renderings=renderings,
        prompt_hash="unset",
        schema_hash="unset",
    )
    return bundle, inventory


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def write_synthetic_restricted_archive(
    root: Path, *, target_standard_id: str
) -> Path:
    """Write a schema-faithful synthetic restricted archive. Not empirical labels."""
    root.mkdir(parents=True, exist_ok=True)
    agree = {
        "D1": "same",
        "D2": "same",
        "D3": "compatible",
        "D4": "equivalent",
        "D4q": "not_applicable",
        "D5": "same",
        "D6": "same",
        "D7": "same",
    }
    disagree_a = dict(agree)
    disagree_b = dict(agree)
    disagree_b["D1"] = "different"
    trigger_a = {
        "D1": "different",
        "D2": "same",
        "D3": "compatible",
        "D4": "incompatible",
        "D4q": "yes",
        "D5": "same",
        "D6": "same",
        "D7": "same",
    }
    pairs = [
        ("syn-pair-agree", agree, agree, False),
        ("syn-pair-disagree", disagree_a, disagree_b, False),
        ("syn-pair-d4q", trigger_a, trigger_a, True),
    ]
    pair_rows: list[dict[str, object]] = []
    request_rows: list[dict[str, str]] = []
    for analysis_id, states_a, states_b, invoked in pairs:
        platform = "redcap" if "agree" in analysis_id or "d4q" in analysis_id else "openclinica3"
        for stream, states in (("A", states_a), ("B", states_b)):
            pair_rows.append(
                {
                    "analysis_id": analysis_id,
                    "reviewer_stream": stream,
                    "platform": platform,
                    "target_standard_id": target_standard_id,
                    "reference_item_id": target_standard_id,
                    "d4q_invoked": invoked,
                    "derived_outcome": None,
                    "new_ai_semantic_label": False,
                    "new_human_adjudication": False,
                    "dimensions": {name: {"state": states[name]} for name in states},
                }
            )
        request_rows.append(
            {
                "task": "pair",
                "analysis_id": analysis_id,
                "platform": platform,
                "source_form": "synthetic_form",
                "source_field_name": "temp",
                "reference_item_id": target_standard_id,
                "native_package_path": "",
            }
        )
    pair_path = root / "pair_annotations_by_reviewer.jsonl"
    _write_jsonl(pair_path, pair_rows)
    evidence_rows = [
        {
            "analysis_id": analysis_id,
            "review_packet_source_fields": {
                "Source_Field_Name": "temp",
                "Source_Label": "Temperature",
                "Source_Note_Instruction": "",
                "Source_Form": "synthetic_form",
                "Source_Section": "Vitals",
                "Source_Heading": "",
                "Source_Choices": "",
                "Source_Datatype": "number",
                "Source_Unit": "degC",
                "Source_Validation_Limits": "",
                "Source_Branching_Expression": "",
                "Source_Calculation_Derivation": "",
            },
            "review_packet_reference_fields": {
                "Standard_ID": target_standard_id,
                "Preferred_Label": SYNTHETIC_CANDIDATE["preferred_label"],
                "Definition": SYNTHETIC_CANDIDATE["definition"],
                "Datatype": SYNTHETIC_CANDIDATE["datatype"],
                "Value_Set": SYNTHETIC_CANDIDATE["value_set"],
            },
        }
        for analysis_id, _, _, _ in pairs
    ]
    evidence_path = root / "pair_evidence_audit_only.jsonl"
    _write_jsonl(evidence_path, evidence_rows)
    occ_rows = []
    for analysis_id, role_a, role_b in (
        ("syn-occ-agree", " procedural_item", "procedural_item"),
        ("syn-occ-gap", "unknown", "unknown"),
    ):
        for stream, role, basis in (
            ("A", role_a.strip(), "source_text"),
            ("B", role_b.strip(), "vocabulary_gap" if role_b.strip() == "unknown" else "source_text"),
        ):
            occ_rows.append(
                {
                    "analysis_id": analysis_id,
                    "reviewer_stream": stream,
                    "role": role,
                    "domain_primary": "vital_signs" if role != "unknown" else "unknown",
                    "intent": "collect" if role != "unknown" else "unknown",
                    "role_decision_basis": basis,
                    "domain_decision_basis": basis,
                    "intent_decision_basis": basis,
                    "reference_decision": "in_scope" if role != "unknown" else "uncertain",
                    "new_ai_semantic_label": False,
                    "new_human_adjudication": False,
                }
            )
    occ_path = root / "occurrence_annotations_by_reviewer.jsonl"
    _write_jsonl(occ_path, occ_rows)
    selection = {
        "mode": "legacy_reviewed_reanalysis",
        "selection_seed": "ch5-retrospective-20260909-v1",
        "core_pair_ids": [row[0] for row in pairs],
        "secondary_occurrence_ids": ["syn-occ-agree", "syn-occ-gap"],
        "note": "synthetic fixture; not the Stage D cohort",
    }
    selection_path = root / "retrospective_selection_manifest.json"
    selection_path.write_text(json.dumps(selection, indent=2) + "\n", encoding="utf-8")
    _write_csv(root / "pair_source_requests.csv", request_rows)
    _write_csv(
        root / "occurrence_source_requests.csv",
        [
            {
                "task": "occ",
                "analysis_id": "syn-occ-agree",
                "platform": "redcap",
            },
            {
                "task": "occ",
                "analysis_id": "syn-occ-gap",
                "platform": "openclinica3",
            },
        ],
    )
    files = [
        "pair_annotations_by_reviewer.jsonl",
        "pair_evidence_audit_only.jsonl",
        "occurrence_annotations_by_reviewer.jsonl",
        "retrospective_selection_manifest.json",
        "pair_source_requests.csv",
        "occurrence_source_requests.csv",
    ]
    manifest = {
        "files": [
            {"path": name, "sha256": _digest(root / name), "bytes": (root / name).stat().st_size}
            for name in files
        ]
    }
    (root / "CONTENT_MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (root / "SOURCE_PROVENANCE.json").write_text(
        json.dumps({"source_files": [], "note": "synthetic fixture"}, indent=2) + "\n",
        encoding="utf-8",
    )
    return root


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fieldnames = list(rows[0])
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
