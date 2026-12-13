"""Migrate the adjudicated development gold to the v1.2 canonical schema (DL-094).

**Representation only.** Every human judgement survives: a value the reviewers agreed is the
value written, a value an adjudicator settled is the value written, a dimension state that was
adjudicated is carried unchanged. What changes is the shape — canonical field names, `unknown`
replaced by a null label beside the decision basis that was already recorded, `ovg_module`
separated from `standards_domain`, a human `vocabulary_gap` turned into an auditable declaration
(DL-093), and the correspondence relation *derived* from the adjudicated states through the
frozen workbook predicates rather than copied.

The inputs are read and never written. Nothing here regenerates, edits or overwrites a completed
human first pass or adjudication.

Three things this module refuses to do:

**It does not re-judge.** Where the adjudicated gold and a reviewer's first pass differ, the gold
wins because that is what adjudication means; the first passes are used to *check* the recorded
provenance and to supply the evidence source a gap declaration needs, never to overrule it.

**It does not invent a vocabulary gap.** Only a basis a human actually wrote becomes one, and
only with the reviewer identity, evidence source and rationale attached (DL-091, DL-093).

**It does not label a relation.** The recorded relation is preserved beside the derived one and
compared, because a disagreement between the two is a finding about the predicates or the row.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.dimensions import DimensionAssessment, DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import AssessmentMethod, DimensionId, EvidenceSource
from ovg_crf_mapper.correspondence.deriver import DerivationStatus, derive_for_pair
from ovg_crf_mapper.experiments.context_first_v1.classification import (
    VocabularyGapDeclaration,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import (
    TERMINOLOGY_VERSION,
    ClassificationAxis,
    ClassificationDecisionBasis,
    SecondaryDomainDecisionBasis,
    VocabularyGapOrigin,
    facets_for_item,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.orchestrator import PairAssessment

__all__ = [
    "GOLD_MIGRATION_VERSION",
    "AxisSummary",
    "CanonicalOccurrenceGold",
    "CanonicalSemanticGold",
    "FieldTreatment",
    "GoldMigrationAudit",
    "GoldProvenance",
    "ProvenanceCheck",
    "ReviewerFirstPass",
    "migrate_occurrence_gold",
    "migrate_semantic_gold",
]

GOLD_MIGRATION_VERSION = "context-first-v1-gold-migration-1.2.2"

#: The rows a workbook carries as a worked example rather than as data. Excluded, and the
#: exclusion reported: a demonstration row silently counted as a case is a fabricated judgement.
EXAMPLE_ROW_PREFIX = "EXAMPLE_ONLY"

#: Adjudicated-gold column -> canonical field, for the occurrence gold.
OCCURRENCE_FIELD_MAP: dict[str, str] = {
    "Role": "procedural_role",
    "Role_Basis": "procedural_role_decision_basis",
    "Role_Provenance": "procedural_role_provenance",
    "Domain_Primary": "standards_domain",
    "Domain_Basis": "standards_domain_decision_basis",
    "Domain_Provenance": "standards_domain_provenance",
    "Domain_Secondary": "standards_domain_secondary",
    "Domain_Secondary_Provenance": "standards_domain_secondary_provenance",
    "Intent": "semantic_intent",
    "Intent_Basis": "semantic_intent_decision_basis",
    "Intent_Provenance": "semantic_intent_provenance",
    "Reference_Decision": "reference_decision",
    "Reference_Item_ID": "reference_item_id",
    "Reference_Provenance": "reference_provenance",
}

#: Adjudicated-gold column -> canonical field, for the semantic gold.
SEMANTIC_FIELD_MAP: dict[str, str] = {
    "D1_State": "d1_concept",
    "D2_State": "d2_subject",
    "D3_State": "d3_observation_mode",
    "D4_State": "d4_value_domain",
    "D4q_State": "d4q_decisive_mismatch",
    "D5_State": "d5_temporal",
    "D6_State": "d6_applicability",
    "D7_State": "d7_usage_context",
    "Reference_ID": "reference_item_id",
    "Derived_Relation": "recorded_relation",
}

_DIMENSION_COLUMNS: dict[DimensionId, str] = {
    DimensionId.D1: "D1_State",
    DimensionId.D2: "D2_State",
    DimensionId.D3: "D3_State",
    DimensionId.D4: "D4_State",
    DimensionId.D4Q: "D4q_State",
    DimensionId.D5: "D5_State",
    DimensionId.D6: "D6_State",
    DimensionId.D7: "D7_State",
}

_AXES: tuple[tuple[str, str, str, str], ...] = (
    # canonical axis, gold label column, gold basis column, gold provenance column
    ("procedural_role", "Role", "Role_Basis", "Role_Provenance"),
    ("standards_domain", "Domain_Primary", "Domain_Basis", "Domain_Provenance"),
    ("semantic_intent", "Intent", "Intent_Basis", "Intent_Provenance"),
)

#: What each axis is called **in a reviewer workbook**. Kept beside the gold column map and
#: never mixed with it: the two workbooks name the same judgement differently, and a missing
#: column returns "" from a row rather than raising, so a mix-up compares blank against blank
#: and reports agreement (DL-095).
_REVIEWER_LABEL: dict[str, str] = {
    "procedural_role": "Role",
    "standards_domain": "Domain_Primary",
    "semantic_intent": "Intent",
}
_REVIEWER_BASIS: dict[str, str] = {
    "procedural_role": "Role_Decision_Basis",
    "standards_domain": "Domain_Decision_Basis",
    "semantic_intent": "Intent_Decision_Basis",
}

#: Reviewer-workbook columns that hold the evidence a gap declaration needs.
_REVIEWER_EVIDENCE: dict[str, str] = {
    "procedural_role": "Role_Evidence_Source",
    "standards_domain": "Domain_Evidence_Source",
    "semantic_intent": "Intent_Evidence_Source",
}
_REVIEWER_AMBIGUOUS: dict[str, str] = {
    "procedural_role": "Role_Ambiguous_Between",
    "standards_domain": "Domain_Ambiguous_Between",
    "semantic_intent": "Intent_Ambiguous_Between",
}

#: A cell that records a decision state rather than a governed label. `unknown` is the pre-v1.2
#: instrument's way of saying "no label"; v1.2 says that with a null and the basis (schema §0.2).
_NON_LABELS = frozenset({"", "unknown", "needs_review", "unclassified", "n/a", "na"})

#: The literal the instrument uses in `Domain_Secondary` to assert there is no second domain.
_EXPLICIT_ABSENCE = "none"


class GoldProvenance(StrEnum):
    """How a final value was reached.

    Load-bearing: a value two reviewers reached independently and a value an adjudicator settled
    after they disagreed are different evidence, and an analysis that cannot separate them cannot
    report agreement honestly.
    """

    REVIEWER_AGREEMENT = "reviewer_agreement"
    ADJUDICATION = "adjudication"
    #: Neither established. Used only where the source records no provenance at all.
    UNRECORDED = "unrecorded"


_PROVENANCE_WORDS: dict[str, GoldProvenance] = {
    "agreement": GoldProvenance.REVIEWER_AGREEMENT,
    "reviewer_agreement": GoldProvenance.REVIEWER_AGREEMENT,
    "adjudicated": GoldProvenance.ADJUDICATION,
    "adjudication": GoldProvenance.ADJUDICATION,
}


class ReviewerFirstPass(Contract):
    """One reviewer's completed first pass for one case, as read from their workbook."""

    reviewer_id: str
    case_id: str
    values: dict[str, str] = Field(default_factory=dict)

    def get(self, column: str) -> str:
        return (self.values.get(column) or "").strip()

    def has(self, column: str) -> bool:
        """Whether the workbook carried the column at all.

        Distinct from an empty cell: a column the reviewer left blank is a judgement, a column
        that was never there is a reading error.
        """
        return column in self.values


class ProvenanceCheck(Contract):
    """Whether the gold's recorded provenance agrees with the two first passes.

    Agreement is equality of the **complete judgement**, not of the displayed value. Under the
    pre-v1.2 instrument two reviewers both write `unknown` whenever neither could assign a
    governed label -- but one may mean *two values remain defensible* and the other *no governed
    value is adequate*. Those are different findings that happen to render identically, and a
    comparison that stops at the displayed value reads a real disagreement as agreement (DL-095).
    """

    axis: str
    recorded: GoldProvenance
    reviewers_agreed_on_label: bool
    reviewers_agreed_on_basis: bool
    reviewers_agreed_on_ambiguity_set: bool
    consistent: bool
    note: str | None = None

    @property
    def judgements_identical(self) -> bool:
        """Every compared component of the judgement matched."""
        return (
            self.reviewers_agreed_on_label
            and self.reviewers_agreed_on_basis
            and self.reviewers_agreed_on_ambiguity_set
        )


class AxisSummary(Contract):
    """Per-axis counts, so a reader is never left dividing a total three ways."""

    axis: str
    assigned: int = 0
    null_label: int = 0
    by_decision_basis: tuple[tuple[str, int], ...] = ()
    vocabulary_gap_declarations: int = 0


class FieldTreatment(Contract):
    """What the migration did to one source column, and how often."""

    source_field: str
    canonical_field: str | None = None
    rule: str = Field(min_length=1)
    rows_affected: int = 0
    value_changes: tuple[tuple[str, str, int], ...] = ()


class GoldMigrationAudit(Contract):
    """Old -> new field and value treatment for one migrated artefact."""

    artefact: str
    source_path: str
    source_sha256: str
    source_rows: int
    canonical_rows: int
    excluded_example_rows: int = 0
    treatments: tuple[FieldTreatment, ...] = ()
    provenance_checks_run: int = 0
    provenance_inconsistencies: tuple[str, ...] = ()
    axis_summaries: tuple[AxisSummary, ...] = ()
    notes: tuple[str, ...] = ()
    terminology_version: str = TERMINOLOGY_VERSION
    gold_migration_version: str = GOLD_MIGRATION_VERSION

    @model_validator(mode="after")
    def _every_row_survives(self) -> GoldMigrationAudit:
        if self.source_rows != self.canonical_rows:
            raise ValueError(
                f"{self.artefact}: {self.source_rows} source rows produced "
                f"{self.canonical_rows} canonical rows. A representation change never drops or "
                "adds a row; a count mismatch means a judgement was lost."
            )
        return self


class CanonicalOccurrenceGold(Contract):
    """One adjudicated development occurrence, in canonical v1.2 form."""

    case_number: int = Field(ge=1)
    lineage_id: str | None = None
    platform: str | None = None
    strata: str | None = None
    field_name: str
    question_label: str | None = None
    form_name: str | None = None
    section_path: str | None = None

    procedural_role: str | None = None
    procedural_role_decision_basis: ClassificationDecisionBasis
    procedural_role_provenance: GoldProvenance
    procedural_role_rationale: str | None = None
    procedural_role_ambiguous_between: tuple[str, ...] = ()
    procedural_role_vocabulary_gap: VocabularyGapDeclaration | None = None

    standards_domain: str | None = None
    standards_domain_decision_basis: ClassificationDecisionBasis
    standards_domain_provenance: GoldProvenance
    standards_domain_rationale: str | None = None
    standards_domain_ambiguous_between: tuple[str, ...] = ()
    standards_domain_vocabulary_gap: VocabularyGapDeclaration | None = None

    standards_domain_secondary: str | None = None
    standards_domain_secondary_basis: SecondaryDomainDecisionBasis
    standards_domain_secondary_provenance: GoldProvenance

    semantic_intent: str | None = None
    semantic_intent_decision_basis: ClassificationDecisionBasis
    semantic_intent_provenance: GoldProvenance
    semantic_intent_rationale: str | None = None
    semantic_intent_ambiguous_between: tuple[str, ...] = ()
    semantic_intent_vocabulary_gap: VocabularyGapDeclaration | None = None

    reference_decision: str | None = None
    reference_item_id: str | None = None
    reference_provenance: GoldProvenance
    reference_rationale: str | None = None
    #: Read from the selected governed reference item only. Never parsed from the item id and
    #: never inferred from the standards domain (schema v1.2, DL-090).
    ovg_module: str | None = None

    reviewer_ids: tuple[str, ...] = ()
    provenance_checks: tuple[ProvenanceCheck, ...] = ()
    terminology_version: str = TERMINOLOGY_VERSION
    gold_migration_version: str = GOLD_MIGRATION_VERSION

    @model_validator(mode="after")
    def _each_basis_agrees_with_its_label(self) -> CanonicalOccurrenceGold:
        for axis in ClassificationAxis:
            label = getattr(self, axis.value)
            basis: ClassificationDecisionBasis = getattr(self, f"{axis.value}_decision_basis")
            if basis.requires_label and label is None:
                raise ValueError(f"{axis.value}: decision_basis={basis.value} requires a label.")
            if basis.forbids_label and label is not None:
                raise ValueError(
                    f"{axis.value}: decision_basis={basis.value} cannot carry {label!r}. "
                    "`unknown` is not a label in v1.2; the basis carries the uncertainty."
                )
            if label is not None and label.strip().casefold() in _NON_LABELS:
                raise ValueError(
                    f"{axis.value}: {label!r} is a decision state, not a governed label."
                )
            gap = getattr(self, f"{axis.value}_vocabulary_gap")
            if basis is ClassificationDecisionBasis.VOCABULARY_GAP and gap is None:
                raise ValueError(
                    f"{axis.value}: decision_basis=vocabulary_gap requires a "
                    "VocabularyGapDeclaration (DL-091)."
                )
            if basis is not ClassificationDecisionBasis.VOCABULARY_GAP and gap is not None:
                raise ValueError(f"{axis.value}: a gap declaration with basis={basis.value}.")
        return self

    @model_validator(mode="after")
    def _the_secondary_domain_agrees_with_its_basis(self) -> CanonicalOccurrenceGold:
        basis = self.standards_domain_secondary_basis
        if basis.requires_label and self.standards_domain_secondary is None:
            raise ValueError("standards_domain_secondary_basis=assigned requires a value.")
        if basis.forbids_label and self.standards_domain_secondary is not None:
            raise ValueError(
                f"standards_domain_secondary_basis={basis.value} cannot carry "
                f"{self.standards_domain_secondary!r}."
            )
        return self

    @model_validator(mode="after")
    def _the_module_comes_from_a_selected_item(self) -> CanonicalOccurrenceGold:
        if self.ovg_module is not None and self.reference_item_id is None:
            raise ValueError(
                "ovg_module is set without a reference_item_id. The module is a property of the "
                "selected governed item; with no item selected there is nothing to read it from."
            )
        return self


class CanonicalSemanticGold(Contract):
    """One adjudicated pair, with its relation derived rather than asserted."""

    case_number: int = Field(ge=1)
    lineage_id: str | None = None
    platform: str | None = None
    pair_construction: str | None = None
    source_field_name: str
    source_label: str | None = None
    reference_item_id: str = Field(min_length=1)
    reference_label: str | None = None
    ovg_module: str | None = None

    d1_concept: str
    d1_provenance: GoldProvenance
    d2_subject: str
    d2_provenance: GoldProvenance
    d3_observation_mode: str
    d3_provenance: GoldProvenance
    d4_value_domain: str
    d4_provenance: GoldProvenance
    d4q_decisive_mismatch: str | None = None
    d4q_provenance: GoldProvenance
    d5_temporal: str
    d5_provenance: GoldProvenance
    d6_applicability: str
    d6_provenance: GoldProvenance
    d7_usage_context: str | None = None
    d7_provenance: GoldProvenance

    #: Derived from D1-D6 and D4q through the frozen workbook predicates. D7 is excluded by the
    #: deriver itself, not by this module.
    derived_relation: str | None = None
    derivation_status: DerivationStatus
    derivation_decision_outcome: str
    derivation_rule_version: str
    unresolved_dimensions: tuple[str, ...] = ()

    #: What the source row recorded. Kept for comparison, never used as an input.
    recorded_relation: str | None = None
    recorded_rule_version: str | None = None
    derivation_matches_recorded: bool
    adjudicated_dimensions: tuple[str, ...] = ()

    reviewer_ids: tuple[str, ...] = ()
    terminology_version: str = TERMINOLOGY_VERSION
    gold_migration_version: str = GOLD_MIGRATION_VERSION


def _clean(value: Any) -> str | None:
    text = "" if value is None else str(value).strip()
    return text or None


def _provenance(raw: Any) -> GoldProvenance:
    value = (str(raw or "")).strip().casefold()
    return _PROVENANCE_WORDS.get(value, GoldProvenance.UNRECORDED)


def _split(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    parts = raw.replace("|", ";").replace(",", ";").split(";")
    return tuple(part.strip() for part in parts if part.strip())


def _label_for(raw: Any, basis: ClassificationDecisionBasis) -> str | None:
    """The canonical label for one axis cell.

    A recorded value survives verbatim. `unknown` -- the pre-v1.2 instrument's way of writing
    "no label" -- becomes None, and the basis the human already recorded beside it carries the
    reason unchanged. That is the whole of schema §0.2 applied to real data.
    """
    value = _clean(raw)
    if value is None or value.casefold() in _NON_LABELS:
        return None
    if basis.forbids_label:
        # The human wrote a value *and* a non-assigned basis. Only they can reconcile that, so
        # it is refused rather than silently resolved in either direction.
        raise ValueError(
            f"the row records the label {value!r} beside decision_basis={basis.value}. A "
            "non-assigned basis asserts that no label was settled; the record contradicts "
            "itself and is not migratable without guessing which the human meant."
        )
    return value


def _gap_declaration(
    axis: ClassificationAxis,
    *,
    rationale: str | None,
    provenance: GoldProvenance,
    reviewers: tuple[ReviewerFirstPass, ...],
) -> VocabularyGapDeclaration:
    """Turn a human's recorded `vocabulary_gap` into an auditable declaration (DL-093).

    The evidence source comes from the first-pass workbooks, which is where the reviewers
    recorded which represented fields they read. `nearest_rejected_values` stays empty: a human
    establishes that nothing fits by reading the vocabulary, and is not required to nominate
    runners-up (DL-093).
    """
    evidence: list[str] = []
    for reviewer in reviewers:
        evidence += list(_split(reviewer.get(_REVIEWER_EVIDENCE[axis.value])))
    unique_evidence = tuple(dict.fromkeys(evidence))
    declared_by = ", ".join(reviewer.reviewer_id for reviewer in reviewers if reviewer.reviewer_id)

    return VocabularyGapDeclaration(
        axis=axis,
        origin=VocabularyGapOrigin.HUMAN_REVIEWER,
        declared_by=f"{provenance.value}: {declared_by}" if declared_by else provenance.value,
        evidence_fields=unique_evidence or ("adjudicated_gold_record",),
        nearest_rejected_values=(),
        rationale=rationale or "recorded as a vocabulary gap in the adjudicated gold",
    )


def _secondary_domain(raw: Any) -> tuple[str | None, SecondaryDomainDecisionBasis]:
    """The optional second domain, and why it is or is not there.

    The instrument writes the literal `none` to assert that the proposition spans no second
    standards domain. That is an explicit absence, so it becomes `null` with basis `none`. An
    empty cell asserts nothing and becomes `insufficient_evidence` (DL-090).
    """
    value = _clean(raw)
    if value is None:
        return None, SecondaryDomainDecisionBasis.INSUFFICIENT_EVIDENCE
    if value.casefold() == _EXPLICIT_ABSENCE:
        return None, SecondaryDomainDecisionBasis.NONE
    if value.casefold() in _NON_LABELS:
        return None, SecondaryDomainDecisionBasis.INSUFFICIENT_EVIDENCE
    return value, SecondaryDomainDecisionBasis.ASSIGNED


def _module_for(reference_item_id: str | None, model: LoadedReferenceModel) -> str | None:
    if reference_item_id is None:
        return None
    item = model.item(reference_item_id)
    if item is None:
        return None
    return facets_for_item(item).ovg_module


def _canonical_label_of(raw: str) -> str | None:
    """What a reviewer's cell means as a v1.2 label: a governed value, or nothing."""
    value = raw.strip()
    return None if value.casefold() in _NON_LABELS else value


def _check_provenance(
    axis: str,
    recorded: GoldProvenance,
    reviewers: tuple[ReviewerFirstPass, ...],
) -> ProvenanceCheck | None:
    """Does the recorded provenance match what the two first passes actually show?

    Two reviewers **agree** on an axis only where their whole judgement matches: the canonical
    label, the decision basis, and -- where either called it ambiguous -- the set of candidates
    they could not separate. Anything less compares the rendering rather than the finding, and
    the pre-v1.2 rendering collapses every non-assigned basis into the single word `unknown`
    (DL-095).

    Verification, never correction. A mismatch is reported and the gold's own value stands: the
    adjudicated record is the judgement, and this module is not entitled to revise it.
    """
    if len(reviewers) != 2:
        return None
    first, second = reviewers
    label_column = _REVIEWER_LABEL[axis]
    basis_column = _REVIEWER_BASIS[axis]
    ambiguity_column = _REVIEWER_AMBIGUOUS[axis]

    for reviewer in reviewers:
        if not reviewer.has(basis_column):
            # A reviewer row with no basis column would compare blank against blank and read as
            # agreement. Refusing is the only answer that cannot quietly be wrong.
            raise ValueError(
                f"reviewer {reviewer.reviewer_id!r} case {reviewer.case_id!r} has no "
                f"{basis_column!r} column. The decision basis is part of the judgement being "
                "compared; without it no agreement claim can be checked."
            )

    same_label = _canonical_label_of(first.get(label_column)) == _canonical_label_of(
        second.get(label_column)
    )
    first_basis = first.get(basis_column).casefold()
    second_basis = second.get(basis_column).casefold()
    same_basis = first_basis == second_basis

    # The ambiguity set is only part of the judgement where somebody claimed an ambiguity.
    ambiguous = ClassificationDecisionBasis.AMBIGUOUS_BETWEEN.value
    if ambiguous in (first_basis, second_basis):
        same_ambiguity = set(_split(first.get(ambiguity_column))) == set(
            _split(second.get(ambiguity_column))
        )
    else:
        same_ambiguity = True

    identical = same_label and same_basis and same_ambiguity

    note: str | None = None
    if recorded is GoldProvenance.REVIEWER_AGREEMENT:
        consistent = identical
        if not consistent:
            note = "recorded as agreement but the first passes differ on " + ", ".join(
                part
                for part, ok in (
                    ("label", same_label),
                    ("decision basis", same_basis),
                    ("ambiguity set", same_ambiguity),
                )
                if not ok
            )
    elif recorded is GoldProvenance.ADJUDICATION:
        consistent = not identical
        if consistent and same_label:
            note = (
                f"adjudicated on the decision basis ({first_basis!r} vs {second_basis!r}); the "
                "displayed values matched because the pre-v1.2 instrument writes `unknown` for "
                "every non-assigned basis"
            )
        elif not consistent:
            note = "recorded as adjudicated but the two first passes are identical"
    else:
        consistent = True

    return ProvenanceCheck(
        axis=axis,
        recorded=recorded,
        reviewers_agreed_on_label=same_label,
        reviewers_agreed_on_basis=same_basis,
        reviewers_agreed_on_ambiguity_set=same_ambiguity,
        consistent=consistent,
        note=note,
    )


def migrate_occurrence_gold(
    rows: list[dict[str, Any]],
    *,
    model: LoadedReferenceModel,
    source_path: str,
    source_sha256: str,
    first_passes: Mapping[int, tuple[ReviewerFirstPass, ...]] | None = None,
    excluded_example_rows: int = 0,
) -> tuple[tuple[CanonicalOccurrenceGold, ...], GoldMigrationAudit]:
    """Rewrite the adjudicated occurrence gold into canonical v1.2 form."""
    records: list[CanonicalOccurrenceGold] = []
    changes: dict[str, dict[tuple[str, str], int]] = {}
    inconsistencies: list[str] = []
    checks_run = 0
    gaps_imported = 0
    modules_derived = 0

    for row in rows:
        case_number = int(str(row.get("Case_Number") or "0").strip() or 0)
        reviewers = (first_passes or {}).get(case_number, ())
        payload: dict[str, Any] = {}
        checks: list[ProvenanceCheck] = []

        for canonical, label_column, basis_column, provenance_column in _AXES:
            axis = ClassificationAxis(canonical)
            basis = ClassificationDecisionBasis(str(row[basis_column]).strip())
            label = _label_for(row.get(label_column), basis)
            provenance = _provenance(row.get(provenance_column))
            rationale = _clean(row.get(f"{label_column.split('_')[0]}_Rationale"))

            ambiguous: tuple[str, ...] = ()
            if basis is ClassificationDecisionBasis.AMBIGUOUS_BETWEEN:
                for reviewer in reviewers:
                    ambiguous += _split(reviewer.get(_REVIEWER_AMBIGUOUS[canonical]))
                ambiguous = tuple(dict.fromkeys(ambiguous))

            gap = None
            if basis is ClassificationDecisionBasis.VOCABULARY_GAP:
                gap = _gap_declaration(
                    axis, rationale=rationale, provenance=provenance, reviewers=reviewers
                )
                gaps_imported += 1

            payload[canonical] = label
            payload[f"{canonical}_decision_basis"] = basis
            payload[f"{canonical}_provenance"] = provenance
            payload[f"{canonical}_rationale"] = rationale
            payload[f"{canonical}_ambiguous_between"] = ambiguous
            payload[f"{canonical}_vocabulary_gap"] = gap

            recorded_value = str(row.get(label_column) or "").strip()
            bucket = changes.setdefault(canonical, {})
            key = (recorded_value or "<blank>", "null" if label is None else label)
            bucket[key] = bucket.get(key, 0) + 1

            check = _check_provenance(canonical, provenance, reviewers)
            if check is not None:
                checks.append(check)
                checks_run += 1
                if not check.consistent:
                    inconsistencies.append(f"case {case_number} / {canonical}: {check.note}")

        secondary, secondary_basis = _secondary_domain(row.get("Domain_Secondary"))
        bucket = changes.setdefault("standards_domain_secondary", {})
        key = (
            str(row.get("Domain_Secondary") or "").strip() or "<blank>",
            "null" if secondary is None else secondary,
        )
        bucket[key] = bucket.get(key, 0) + 1

        reference_item_id = _clean(row.get("Reference_Item_ID"))
        module = _module_for(reference_item_id, model)
        modules_derived += module is not None

        records.append(
            CanonicalOccurrenceGold(
                case_number=case_number,
                lineage_id=_clean(row.get("Lineage_ID")),
                platform=_clean(row.get("Platform")),
                strata=_clean(row.get("Strata")),
                field_name=str(row.get("Field_Name") or ""),
                question_label=_clean(row.get("Question_Label")),
                form_name=_clean(row.get("Form_Name")),
                section_path=_clean(row.get("Section_Path")),
                standards_domain_secondary=secondary,
                standards_domain_secondary_basis=secondary_basis,
                standards_domain_secondary_provenance=_provenance(
                    row.get("Domain_Secondary_Provenance")
                ),
                reference_decision=_clean(row.get("Reference_Decision")),
                reference_item_id=reference_item_id,
                reference_provenance=_provenance(row.get("Reference_Provenance")),
                reference_rationale=_clean(row.get("Reference_Rationale")),
                ovg_module=module,
                reviewer_ids=tuple(r.reviewer_id for r in reviewers if r.reviewer_id),
                provenance_checks=tuple(checks),
                **payload,
            )
        )

    summaries = tuple(_summarise_axis(axis, records) for axis in ClassificationAxis)

    treatments = [
        FieldTreatment(
            source_field=source,
            canonical_field=canonical,
            rule=_OCCURRENCE_RULES.get(source, "Renamed. Value carried verbatim."),
            rows_affected=len(rows),
            value_changes=tuple(
                (old, new, count)
                for (old, new), count in sorted(
                    changes.get(canonical, {}).items(), key=lambda item: (-item[1], item[0])
                )
            )[:12],
        )
        for source, canonical in OCCURRENCE_FIELD_MAP.items()
    ]
    treatments.append(
        FieldTreatment(
            source_field="(none)",
            canonical_field="ovg_module",
            rule=(
                "Derived from the selected governed reference item only, through the same facet "
                "reader every other v1.2 consumer uses. Never parsed from the item id and never "
                "inferred from the standards domain."
            ),
            rows_affected=modules_derived,
        )
    )

    audit = GoldMigrationAudit(
        artefact="development occurrence gold",
        source_path=source_path,
        source_sha256=source_sha256,
        source_rows=len(rows),
        canonical_rows=len(records),
        excluded_example_rows=excluded_example_rows,
        treatments=tuple(treatments),
        provenance_checks_run=checks_run,
        provenance_inconsistencies=tuple(inconsistencies),
        axis_summaries=summaries,
        notes=(
            "No recorded value was altered. Every governed label is written verbatim; every "
            "`unknown` becomes label=null beside the decision basis the human already recorded.",
            f"{gaps_imported} human vocabulary_gap findings across all axes were imported as "
            "auditable VocabularyGapDeclaration(origin=human_reviewer) records, carrying the "
            "reviewers, their evidence source and their rationale (DL-093).",
            "Provenance was checked against the two first passes, never corrected from them: "
            "the adjudicated record is the judgement. Agreement means the complete judgement "
            "matched -- label, decision basis and ambiguity set -- not merely the displayed "
            "value (DL-095).",
        ),
    )
    return tuple(records), audit


def _summarise_axis(
    axis: ClassificationAxis, records: list[CanonicalOccurrenceGold]
) -> AxisSummary:
    """Count one axis on its own.

    Reported per axis rather than as one total because the axes behaved completely differently
    here, and a single "46 nulls" figure invites the reader to assume they were spread evenly.
    """
    counts: dict[str, int] = {}
    assigned = 0
    nulls = 0
    gaps = 0
    for record in records:
        basis: ClassificationDecisionBasis = getattr(record, f"{axis.value}_decision_basis")
        counts[basis.value] = counts.get(basis.value, 0) + 1
        if getattr(record, axis.value) is None:
            nulls += 1
        else:
            assigned += 1
        if getattr(record, f"{axis.value}_vocabulary_gap") is not None:
            gaps += 1
    return AxisSummary(
        axis=axis.value,
        assigned=assigned,
        null_label=nulls,
        by_decision_basis=tuple(sorted(counts.items(), key=lambda item: (-item[1], item[0]))),
        vocabulary_gap_declarations=gaps,
    )


_OCCURRENCE_RULES: dict[str, str] = {
    "Role": (
        "Renamed to procedural_role. A governed label is carried verbatim; `unknown` becomes "
        "label=null, with the recorded decision basis carrying the reason unchanged."
    ),
    "Role_Basis": "Renamed to procedural_role_decision_basis. Value carried verbatim.",
    "Role_Provenance": (
        "Renamed to procedural_role_provenance: agreement -> reviewer_agreement, adjudicated -> "
        "adjudication. Checked against the two first passes and never corrected from them."
    ),
    "Domain_Primary": "Renamed to standards_domain. Same treatment as the other axes.",
    "Domain_Basis": "Renamed to standards_domain_decision_basis. Value carried verbatim.",
    "Domain_Secondary": (
        "Renamed to standards_domain_secondary. The literal `none` is an explicit absence and "
        "becomes null with basis `none`; a governed value becomes that value with basis "
        "`assigned`."
    ),
    "Intent": "Renamed to semantic_intent. Same treatment as the other axes.",
    "Intent_Basis": "Renamed to semantic_intent_decision_basis. Value carried verbatim.",
    "Reference_Decision": "Renamed to reference_decision. Value carried verbatim.",
    "Reference_Item_ID": (
        "Renamed to reference_item_id. Value carried verbatim; it is the only input to ovg_module."
    ),
}


def _assessment_for(
    row: dict[str, Any], *, state_policy_version: str, d4q_trigger_state: str
) -> PairAssessment:
    """Build a PairAssessment from adjudicated states, so the frozen deriver can run on it."""
    assessments = []
    for dimension, column in _DIMENSION_COLUMNS.items():
        state = _clean(row.get(column))
        if state is None:
            continue
        if dimension is DimensionId.D4Q and _clean(row.get("D4_State")) != d4q_trigger_state:
            continue
        assessments.append(
            DimensionAssessment(
                dimension=dimension,
                state=state,
                evidence_source=EvidenceSource.JUDGEMENT,
                method=AssessmentMethod.HUMAN,
                correspondence_determining=dimension is not DimensionId.D7,
            )
        )

    occurrence_id = str(row.get("Source_Field_Name") or row.get("Case_Number") or "pair")
    target = str(row.get("Reference_ID") or "")
    return PairAssessment(
        occurrence_id=occurrence_id,
        target_standard_id=target,
        candidate_rank=1,
        dimensions=DimensionAssessmentSet(
            occurrence_id=occurrence_id,
            target_standard_id=target,
            assessments=tuple(assessments),
            d4q_trigger_state=d4q_trigger_state,
        ),
        state_policy_version=state_policy_version,
    )


def migrate_semantic_gold(
    rows: list[dict[str, Any]],
    *,
    model: LoadedReferenceModel,
    source_path: str,
    source_sha256: str,
    state_policy_version: str,
    d4q_trigger_state: str = "incompatible",
    reviewer_ids: tuple[str, ...] = (),
    excluded_example_rows: int = 0,
) -> tuple[tuple[CanonicalSemanticGold, ...], GoldMigrationAudit]:
    """Rewrite the semantic gold, deriving each relation from its adjudicated states."""
    records: list[CanonicalSemanticGold] = []
    agreements = 0
    disagreements: list[str] = []

    for row in rows:
        assessment = _assessment_for(
            row, state_policy_version=state_policy_version, d4q_trigger_state=d4q_trigger_state
        )
        derivation = derive_for_pair(assessment, model=model)
        derived = derivation.correspondence.relation
        recorded = _clean(row.get("Derived_Relation"))

        # The instrument writes `abstain` where no relation was derived; v1.2 carries that as a
        # null relation beside an explicit decision outcome, so the two are compared on meaning.
        recorded_relation = None if (recorded or "").casefold() == "abstain" else recorded
        matches = (derived or None) == recorded_relation
        agreements += matches
        if not matches:
            disagreements.append(
                f"case {row.get('Case_Number')}: recorded {recorded or 'none'}, derived "
                f"{derived or 'none'} ({derivation.derivation_status.value})"
            )

        reference_item_id = str(row.get("Reference_ID") or "")
        records.append(
            CanonicalSemanticGold(
                case_number=int(str(row.get("Case_Number") or "0").strip() or 0),
                lineage_id=_clean(row.get("Lineage_ID")),
                platform=_clean(row.get("Platform")),
                pair_construction=_clean(row.get("Pair_Construction")),
                source_field_name=str(row.get("Source_Field_Name") or ""),
                source_label=_clean(row.get("Source_Label")),
                reference_item_id=reference_item_id,
                reference_label=_clean(row.get("Reference_Label")),
                ovg_module=_module_for(reference_item_id, model),
                d1_concept=str(row.get("D1_State") or ""),
                d1_provenance=_provenance(row.get("D1_Provenance")),
                d2_subject=str(row.get("D2_State") or ""),
                d2_provenance=_provenance(row.get("D2_Provenance")),
                d3_observation_mode=str(row.get("D3_State") or ""),
                d3_provenance=_provenance(row.get("D3_Provenance")),
                d4_value_domain=str(row.get("D4_State") or ""),
                d4_provenance=_provenance(row.get("D4_Provenance")),
                d4q_decisive_mismatch=_clean(row.get("D4q_State")),
                d4q_provenance=_provenance(row.get("D4q_Provenance")),
                d5_temporal=str(row.get("D5_State") or ""),
                d5_provenance=_provenance(row.get("D5_Provenance")),
                d6_applicability=str(row.get("D6_State") or ""),
                d6_provenance=_provenance(row.get("D6_Provenance")),
                d7_usage_context=_clean(row.get("D7_State")),
                d7_provenance=_provenance(row.get("D7_Provenance")),
                derived_relation=derived,
                derivation_status=derivation.derivation_status,
                derivation_decision_outcome=derivation.correspondence.decision_outcome.value,
                derivation_rule_version=derivation.derivation_rule_version,
                unresolved_dimensions=derivation.unresolved_dimensions,
                recorded_relation=recorded,
                recorded_rule_version=_clean(row.get("Relation_Rule_Version")),
                derivation_matches_recorded=matches,
                adjudicated_dimensions=_split(_clean(row.get("Adjudicated_Dimensions"))),
                reviewer_ids=reviewer_ids,
            )
        )

    treatments = [
        FieldTreatment(
            source_field=source,
            canonical_field=canonical,
            rule=(
                "Adjudicated state carried verbatim; an input to derivation, never an output."
                if canonical.startswith("d")
                else "Renamed. Value carried verbatim."
            ),
            rows_affected=len(rows),
        )
        for source, canonical in SEMANTIC_FIELD_MAP.items()
        if source != "Derived_Relation"
    ]
    treatments.append(
        FieldTreatment(
            source_field="Derived_Relation",
            canonical_field="derived_relation",
            rule=(
                "NOT copied. Re-derived from the adjudicated D1-D6 and D4q states through the "
                "frozen workbook predicates; the recorded value is retained beside it as "
                "recorded_relation and compared. `abstain` is carried as a null relation with an "
                "explicit decision outcome."
            ),
            rows_affected=len(rows),
        )
    )
    treatments.append(
        FieldTreatment(
            source_field="(none)",
            canonical_field="ovg_module",
            rule="Read from the paired governed reference item.",
            rows_affected=sum(1 for record in records if record.ovg_module),
        )
    )

    notes = [
        f"Re-derivation reproduced the recorded relation on {agreements}/{len(rows)} pairs.",
        "No relation was hand-labelled. Where derivation and the recorded relation differ, both "
        "are kept and the disagreement is reported rather than resolved.",
    ]
    notes += [f"disagreement -- {line}" for line in disagreements[:20]]

    audit = GoldMigrationAudit(
        artefact="development semantic gold",
        source_path=source_path,
        source_sha256=source_sha256,
        source_rows=len(rows),
        canonical_rows=len(records),
        excluded_example_rows=excluded_example_rows,
        treatments=tuple(treatments),
        notes=tuple(notes),
    )
    return tuple(records), audit
