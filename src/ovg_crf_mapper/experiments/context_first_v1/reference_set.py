"""Blind, lineage-separated reference-set preparation (DL-089).

Builds the material a human adjudicator needs and nothing else: a lineage inventory, a
stratified sample, two independently blinded reviewer packets per level, a withheld identity
key, and a freeze template.

Four properties are load-bearing and are enforced here rather than described:

**A lineage is a form design, not a project identifier.** Site variants of one questionnaire
collapse into one lineage and move as a unit, or the same questions land on both sides of the
split and the result reads as generalisation.

**Strata come from represented source characteristics.** Never from a pipeline prediction, a
confidence or a disagreement — sampling on the pipeline's uncertainty would select what it
finds hard and then report its performance on that.

**Pairs are constructed by a declared, seeded rule, never by retrieval.** A retrieved candidate
inside a blind packet is a pipeline prediction inside a blind packet.

**Reviewer A and Reviewer B get different opaque identifiers for the same case**, so two
reviewers cannot align their packets and neither can align one against a run artefact.

Nothing in this module writes a label.
"""

from __future__ import annotations

import csv
import hashlib
import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.enums import SourcePlatform, TypingDecision
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import StandardItem

__all__ = [
    "REFERENCE_SET_VERSION",
    "CaseIdentifiers",
    "ContaminationGrade",
    "FrozenCaseIdError",
    "LineageRecord",
    "PairConstruction",
    "SampleAllocation",
    "SampledOccurrence",
    "SampledPair",
    "SplitAssignment",
    "Stratum",
    "design_sample",
    "lineage_key",
    "strata_for",
    "write_freeze_template",
    "write_occurrence_packets",
    "write_pair_packets",
    "write_withheld_key",
]

REFERENCE_SET_VERSION = "context-first-v1-reference-set-1.0.0"

_WORD = re.compile(r"[a-z0-9]+")
#: Tokens too common in CRF wording to make a lexical decoy interesting.
_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "of",
        "is",
        "was",
        "are",
        "were",
        "in",
        "on",
        "at",
        "to",
        "for",
        "and",
        "or",
        "if",
        "any",
        "please",
        "date",
        "time",
        "yes",
        "no",
        "other",
        "specify",
        "participant",
        "subject",
        "study",
        "visit",
        "form",
        "type",
        "number",
        "value",
        "result",
        "has",
        "have",
        "been",
        "this",
        "that",
        "with",
        "from",
        "select",
        "enter",
    }
)


def _tokens(text: str | None) -> set[str]:
    return {t for t in _WORD.findall((text or "").casefold()) if t not in _STOPWORDS and len(t) > 2}


class ContaminationGrade(StrEnum):
    """How far a lineage has been touched. Two grades, deliberately not one (DL-089)."""

    #: Developed this pipeline's rules, or its outputs were read during development.
    DEVELOPED_THIS_PIPELINE = "developed_this_pipeline"
    #: Carries model-drafted labels.
    MODEL_DRAFTED_LABELS = "model_drafted_labels"
    #: Classified by a *different* system with a different vocabulary; never shown here.
    FOREIGN_SYSTEM_PREDICTIONS = "foreign_system_predictions"
    #: No prediction of any kind found.
    UNTOUCHED = "untouched"

    @property
    def held_out_eligible(self) -> bool:
        return self in (
            ContaminationGrade.UNTOUCHED,
            ContaminationGrade.FOREIGN_SYSTEM_PREDICTIONS,
        )


class SplitAssignment(StrEnum):
    DEVELOPMENT = "development"
    HELD_OUT = "held_out"
    EXCLUDED = "excluded"


class Stratum(StrEnum):
    """Represented source characteristics. Never a pipeline prediction (DL-089)."""

    ORDINARY_CLINICAL = "ordinary_clinical_question"
    GENERIC_DEPENDENT = "generic_dependent_field"
    CALCULATED = "calculated_or_derived_field"
    OPERATIONAL = "operational_or_study_administration"
    CODED_DOMAIN = "coded_response_domain"
    NUMERIC_WITH_UNIT = "numeric_measurement_with_unit"
    DATE_OR_TIME = "date_or_time_field"
    FREE_TEXT = "free_text_field"
    BRANCHING_DEPENDENT = "branching_or_applicability_condition"


def lineage_key(contexts: Sequence[OccurrenceContext]) -> str:
    """A digest of the **form design**, so site variants of one questionnaire collapse.

    Keyed on the sorted (form, component id) multiset. Two deployments of the same
    questionnaire at different sites produce the same key and move as a unit.
    """
    payload = "|".join(sorted(f"{c.form_name}::{c.field_name}" for c in contexts))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class LineageRecord(Contract):
    """One study/form lineage, described so its split assignment can be checked."""

    lineage_id: str = Field(min_length=1)
    lineage_key: str = Field(min_length=1, description="Digest of the form design.")
    platform: SourcePlatform
    study_identifier: str | None = None
    form_identifiers: tuple[str, ...] = ()
    source_path: str

    occurrence_count: int = Field(ge=0)
    linkable_occurrence_count: int = Field(ge=0)
    calculated_field_count: int = Field(ge=0)
    branching_dependent_count: int = Field(ge=0)
    operational_workflow_count: int = Field(ge=0)

    influenced_rule_or_model_development: bool
    pipeline_outputs_inspected: bool
    contamination: ContaminationGrade
    contamination_note: str | None = None

    suitable_for_development: bool
    suitable_for_held_out: bool
    site_variants: tuple[str, ...] = Field(
        default=(),
        description="Other project identifiers sharing this form design, collapsed into it.",
    )
    reference_set_version: str = REFERENCE_SET_VERSION


def strata_for(context: OccurrenceContext) -> tuple[Stratum, ...]:
    """Every stratum a source occurrence belongs to, from its represented characteristics.

    An occurrence may sit in several. `clinical_scope_route` is consulted **only** to ensure
    operational fields appear in the sample; it never becomes a label and never enters a packet.
    """
    found: list[Stratum] = []
    if context.calculation_expression or context.derived_from:
        found.append(Stratum.CALCULATED)
    if context.branching_expression:
        found.append(Stratum.BRANCHING_DEPENDENT)
    if context.is_generic_label:
        found.append(Stratum.GENERIC_DEPENDENT)
    if context.clinical_scope_route == "workflow_or_edc_operational":
        found.append(Stratum.OPERATIONAL)

    datatype = (context.datatype or "").casefold()
    if context.choices:
        found.append(Stratum.CODED_DOMAIN)
    elif datatype in ("date", "datetime", "time"):
        found.append(Stratum.DATE_OR_TIME)
    elif context.unit or datatype in ("integer", "decimal"):
        found.append(Stratum.NUMERIC_WITH_UNIT)
    elif datatype in ("string", "text"):
        found.append(Stratum.FREE_TEXT)

    if not found or found == [Stratum.BRANCHING_DEPENDENT]:
        found.append(Stratum.ORDINARY_CLINICAL)
    return tuple(dict.fromkeys(found))


class PairConstruction(StrEnum):
    """How a source-reference pair was constructed. Declared, never a retrieval score."""

    #: Shares at least one content token with the source wording. A decoy as often as a match.
    NEAR_LEXICAL = "near_lexical"
    #: A different module, sharing no content token. A distant control.
    DISTANT_CONTROL = "distant_control"


@dataclass(frozen=True)
class SampledOccurrence:
    """One selected occurrence, with the strata that selected it."""

    case_number: int
    context: OccurrenceContext
    lineage_id: str
    split: SplitAssignment
    strata: tuple[Stratum, ...]


@dataclass(frozen=True)
class SampledPair:
    """One selected source-reference pair, with the rule that constructed it."""

    case_number: int
    context: OccurrenceContext
    item: StandardItem
    lineage_id: str
    split: SplitAssignment
    construction: PairConstruction


class SampleAllocation(Contract):
    """What the design asked for, what the material allowed, and the gap."""

    requested_occurrences: int = Field(ge=0)
    requested_pairs: int = Field(ge=0)
    selected_occurrences: int = Field(ge=0)
    selected_pairs: int = Field(ge=0)

    occurrences_by_split: dict[str, int] = Field(default_factory=dict)
    pairs_by_split: dict[str, int] = Field(default_factory=dict)
    occurrences_by_platform: dict[str, int] = Field(default_factory=dict)
    occurrences_by_stratum: dict[str, int] = Field(default_factory=dict)
    pairs_by_construction: dict[str, int] = Field(default_factory=dict)

    development_lineages: tuple[str, ...] = ()
    held_out_lineages: tuple[str, ...] = ()
    excluded_lineages: tuple[tuple[str, str], ...] = Field(
        default=(), description="(lineage_id, reason)."
    )

    feasible: bool = False
    shortfalls: tuple[str, ...] = ()
    seed: int = 0
    reference_set_version: str = REFERENCE_SET_VERSION

    @property
    def lineages_overlap(self) -> bool:
        return bool(set(self.development_lineages) & set(self.held_out_lineages))


def design_sample(
    lineages: Sequence[tuple[LineageRecord, tuple[OccurrenceContext, ...]]],
    *,
    model: LoadedReferenceModel,
    target_occurrences: int = 350,
    target_pairs: int = 125,
    seed: int = 20260823,
) -> tuple[tuple[SampledOccurrence, ...], tuple[SampledPair, ...], SampleAllocation]:
    """Partition lineages, then sample within them.

    The partition happens **first and at lineage level**, so no case can cross the split.
    Within each side, selection is round-robin over strata so a rare stratum is not crowded out
    by a common one, and deterministic under ``seed``.
    """
    rng = random.Random(seed)

    development: list[tuple[LineageRecord, tuple[OccurrenceContext, ...]]] = []
    held_out: list[tuple[LineageRecord, tuple[OccurrenceContext, ...]]] = []
    excluded: list[tuple[str, str]] = []
    for record, contexts in lineages:
        if not record.suitable_for_development and not record.suitable_for_held_out:
            excluded.append((record.lineage_id, record.contamination.value))
        elif record.suitable_for_held_out:
            held_out.append((record, contexts))
        else:
            development.append((record, contexts))

    occurrences: list[SampledOccurrence] = []
    counter = 0
    for pool, split, share in (
        (development, SplitAssignment.DEVELOPMENT, 0.4),
        (held_out, SplitAssignment.HELD_OUT, 0.6),
    ):
        want = round(target_occurrences * share)
        picked = _select_stratified(pool, want, rng)
        for record, context, strata in picked:
            counter += 1
            occurrences.append(
                SampledOccurrence(
                    case_number=counter,
                    context=context,
                    lineage_id=record.lineage_id,
                    split=split,
                    strata=strata,
                )
            )

    pairs = _construct_pairs(occurrences, model=model, target=target_pairs, rng=rng)

    shortfalls: list[str] = []
    if len(occurrences) < target_occurrences:
        shortfalls.append(
            f"{len(occurrences)} occurrences selected against a target of {target_occurrences}"
        )
    if len(pairs) < target_pairs:
        shortfalls.append(f"{len(pairs)} pairs constructed against a target of {target_pairs}")
    if not held_out:
        shortfalls.append("no lineage is eligible for held-out evaluation")
    platforms = {o.context.platform for o in occurrences}
    if len(platforms) < 2:
        shortfalls.append(
            "only one source platform is represented; both REDCap and OpenClinica were wanted"
        )

    allocation = SampleAllocation(
        requested_occurrences=target_occurrences,
        requested_pairs=target_pairs,
        selected_occurrences=len(occurrences),
        selected_pairs=len(pairs),
        occurrences_by_split=_count(o.split.value for o in occurrences),
        pairs_by_split=_count(p.split.value for p in pairs),
        occurrences_by_platform=_count(o.context.platform.value for o in occurrences),
        occurrences_by_stratum=_count(s.value for o in occurrences for s in o.strata),
        pairs_by_construction=_count(p.construction.value for p in pairs),
        development_lineages=tuple(r.lineage_id for r, _ in development),
        held_out_lineages=tuple(r.lineage_id for r, _ in held_out),
        excluded_lineages=tuple(excluded),
        feasible=not shortfalls,
        shortfalls=tuple(shortfalls),
        seed=seed,
    )
    return tuple(occurrences), tuple(pairs), allocation


def _count(values: object) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:  # type: ignore[attr-defined]
        out[str(value)] = out.get(str(value), 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def _select_stratified(
    pool: Sequence[tuple[LineageRecord, tuple[OccurrenceContext, ...]]],
    want: int,
    rng: random.Random,
) -> list[tuple[LineageRecord, OccurrenceContext, tuple[Stratum, ...]]]:
    """Round-robin over strata, then over lineages, so nothing rare is crowded out."""
    by_stratum: dict[
        Stratum, list[tuple[LineageRecord, OccurrenceContext, tuple[Stratum, ...]]]
    ] = {}
    for record, contexts in pool:
        for context in contexts:
            if context.typing_decision is not TypingDecision.LINKABLE:
                continue
            strata = strata_for(context)
            for stratum in strata:
                by_stratum.setdefault(stratum, []).append((record, context, strata))
    for entries in by_stratum.values():
        rng.shuffle(entries)

    chosen: list[tuple[LineageRecord, OccurrenceContext, tuple[Stratum, ...]]] = []
    seen: set[str] = set()
    order = sorted(by_stratum, key=lambda s: len(by_stratum[s]))
    while len(chosen) < want:
        progressed = False
        for stratum in order:
            entries = by_stratum[stratum]
            while entries:
                record, context, strata = entries.pop()
                if context.occurrence_id in seen:
                    continue
                seen.add(context.occurrence_id)
                chosen.append((record, context, strata))
                progressed = True
                break
            if len(chosen) >= want:
                break
        if not progressed:
            break
    return chosen


def _construct_pairs(
    occurrences: Sequence[SampledOccurrence],
    *,
    model: LoadedReferenceModel,
    target: int,
    rng: random.Random,
) -> tuple[SampledPair, ...]:
    """Pair by a declared, seeded rule. No retrieval, no score, no claim of correctness."""
    items = list(model.items)
    by_module: dict[str, list[StandardItem]] = {}
    tokens_by_item = {
        item.standard_id: _tokens(f"{item.preferred_label} {item.canonical_name} {item.definition}")
        for item in items
    }
    for item in items:
        by_module.setdefault(item.module or "", []).append(item)

    pairs: list[SampledPair] = []
    counter = 0
    # Pairs are allocated per split in the same proportion as the occurrences. Without this
    # the first split encountered exhausts the target and the held-out side gets none, which
    # would leave the semantic subset unable to support held-out evaluation at all.
    per_split: dict[SplitAssignment, int] = {}
    total = len(occurrences) or 1
    for split in (SplitAssignment.DEVELOPMENT, SplitAssignment.HELD_OUT):
        share = sum(1 for o in occurrences if o.split is split) / total
        per_split[split] = round(target * share)
    taken: dict[SplitAssignment, int] = dict.fromkeys(per_split, 0)

    for sampled in occurrences:
        if len(pairs) >= target:
            break
        if taken.get(sampled.split, 0) >= per_split.get(sampled.split, 0):
            continue
        source_tokens = _tokens(
            f"{sampled.context.cleaned_field_label} {sampled.context.field_name}"
        )
        near = [i for i in items if tokens_by_item[i.standard_id] & source_tokens]
        distant = [i for i in items if not (tokens_by_item[i.standard_id] & source_tokens)]

        # Alternate so both constructions are represented, and so a near pair is never
        # presented as more likely than a distant one.
        want_near = counter % 2 == 0
        pool = near if (want_near and near) else distant
        construction = (
            PairConstruction.NEAR_LEXICAL
            if (want_near and near)
            else PairConstruction.DISTANT_CONTROL
        )
        if not pool:
            continue
        counter += 1
        taken[sampled.split] = taken.get(sampled.split, 0) + 1
        pairs.append(
            SampledPair(
                case_number=counter,
                context=sampled.context,
                item=rng.choice(pool),
                lineage_id=sampled.lineage_id,
                split=sampled.split,
                construction=construction,
            )
        )
    return tuple(pairs)


# ======================================================================================
# Packets
# ======================================================================================


def _case_id(reviewer: str, salt: str, key: str) -> str:
    """An opaque identifier, different per reviewer for the same case (DL-089)."""
    digest = hashlib.sha256(f"{salt}|{reviewer}|{key}".encode()).hexdigest()[:16]
    return f"{reviewer}-{digest}"


class FrozenCaseIdError(KeyError):
    """A case identifier was requested that the frozen ledger does not carry."""


class CaseIdentifiers:
    """Where a packet's `case_id` values come from.

    A blinded identifier is an **experimental identifier**, not a rendering detail. Once a
    packet has been issued, external artefacts key off it -- the reviewers' own workbooks, the
    adjudication record, every note anyone wrote about a case. Re-deriving it from a fresh salt
    silently breaks all of them, and breaks them invisibly, because the regenerated packet still
    looks like a valid packet.

    So identifiers are minted **once** and then frozen into a committed ledger. After that the
    ledger is the authority, and a case it does not carry is an error rather than an
    opportunity to mint a replacement (DL-092).
    """

    def __init__(self, entries: Mapping[tuple[str, int], tuple[str, str]], *, frozen: bool):
        self._entries = dict(entries)
        self.frozen = frozen

    @classmethod
    def from_ledger(cls, path: Path) -> CaseIdentifiers:
        """Load identifiers already issued. The only path used for an issued sample."""
        entries: dict[tuple[str, int], tuple[str, str]] = {}
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                entries[(row["case_kind"], int(row["case_number"]))] = (
                    row["reviewer_a_case_id"],
                    row["reviewer_b_case_id"],
                )
        if not entries:
            raise ValueError(f"{path} carries no case identifiers")
        return cls(entries, frozen=True)

    @classmethod
    def mint(cls, salt: str, *, occurrences: int, pairs: int) -> CaseIdentifiers:
        """Mint identifiers for a sample that has never been issued.

        Reachable only for a genuinely new sample. Calling it for one already issued is what
        the ledger exists to prevent.
        """
        entries: dict[tuple[str, int], tuple[str, str]] = {}
        for kind, count in (("occurrence", occurrences), ("pair", pairs)):
            prefix = "occ" if kind == "occurrence" else "pair"
            for number in range(1, count + 1):
                entries[(kind, number)] = (
                    _case_id("A", salt, f"{prefix}:{number}"),
                    _case_id("B", salt, f"{prefix}:{number}"),
                )
        return cls(entries, frozen=False)

    def case_id(self, reviewer: str, kind: str, case_number: int) -> str:
        try:
            pair = self._entries[(kind, case_number)]
        except KeyError as exc:
            raise FrozenCaseIdError(
                f"the frozen ledger carries no {kind} identifier for case_number "
                f"{case_number}. Identifiers for an issued sample are immutable, so a missing "
                "one means the sample has changed, not that a new identifier should be minted "
                "(DL-092)."
            ) from exc
        return pair[0] if reviewer == "A" else pair[1]

    def covers(self, kind: str, case_numbers: Sequence[int]) -> None:
        """Refuse a sample the ledger does not fully cover, before writing anything."""
        missing = [number for number in case_numbers if (kind, number) not in self._entries]
        if missing:
            raise FrozenCaseIdError(
                f"the frozen ledger is missing {len(missing)} {kind} case number(s): "
                f"{missing[:5]}{' ...' if len(missing) > 5 else ''}. Refusing to write a packet "
                "with partly minted identifiers."
            )

    def write_ledger(self, path: Path) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [
            {
                "case_kind": kind,
                "case_number": str(number),
                "reviewer_a_case_id": ids[0],
                "reviewer_b_case_id": ids[1],
            }
            for (kind, number), ids in sorted(
                self._entries.items(), key=lambda item: (item[0][0] != "occurrence", item[0][1])
            )
        ]
        return _write(
            path,
            ("case_kind", "case_number", "reviewer_a_case_id", "reviewer_b_case_id"),
            rows,
        )


_OCCURRENCE_COLUMNS = (
    "case_id",
    "field_name",
    "field_label",
    "field_note",
    "form_name",
    "section_path",
    "nearest_preceding_heading",
    "preceding_descriptive_text",
    "branching_parent_wording",
    "datatype",
    "response_choices",
    "unit",
    "validation_limits",
    "calculation_expression",
    "derived_from",
    "event_or_visit",
    "subject_scope",
    # -- reviewer fields, all empty --
    "reviewer_procedural_role",
    "reviewer_standards_domain_primary",
    "reviewer_standards_domain_secondary",
    "reviewer_standards_domain_secondary_basis",
    "reviewer_semantic_intent",
    "reviewer_reference_item",
    "reviewer_out_of_scope",
    "reviewer_potential_reference_model_gap",
    "reviewer_insufficient_information",
    "reviewer_evidence_used",
    "reviewer_rationale",
    "reviewer_comment",
)

_PAIR_COLUMNS = (
    "case_id",
    # -- source --
    "source_field_name",
    "source_field_label",
    "source_field_note",
    "source_form_name",
    "source_section_path",
    "source_heading",
    "source_datatype",
    "source_response_choices",
    "source_unit",
    "source_validation_limits",
    "source_branching_expression",
    "source_calculation_expression",
    "source_event_or_visit",
    "source_subject_scope",
    # -- supplied reference item --
    "reference_standard_id",
    "reference_preferred_label",
    "reference_definition",
    "reference_datatype",
    "reference_value_set",
    "reference_unit",
    "reference_value_constraints",
    "reference_applicability",
    "reference_temporal_frame",
    "reference_temporal_reference",
    "reference_observation_mode",
    "reference_subject",
)

_DIMENSIONS = ("D1", "D2", "D3", "D4", "D4q", "D5", "D6", "D7")
_PER_DIMENSION = (
    "state",
    "evidence_source",
    "rationale",
    "unknown",
    "not_represented",
    "ambiguous_between",
    "comment",
)


def _pair_columns() -> tuple[str, ...]:
    columns = list(_PAIR_COLUMNS)
    for dimension in _DIMENSIONS:
        columns.extend(f"{dimension}_{field}" for field in _PER_DIMENSION)
    columns.append("reviewer_overall_comment")
    return tuple(columns)


def _occurrence_row(case_id: str, context: OccurrenceContext) -> dict[str, str]:
    parent = next((p.label for p in context.parent_fields if p.occurrence_id and p.label), "")
    row = dict.fromkeys(_OCCURRENCE_COLUMNS, "")
    row.update(
        {
            "case_id": case_id,
            "field_name": context.field_name,
            "field_label": context.cleaned_field_label or "",
            "field_note": context.field_note or "",
            "form_name": context.form_name,
            "section_path": " > ".join(context.section_path),
            "nearest_preceding_heading": context.nearest_preceding_heading or "",
            "preceding_descriptive_text": " | ".join(context.preceding_descriptive_text),
            "branching_parent_wording": parent,
            "datatype": context.datatype or "",
            "response_choices": "; ".join(f"{c}={label}" for c, label in context.choices),
            "unit": context.unit or "",
            "validation_limits": "; ".join(f"{n}={v}" for n, v in context.validation_limits),
            "calculation_expression": context.calculation_expression or "",
            "derived_from": ", ".join(context.derived_from),
            "event_or_visit": context.event_or_visit or "",
            "subject_scope": context.subject_scope or "",
        }
    )
    return row


def _pair_row(case_id: str, pair: SampledPair) -> dict[str, str]:
    context, item = pair.context, pair.item
    row = dict.fromkeys(_pair_columns(), "")
    row.update(
        {
            "case_id": case_id,
            "source_field_name": context.field_name,
            "source_field_label": context.cleaned_field_label or "",
            "source_field_note": context.field_note or "",
            "source_form_name": context.form_name,
            "source_section_path": " > ".join(context.section_path),
            "source_heading": context.nearest_preceding_heading or "",
            "source_datatype": context.datatype or "",
            "source_response_choices": "; ".join(f"{c}={label}" for c, label in context.choices),
            "source_unit": context.unit or "",
            "source_validation_limits": "; ".join(f"{n}={v}" for n, v in context.validation_limits),
            "source_branching_expression": context.branching_expression or "",
            "source_calculation_expression": context.calculation_expression or "",
            "source_event_or_visit": context.event_or_visit or "",
            "source_subject_scope": context.subject_scope or "",
            "reference_standard_id": item.standard_id,
            "reference_preferred_label": item.preferred_label or "",
            "reference_definition": item.definition or "",
            "reference_datatype": item.datatype or "",
            "reference_value_set": item.value_set or "",
            "reference_unit": item.unit or "",
            "reference_value_constraints": item.value_constraints or "",
            "reference_applicability": item.applicability or "",
            "reference_temporal_frame": item.temporal_frame or "",
            "reference_temporal_reference": item.temporal_reference or "",
            "reference_observation_mode": item.observation_mode or "",
            "reference_subject": item.subject or "",
        }
    )
    return row


def _write(path: Path, columns: Sequence[str], rows: Sequence[dict[str, str]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(rows)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_occurrence_packets(
    occurrences: Sequence[SampledOccurrence], *, out_dir: Path, identifiers: CaseIdentifiers
) -> dict[str, str]:
    """One packet per reviewer, with independent opaque identifiers."""
    identifiers.covers("occurrence", [sampled.case_number for sampled in occurrences])
    checksums: dict[str, str] = {}
    for reviewer in ("A", "B"):
        rows = [
            _occurrence_row(
                identifiers.case_id(reviewer, "occurrence", sampled.case_number), sampled.context
            )
            for sampled in occurrences
        ]
        path = out_dir / f"CONTEXT_FIRST_V1_REVIEWER_{reviewer}_OCCURRENCES.csv"
        checksums[path.name] = _write(path, _OCCURRENCE_COLUMNS, rows)
    return checksums


def write_pair_packets(
    pairs: Sequence[SampledPair], *, out_dir: Path, identifiers: CaseIdentifiers
) -> dict[str, str]:
    identifiers.covers("pair", [pair.case_number for pair in pairs])
    checksums: dict[str, str] = {}
    columns = _pair_columns()
    for reviewer in ("A", "B"):
        rows = [
            _pair_row(identifiers.case_id(reviewer, "pair", pair.case_number), pair)
            for pair in pairs
        ]
        path = out_dir / f"CONTEXT_FIRST_V1_REVIEWER_{reviewer}_SEMANTIC_PAIRS.csv"
        checksums[path.name] = _write(path, columns, rows)
    return checksums


def write_withheld_key(
    occurrences: Sequence[SampledOccurrence],
    pairs: Sequence[SampledPair],
    *,
    out_dir: Path,
    identifiers: CaseIdentifiers,
) -> str:
    """The identity map, written outside the packet directory. Never issued to a reviewer."""
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = [
        {
            "case_number": str(sampled.case_number),
            "reviewer_a_case_id": identifiers.case_id("A", "occurrence", sampled.case_number),
            "reviewer_b_case_id": identifiers.case_id("B", "occurrence", sampled.case_number),
            "occurrence_id": sampled.context.occurrence_id,
            "lineage_id": sampled.lineage_id,
            "split": sampled.split.value,
            "platform": sampled.context.platform.value,
            "form_name": sampled.context.form_name,
            "field_name": sampled.context.field_name,
            "strata": ", ".join(s.value for s in sampled.strata),
        }
        for sampled in occurrences
    ]
    _write(
        out_dir / "occurrence_identity_key.csv",
        (
            "case_number",
            "reviewer_a_case_id",
            "reviewer_b_case_id",
            "occurrence_id",
            "lineage_id",
            "split",
            "platform",
            "form_name",
            "field_name",
            "strata",
        ),
        rows,
    )

    pair_rows = [
        {
            "case_number": str(pair.case_number),
            "reviewer_a_case_id": identifiers.case_id("A", "pair", pair.case_number),
            "reviewer_b_case_id": identifiers.case_id("B", "pair", pair.case_number),
            "occurrence_id": pair.context.occurrence_id,
            "reference_standard_id": pair.item.standard_id,
            "pair_construction": pair.construction.value,
            "lineage_id": pair.lineage_id,
            "split": pair.split.value,
        }
        for pair in pairs
    ]
    _write(
        out_dir / "pair_identity_key.csv",
        (
            "case_number",
            "reviewer_a_case_id",
            "reviewer_b_case_id",
            "occurrence_id",
            "reference_standard_id",
            "pair_construction",
            "lineage_id",
            "split",
        ),
        pair_rows,
    )
    # No salt is written. Identifiers are not re-derivable by design: they are frozen in
    # the committed ledger, and a salt file here would invite regenerating them (DL-092).
    stale_salt = out_dir / "SALT-do-not-share.txt"
    if stale_salt.exists():
        stale_salt.unlink()
    (out_dir / "README.txt").write_text(
        "Withheld identity key. Do not issue with a packet.\n\n"
        "Holds the mapping from each reviewer's opaque case identifier to the source "
        "occurrence, its lineage, its split and -- for pairs -- the construction rule that "
        "produced it. Reviewer A and Reviewer B hold different identifiers for the same case, "
        "so two reviewers cannot align their packets and neither can align one against a run "
        "artefact.\n\n"
        "Open only after both first passes are committed by checksum.\n\n"
        "Case identifiers are frozen in "
        "docs/experiments/CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv and are immutable. They are "
        "no longer derived from a salt, and no salt is kept here: the identifiers have been "
        "issued, external artefacts key off them, and regenerating them would invalidate "
        "those artefacts invisibly (DL-092).\n",
        encoding="utf-8",
    )
    return hashlib.sha256((out_dir / "occurrence_identity_key.csv").read_bytes()).hexdigest()


def write_freeze_template(path: Path, *, allocation: SampleAllocation, salt_digest: str) -> None:
    """The seal. Every precondition is a field that must be filled before it may be broken."""
    import json

    payload = {
        "reference_set_version": REFERENCE_SET_VERSION,
        "status": "SEALED",
        "seed": allocation.seed,
        "salt_sha256": salt_digest,
        "selected_occurrences": allocation.selected_occurrences,
        "selected_pairs": allocation.selected_pairs,
        "development_lineages": list(allocation.development_lineages),
        "held_out_lineages": list(allocation.held_out_lineages),
        "preconditions_for_unsealing": {
            "context_bounds_fixed": None,
            "stage_c_retrieval_signals_and_fusion_fixed": None,
            "stage_d_comparators_fixed": None,
            "prompts_and_schemas_fixed": None,
            "provider_identities_and_model_digests_fixed": None,
            "thresholds_fixed": None,
            "development_analysis_complete": None,
        },
        "first_pass_commitments": {
            "reviewer_a_occurrences_sha256": None,
            "reviewer_b_occurrences_sha256": None,
            "reviewer_a_pairs_sha256": None,
            "reviewer_b_pairs_sha256": None,
            "committed_at": None,
        },
        "adjudication": {
            "both_first_passes_retained": None,
            "inter_rater_agreement_reported_before_any_system_metric": None,
            "adjudicator": None,
        },
        "unsealed_at": None,
        "unsealed_by": None,
        "notes": (
            "Every precondition must read true before the held-out labels are read. A null "
            "means it has not been established. Breaking the seal early therefore requires "
            "writing down what was not yet fixed."
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
