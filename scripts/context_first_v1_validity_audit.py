"""Implementation-validity audit for Stage D (DL-100).

Where Stage D reaches few determinate states or abstains on a relation, this audit asks which of
three things the outcome reflects:

1. correctly wired comparators with insufficient represented evidence;
2. correctly wired comparators with insufficient deterministic rule coverage;
3. a remaining join, serialisation, dispatch or evidence-projection defect.

**The Chapter 3 representation is reconstructed from the source packages through Stage A**, not
read from the human gold workbook. The gold supplies the target judgement; the source package and
Stage A supply the experimental evidence. Reading the representation out of the gold is precisely
the class of error this audit exists to detect.

Nothing here changes a semantic rule, a dimension definition, a predicate or the reference model.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import ApplicabilityEvidenceStatus, SourcePlatform
from ovg_crf_mapper.contracts.source_occurrence import (
    ResponseOption,
    SourceOccurrence,
    ValueDomain,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext, build_contexts
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

EXPERIMENT_NAME = "context_first_v1"
SEMANTIC_GOLD = Path("data/gold/canonical_v1_2/CONTEXT_FIRST_V1_DEVELOPMENT_SEMANTIC_GOLD_v1_2.csv")
EVIDENCE = Path("data/gold/first_pass_v1_0/CONTEXT_FIRST_V1_DEVELOPMENT_GOLD_PROVISIONAL_v1_0.xlsx")
SOURCES = Path("config/context_first_v1_sources.json")
OUT = Path("docs/experiments")

#: Every represented field the audit accounts for, and how to read it off a Stage A context.
FIELD_READERS: dict[str, Any] = {
    "cleaned_source_label": lambda c: c.cleaned_field_label,
    "field_name": lambda c: c.field_name,
    "form": lambda c: c.form_name,
    "section_path": lambda c: "; ".join(c.section_path) or None,
    "nearest_heading": lambda c: c.nearest_preceding_heading,
    "descriptive_context": lambda c: "; ".join(c.preceding_descriptive_text) or None,
    "field_note_instruction": lambda c: c.field_note,
    "branching_expression": lambda c: c.branching_expression,
    "parsed_branching_ast": lambda c: c.branching_expression_normalised,
    "resolved_parent_field": lambda c: "; ".join(p.component_id for p in c.parent_fields) or None,
    "resolved_parent_wording": lambda c: (
        "; ".join(p.label or "" for p in c.parent_fields).strip("; ") or None
    ),
    "datatype": lambda c: c.datatype,
    "choices_value_set": lambda c: (
        "; ".join(f"{code}={label}" for code, label in c.choices) or None
    ),
    "unit": lambda c: c.unit,
    "validation_constraints": lambda c: (
        "; ".join(f"{name}={value}" for name, value in c.validation_limits) or None
    ),
    "calculation_expression": lambda c: c.calculation_expression,
    "derived_from": lambda c: "; ".join(getattr(c, "derived_from", ()) or ()) or None,
    "event_visit": lambda c: c.event_or_visit,
    "subject_scope": lambda c: getattr(c, "subject_scope", None),
    "clinical_scope_route": lambda c: c.clinical_scope_route,
}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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


def stage_a_contexts(declaration: dict[str, Any], *, model: Any) -> tuple[OccurrenceContext, ...]:
    """The frozen Stage A path, exactly as the reference-set builder runs it."""
    package = SourcePackage(
        source_platform=SourcePlatform(declaration["platform"]),
        primary_crf_file=Path(declaration["path"]),
        study_id=declaration.get("study_id"),
        subject_scope=SubjectScope.UNKNOWN,
    )
    with use_reference_model(model):
        imported = import_source_package(package, model=model)
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        return build_contexts(imported, normalised, eligibility)


def legacy_projection(
    pair_row: dict[str, str], occurrence_row: dict[str, str] | None
) -> SourceOccurrence:
    """The projection Stage D used before this audit, reproduced exactly.

    Kept here rather than imported so the audit is self-contained and the defective mapping stays
    on the record after the live code is corrected. It built the source occurrence out of the
    human gold workbook, joining the pair sheet to the occurrence sheet by field name.
    """
    structure = occurrence_row or {}
    platform = (
        SourcePlatform.OPENCLINICA3
        if pair_row.get("Platform", "").casefold().startswith("openclinica")
        else SourcePlatform.REDCAP
    )
    wording = pair_row.get("Source_Label") or pair_row.get("Source_Field_Name") or ""
    choices = []
    for part in (structure.get("Choices_Value_Set") or "").replace("|", ";").split(";"):
        piece = part.strip()
        if piece:
            code, _, label = piece.partition("=")
            choices.append(
                ResponseOption(code=code.strip() or label.strip(), label=(label or code).strip())
            )
    validation: dict[str, Any] = {}
    for part in (structure.get("Validation_Limits") or "").replace("|", ";").split(";"):
        piece = part.strip()
        if piece:
            name, _, value = piece.partition("=")
            if name.strip():
                validation[name.strip()] = value.strip()

    return SourceOccurrence(
        occurrence_id=f"PAIR-{int(pair_row['Case_Number']):04d}",
        source_platform=platform,
        source_form=pair_row.get("Source_Form") or "unknown_form",
        source_section=pair_row.get("Source_Section") or None,
        source_component_id=pair_row.get("Source_Field_Name") or "unknown",
        source_text_original=wording,
        source_text_normalised=wording,
        source_description=structure.get("Descriptive_Context") or None,
        source_instruction=structure.get("Field_Note") or None,
        source_native_field_type=structure.get("Field_Type") or None,
        source_datatype=structure.get("Datatype") or None,
        source_response_domain=ValueDomain(options=tuple(choices)) if choices else None,
        source_unit_original=structure.get("Unit") or None,
        source_unit_normalised=structure.get("Unit") or None,
        source_validation=validation,
        # The defect in miniature: a parent *label* where D6 expects a branching expression.
        source_applicability_raw=structure.get("Branching_Parent") or None,
        source_derivation_raw=structure.get("Calculation_Derivation") or None,
        applicability_evidence_status=(
            ApplicabilityEvidenceStatus.REPRESENTED_INLINE
            if structure.get("Branching_Parent")
            else ApplicabilityEvidenceStatus.NOT_AVAILABLE
        ),
    )


@dataclass(frozen=True)
class JoinedPair:
    """One challenge pair beside the Stage A context it was actually built from."""

    row: dict[str, str]
    context: OccurrenceContext


def present(value: Any) -> bool:
    """Whether a field carries evidence. `unknown` is a recorded state, so it counts."""
    if value is None:
        return False
    text = str(value).strip()
    return bool(text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, choices=[EXPERIMENT_NAME])
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--sources", type=Path, default=SOURCES)
    parser.add_argument("--semantic-gold", type=Path, default=SEMANTIC_GOLD)
    parser.add_argument("--evidence", type=Path, default=EVIDENCE)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    model = load_reference_model(args.workbook)
    with args.semantic_gold.open(encoding="utf-8-sig", newline="") as handle:
        gold = list(csv.DictReader(handle))
    pair_evidence = {int(r["Case_Number"]): r for r in sheet_rows(args.evidence, "Semantic_Gold")}
    occurrence_evidence = {r["Field_Name"]: r for r in sheet_rows(args.evidence, "Occurrence_Gold")}
    declarations = {
        entry["lineage_id"]: entry
        for entry in json.loads(args.sources.read_text(encoding="utf-8"))["sources"]
    }

    needed = sorted({row["lineage_id"] for row in gold})
    print(f"reconstructing Stage A for {len(needed)} development lineages: {', '.join(needed)}")

    stage_a: dict[str, dict[str, OccurrenceContext]] = {}
    for lineage in needed:
        contexts = stage_a_contexts(declarations[lineage], model=model)
        stage_a[lineage] = {context.field_name: context for context in contexts}
        print(f"  {lineage:<26} {len(contexts):>5} occurrences")

    # ---- join the 50 pairs to their Stage A context ---------------------------------
    joined: list[JoinedPair] = []
    unjoined: list[dict[str, str]] = []
    for row in gold:
        field = row["source_field_name"]
        context = stage_a.get(row["lineage_id"], {}).get(field)
        if context is None:
            unjoined.append({"case_number": row["case_number"], "field_name": field})
            continue
        joined.append(JoinedPair(row=row, context=context))

    print(f"\npairs joined to Stage A: {len(joined)}/{len(gold)}   unjoined: {len(unjoined)}")
    for missing in unjoined[:10]:
        print(f"    case {missing['case_number']}: {missing['field_name']}")

    # ---- field-by-field: Stage A versus what Stage D received -----------------------

    coverage: dict[str, dict[str, int]] = {}
    losses: list[dict[str, str]] = []
    for name in FIELD_READERS:
        coverage[name] = {"stage_a": 0, "d_b": 0, "d_c": 0, "lost": 0}

    stage_d_readers: dict[str, Any] = {
        "cleaned_source_label": lambda o: o.source_text_normalised,
        "field_name": lambda o: o.source_component_id,
        "form": lambda o: o.source_form,
        "section_path": lambda o: o.source_section,
        "nearest_heading": lambda o: None,
        "descriptive_context": lambda o: o.source_description,
        "field_note_instruction": lambda o: o.source_instruction,
        "branching_expression": lambda o: o.source_applicability_raw,
        "parsed_branching_ast": lambda o: None,
        "resolved_parent_field": lambda o: None,
        "resolved_parent_wording": lambda o: None,
        "datatype": lambda o: o.source_datatype,
        "choices_value_set": lambda o: (
            "; ".join(
                f"{option.code}={option.label}" for option in o.source_response_domain.options
            )
            if o.source_response_domain
            else None
        ),
        "unit": lambda o: o.source_unit_original,
        "validation_constraints": lambda o: (
            "; ".join(f"{k}={v}" for k, v in o.source_validation.items()) or None
        ),
        "calculation_expression": lambda o: o.source_derivation_raw,
        "derived_from": lambda o: None,
        "event_visit": lambda o: None,
        "subject_scope": lambda o: None,
        "clinical_scope_route": lambda o: None,
    }

    serialised_inputs: dict[str, str] = {}
    # Contracts carry workbook-owned vocabulary, so the model must be bound while they build.
    with use_reference_model(model):
        for entry in joined:
            pair_row = entry.row
            stage_a_context = entry.context
            case_row = pair_evidence[int(pair_row["case_number"])]
            occurrence_row = occurrence_evidence.get(pair_row["source_field_name"])
            supplied = legacy_projection(case_row, occurrence_row)
            serialised_inputs[pair_row["case_number"]] = sha256_text(supplied.model_dump_json())

            for name, reader in FIELD_READERS.items():
                in_stage_a = present(reader(stage_a_context))
                in_supplied = present(stage_d_readers[name](supplied))
                coverage[name]["stage_a"] += in_stage_a
                coverage[name]["d_b"] += in_supplied
                # D-C receives the same source occurrence as D-B; only the views differ.
                coverage[name]["d_c"] += in_supplied
                if in_stage_a and not in_supplied:
                    coverage[name]["lost"] += 1
                    losses.append(
                        {
                            "case_number": pair_row["case_number"],
                            "field_name": pair_row["source_field_name"],
                            "represented_field": name,
                            "stage_a_value": str(reader(stage_a_context))[:160],
                        }
                    )

    print("\nfield-by-field coverage (Stage A -> Stage D full arm):")
    print(f"  {'field':<26}{'stage A':>9}{'D-B':>7}{'D-C':>7}{'lost':>7}")
    for name, counts in coverage.items():
        flag = "  <-- LOST" if counts["lost"] else ""
        print(
            f"  {name:<26}{counts['stage_a']:>9}{counts['d_b']:>7}{counts['d_c']:>7}"
            f"{counts['lost']:>7}{flag}"
        )

    payload = {
        "experiment": EXPERIMENT_NAME,
        "audit": "implementation validity",
        "reference_model_checksum": model.binding.workbook_checksum,
        "held_out_opened": False,
        "representation_source": (
            "reconstructed from the declared source packages through Stage A "
            "(import -> normalise -> eligibility -> build_contexts). The human gold workbook "
            "supplies the target judgement only."
        ),
        "pairs": len(gold),
        "pairs_joined_to_stage_a": len(joined),
        "pairs_unjoined": unjoined,
        "field_coverage": coverage,
        "evidence_lost_between_stage_a_and_stage_d": losses,
        "serialised_input_checksums": serialised_inputs,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "CONTEXT_FIRST_V1_IMPLEMENTATION_VALIDITY_AUDIT.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    print(f"\nlost-evidence findings: {len(losses)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
