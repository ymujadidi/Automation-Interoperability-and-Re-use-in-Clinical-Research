"""A focused audit of D4 disagreements, without touching D4.

Stage 17 surfaced that D4q's development disagreements were inherited: on almost every
labelled pair the reference says D4q is `not_applicable`, meaning the adjudicator found D4
**not** incompatible where the pipeline did. This module assembles those cases so the cause can
be named per case rather than guessed at in aggregate.

**It changes nothing.** D4 is read, not modified. The output is a record, and each case carries
whether a *generic* comparator defect can be demonstrated from represented evidence alone —
because a change justified only by "it would make the gold agree" is a change fitted to 52
pairs.

The causes are the ones the stage enumerates, and each is decided from a represented fact:

============================  ==================================================
Cause                         Decided by
============================  ==================================================
``datatype``                  D4 rejected on datatype family (rule D4-R01)
``units``                     D4 rejected on unit dimension (rule D4-R02)
``value_set_relation``        D4 rejected on the enumerated set relation (D4-R03)
``constraints``               D4 concluded from a numeric range rather than a set
``transformation_availability``  both sides agree the domains differ, and the
                              disagreement is over whether a governed rule bridges it
``gold_interpretation``       the pipeline resolved and the reference took a
                              different view of the same represented facts
``unknown``                   none of the above applies
============================  ==================================================
"""

from __future__ import annotations

from collections import Counter
from enum import StrEnum

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.enums import DimensionId
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.normalisation.service import NormalisationResult, NormalisedOccurrence
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import StandardItem
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, PairAssessment

__all__ = [
    "D4AuditCase",
    "D4AuditReport",
    "D4DisagreementCause",
    "audit_d4_disagreements",
]

_INCOMPATIBLE = "incompatible"


class D4DisagreementCause(StrEnum):
    """Where a D4 disagreement comes from."""

    DATATYPE = "datatype"
    VALUE_SET_RELATION = "value_set_relation"
    UNITS = "units"
    CONSTRAINTS = "constraints"
    TRANSFORMATION_AVAILABILITY = "transformation_availability"
    GOLD_INTERPRETATION = "gold_interpretation"
    UNKNOWN = "unknown"


class D4AuditCase(Contract):
    """One pair where the pipeline and the reference differ on whether D4 is incompatible."""

    case_id: str = Field(min_length=1)
    occurrence_id: str = Field(min_length=1)
    standard_id: str = Field(min_length=1)
    source_field: str | None = None
    source_label: str | None = None
    reference_label: str | None = None

    pipeline_d4: str = Field(min_length=1)
    gold_d4: str | None = None
    gold_d4q: str | None = None
    pipeline_says_incompatible: bool = False
    gold_says_incompatible: bool = False

    #: The shape D4 recorded, where it concluded incompatible.
    mismatch_shape: str | None = None
    d4_rule_id: str | None = None
    source_labels: int = 0
    reference_labels: int = 0
    shared_labels: int = 0
    source_datatype: str | None = None
    reference_datatype: str | None = None

    cause: D4DisagreementCause = D4DisagreementCause.UNKNOWN
    cause_reason: str = Field(min_length=1)
    #: True only where a defect in the *generic* comparator can be shown from represented
    #: evidence, without appealing to the answer the reference gives.
    generic_defect_demonstrable: bool = False
    recommendation: str = Field(min_length=1)


class D4AuditReport(Contract):
    """Every disagreement, with the counts a reader needs before the detail."""

    labelled_d4q_pairs: int = 0
    pairs_in_this_run: int = 0
    agreements: int = 0
    cases: tuple[D4AuditCase, ...] = ()

    @property
    def by_cause(self) -> dict[str, int]:
        return dict(Counter(case.cause.value for case in self.cases))

    @property
    def defects_demonstrable(self) -> int:
        return sum(1 for case in self.cases if case.generic_defect_demonstrable)


def _state(pair: PairAssessment, dimension: DimensionId) -> str | None:
    entry = pair.dimensions.by_dimension(dimension)
    return entry.state if entry is not None else None


def _rule_id(pair: PairAssessment, dimension: DimensionId) -> str | None:
    entry = pair.dimensions.by_dimension(dimension)
    return entry.rule_id if entry is not None else None


def _mismatch_shape(pair: PairAssessment) -> str | None:
    """Which kind of incompatibility D4 recorded, where it recorded one.

    Read from the assessment's own reason because :class:`ValueDomainFinding` is a comparator
    detail and is not persisted. The four phrases are D4's own, fixed strings from its source,
    so this is a lookup rather than a natural-language parse — and where none matches, the
    shape is reported as unknown instead of guessed.
    """
    entry = pair.dimensions.by_dimension(DimensionId.D4)
    reason = (entry.concise_reason or "") if entry is not None else ""
    for phrase, shape in (
        ("different quantities", "unit_dimension"),
        ("not compatible with reference datatype", "datatype_family"),
        # Stage 19 wording. The two value-set phrases now describe *spelling*, and after the
        # correction they no longer accompany an `incompatible` conclusion at all -- they are
        # kept so an audit of a pre-Stage-19 run still reads correctly.
        ("share no spelling", "value_set_disjoint"),
        ("share no label", "value_set_disjoint"),
        ("have no counterpart", "value_set_partial_overlap"),
        ("overlap but neither contains", "value_set_partial_overlap"),
        ("declares no safe transform", "value_set_governed_disjointness"),
    ):
        if phrase in reason:
            return shape
    return None


def _classify(
    *,
    pipeline_incompatible: bool,
    mismatch_shape: str | None,
    shared: int,
    source_labels: int,
) -> tuple[D4DisagreementCause, str, bool, str]:
    """Cause, reason, whether a generic defect is demonstrable, and the recommendation."""
    if not pipeline_incompatible:
        return (
            D4DisagreementCause.GOLD_INTERPRETATION,
            "the pipeline did not find the value domains incompatible and the reference did; "
            "the two read the same represented facts differently",
            False,
            "no change: the pipeline is the more permissive of the two here, and a comparator "
            "that becomes stricter to match 52 development pairs is a comparator fitted to "
            "them",
        )

    if mismatch_shape == "unit_dimension":
        return (
            D4DisagreementCause.UNITS,
            "D4 found the two sides measure different physical quantities",
            False,
            "no change: incommensurable units are incompatible on any reading",
        )

    if mismatch_shape == "datatype_family":
        return (
            D4DisagreementCause.DATATYPE,
            "D4 rejected the pair on datatype family before reaching the value domain",
            False,
            "no change demonstrable from represented evidence alone; whether a text field can "
            "carry a coded item's value is a transformation question, and D4q already reports "
            "it as unresolved rather than decisive",
        )

    if mismatch_shape in {"value_set_disjoint", "value_set_partial_overlap"}:
        semantic = shared == 0 and source_labels > 0
        return (
            D4DisagreementCause.VALUE_SET_RELATION,
            (
                "D4 compared the enumerated sets by **label string** and found "
                + ("no shared label" if semantic else f"{shared} shared label(s)")
                + "; the reference read the same two sets as related, which is a judgement "
                "about what the labels *mean*"
            ),
            semantic,
            (
                "a generic defect is demonstrable: D4's set relation is computed on label "
                "strings, and the workbook's own mapping rule (TR-002) maps by label "
                "**meaning**. Two sets sharing no spelling are not thereby disjoint in "
                "extension. The defensible generic change is for D4 to distinguish "
                "'the sets differ in spelling' from 'the sets differ in extension', and to "
                "leave the second unestablished where only the first is represented. "
                "**Recommended for a separate stage, not applied here.**"
                if semantic
                else "no change demonstrable: a partial overlap computed on labels that do "
                "share spellings is a real set relation, not an artefact of string comparison"
            ),
        )

    return (
        D4DisagreementCause.UNKNOWN,
        "D4 concluded incompatible without recording a mismatch shape this audit recognises",
        False,
        "no change: the cause is not established from represented evidence",
    )


class _DomainFacts(Contract):
    """The represented value-domain facts for one pair, recomputed for the audit.

    Recomputed from the normalised occurrence and the workbook rather than parsed back out of
    D4's prose. An audit that reads a comparator's own explanation is auditing the explanation.
    """

    source_labels: int = 0
    reference_labels: int = 0
    shared_labels: int = 0
    source_datatype: str | None = None
    reference_datatype: str | None = None


def _domain_facts(
    occurrence: NormalisedOccurrence | None, item: StandardItem, model: LoadedReferenceModel
) -> _DomainFacts:
    if occurrence is None:
        return _DomainFacts()
    source_labels: set[str] = set()
    domain = occurrence.response_domain
    if domain is not None:
        source_labels = {label for label in domain.labels if label}

    reference_labels: set[str] = set()
    for value_set in model.value_sets:
        if value_set.value_set_id == item.value_set and value_set.is_enumerated:
            reference_labels = {
                " ".join(member.split()).casefold() for member in value_set.values if member.strip()
            }
            break

    return _DomainFacts(
        source_labels=len(source_labels),
        reference_labels=len(reference_labels),
        shared_labels=len(source_labels & reference_labels),
        source_datatype=occurrence.datatype.datatype.value,
        reference_datatype=(item.datatype or "").strip().casefold() or None,
    )


def audit_d4_disagreements(
    comparison: ComparisonRun,
    gold: GoldDataset,
    *,
    model: LoadedReferenceModel,
    normalised: NormalisationResult | None = None,
    split: Split | None = None,
    source_labels_by_occurrence: dict[str, str] | None = None,
) -> D4AuditReport:
    """Every labelled pair where the pipeline and the reference differ on D4 incompatibility.

    Scoped to pairs the reference labelled for **D4q**, because those are the pairs where the
    D4 verdict actually changed what happened next.
    """
    d4q_labels = {
        label.case_id: label.value
        for label in gold.for_axis(LabelledAxis.DIMENSION, split)
        if label.dimension_id == DimensionId.D4Q.value
        and label.provenance.independent_of_pipeline_output
    }
    d4_labels = {
        label.case_id: label.value
        for label in gold.for_axis(LabelledAxis.DIMENSION, split)
        if label.dimension_id == DimensionId.D4.value
        and label.provenance.independent_of_pipeline_output
    }
    pairs = {f"{p.occurrence_id}|{p.target_standard_id}": p for p in comparison.assessments}
    normalised_by_id = (
        {o.occurrence_id: o for o in normalised.occurrences} if normalised is not None else {}
    )
    texts = source_labels_by_occurrence or {}

    cases: list[D4AuditCase] = []
    present = 0
    agreements = 0
    for case_id in sorted(d4q_labels):
        pair = pairs.get(case_id)
        if pair is None:
            continue
        present += 1
        pipeline_d4 = _state(pair, DimensionId.D4) or "unknown"
        gold_d4 = d4_labels.get(case_id)
        pipeline_incompatible = pipeline_d4 == _INCOMPATIBLE
        gold_incompatible = gold_d4 == _INCOMPATIBLE
        if pipeline_incompatible == gold_incompatible:
            agreements += 1
            continue

        item = model.item(pair.target_standard_id)
        facts = (
            _domain_facts(normalised_by_id.get(pair.occurrence_id), item, model)
            if item is not None
            else _DomainFacts()
        )
        shape = _mismatch_shape(pair)
        cause, cause_reason, demonstrable, recommendation = _classify(
            pipeline_incompatible=pipeline_incompatible,
            mismatch_shape=shape,
            shared=facts.shared_labels,
            source_labels=facts.source_labels,
        )
        cases.append(
            D4AuditCase(
                case_id=case_id,
                occurrence_id=pair.occurrence_id,
                standard_id=pair.target_standard_id,
                source_label=texts.get(pair.occurrence_id),
                reference_label=item.preferred_label if item is not None else None,
                pipeline_d4=pipeline_d4,
                gold_d4=gold_d4,
                gold_d4q=d4q_labels[case_id],
                pipeline_says_incompatible=pipeline_incompatible,
                gold_says_incompatible=gold_incompatible,
                mismatch_shape=shape,
                d4_rule_id=_rule_id(pair, DimensionId.D4),
                source_labels=facts.source_labels,
                reference_labels=facts.reference_labels,
                shared_labels=facts.shared_labels,
                source_datatype=facts.source_datatype,
                reference_datatype=facts.reference_datatype,
                cause=cause,
                cause_reason=cause_reason,
                generic_defect_demonstrable=demonstrable,
                recommendation=recommendation,
            )
        )

    return D4AuditReport(
        labelled_d4q_pairs=len(d4q_labels),
        pairs_in_this_run=present,
        agreements=agreements,
        cases=tuple(cases),
    )
