"""The explicit legacy-name migration layer (schema v1.2 §0.3, §8.8, §8.10).

Historical artefacts written under the pre-v1.2 names — `role`, `domain`, `domain_secondary`,
`intent` — remain readable, but **only through here**. Nothing else in the experiment accepts a
legacy key, so a legacy artefact cannot enter a v1.2 run by being quietly tolerated somewhere.

Two rules make that guarantee real:

**Every migration records that it happened.** A caller receives a `MigrationRecord` alongside
the canonical payload, so a run built from historical material says so in its provenance rather
than looking native.

**A mixed payload is refused, not reconciled.** A record carrying both `role` and
`procedural_role` is a file somebody has half-migrated, and guessing which key is authoritative
would silently pick a winner. Refusing is the only answer that cannot be wrong.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.experiments.context_first_v1.classification import (
    VocabularyGapDeclaration,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import (
    CANONICAL_CLASSIFICATION_KEYS,
    FORBIDDEN_LABELS,
    ClassificationAxis,
    ClassificationDecisionBasis,
    SecondaryDomainDecisionBasis,
    VocabularyGapOrigin,
)

__all__ = [
    "LEGACY_AXIS_KEYS",
    "LEGACY_TO_CANONICAL",
    "REVIEWER_BASIS_COLUMNS",
    "REVIEWER_LABEL_COLUMNS",
    "ImportedReviewerAxis",
    "MigrationRecord",
    "MixedTerminologyError",
    "ReviewerImportError",
    "import_reviewer_record",
    "migrate_classification_payload",
    "read_legacy_axis_labels",
]

#: The whole of the rename, in one place. Schema §0.3.
LEGACY_TO_CANONICAL: dict[str, str] = {
    "role": "procedural_role",
    "domain": "standards_domain",
    "domain_secondary": "standards_domain_secondary",
    "intent": "semantic_intent",
    "module_code": "ovg_module",
    "module": "ovg_module",
    # Reviewer-facing export headers.
    "Domain_Primary": "Standards_Domain_Primary",
    "Domain_Secondary": "Standards_Domain_Secondary",
    # The completed reviewer instrument's decision-basis headers (DL-093).
    "Role_Decision_Basis": "Procedural_Role_Decision_Basis",
    "Domain_Decision_Basis": "Standards_Domain_Decision_Basis",
    "Intent_Decision_Basis": "Semantic_Intent_Decision_Basis",
}

LEGACY_AXIS_KEYS = frozenset({"role", "domain", "domain_secondary", "intent"})


class MixedTerminologyError(ValueError):
    """A payload carrying both a legacy key and its canonical replacement."""


class MigrationRecord(Contract):
    """What a legacy read had to change, kept so a migrated run does not look native."""

    migrated: bool = False
    renamed_keys: tuple[tuple[str, str], ...] = Field(
        default=(), description="(legacy key, canonical key) pairs actually applied."
    )
    dropped_labels: tuple[tuple[str, str], ...] = Field(
        default=(),
        description=(
            "(canonical key, value) pairs whose value is not a governed label -- `unknown` and "
            "friends. The label is dropped and a decision basis substituted; the original value "
            "is retained here so nothing is lost silently."
        ),
    )
    source_schema: str = "pre-1.2"
    target_schema: str = "1.2"

    @property
    def is_native_v1_2(self) -> bool:
        return not self.migrated


def _canonical_for(key: str) -> str | None:
    return LEGACY_TO_CANONICAL.get(key)


def migrate_classification_payload(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any], MigrationRecord]:
    """Return a canonical v1.2 payload and a record of what changed.

    A payload already in canonical form passes through with `migrated=False`, so the same reader
    handles both and a caller never has to guess which it has.

    A value that is not a governed label — `unknown`, `needs_review`, an empty string — is
    **dropped to `None`** and paired with a `decision_basis` of `insufficient_evidence`, because
    schema §0.2 removes `unknown` from the vocabularies and a historical `unknown` is exactly the
    state that basis exists to carry. The original value is preserved in the record.
    """
    renamed: list[tuple[str, str]] = []
    dropped: list[tuple[str, str]] = []

    # Refuse a half-migrated record before touching anything.
    for legacy_key, replacement in LEGACY_TO_CANONICAL.items():
        if legacy_key in payload and replacement in payload:
            raise MixedTerminologyError(
                f"payload carries both the legacy key {legacy_key!r} and its canonical "
                f"replacement {replacement!r}. A half-migrated record cannot be read without "
                "guessing which is authoritative, so it is refused rather than reconciled "
                "(schema §8.10)."
            )

    out: dict[str, Any] = {}
    for key, value in payload.items():
        canonical: str | None = _canonical_for(key)
        target: str = canonical if canonical is not None else key
        if canonical is not None:
            renamed.append((key, canonical))
        out[target] = value

    for axis_key in ("procedural_role", "standards_domain", "semantic_intent"):
        value = out.get(axis_key)
        if isinstance(value, str) and value.strip().casefold() in FORBIDDEN_LABELS:
            dropped.append((axis_key, value))
            out[axis_key] = None
            out.setdefault(
                f"{axis_key}_basis", ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE.value
            )
        elif value is None:
            out.setdefault(
                f"{axis_key}_basis", ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE.value
            )
        elif isinstance(value, str):
            out.setdefault(f"{axis_key}_basis", ClassificationDecisionBasis.ASSIGNED.value)

    if "standards_domain_secondary" in out:
        secondary = out["standards_domain_secondary"]
        if isinstance(secondary, str) and secondary.strip().casefold() in FORBIDDEN_LABELS:
            dropped.append(("standards_domain_secondary", secondary))
            out["standards_domain_secondary"] = None
            # A historical blank or `none` in this column is the one case where the source
            # really did assert absence, so `none` is the honest basis here.
            out.setdefault(
                "standards_domain_secondary_basis", SecondaryDomainDecisionBasis.NONE.value
            )
        elif secondary is None:
            out.setdefault(
                "standards_domain_secondary_basis",
                SecondaryDomainDecisionBasis.INSUFFICIENT_EVIDENCE.value,
            )
        else:
            out.setdefault(
                "standards_domain_secondary_basis", SecondaryDomainDecisionBasis.ASSIGNED.value
            )

    return out, MigrationRecord(
        migrated=bool(renamed) or bool(dropped),
        renamed_keys=tuple(renamed),
        dropped_labels=tuple(dropped),
    )


def read_legacy_axis_labels(
    row: Mapping[str, Any],
) -> tuple[dict[str, str | None], MigrationRecord]:
    """Read the three axis labels from a historical row, canonically named.

    Used by the labelled-data audit, which reads CSVs written long before v1.2. Values that are
    not governed labels come back as `None`; the record says which they were.
    """
    subset = {
        key: row[key] for key in ("role", "domain", "domain_secondary", "intent") if key in row
    }
    subset.update(
        {
            key: row[key]
            for key in ("procedural_role", "standards_domain", "semantic_intent")
            if key in row
        }
    )
    migrated, record = migrate_classification_payload(subset)
    labels = {
        key: migrated.get(key) for key in ("procedural_role", "standards_domain", "semantic_intent")
    }
    return labels, record


def contains_legacy_keys(payload: Mapping[str, Any]) -> bool:
    """Whether a payload carries any pre-v1.2 classification key."""
    return bool(set(payload) & set(LEGACY_TO_CANONICAL))


def contains_only_canonical_keys(payload: Mapping[str, Any]) -> bool:
    """Whether every classification-ish key in a payload is canonical v1.2.

    Checks the classification vocabulary only; a payload may carry any number of unrelated
    keys, which is why this asks about the intersection rather than about equality.
    """
    if contains_legacy_keys(payload):
        return False
    return bool(set(payload) & CANONICAL_CLASSIFICATION_KEYS) or not set(payload)


# ======================================================================================
# The completed human reviewer instrument (DL-093)
# ======================================================================================

#: The decision-basis columns the completed reviewer instrument actually carries. They use the
#: pre-v1.2 axis names, which is why reading them belongs here and nowhere else.
REVIEWER_BASIS_COLUMNS: dict[str, str] = {
    "Role_Decision_Basis": "procedural_role",
    "Domain_Decision_Basis": "standards_domain",
    "Intent_Decision_Basis": "semantic_intent",
}

#: Where each axis's label is recorded, in the same instrument.
REVIEWER_LABEL_COLUMNS: dict[str, str] = {
    "Role": "procedural_role",
    "Domain_Primary": "standards_domain",
    "Intent": "semantic_intent",
}

_AXIS_FOR_CANONICAL = {axis.value: axis for axis in ClassificationAxis}

#: Per-axis evidence and rationale, then the shared fallbacks. Ordered: the first header
#: present wins, so a per-axis column always beats a row-level one.
_EVIDENCE_COLUMNS: dict[str, tuple[str, ...]] = {
    "procedural_role": ("Role_Evidence_Source", "Evidence_Source", "reviewer_evidence_used"),
    "standards_domain": ("Domain_Evidence_Source", "Evidence_Source", "reviewer_evidence_used"),
    "semantic_intent": ("Intent_Evidence_Source", "Evidence_Source", "reviewer_evidence_used"),
}
_RATIONALE_COLUMNS: dict[str, tuple[str, ...]] = {
    "procedural_role": ("Role_Rationale", "Rationale", "reviewer_rationale"),
    "standards_domain": ("Domain_Rationale", "Rationale", "reviewer_rationale"),
    "semantic_intent": ("Intent_Rationale", "Rationale", "reviewer_rationale"),
}
_REJECTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "procedural_role": ("Role_Rejected_Values", "Role_Considered_Values"),
    "standards_domain": ("Domain_Rejected_Values", "Domain_Considered_Values"),
    "semantic_intent": ("Intent_Rejected_Values", "Intent_Considered_Values"),
}
_REVIEWER_ID_COLUMNS = ("Reviewer_ID", "Reviewer", "reviewer_id", "Adjudicator", "Adjudicator_ID")


class ReviewerImportError(ValueError):
    """A completed reviewer record cannot be imported without guessing what it meant."""


class ImportedReviewerAxis(Contract):
    """One axis of one human record, in canonical v1.2 form."""

    axis: ClassificationAxis
    label: str | None = None
    decision_basis: ClassificationDecisionBasis
    vocabulary_gap: VocabularyGapDeclaration | None = None


def _first_present(row: Mapping[str, Any], headers: Sequence[str]) -> tuple[str | None, str]:
    for header in headers:
        value = row.get(header)
        if value is not None and str(value).strip():
            return str(value).strip(), header
    return None, ""


def _split_values(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    parts = re.split(r"[;,|]", raw)
    return tuple(part.strip() for part in parts if part.strip())


def import_reviewer_record(
    row: Mapping[str, Any],
) -> tuple[tuple[ImportedReviewerAxis, ...], MigrationRecord]:
    """Read a completed human first-pass or adjudicated record into canonical v1.2 form.

    The instrument records a `*_Decision_Basis` per axis and permits `vocabulary_gap` there. A
    reviewer writing it has done the thing the basis actually means: they read the represented
    evidence, identified the concept, consulted the governed vocabulary and found nothing
    adequate. That is the evidence no automated method can produce (DL-091), so this is the path
    by which a real gap enters the experiment.

    A gap is imported as `label=None` plus a `VocabularyGapDeclaration(origin=human_reviewer)`
    carrying the reviewer, their evidence source and their rationale. `nearest_rejected_values`
    is populated where the instrument records it and left empty where it does not: a human need
    not nominate runners-up to establish that nothing fits (DL-093).

    The completed workbooks are read, never written. Where a record is incomplete this raises
    rather than filling anything in, because the missing piece is the reviewer's to supply.
    """
    axes: list[ImportedReviewerAxis] = []
    renamed: list[tuple[str, str]] = []
    dropped: list[tuple[str, str]] = []

    reviewer, _ = _first_present(row, _REVIEWER_ID_COLUMNS)
    case = str(row.get("case_id") or row.get("Case_ID") or "<unidentified case>")

    for basis_column, canonical in REVIEWER_BASIS_COLUMNS.items():
        if basis_column not in row:
            continue
        renamed.append((basis_column, f"{canonical}_basis"))
        axis = _AXIS_FOR_CANONICAL[canonical]

        raw_basis = str(row.get(basis_column) or "").strip().casefold()
        label_column = next(
            (header for header, name in REVIEWER_LABEL_COLUMNS.items() if name == canonical), ""
        )
        if label_column in row:
            renamed.append((label_column, canonical))
        raw_label = str(row.get(label_column) or "").strip()
        label: str | None = raw_label or None
        if label is not None and label.casefold() in FORBIDDEN_LABELS:
            dropped.append((canonical, label))
            label = None

        if raw_basis == ClassificationDecisionBasis.VOCABULARY_GAP.value:
            if label is not None:
                # The reviewer said no governed value is adequate and then named one. Only they
                # can say which they meant.
                raise ReviewerImportError(
                    f"{case}: {basis_column} is 'vocabulary_gap' but {label_column} carries the "
                    f"label {label!r}. A gap asserts that no governed value is adequate, so the "
                    "record contradicts itself and is not importable without guessing."
                )
            evidence, evidence_column = _first_present(row, _EVIDENCE_COLUMNS[canonical])
            rationale, _ = _first_present(row, _RATIONALE_COLUMNS[canonical])
            if not reviewer:
                raise ReviewerImportError(
                    f"{case}: a vocabulary gap on {canonical} has no reviewer identifier. "
                    f"Expected one of {list(_REVIEWER_ID_COLUMNS)}; a gap nobody signed is not "
                    "auditable."
                )
            if not evidence:
                raise ReviewerImportError(
                    f"{case}: a vocabulary gap on {canonical} records no evidence source. "
                    f"Expected one of {list(_EVIDENCE_COLUMNS[canonical])}; without it the "
                    "finding is insufficient_evidence, which is a different claim."
                )
            if not rationale:
                raise ReviewerImportError(
                    f"{case}: a vocabulary gap on {canonical} records no rationale. Expected one "
                    f"of {list(_RATIONALE_COLUMNS[canonical])}; the rationale is the finding."
                )
            rejected_raw, _ = _first_present(row, _REJECTED_COLUMNS[canonical])
            axes.append(
                ImportedReviewerAxis(
                    axis=axis,
                    label=None,
                    decision_basis=ClassificationDecisionBasis.VOCABULARY_GAP,
                    vocabulary_gap=VocabularyGapDeclaration(
                        axis=axis,
                        origin=VocabularyGapOrigin.HUMAN_REVIEWER,
                        declared_by=reviewer,
                        evidence_fields=_split_values(evidence) or (evidence_column,),
                        nearest_rejected_values=_split_values(rejected_raw),
                        rationale=rationale,
                    ),
                )
            )
            continue

        if raw_basis in _NON_GAP_BASES:
            basis = ClassificationDecisionBasis(raw_basis)
        elif label is not None:
            basis = ClassificationDecisionBasis.ASSIGNED
        else:
            basis = ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE
        if basis is ClassificationDecisionBasis.ASSIGNED and label is None:
            basis = ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE
        if basis is not ClassificationDecisionBasis.ASSIGNED:
            label = None
        axes.append(ImportedReviewerAxis(axis=axis, label=label, decision_basis=basis))

    if not axes:
        raise ReviewerImportError(
            f"{case}: no decision-basis column found. Expected any of "
            f"{list(REVIEWER_BASIS_COLUMNS)}."
        )

    return tuple(axes), MigrationRecord(
        migrated=True,
        renamed_keys=tuple(renamed),
        dropped_labels=tuple(dropped),
        source_schema="reviewer-instrument",
    )


_NON_GAP_BASES = frozenset(
    {
        ClassificationDecisionBasis.ASSIGNED.value,
        ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE.value,
        ClassificationDecisionBasis.AMBIGUOUS_BETWEEN.value,
    }
)
