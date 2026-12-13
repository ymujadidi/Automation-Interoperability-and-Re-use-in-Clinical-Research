"""Blind, lineage-separated reference-set preparation for `context_first_v1` (DL-089).

Inventories the declared source packages, partitions them by **form-design lineage**, samples
within the partition from represented source characteristics, and writes two independently
blinded reviewer packets per level plus a withheld key and a freeze template.

Writes no label, calculates no metric, and shows no reviewer a prediction of any kind.

    python scripts/context_first_v1_reference_set.py --experiment context_first_v1 \\
        --workbook <path> --sources config/context_first_v1_sources.json --out docs/experiments
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
from collections import Counter
from pathlib import Path
from typing import Any

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.experiments.context_first_v1 import EXPERIMENT_NAME, build_contexts
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext
from ovg_crf_mapper.experiments.context_first_v1.reference_set import (
    REFERENCE_SET_VERSION,
    CaseIdentifiers,
    ContaminationGrade,
    LineageRecord,
    design_sample,
    lineage_key,
    write_freeze_template,
    write_occurrence_packets,
    write_pair_packets,
    write_withheld_key,
)
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

LINEAGE_COLUMNS = (
    "lineage_id",
    "lineage_key",
    "platform",
    "study_identifier",
    "form_identifiers",
    "source_path",
    "occurrence_count",
    "linkable_occurrence_count",
    "calculated_field_count",
    "branching_dependent_count",
    "operational_workflow_count",
    "influenced_rule_or_model_development",
    "pipeline_outputs_inspected",
    "contamination",
    "contamination_note",
    "suitable_for_development",
    "suitable_for_held_out",
    "site_variants",
    "split_assignment",
)

SAMPLE_COLUMNS = (
    "case_number",
    "level",
    "lineage_id",
    "split",
    "platform",
    "form_name",
    "field_name",
    "strata",
    "pair_construction",
    "reference_standard_id",
)


def _load_contexts(declaration: dict[str, Any], *, model: Any) -> tuple[OccurrenceContext, ...]:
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


#: The blinded identifiers issued to reviewers, frozen as an artefact (DL-092).
CASE_ID_LEDGER = "CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv"

#: The digest of the salt that minted the issued identifiers. The salt itself was never
#: committed and no longer exists; the digest is retained because the issued manifest carries
#: it, and the identifiers it produced now live in the ledger instead.
ISSUED_SALT_SHA256 = "792d68d3807b13235b4482c2bfee4e66c1186dada58330c555e05e2dd3d9c736"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, choices=[EXPERIMENT_NAME])
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--keys-out", type=Path, required=True)
    parser.add_argument("--target-occurrences", type=int, default=350)
    parser.add_argument("--target-pairs", type=int, default=125)
    parser.add_argument("--seed", type=int, default=20260823)
    parser.add_argument(
        "--mint-new-case-ids",
        action="store_true",
        help=(
            "Mint fresh blinded identifiers. Refused while a ledger exists: the identifiers "
            "in it have been issued and are immutable (DL-092)."
        ),
    )
    args = parser.parse_args()

    model = load_reference_model(args.workbook)
    declarations = json.loads(args.sources.read_text(encoding="utf-8"))["sources"]

    # ---- inventory ------------------------------------------------------------------
    loaded: list[tuple[LineageRecord, tuple[OccurrenceContext, ...]]] = []
    failures: list[dict[str, str]] = []
    by_key: dict[str, str] = {}
    variants: dict[str, list[str]] = {}

    for declaration in declarations:
        try:
            contexts = _load_contexts(declaration, model=model)
        except Exception as error:
            failures.append(
                {
                    "lineage_id": declaration["lineage_id"],
                    "error": f"{type(error).__name__}: {error}",
                }
            )
            continue
        if not contexts:
            failures.append({"lineage_id": declaration["lineage_id"], "error": "no occurrences"})
            continue

        key = lineage_key(contexts)
        if key in by_key:
            # A site variant of a lineage already inventoried: collapse it (DL-089).
            variants.setdefault(by_key[key], []).append(declaration["lineage_id"])
            continue
        by_key[key] = declaration["lineage_id"]

        grade = ContaminationGrade(declaration["contamination"])
        record = LineageRecord(
            lineage_id=declaration["lineage_id"],
            lineage_key=key,
            platform=SourcePlatform(declaration["platform"]),
            study_identifier=declaration.get("study_id"),
            form_identifiers=tuple(sorted({c.form_name for c in contexts})),
            source_path=str(declaration["path"]).replace("\\", "/"),
            occurrence_count=len(contexts),
            linkable_occurrence_count=sum(
                1 for c in contexts if c.typing_decision is TypingDecision.LINKABLE
            ),
            calculated_field_count=sum(
                1 for c in contexts if c.calculation_expression or c.derived_from
            ),
            branching_dependent_count=sum(1 for c in contexts if c.branching_expression),
            operational_workflow_count=sum(
                1 for c in contexts if c.clinical_scope_route == "workflow_or_edc_operational"
            ),
            influenced_rule_or_model_development=bool(
                declaration.get("influenced_development", False)
            ),
            pipeline_outputs_inspected=bool(declaration.get("outputs_inspected", False)),
            contamination=grade,
            contamination_note=declaration.get("contamination_note"),
            suitable_for_development=grade is not ContaminationGrade.UNTOUCHED
            or bool(declaration.get("use_for_development", False)),
            suitable_for_held_out=grade.held_out_eligible
            and not declaration.get("influenced_development", False)
            and not declaration.get("use_for_development", False),
        )
        loaded.append((record, contexts))

    for record, _ in loaded:
        if record.lineage_id in variants:
            object.__setattr__(record, "site_variants", tuple(sorted(variants[record.lineage_id])))

    # ---- sample ---------------------------------------------------------------------
    occurrences, pairs, allocation = design_sample(
        loaded,
        model=model,
        target_occurrences=args.target_occurrences,
        target_pairs=args.target_pairs,
        seed=args.seed,
    )

    # ---- write ----------------------------------------------------------------------
    args.out.mkdir(parents=True, exist_ok=True)
    split_by_lineage = dict.fromkeys(allocation.development_lineages, "development")
    split_by_lineage.update(dict.fromkeys(allocation.held_out_lineages, "held_out"))
    split_by_lineage.update({lid: "excluded" for lid, _ in allocation.excluded_lineages})

    import csv as _csv

    with (args.out / "CONTEXT_FIRST_V1_SOURCE_LINEAGE_INVENTORY.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = _csv.DictWriter(handle, fieldnames=list(LINEAGE_COLUMNS))
        writer.writeheader()
        for record, _ in loaded:
            payload = json.loads(record.model_dump_json())
            payload["form_identifiers"] = "; ".join(record.form_identifiers)
            payload["site_variants"] = "; ".join(record.site_variants)
            payload["split_assignment"] = split_by_lineage.get(record.lineage_id, "unassigned")
            writer.writerow({c: payload.get(c, "") for c in LINEAGE_COLUMNS})

    with (args.out / "CONTEXT_FIRST_V1_SAMPLE_MANIFEST.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = _csv.DictWriter(handle, fieldnames=list(SAMPLE_COLUMNS))
        writer.writeheader()
        for sampled in occurrences:
            writer.writerow(
                {
                    "case_number": sampled.case_number,
                    "level": "occurrence",
                    "lineage_id": sampled.lineage_id,
                    "split": sampled.split.value,
                    "platform": sampled.context.platform.value,
                    "form_name": sampled.context.form_name,
                    "field_name": sampled.context.field_name,
                    "strata": "; ".join(s.value for s in sampled.strata),
                    "pair_construction": "",
                    "reference_standard_id": "",
                }
            )
        for pair in pairs:
            writer.writerow(
                {
                    "case_number": pair.case_number,
                    "level": "pair",
                    "lineage_id": pair.lineage_id,
                    "split": pair.split.value,
                    "platform": pair.context.platform.value,
                    "form_name": pair.context.form_name,
                    "field_name": pair.context.field_name,
                    "strata": "",
                    "pair_construction": pair.construction.value,
                    "reference_standard_id": pair.item.standard_id,
                }
            )

    ledger_path = args.out / CASE_ID_LEDGER
    if ledger_path.exists() and not args.mint_new_case_ids:
        identifiers = CaseIdentifiers.from_ledger(ledger_path)
        salt_digest = ISSUED_SALT_SHA256
        print(f"case identifiers: FROZEN, read from {ledger_path.name}")
    elif ledger_path.exists():
        raise SystemExit(
            f"{ledger_path.name} exists and --mint-new-case-ids was passed. These identifiers "
            "have been issued to reviewers and external artefacts key off them; minting new "
            "ones would silently invalidate every completed workbook. Delete the ledger "
            "deliberately if this really is a new sample (DL-092)."
        )
    else:
        salt = secrets.token_hex(16)
        identifiers = CaseIdentifiers.mint(salt, occurrences=len(occurrences), pairs=len(pairs))
        salt_digest = hashlib.sha256(salt.encode()).hexdigest()
        identifiers.write_ledger(ledger_path)
        print(f"case identifiers: MINTED and frozen into {ledger_path.name}")

    occurrence_checksums = write_occurrence_packets(
        occurrences, out_dir=args.out, identifiers=identifiers
    )
    pair_checksums = write_pair_packets(pairs, out_dir=args.out, identifiers=identifiers)
    write_withheld_key(occurrences, pairs, out_dir=args.keys_out, identifiers=identifiers)
    write_freeze_template(
        args.out / "CONTEXT_FIRST_V1_REFERENCE_SET_FREEZE_TEMPLATE.json",
        allocation=allocation,
        salt_digest=salt_digest,
    )

    manifest = {
        "experiment": EXPERIMENT_NAME,
        "reference_set_version": REFERENCE_SET_VERSION,
        "reference_model_version": model.binding.framework_version,
        "reference_model_checksum": model.binding.workbook_checksum,
        "seed": args.seed,
        "salt_sha256": salt_digest,
        "case_ids_frozen": identifiers.frozen,
        "case_id_ledger_sha256": hashlib.sha256(ledger_path.read_bytes()).hexdigest(),
        "packet_checksums": {**occurrence_checksums, **pair_checksums},
        "allocation": json.loads(allocation.model_dump_json()),
        "unreadable_sources": failures,
        "lineages_inventoried": len(loaded),
        "site_variants_collapsed": dict(variants),
        "labels_populated": False,
        "predictions_included": False,
    }
    (args.out / "CONTEXT_FIRST_V1_REFERENCE_SET_MANIFEST.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )

    # ---- dry-run report -------------------------------------------------------------
    print(f"lineages inventoried: {len(loaded)}   unreadable: {len(failures)}")
    if variants:
        print(f"site variants collapsed: {sum(len(v) for v in variants.values())}")
    print(f"development lineages: {len(allocation.development_lineages)}")
    print(f"held-out lineages:    {len(allocation.held_out_lineages)}")
    print(f"excluded lineages:    {len(allocation.excluded_lineages)}")
    print(f"lineage overlap:      {allocation.lineages_overlap}")
    print(
        f"\noccurrences: {allocation.selected_occurrences}/{allocation.requested_occurrences}"
        f"   pairs: {allocation.selected_pairs}/{allocation.requested_pairs}"
    )
    print(f"  by split:    {allocation.occurrences_by_split}")
    print(f"  by platform: {allocation.occurrences_by_platform}")
    print(f"  by stratum:  {allocation.occurrences_by_stratum}")
    print(f"  pairs:       {allocation.pairs_by_construction} {allocation.pairs_by_split}")
    print(f"\nfeasible: {allocation.feasible}")
    for shortfall in allocation.shortfalls:
        print(f"  SHORTFALL {shortfall}")
    for failure in failures:
        print(f"  UNREADABLE {failure['lineage_id']}: {failure['error'][:90]}")
    excluded_reasons = Counter(reason for _, reason in allocation.excluded_lineages)
    if excluded_reasons:
        print(f"\nexclusion reasons: {dict(excluded_reasons)}")
    print(f"\nwritten to {args.out}; keys to {args.keys_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
