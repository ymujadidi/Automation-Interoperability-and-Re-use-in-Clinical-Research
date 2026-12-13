"""Run Stage D on the frozen 50-pair development challenge set (DL-098).

Assembles the frozen assessment stack per arm, derives correspondence through the frozen
predicates, and scores both against the adjudicated human states. Nothing about D1-D7, the
predicates or the reference model changes here.

The 77 archived target-derived packets are never read: they carry no human judgement and are
not gold.

    python scripts/context_first_v1_stage_d.py --experiment context_first_v1 \\
        --workbook <reference model .xlsx>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import warnings
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.evidence import build_evidence_index
from ovg_crf_mapper.classification.service import classify_occurrence
from ovg_crf_mapper.config.settings import SemanticPolicy
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    DimensionId,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import derive_for_pair
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.experiments.context_first_v1.stage_d import (
    D4Q_TRIGGER_STATE,
    DIMENSIONS,
    NOT_ESTIMABLE,
    STAGE_D_ARMS,
    STAGE_D_VERSION,
    StageDArm,
    score_conditional_dimension,
    score_correspondence,
    score_dimension,
)
from ovg_crf_mapper.expressions.semantics import ApplicabilityPolicy
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.comparators import ComparisonContext
from ovg_crf_mapper.semantic_comparison.orchestrator import (
    assess_pair,
    concept_view_for,
    observation_view_for,
    temporal_view_for,
)
from ovg_crf_mapper.semantic_comparison.states import DimensionStatePolicy
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

EXPERIMENT_NAME = "context_first_v1"
SEMANTIC_GOLD = Path("data/gold/canonical_v1_2/CONTEXT_FIRST_V1_DEVELOPMENT_SEMANTIC_GOLD_v1_2.csv")
EVIDENCE = Path("data/gold/first_pass_v1_0/CONTEXT_FIRST_V1_DEVELOPMENT_GOLD_PROVISIONAL_v1_0.xlsx")
SOURCES = Path("config/context_first_v1_sources.json")
OUT = Path("docs/experiments")

#: Canonical gold column per dimension.
HUMAN_STATE_COLUMNS = {
    "D1": "d1_concept",
    "D2": "d2_subject",
    "D3": "d3_observation_mode",
    "D4": "d4_value_domain",
    "D4q": "d4q_decisive_mismatch",
    "D5": "d5_temporal",
    "D6": "d6_applicability",
    "D7": "d7_usage_context",
}
DIMENSION_IDS = {
    "D1": DimensionId.D1,
    "D2": DimensionId.D2,
    "D3": DimensionId.D3,
    "D4": DimensionId.D4,
    "D4q": DimensionId.D4Q,
    "D5": DimensionId.D5,
    "D6": DimensionId.D6,
    "D7": DimensionId.D7,
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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


def load_stage_a(
    declaration: dict[str, Any], *, model: Any
) -> tuple[dict[str, SourceOccurrence], dict[str, Any]]:
    """The frozen Stage A path for one declared source package.

    Returns the imported occurrences and their normalised readings, keyed by component id. These
    are the artefacts the pipeline itself produces -- not a reconstruction of them, so there is no
    field mapping left to get wrong (DL-100).
    """
    package = SourcePackage(
        source_platform=SourcePlatform(declaration["platform"]),
        primary_crf_file=Path(declaration["path"]),
        study_id=declaration.get("study_id"),
        # The source owner declared no subject scope. Represented fact, not a harness gap: an
        # undeclared package leaves D2 unresolved (DL-054).
        subject_scope=SubjectScope.UNKNOWN,
    )
    imported = import_source_package(package, model=model)
    normalised = normalise_import(imported)
    assess_eligibility(imported, normalised)
    occurrences = {o.source_component_id: o for o in imported.occurrences}
    readings = {n.occurrence_id: n for n in normalised.occurrences}
    return occurrences, {
        o.occurrence_id: readings.get(o.occurrence_id) for o in imported.occurrences
    }


def wording_only(occurrence: SourceOccurrence) -> SourceOccurrence:
    """The D-A view: the source's own wording, and nothing else.

    Built by dropping fields from the real occurrence rather than by assembling a new one, so
    D-A is provably a subset of what D-B sees.
    """
    return SourceOccurrence(
        occurrence_id=occurrence.occurrence_id,
        source_platform=occurrence.source_platform,
        source_form=occurrence.source_form,
        source_component_id=occurrence.source_component_id,
        source_text_original=occurrence.source_text_original,
        source_text_normalised=occurrence.source_text_normalised,
        applicability_evidence_status=ApplicabilityEvidenceStatus.NOT_AVAILABLE,
    )


def assess(
    occurrence: SourceOccurrence,
    arm: StageDArm,
    *,
    model: Any,
    item: Any,
    normalised: Any,
    classification: Any = None,
) -> tuple[dict[str, str], Any]:
    """Assess one pair under one arm. Returns the state per dimension and the assessment."""
    if arm.wording_only:
        source = wording_only(occurrence)
        readings = normalise_occurrence_for(source)
    else:
        source = occurrence
        readings = normalised

    context = ComparisonContext(
        normalised=readings,
        item=item,
        model=model,
        subject_scope=SubjectScope.UNKNOWN,
        source_texts=tuple(
            text
            for text in (
                source.source_text_normalised,
                source.source_description,
                source.source_instruction,
            )
            if text
        ),
        # D7 compares the occurrence's classification with the reference item's. Supplying None,
        # as the first implementation did, left D7 structurally unable to return anything but
        # `unknown` (DL-100). The automated classification is supplied here -- never the human
        # gold, which would be tuning against the target.
        classification=None if arm.wording_only else classification,
        # The Stage 16/17 per-dimension evidence views. D-A and D-B run without them; D-C routes
        # the same evidence per dimension through them.
        concept_view=concept_view_for(source) if arm.dimension_views else None,
        observation_view=(observation_view_for(source, readings) if arm.dimension_views else None),
        temporal_view=temporal_view_for(source) if arm.dimension_views else None,
    )

    assessment = assess_pair(
        context,
        candidate_rank=1,
        policy=DimensionStatePolicy(),
        semantic_policy=SemanticPolicy(),
        # No assistant is supplied. D-D is reported as not run rather than approximated: the
        # frozen policy admits assistance only from an approved provider, and inventing one
        # would be inventing an LLM workflow.
        assistant=None,
    )
    states = {
        name: next(
            (
                a.state
                for a in assessment.dimensions.assessments
                if a.dimension is DIMENSION_IDS[name]
            ),
            "",
        )
        for name in DIMENSIONS
    }
    return states, assessment


def normalise_occurrence_for(occurrence: SourceOccurrence) -> Any:
    """Normalise one reduced occurrence, for the wording-only arm."""
    from ovg_crf_mapper.normalisation.service import normalise_occurrence

    return normalise_occurrence(occurrence, policy=ApplicabilityPolicy())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, choices=[EXPERIMENT_NAME])
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--semantic-gold", type=Path, default=SEMANTIC_GOLD)
    parser.add_argument("--evidence", type=Path, default=EVIDENCE)
    parser.add_argument("--sources", type=Path, default=SOURCES)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    model = load_reference_model(args.workbook)
    with args.semantic_gold.open(encoding="utf-8-sig", newline="") as handle:
        gold = list(csv.DictReader(handle))
    evidence = {int(r["Case_Number"]): r for r in sheet_rows(args.evidence, "Semantic_Gold")}

    # The Chapter 3 representation comes from the declared source packages through the frozen
    # Stage A pipeline. The gold workbook supplies the target judgement and nothing else: it
    # carries a reviewer-facing summary of the representation, not the representation, and
    # reading the experiment's evidence out of it is the defect DL-100 corrected.
    declarations = {
        entry["lineage_id"]: entry
        for entry in json.loads(args.sources.read_text(encoding="utf-8"))["sources"]
    }
    stage_a: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    with use_reference_model(model):
        for lineage in sorted({row["lineage_id"] for row in gold}):
            stage_a[lineage] = load_stage_a(declarations[lineage], model=model)

    unjoined = [
        row["source_field_name"]
        for row in gold
        if row["source_field_name"] not in stage_a[row["lineage_id"]][0]
    ]
    if unjoined:
        raise SystemExit(
            f"HARD BLOCKER: {len(unjoined)} pair sources do not join to Stage A: {unjoined[:5]}"
        )

    if len(gold) != 50:
        raise SystemExit(f"HARD BLOCKER: expected the frozen 50-pair set, found {len(gold)}")
    if {int(r["case_number"]) for r in gold} != set(evidence):
        raise SystemExit("HARD BLOCKER: canonical semantic gold and evidence do not join")

    constructions = [row["pair_construction"] or "unrecorded" for row in gold]
    pair_ids = [f"case {row['case_number']}" for row in gold]
    human_relations = [row["recorded_relation"] or "abstain" for row in gold]

    dimension_scores: list[dict[str, Any]] = []
    conditional_scores: list[dict[str, Any]] = []
    correspondence_scores: list[dict[str, Any]] = []
    per_arm_states: dict[str, list[dict[str, str]]] = {}
    arms_run: list[str] = []
    arms_not_run: list[dict[str, str]] = []

    # The frozen production classifier, so D7 has the occurrence classification it compares.
    # Automated, never the human gold: using the target as an input would be tuning against it.
    classifications: dict[str, Any] = {}
    with use_reference_model(model):
        for lineage, (occurrences, _) in stage_a.items():
            del lineage
            index = build_evidence_index(model)
            for occurrence in occurrences.values():
                classifications[occurrence.occurrence_id] = classify_occurrence(
                    occurrence, model=model, index=index
                )

    with use_reference_model(model):
        for arm in STAGE_D_ARMS:
            if arm.assistance:
                arms_not_run.append(
                    {
                        "arm": arm.name,
                        "reason": (
                            "no approved generative assistant is configured. The frozen "
                            "assistance policy admits a provider only when it is declared and "
                            "approved; supplying one here would be inventing an LLM workflow, "
                            "which this stage forbids. Reported as not run rather than "
                            "approximated."
                        ),
                    }
                )
                continue

            states_per_pair: list[dict[str, str]] = []
            system_relations: list[str | None] = []
            for row in gold:
                item = model.item(row["reference_item_id"])
                if item is None:
                    raise SystemExit(f"HARD BLOCKER: {row['reference_item_id']} is not governed")
                occurrences, readings = stage_a[row["lineage_id"]]
                occurrence = occurrences[row["source_field_name"]]
                states, assessment = assess(
                    occurrence,
                    arm,
                    model=model,
                    item=item,
                    normalised=readings[occurrence.occurrence_id],
                    classification=classifications.get(occurrence.occurrence_id),
                )
                derivation = derive_for_pair(assessment, model=model)
                system_relations.append(derivation.correspondence.relation)
                states_per_pair.append(states)

            per_arm_states[arm.name] = states_per_pair
            arms_run.append(arm.name)

            for dimension in DIMENSIONS:
                if dimension == "D4q":
                    # Scored on its conditional denominator instead: see below.
                    continue
                score = score_dimension(
                    arm=arm.name,
                    dimension=dimension,
                    human_states=[row[HUMAN_STATE_COLUMNS[dimension]] for row in gold],
                    system_states=[states[dimension] for states in states_per_pair],
                    constructions=constructions,
                )
                dimension_scores.append(json.loads(score.model_dump_json()))

            conditional_scores.append(
                json.loads(
                    score_conditional_dimension(
                        arm=arm.name,
                        human_d4=[row["d4_value_domain"] for row in gold],
                        human_d4q=[row["d4q_decisive_mismatch"] for row in gold],
                        system_d4q=[states["D4q"] for states in states_per_pair],
                    ).model_dump_json()
                )
            )

            correspondence_scores.append(
                json.loads(
                    score_correspondence(
                        arm=arm.name,
                        human_relations=human_relations,
                        system_relations=system_relations,
                        pair_ids=pair_ids,
                    ).model_dump_json()
                )
            )

    payload = {
        "experiment": EXPERIMENT_NAME,
        "stage": "D",
        "stage_d_version": STAGE_D_VERSION,
        "reference_model_checksum": model.binding.workbook_checksum,
        "semantic_gold_sha256": sha256(args.semantic_gold),
        "evidence_sha256": sha256(args.evidence),
        "held_out_opened": False,
        "reference_set": {
            "pairs": len(gold),
            "character": (
                "challenge set, deliberately enriched for near-lexical confounders and distant "
                "controls. NOT sampled to estimate natural correspondence prevalence."
            ),
            "by_construction": {
                name: constructions.count(name) for name in sorted(set(constructions))
            },
            "human_relation_distribution": {
                name: human_relations.count(name) for name in sorted(set(human_relations))
            },
            "not_estimable_classes": ["conformsTo", "refines", "closeMatch"],
            "not_estimable_reason": NOT_ESTIMABLE,
        },
        "arms_run": arms_run,
        "arms_not_run": arms_not_run,
        "arm_definitions": {
            arm.name: {
                "description": arm.description,
                "reads_wording_only": arm.wording_only,
                "deterministic_dimension_views": arm.dimension_views,
                "model_assistance": arm.assistance,
            }
            for arm in STAGE_D_ARMS
        },
        "dimension_scores": dimension_scores,
        "conditional_dimension_scores": conditional_scores,
        "correspondence_scores": correspondence_scores,
        "d7_in_correspondence_derivation": False,
        "conclusion": (
            "Full representation improved intermediate assessment of D3 and D4 and "
            "marginally D5, but the deterministic stack did not resolve D1, D2 or D6 "
            "sufficiently to derive a correspondence relation. It abstained on all 50 "
            "challenge pairs, detected none of the 44 human doesNotMatch outcomes, and made "
            "no unsupported positive assertion. The result demonstrates conservative "
            "failure, not successful semantic-link discrimination."
        ),
        "supplementary_target_derived_pairs": {
            "used": False,
            "reason": "archived unused; never reviewed, not gold, no relation inferred",
        },
    }

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "CONTEXT_FIRST_V1_STAGE_D_RESULTS.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    (args.out / "CONTEXT_FIRST_V1_STAGE_D_RESULTS.md").write_text(render(payload), encoding="utf-8")

    print(f"pairs: {len(gold)}   arms run: {', '.join(arms_run)}")
    for arm_name in arms_run:
        print(f"  {arm_name}:")
        for entry in (s for s in dimension_scores if s["arm"] == arm_name):
            kappa = entry["kappa"]
            kappa_text = f"{kappa:.3f}" if isinstance(kappa, float) else "n/e"
            determinate = entry["agreement_among_system_determinate_rate"]
            determinate_text = (
                f"{determinate:.3f}" if isinstance(determinate, float) else "no assertions"
            )
            print(
                f"    {entry['dimension']:<4} all {entry['exact_agreement_all_rate']:.3f}  "
                f"determinate {entry['system_determinate_n']:>2}/{entry['n']:<2} "
                f"agree-when-determinate {determinate_text:<13} kappa {kappa_text}"
                f"{'  [constant output]' if entry['constant_system_output'] else ''}"
            )
        for entry in (s for s in conditional_scores if s["arm"] == arm_name):
            rate = entry["exact_agreement_rate"]
            rate_text = f"{rate:.3f}" if isinstance(rate, float) else "n/e"
            print(
                f"    D4q  eligible {entry['eligible_n']:>2} (D4 == {D4Q_TRIGGER_STATE})  "
                f"agreement {rate_text}  not_applicable {entry['not_applicable_n']}"
            )
    for entry in correspondence_scores:
        recall = entry["does_not_match_recall"]
        print(
            f"  {entry['arm']} abstention {entry['system_abstention_n']}/{entry['cases']}  "
            f"determinate {entry['system_determinate_relation_n']}/{entry['cases']}  "
            f"doesNotMatch recall "
            f"{recall if isinstance(recall, str) else format(recall, '.3f')}  "
            f"positive assertions {entry['positive_relation_assertions']}"
        )
    for entry in arms_not_run:
        print(f"  {entry['arm']}: NOT RUN")
    return 0


def _table(rows: list[list[str]], header: list[str]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
        *["| " + " | ".join(row) + " |" for row in rows],
    ]


def _number(value: Any) -> str:
    return f"{value:.3f}" if isinstance(value, float) else "*not estimable*"


def _ratio(value: Any, denominator: int) -> str:
    """A rate written as its own fraction, so the denominator cannot be lost in a decimal."""
    if not isinstance(value, float):
        return f"`{value}`"
    return f"{round(value * denominator)}/{denominator} ({value:.3f})"


def render(payload: dict[str, Any]) -> str:
    """The Chapter 5 tables, with determinate and unknown outcomes kept apart throughout."""
    reference = payload["reference_set"]
    lines = [
        "# context_first_v1 Stage D — results",
        "",
        "**Challenge-set performance. Development only. No held-out claim.**",
        "",
        f"The {reference['pairs']}-pair development set was deliberately enriched with",
        "near-lexical confounders and distant controls. It is **not** sampled to estimate how",
        "often correspondence occurs in a real form, so nothing below is a prevalence estimate.",
        "",
        f"Stage D version: `{payload['stage_d_version']}`  ",
        f"Reference model: `{payload['reference_model_checksum'][:16]}…`  ",
        f"Held-out opened: **{payload['held_out_opened']}**",
        "",
        "## Conclusion",
        "",
        f"> {payload['conclusion']}",
        "",
        "---",
        "",
        "## 1. Arms",
        "",
        "The arms differ in what the assessment may **read** and which frozen layers are engaged.",
        "They do not differ in the dimension definitions, the state vocabulary or the predicates.",
        "",
        "| arm | source evidence | deterministic per-dimension views | model assistance |",
        "| --- | --- | --- | --- |",
    ]
    for name, definition in payload["arm_definitions"].items():
        reads = "wording only" if definition["reads_wording_only"] else "full bounded occurrence"
        lines.append(
            f"| **{name}** | {reads} | "
            f"{'yes' if definition['deterministic_dimension_views'] else 'no'} | "
            f"{'yes' if definition['model_assistance'] else 'no'} |"
        )
    lines += [
        "",
        "**D-A — wording only.** The source's own question wording and the named reference item,",
        "and nothing else: no datatype, no response options, no unit, no validation limits, no",
        "derivation, no section placement. The evidence is withheld by construction, so nothing",
        "downstream can read it back.",
        "",
        "**D-B — full bounded Chapter 3 representation.** Adds section path, descriptive context,",
        "instruction, native field type, canonical datatype, response options, unit, validation",
        "limits, branching parent and derivation, together with the reference item's governed",
        "metadata. The comparators are identical to D-A's; they simply have more to read.",
        "",
        "**D-C — what it adds beyond D-B.** D-C supplies the deterministic per-dimension evidence",
        "views (the Stage 16/17 view architecture): a concept view for D1, an observation view",
        "for D3 and a temporal view for D5, each an allowlist of the fields that dimension is",
        "permitted to consult. D-C therefore gives the comparators **no more evidence than D-B** —",
        "it routes the same evidence per dimension, so each comparator sees its own and no more.",
        "Any effect is therefore confined to the dimensions those views serve.",
        "",
        "**D-D** would add selective local model assistance. It was not run; see §5.",
        "",
        "---",
        "",
        "## 2. What this reference set can and cannot support",
        "",
        "| human relation | pairs |",
        "| --- | --- |",
    ]
    for name, count in reference["human_relation_distribution"].items():
        lines.append(f"| `{name}` | {count} |")
    for name in reference["not_estimable_classes"]:
        lines.append(f"| `{name}` | 0 |")
    lines += [
        "",
        f"`conformsTo`, `refines` and `closeMatch` are **{reference['not_estimable_reason']}**.",
        "No precision, recall or F1 is reported for them.",
        "",
        "| pair construction | pairs |",
        "| --- | --- |",
    ]
    for name, count in reference["by_construction"].items():
        lines.append(f"| `{name}` | {count} |")

    lines += [
        "",
        "---",
        "",
        "## 3. Dimension assessment",
        "",
        "Determinate and unknown outcomes are reported separately. **Agreeing with a human**",
        "**`unknown` by also returning `unknown` is not successful substantive assessment** — both",
        "parties declined. The substantive column is *agree when determinate*.",
        "",
        "`constant output` marks a dimension where the system returned one state for every case.",
        "Kappa may still be mathematically defined there, and is then 0.0, but it is not",
        "substantively informative.",
        "",
    ]
    for arm in payload["arms_run"]:
        lines += [f"### Arm {arm}", ""]
        rows = []
        for entry in payload["dimension_scores"]:
            if entry["arm"] != arm:
                continue
            determinate = entry["agreement_among_system_determinate_rate"]
            rows.append(
                [
                    f"**{entry['dimension']}**",
                    str(entry["n"]),
                    f"{entry['system_determinate_n']} ({entry['system_determinate_rate']:.3f})",
                    f"{entry['system_unknown_n']} ({entry['system_unknown_rate']:.3f})",
                    f"{entry['human_unknown_n']} ({entry['human_unknown_rate']:.3f})",
                    f"{entry['exact_agreement_all_n']} ({entry['exact_agreement_all_rate']:.3f})",
                    (
                        f"{entry['agreement_among_system_determinate_n']} ({determinate:.3f})"
                        if isinstance(determinate, float)
                        else "*no assertions*"
                    ),
                    _number(entry["kappa"]),
                    "yes" if entry["constant_system_output"] else "no",
                ]
            )
        lines += _table(
            rows,
            [
                "dim",
                "n",
                "system determinate",
                "system unknown",
                "human unknown",
                "exact agreement (all)",
                "agree when determinate",
                "kappa",
                "constant output",
            ],
        )
        lines.append("")

    lines += [
        "### D4q, on its conditional denominator",
        "",
        "D4q qualifies an incompatible value domain, so it is scored only where the adjudicated",
        f"D4 reached `{D4Q_TRIGGER_STATE}`. `not_applicable` is counted and reported separately:",
        "it is **not** an abstention but the correct answer to a question that did not arise.",
        "",
    ]
    rows = []
    for entry in payload["conditional_dimension_scores"]:
        rate = entry["exact_agreement_rate"]
        rows.append(
            [
                f"**{entry['arm']}**",
                str(entry["eligible_n"]),
                str(entry["not_applicable_n"]),
                f"{entry['system_determinate_n']} ({entry['system_determinate_rate']:.3f})",
                (
                    f"{entry['exact_agreement_n']} ({rate:.3f})"
                    if isinstance(rate, float)
                    else "*not estimable*"
                ),
                _number(entry["kappa"]),
                "yes" if entry["constant_system_output"] else "no",
            ]
        )
    lines += _table(
        rows,
        [
            "arm",
            f"eligible n (D4 == {D4Q_TRIGGER_STATE})",
            "not_applicable n",
            "system determinate",
            "agreement within eligible",
            "kappa",
            "constant output",
        ],
    )
    conditional = payload["conditional_dimension_scores"]
    if conditional and conditional[-1]["by_human_state"]:
        lines += ["", "Within the eligible cases, by human state:", ""]
        lines += _table(
            [
                [f"`{state}`", str(agreed), str(total)]
                for state, agreed, total in conditional[-1]["by_human_state"]
            ],
            ["human D4q state", "agreed", "eligible cases"],
        )

    lines += ["", "### Full representation versus wording only", ""]
    by_arm = {(entry["arm"], entry["dimension"]): entry for entry in payload["dimension_scores"]}
    rows = []
    for dimension in DIMENSIONS:
        if dimension == "D4q":
            continue
        first = by_arm.get(("D-A", dimension))
        full = by_arm.get(("D-C", dimension))
        if not first or not full:
            continue
        rows.append(
            [
                f"**{dimension}**",
                f"{first['exact_agreement_all_rate']:.3f}",
                f"{full['exact_agreement_all_rate']:.3f}",
                f"{full['exact_agreement_all_rate'] - first['exact_agreement_all_rate']:+.3f}",
                f"{first['system_determinate_n']} → {full['system_determinate_n']}",
            ]
        )
    lines += _table(
        rows,
        [
            "dimension",
            "D-A exact (all)",
            "D-C exact (all)",
            "difference",
            "determinate n, D-A → D-C",
        ],
    )

    lines += ["", "### Errors by pair construction (D-C)", ""]
    rows = []
    for entry in payload["dimension_scores"]:
        if entry["arm"] != "D-C":
            continue
        for name, errors, cases in entry["errors_by_construction"]:
            rows.append([f"**{entry['dimension']}**", f"`{name}`", str(errors), str(cases)])
    lines += _table(rows, ["dimension", "construction", "errors", "cases"])

    lines += ["", "### Confusion matrices (D-C)", ""]
    for entry in payload["dimension_scores"]:
        if entry["arm"] != "D-C" or not entry["confusion_matrix"]:
            continue
        lines += [f"**{entry['dimension']}**", ""]
        lines += _table(
            [
                [f"`{human}`", f"`{system}`", str(count)]
                for human, system, count in entry["confusion_matrix"]
            ],
            ["human state", "system state", "count"],
        )
        lines.append("")

    lines += [
        "---",
        "",
        "## 4. Relation-level outcome",
        "",
        "D7 is excluded from correspondence derivation by the deriver itself, exactly as frozen.",
        "",
    ]
    rows = []
    for entry in payload["correspondence_scores"]:
        rows.append(
            [
                f"**{entry['arm']}**",
                f"{entry['system_abstention_n']}/{entry['cases']}",
                f"{entry['system_determinate_relation_n']}/{entry['cases']}",
                f"{entry['exact_decision_outcome_agreement_n']}/{entry['cases']}",
                f"{entry['human_abstention_n']}/{entry['cases']}",
                _ratio(entry["abstention_sensitivity"], entry["human_abstention_n"]),
                _ratio(entry["abstention_precision"], entry["system_abstention_n"]),
            ]
        )
    lines += _table(
        rows,
        [
            "arm",
            "system abstention",
            "system determinate relation",
            "exact decision-outcome agreement",
            "human abstention prevalence",
            "abstention sensitivity",
            "abstention precision",
        ],
    )

    lines += [""]
    rows = []
    for entry in payload["correspondence_scores"]:
        recall = entry["does_not_match_recall"]
        rows.append(
            [
                f"**{entry['arm']}**",
                _ratio(recall, entry["human_does_not_match"]),
                f"{entry['positive_relation_assertions']}/{entry['cases']}",
                f"{entry['unsupported_positive_assertions']}/{entry['cases']}",
                f"`{entry['positive_assertion_precision']}`",
            ]
        )
    lines += _table(
        rows,
        [
            "arm",
            "doesNotMatch recall",
            "positive relation assertions",
            "unsupported positive per pair",
            "positive assertion precision",
        ],
    )

    vacuity = next(
        (e["vacuity_note"] for e in payload["correspondence_scores"] if e["vacuity_note"]), ""
    )
    if vacuity:
        lines += ["", f"> **{vacuity}**", ""]

    lines += [
        "High abstention sensitivity beside low abstention precision indicates that the system",
        "abstains indiscriminately, including on pairs for which a reviewer reached a decision.",
        "",
    ]

    if payload["arms_not_run"]:
        lines += ["---", "", "## 5. Arms not run", ""]
        for entry in payload["arms_not_run"]:
            lines += [f"**{entry['arm']}** — {entry['reason']}", ""]

    lines += [
        "---",
        "",
        "## 6. What these numbers do not say",
        "",
        "* Nothing about `conformsTo`, `refines` or `closeMatch`. Those classes have no instance",
        "  here and are recorded as not estimable.",
        "* Nothing about prevalence. This is a challenge set.",
        "* Nothing about held-out performance. The held-out semantic pairs remain sealed.",
        "* Nothing derived from the 77 archived target-derived packets: they were never",
        "  reviewed, are not gold, and no relation was inferred for them.",
        "* Exact agreement on `unknown` is not substantive assessment, and is reported apart from",
        "  agreement among determinate outputs throughout.",
        "",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
