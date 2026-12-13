"""Per-dimension comparators.

Each dimension is assessed on its own evidence. Plan Stage 9 is explicit that a difference on
one dimension must not propagate to another, so no comparator reads another's verdict.

What is actually computable from the available evidence is uneven, and the honest result is
uneven too:

* **D4** is genuinely deterministic — datatype, value-set membership, units and numeric
  ranges are all structurally present on both sides.
* **D7** is computable from the classification axes and the reference item's own axes.
* **D1** is decided by the Stage 16 three-layer concept comparator: deterministic rules
  first, then an optional learned pair comparator, then an optional constrained generative
  fallback. Where no layer establishes a supported state it resolves to ``unknown`` with the
  missing information named. It produces a dimension state and never a relation.
* **D2, D3, D5** depend on source attributes the canonical model does not carry, because a
  CRF does not state its observation mode or temporal frame. D2 resolves where the source
  owner declared the form's subject (DL-054); D3 and D5 resolve to ``unknown`` with
  ``not_represented`` evidence.
* **D6** resolves where the reference item's applicability sentence reads as a generic
  scope (DL-049) and the source's gating evidence is conclusive; it stays ``unknown`` where
  the reference states a substantive condition.

That distribution is a true report of what CRF metadata and the workbook's own prose support,
not a gap in the comparators.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.contracts.classification import ClassificationResult
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    AssessmentMethod,
    DimensionId,
    EvidenceSource,
    VocabularyAxis,
)
from ovg_crf_mapper.normalisation.datatypes import CanonicalDatatype
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence
from ovg_crf_mapper.normalisation.units import UnitDimension, normalise_unit
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import StandardItem, ValueSet
from ovg_crf_mapper.semantic_comparison.d1_evidence import ConceptSourceView
from ovg_crf_mapper.semantic_comparison.d1_service import ConceptDecision, D1Resolver
from ovg_crf_mapper.semantic_comparison.d3_observation import (
    ObservationMode,
    ObservationSourceView,
    compare_modes,
    reference_mode,
    resolve_source_mode,
)
from ovg_crf_mapper.semantic_comparison.d4_value_domains import (
    build_governed_value_evidence,
    compare_value_sets,
)
from ovg_crf_mapper.semantic_comparison.d4q_decisive import (
    ValueDomainFinding,
    ValueDomainMismatch,
    decide_d4q,
)
from ovg_crf_mapper.semantic_comparison.d5_temporal import (
    D5_COMPARATOR_VERSION,
    TemporalExpression,
    TemporalKind,
    TemporalSourceView,
    compare_temporal,
    parse_reference_temporal,
    parse_source_temporal,
    temporal_evidence,
)
from ovg_crf_mapper.semantic_comparison.d6_constraints import (
    ConstraintForm,
    classify_constraint,
    compare_constraints,
    relation_to_conclusion,
)
from ovg_crf_mapper.semantic_comparison.judgement import ASSISTED_DIMENSIONS
from ovg_crf_mapper.semantic_comparison.judgement_assist import (
    build_request_for,
    conclusion_for_assisted_state,
)
from ovg_crf_mapper.semantic_comparison.judgement_router import (
    AssistanceOutcome,
    JudgementAssistant,
)
from ovg_crf_mapper.semantic_comparison.reference_applicability import (
    interpret_reference_applicability,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion, DimensionStatePolicy
from ovg_crf_mapper.semantic_comparison.subject_resolution import (
    SubjectScope,
    resolve_source_subject,
)

__all__ = ["COMPARATORS", "ComparatorOutcome", "ComparisonContext", "compare_dimension"]


#: Source applicability evidence that means "we looked and there is no gating condition",
#: as opposed to "no rule artefact was supplied". Only the former supports D6 `same`.
_APPLICABILITY_LOOKED_AND_FOUND_NONE = frozenset(
    {
        ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES,
        ApplicabilityEvidenceStatus.NOT_APPLICABLE,
    }
)


@dataclass(frozen=True)
class ComparisonContext:
    """Everything a comparator may look at for one source-candidate pair."""

    normalised: NormalisedOccurrence
    item: StandardItem
    model: LoadedReferenceModel
    classification: ClassificationResult | None = None
    #: The source owner's declaration about whose data the form records (DL-054). Never
    #: inferred; an undeclared package leaves D2 unresolved.
    subject_scope: SubjectScope = SubjectScope.UNKNOWN
    #: Source text D2 scans for another named entity. Kept as plain strings so the comparator
    #: needs neither the occurrence contract nor the source package.
    source_texts: tuple[str, ...] = ()
    #: The D1-only view of this occurrence's concept-bearing text (Stage 16). Separate from
    #: ``source_texts`` deliberately: D2 wants any text that might name another entity, D1
    #: wants labelled concept fields and must not see a value domain or a gating expression.
    concept_view: ConceptSourceView | None = None
    #: The three-layer D1 comparator. ``None`` means the deterministic layer alone, which is
    #: the deployment in force.
    concept_resolver: D1Resolver | None = None
    #: What D3 may look at: production evidence only (Stage 17). Separate from the concept and
    #: temporal views because each dimension gets its own evidence and no more.
    observation_view: ObservationSourceView | None = None
    #: What D5 may look at: temporal wording, section heading and repeat context.
    temporal_view: TemporalSourceView | None = None
    #: What D4 established about an incompatible value domain, for D4q. Set by the
    #: orchestrator between the two, because the workbook makes D4q conditional on D4; it
    #: carries the *shape* of the mismatch, never D4's verdict.
    value_domain: ValueDomainFinding | None = None
    #: Optional model assistance (Stage 18). Consulted only where a deterministic comparator
    #: returned `unknown`, from the single call site in :func:`compare_dimension`.
    assistant: JudgementAssistant | None = None
    #: The versioned conclusion/state mapping, needed to read an assisted answer back into a
    #: conclusion. A provider names a workbook state; the pipeline works in conclusions.
    state_policy: DimensionStatePolicy | None = None
    #: Recorded on every judgement request so a cached answer cannot outlive a change to an
    #: accepted scientific reading.
    scientific_policy_hash: str = ""

    @property
    def value_set(self) -> ValueSet | None:
        for candidate in self.model.value_sets:
            if candidate.value_set_id == self.item.value_set:
                return candidate
        return None


@dataclass(frozen=True)
class ComparatorOutcome:
    """One dimension's verdict, with what it rested on."""

    conclusion: Conclusion
    evidence_source: EvidenceSource
    method: AssessmentMethod
    reason: str
    evidence: tuple[EvidencePointer, ...] = ()
    missing_information: tuple[str, ...] = ()
    #: D1 only: the full account of which layer decided and on which rule. Carried here so
    #: the orchestrator can record it without re-running the comparator.
    concept: ConceptDecision | None = None
    #: Which named rule reached this conclusion. The audit handle for D3, D4q, D5 and D6;
    #: D1 carries its own on ``concept``.
    rule_id: str | None = None
    #: D4 only: the shape of an incompatibility, for D4q to reason about.
    value_domain: ValueDomainFinding | None = None
    #: Governed workbook rules a comparator relied on, by id.
    governed_rules: tuple[str, ...] = ()
    #: Set where model assistance ran, whether or not it established anything. Carries the
    #: repetition-stability record and any refused answers, so a run can report what the
    #: provider did rather than only what it settled.
    assistance: AssistanceOutcome | None = None


def _not_represented(dimension: str, missing: str, why: str) -> ComparatorOutcome:
    """The standard outcome where the source simply does not carry the evidence.

    ``not_represented`` is distinct from a comparison that ran and found nothing: it means
    the evidence could exist and was not supplied.
    """
    return ComparatorOutcome(
        conclusion=Conclusion.UNKNOWN,
        evidence_source=EvidenceSource.NOT_REPRESENTED,
        method=AssessmentMethod.RULE,
        reason=why,
        missing_information=(missing,),
    )


# --------------------------------------------------------------------------------------
# D1 — Concept
# --------------------------------------------------------------------------------------


def compare_d1(context: ComparisonContext) -> ComparatorOutcome:
    """Concept identity, through the Stage 16 three-layer comparator.

    design rule 1 forbids asserting semantic *correspondence* from question wording
    alone, and that constraint still holds: what D1 produces is a dimension **state**, and the
    relation is derived from the whole dimension set by the workbook's predicates in Stage 10.
    No layer of this comparator can name a relation — see
    :mod:`~ovg_crf_mapper.semantic_comparison.d1_service`.

    Where the source package was not supplied there is no concept-bearing text to compare, and
    the dimension stays unresolved with ``not_represented``: the same honest outcome as before
    Stage 16, for the same reason.
    """
    if context.concept_view is None:
        return _not_represented(
            "D1",
            "the source package's concept-bearing text (question, description, instruction)",
            (
                "no concept view was supplied for this occurrence, so the source's "
                "proposition cannot be compared with the reference item's definition"
            ),
        )

    resolver = context.concept_resolver or D1Resolver()
    decision = resolver.resolve(context.concept_view, context.item, context.model)
    return ComparatorOutcome(
        conclusion=decision.conclusion,
        evidence_source=decision.evidence_source,
        method=decision.method,
        reason=decision.reason,
        evidence=decision.evidence,
        missing_information=decision.missing_information,
        concept=decision,
    )


# --------------------------------------------------------------------------------------
# D2 — Subject
# --------------------------------------------------------------------------------------


def compare_d2(context: ComparisonContext) -> ComparatorOutcome:
    """Whether the observation concerns the same entity.

    A CRF records no subject attribute. DL-054 permits one inference from usage context, and
    only where the source owner has *declared* the form to be a single-participant CRF: then
    a field that names no other entity is about the participant, and matches a reference item
    whose stated subject is `participant`.

    Everything else stays unresolved. A field naming a specimen, a site or an investigator is
    not the participant's, but knowing what it is *not* is not knowing what it is.
    """
    reference_subject = (context.item.subject or "").strip()
    resolution = resolve_source_subject(
        scope=context.subject_scope,
        source_text=" ".join(context.source_texts) or None,
    )

    if not resolution.resolved:
        return ComparatorOutcome(
            conclusion=Conclusion.UNKNOWN,
            evidence_source=EvidenceSource.NOT_REPRESENTED,
            method=AssessmentMethod.RULE,
            reason=(
                "the source subject cannot be established: " + resolution.evidence[0]
                if resolution.evidence
                else "the source subject cannot be established"
            ),
            evidence=(
                EvidencePointer(
                    side="reference", attribute="subject", quote=reference_subject or None
                ),
            ),
            missing_information=(
                *resolution.evidence,
                f"[{resolution.policy_version}]",
            ),
        )

    if not reference_subject:
        return ComparatorOutcome(
            conclusion=Conclusion.UNKNOWN,
            evidence_source=EvidenceSource.NOT_REPRESENTED,
            method=AssessmentMethod.RULE,
            reason="the reference item states no subject, so the comparison cannot be made",
            missing_information=("the reference item states no subject",),
        )

    same = reference_subject.casefold() == (resolution.subject or "").casefold()
    return ComparatorOutcome(
        conclusion=Conclusion.SAME if same else Conclusion.DIFFERENT,
        evidence_source=EvidenceSource.USAGE_CONTEXT,
        method=AssessmentMethod.RULE,
        reason=(
            f"the source form is a declared single-participant CRF and this occurrence names "
            f"no other entity, so its subject is {resolution.subject!r}; the reference item "
            f"states {reference_subject!r}"
        ),
        evidence=(EvidencePointer(side="reference", attribute="subject", quote=reference_subject),),
    )


def compare_d3(context: ComparisonContext) -> ComparatorOutcome:
    """Whether the observation modes are compatible.

    Both sides are put into the same internal vocabulary — the workbook's own six modes — and
    then compared. The source mode is established only from evidence about how the value is
    produced: a derivation, explicit wording about who observed, measurement wording, or an
    instrument unit on a numeric field. Role, domain, intent and section membership establish
    nothing here (:mod:`d3_observation`).
    """
    reference = reference_mode(context.item.observation_mode)
    # Without a source package there is no wording, but the canonical layer still carries the
    # strongest D3 evidence there is: whether the platform computes the value. A run assembled
    # from normalisation and retrieval alone can still resolve a calculated field, and
    # declining to would report an absent *package* as absent *evidence*.
    view = context.observation_view or ObservationSourceView(
        occurrence_id=context.normalised.occurrence_id,
        interaction=context.normalised.datatype.interaction,
        datatype=context.normalised.datatype.datatype,
        native_field_type=context.normalised.datatype.native_field_type,
        has_derivation=context.normalised.derivation is not None,
        derivation_quote=(
            context.normalised.derivation.original_expression
            if context.normalised.derivation
            else None
        ),
        unit_dimension=(
            context.normalised.unit.dimension
            if context.normalised.unit and context.normalised.unit.recognised
            else UnitDimension.UNKNOWN
        ),
        unit_quote=context.normalised.unit.original if context.normalised.unit else None,
    )

    resolution = resolve_source_mode(view)
    reference_pointer = EvidencePointer(
        side="reference",
        attribute="observation_mode",
        quote=context.item.observation_mode,
        locator=context.item.standard_id,
    )

    if reference is ObservationMode.UNKNOWN:
        return ComparatorOutcome(
            conclusion=Conclusion.UNKNOWN,
            evidence_source=EvidenceSource.NOT_REPRESENTED,
            method=AssessmentMethod.RULE,
            reason=(
                f"the reference item declares observation mode "
                f"{context.item.observation_mode!r}, which this comparator has no reading for"
            ),
            evidence=(reference_pointer,),
            missing_information=(
                f"an accepted reading for reference observation mode "
                f"{context.item.observation_mode!r}",
            ),
        )

    if not resolution.resolved:
        return ComparatorOutcome(
            conclusion=Conclusion.UNKNOWN,
            evidence_source=EvidenceSource.NOT_REPRESENTED,
            method=AssessmentMethod.RULE,
            reason=resolution.reason
            or "the source carries no evidence of how the value was produced",
            evidence=(reference_pointer,),
            missing_information=(
                *resolution.unresolved_reason,
                f"[{resolution.comparator_version}]",
            ),
        )

    conclusion, reason, rule_id = compare_modes(resolution.mode, reference)
    return ComparatorOutcome(
        conclusion=conclusion,
        evidence_source=(
            EvidenceSource.NOT_REPRESENTED
            if conclusion is Conclusion.UNKNOWN
            else EvidenceSource.PROFILE
        ),
        method=AssessmentMethod.RULE,
        reason=f"[{resolution.rule_id}/{rule_id}] {reason}",
        evidence=(*resolution.evidence, reference_pointer),
        missing_information=() if conclusion is not Conclusion.UNKNOWN else (reason,),
        rule_id=rule_id,
    )


# --------------------------------------------------------------------------------------
# D4 — Value domain
# --------------------------------------------------------------------------------------

#: Reference datatypes and the canonical datatypes compatible with them.
_DATATYPE_FAMILIES: dict[str, set[CanonicalDatatype]] = {
    "string": {CanonicalDatatype.STRING, CanonicalDatatype.TEXT},
    "text": {CanonicalDatatype.STRING, CanonicalDatatype.TEXT},
    "integer": {CanonicalDatatype.INTEGER},
    "decimal": {CanonicalDatatype.DECIMAL, CanonicalDatatype.INTEGER},
    "date": {CanonicalDatatype.DATE},
    "datetime": {CanonicalDatatype.DATETIME},
    "time": {CanonicalDatatype.TIME},
    "boolean": {CanonicalDatatype.BOOLEAN, CanonicalDatatype.CODED},
    "coded": {CanonicalDatatype.CODED, CanonicalDatatype.BOOLEAN},
}


def compare_d4(context: ComparisonContext) -> ComparatorOutcome:
    """Value-domain comparison.

    Genuinely deterministic, because both sides carry structure. Datatype family, then
    enumerated value-set membership, then units, then numeric range.

    Set relations are computed on **labels**, never on codes. Two domains coding Yes as 1 and
    as Y are the same domain; two domains both coding 1 may mean anything. Mapping by numeric
    coincidence is exactly what ``Source_Profile_Mapping`` forbids.
    """
    evidence: list[EvidencePointer] = []
    source_type = context.normalised.datatype.datatype
    reference_type = (context.item.datatype or "").strip().casefold()

    if source_type is CanonicalDatatype.UNKNOWN or not reference_type:
        return _not_represented(
            DimensionId.D4.value,
            "a canonical datatype on one side",
            "the datatype is unknown on one side, so the value domains cannot be compared",
        )

    family = _DATATYPE_FAMILIES.get(reference_type)
    if family is None:
        return _not_represented(
            DimensionId.D4.value,
            f"a compatibility rule for reference datatype {reference_type!r}",
            f"reference datatype {reference_type!r} has no compatibility rule",
        )

    evidence.append(EvidencePointer(side="reference", attribute="datatype", quote=reference_type))

    if source_type not in family:
        return ComparatorOutcome(
            conclusion=Conclusion.INCOMPATIBLE,
            evidence_source=EvidenceSource.CH3,
            method=AssessmentMethod.RULE,
            reason=(
                f"source datatype {source_type.value!r} is not compatible with reference "
                f"datatype {reference_type!r}"
            ),
            evidence=tuple(evidence),
            rule_id="D4-R01",
            # Recorded so D4q can ask whether *this kind* of incompatibility is decisive,
            # rather than re-deriving it from evidence it has already been shown once.
            value_domain=ValueDomainFinding(
                mismatch=ValueDomainMismatch.DATATYPE_FAMILY,
                source_datatype=source_type.value,
                reference_datatype=reference_type,
                reference_value_set=context.item.value_set,
                source_native_field_type=context.normalised.datatype.native_field_type,
            ),
        )

    # Units, where both sides state one. A dimension mismatch is decisive; a spelling
    # difference within one dimension is not, because a named conversion rule may exist.
    reference_unit = normalise_unit(context.item.unit)
    source_unit = context.normalised.unit
    if reference_unit and source_unit and reference_unit.recognised and source_unit.recognised:
        evidence.append(
            EvidencePointer(side="reference", attribute="unit", quote=context.item.unit)
        )
        if reference_unit.dimension is not source_unit.dimension:
            return ComparatorOutcome(
                conclusion=Conclusion.INCOMPATIBLE,
                evidence_source=EvidenceSource.CH3,
                method=AssessmentMethod.RULE,
                reason=(
                    f"units measure different quantities: source "
                    f"{source_unit.dimension.value}, reference {reference_unit.dimension.value}"
                ),
                evidence=tuple(evidence),
                rule_id="D4-R02",
                value_domain=ValueDomainFinding(
                    mismatch=ValueDomainMismatch.UNIT_DIMENSION,
                    source_datatype=source_type.value,
                    reference_datatype=reference_type,
                    source_unit_dimension=source_unit.dimension.value,
                    reference_unit_dimension=reference_unit.dimension.value,
                    reference_value_set=context.item.value_set,
                    source_native_field_type=context.normalised.datatype.native_field_type,
                ),
            )
        if (
            reference_unit.canonical != source_unit.canonical
            and reference_unit.dimension is not UnitDimension.DIMENSIONLESS
        ):
            return ComparatorOutcome(
                conclusion=Conclusion.SOURCE_RESTRICTED,
                evidence_source=EvidenceSource.CH3,
                method=AssessmentMethod.RULE,
                reason=(
                    f"same quantity in different units: source {source_unit.canonical}, "
                    f"reference {reference_unit.canonical}. Whether a safe conversion exists "
                    "is a transformation question, assessed separately"
                ),
                evidence=tuple(evidence),
            )

    # Enumerated set relation (Stage 19, DL-077).
    #
    # Comparison happens in `d4_value_domains`, which will not read unmatched **spellings** as
    # unmatched **meanings**. Where the labels differ and the workbook publishes no mapping
    # relating them, the answer is `unknown` with the missing mapping named — not
    # `incompatible`.
    domain = context.normalised.response_domain
    value_set = context.value_set
    if domain is not None and value_set is not None and value_set.is_enumerated:
        source_labels = {label for label in domain.labels if label}
        reference_labels = {member for member in value_set.values if member.strip()}
        evidence.append(
            EvidencePointer(side="reference", attribute="value_set", quote=value_set.value_set_id)
        )
        if source_labels and reference_labels:
            comparison = compare_value_sets(
                source_labels,
                reference_labels,
                source_value_set=None,
                reference_value_set=value_set.value_set_id,
                governed=build_governed_value_evidence(context.model),
            )
            # Both label sets travel in the evidence, so a reader can see what was compared
            # as well as what was concluded.
            evidence.append(
                EvidencePointer(
                    side="source",
                    attribute="source_response_domain",
                    quote="; ".join(comparison.source_labels)[:200],
                )
            )
            evidence.append(
                EvidencePointer(
                    side="reference",
                    attribute="value_set_values",
                    quote="; ".join(comparison.reference_labels)[:200],
                    locator=value_set.value_set_id,
                )
            )
            for rule_id in comparison.governed_mappings_used:
                evidence.append(
                    EvidencePointer(
                        side="reference",
                        attribute="transformation_rule",
                        quote=f"governed value mapping {rule_id}",
                        locator=rule_id,
                    )
                )
            return ComparatorOutcome(
                conclusion=comparison.conclusion,
                evidence_source=(
                    EvidenceSource.NOT_REPRESENTED
                    if comparison.conclusion is Conclusion.UNKNOWN
                    else EvidenceSource.CH3
                ),
                method=AssessmentMethod.RULE,
                reason=f"[{comparison.rule_id}] {comparison.reason}",
                evidence=tuple(evidence),
                missing_information=comparison.missing_information,
                rule_id=comparison.rule_id,
                governed_rules=comparison.governed_mappings_used,
                # None unless the conclusion is incompatible, so an unresolved D4 cannot
                # trigger D4q: the orchestrator gates on the state, and D4q additionally
                # refuses to decide without a recorded mismatch shape.
                value_domain=(
                    ValueDomainFinding(
                        mismatch=comparison.mismatch,
                        source_datatype=source_type.value,
                        reference_datatype=reference_type,
                        reference_value_set=value_set.value_set_id,
                        source_native_field_type=context.normalised.datatype.native_field_type,
                        shared_labels=len(comparison.exact_matches),
                        source_labels=len(comparison.source_labels),
                        reference_labels=len(comparison.reference_labels),
                    )
                    if comparison.mismatch is not None
                    else None
                ),
            )

    # Numeric range, where the source states one and the reference does not contradict it.
    numeric = context.normalised.constraints.numeric_range
    if numeric is not None and numeric.is_bounded:
        evidence.append(
            EvidencePointer(
                side="source",
                attribute="source_validation",
                quote=f"{numeric.minimum_raw}..{numeric.maximum_raw}",
            )
        )
        return ComparatorOutcome(
            conclusion=Conclusion.SOURCE_RESTRICTED,
            evidence_source=EvidenceSource.CH3,
            method=AssessmentMethod.RULE,
            reason=(
                "datatypes are compatible and the source states a bounded range the "
                "reference item does not"
            ),
            evidence=tuple(evidence),
        )

    return ComparatorOutcome(
        conclusion=Conclusion.EQUIVALENT,
        evidence_source=EvidenceSource.CH3,
        method=AssessmentMethod.RULE,
        reason="datatypes are compatible and neither side states a narrowing constraint",
        evidence=tuple(evidence),
    )


# --------------------------------------------------------------------------------------
# D4q — Decisive value-domain mismatch
# --------------------------------------------------------------------------------------


def compare_d4q(context: ComparisonContext) -> ComparatorOutcome:
    """Whether an incompatible value domain is a decisive semantic mismatch.

    Runs only where D4 is incompatible — the orchestrator enforces that. The decision is made
    from the workbook's own ``Transformation_Rules``: whether a governed bridge exists, whether
    it loses information, and whether its stated preconditions are established by represented
    evidence. A blanket "different datatype means yes" is exactly what this must not be, and a
    precondition that is not established yields `unknown` rather than a guess
    (:mod:`d4q_decisive`).
    """
    if context.value_domain is None:
        return _not_represented(
            DimensionId.D4Q.value,
            "the shape of the value-domain incompatibility D4 established",
            "D4q ran without D4's finding, so what kind of incompatibility this is was not "
            "known and its decisiveness could not be assessed",
        )

    decision = decide_d4q(context.value_domain, model=context.model)
    return ComparatorOutcome(
        conclusion=decision.conclusion,
        evidence_source=(
            EvidenceSource.NOT_REPRESENTED
            if decision.conclusion is Conclusion.UNKNOWN
            else EvidenceSource.CH3
        ),
        method=AssessmentMethod.RULE,
        reason=f"[{decision.rule_id}] {decision.reason}",
        evidence=decision.evidence,
        missing_information=decision.missing_information,
        rule_id=decision.rule_id,
        governed_rules=decision.governed_rules,
    )


# --------------------------------------------------------------------------------------
# D5 — Temporal frame
# --------------------------------------------------------------------------------------


def compare_d5(context: ComparisonContext) -> ComparatorOutcome:
    """Temporal frame comparison, on structure rather than on text.

    Both sides are parsed into the same shape — kind, anchor event, bounds, unit, aggregation
    — and compared as structures. A frame missing its anchor, or a period whose unit is not
    stated, is `unknown`: half a frame compares equal to any other half frame, which is worse
    than admitting ignorance (:mod:`d5_temporal`).
    """
    reference = parse_reference_temporal(
        context.item.temporal_frame, context.item.temporal_reference
    )
    if reference.temporal_kind is TemporalKind.NOT_APPLICABLE:
        conclusion, reason, rule_id = compare_temporal(reference, reference)
        return ComparatorOutcome(
            conclusion=conclusion,
            evidence_source=EvidenceSource.CH3,
            method=AssessmentMethod.RULE,
            reason=f"[{rule_id}] {reason}",
            evidence=temporal_evidence(
                TemporalExpression(), reference, "", context.item.standard_id
            ),
            rule_id=rule_id,
        )

    if context.temporal_view is None:
        return _not_represented(
            DimensionId.D5.value,
            "the source occurrence's temporal wording, section and repeat context",
            "no temporal view was supplied for this occurrence, so its frame cannot be "
            "compared with the reference item's",
        )

    source = parse_source_temporal(context.temporal_view)
    conclusion, reason, rule_id = compare_temporal(source, reference)
    evidence = temporal_evidence(
        source, reference, context.temporal_view.occurrence_id, context.item.standard_id
    )
    if conclusion is Conclusion.UNKNOWN:
        return ComparatorOutcome(
            conclusion=conclusion,
            evidence_source=EvidenceSource.NOT_REPRESENTED,
            method=AssessmentMethod.RULE,
            reason=reason,
            evidence=evidence,
            missing_information=(
                *source.unresolved_reason,
                *reference.unresolved_reason,
                reason,
                f"[{D5_COMPARATOR_VERSION}]",
            ),
            rule_id=rule_id,
        )
    return ComparatorOutcome(
        conclusion=conclusion,
        evidence_source=EvidenceSource.CH3,
        method=AssessmentMethod.RULE,
        reason=f"[{rule_id}] {reason}",
        evidence=evidence,
        rule_id=rule_id,
    )


# --------------------------------------------------------------------------------------
# D6 — Applicability
# --------------------------------------------------------------------------------------


def compare_d6(context: ComparisonContext) -> ComparatorOutcome:
    """Applicability, compared as logic where both sides can be put into logical form.

    The reference sentence is a tautology where DL-049 licenses reading it as a generic scope,
    and otherwise indeterminate — this pipeline does not structurally interpret a stated
    condition. The source side is the parsed constraint tree, classified as tautology,
    contradiction, condition or indeterminate (:mod:`d6_constraints`).

    The DL-049 reading is unchanged. What the AST adds is that a tautological gate is now
    recognised as no restriction, and a partially parsed one as no evidence rather than as a
    restriction.

    **Missing rule material is still not evidence of no condition.** Only
    ``none_encoded_in_supplied_sources`` and ``not_applicable`` mean "we looked".
    """
    reference = interpret_reference_applicability(context.item.applicability)
    evidence = (
        EvidencePointer(
            side="reference",
            attribute="applicability",
            quote=(reference.original_reference_applicability or "")[:160] or None,
            locator=context.item.standard_id,
        ),
    )
    trace = (
        f"reference applicability read as {reference.interpretation_class.value} "
        f"[{reference.interpretation_policy_version}]",
        *reference.evidence,
    )
    reference_form = (
        ConstraintForm.TAUTOLOGY if reference.is_generic_scope else ConstraintForm.INDETERMINATE
    )

    if reference_form is ConstraintForm.INDETERMINATE:
        detail = (
            f"restrictions: {', '.join(reference.restriction_categories)}"
            if reference.restriction_categories
            else "the sentence matches no enabling frame"
        )
        relation, reason, rule_id = compare_constraints(ConstraintForm.CONDITION, reference_form)
        return ComparatorOutcome(
            conclusion=relation_to_conclusion(relation),
            evidence_source=EvidenceSource.NOT_REPRESENTED,
            method=AssessmentMethod.RULE,
            reason=(
                f"[{rule_id}] {reason}; the reference condition is "
                f"{reference.interpretation_class.value} ({detail})"
            ),
            evidence=evidence,
            missing_information=trace,
            rule_id=rule_id,
        )

    applicability = context.normalised.applicability
    # DL-048 decides whether the expression is a *semantic* gate at all. A display or
    # data-entry rule restricts nothing about when the proposition holds, so it is not
    # classified as a constraint here.
    if applicability is not None and applicability.is_applicability_constraint:
        source_form = classify_constraint(applicability.expression.parsed_ast)
        source_pointer = EvidencePointer(
            side="source",
            attribute="applicability",
            quote=(applicability.expression.original_expression or "")[:160] or None,
        )
        relation, reason, rule_id = compare_constraints(source_form, reference_form)
        conclusion = relation_to_conclusion(relation)
        return ComparatorOutcome(
            conclusion=conclusion,
            evidence_source=(
                EvidenceSource.NOT_REPRESENTED
                if conclusion is Conclusion.UNKNOWN
                else EvidenceSource.CH3
            ),
            method=AssessmentMethod.SYMBOLIC,
            reason=f"[{rule_id}] source constraint reads as {source_form.value}: {reason}",
            evidence=(*evidence, source_pointer),
            missing_information=(() if conclusion is not Conclusion.UNKNOWN else (*trace, reason)),
            rule_id=rule_id,
        )

    status = context.normalised.applicability_evidence_status
    if status in _APPLICABILITY_LOOKED_AND_FOUND_NONE:
        relation, reason, rule_id = compare_constraints(ConstraintForm.TAUTOLOGY, reference_form)
        return ComparatorOutcome(
            conclusion=relation_to_conclusion(relation),
            evidence_source=EvidenceSource.CH3,
            method=AssessmentMethod.RULE,
            reason=f"[{rule_id}] {reason} (source evidence: {status.value})",
            evidence=evidence,
            rule_id=rule_id,
        )

    return ComparatorOutcome(
        conclusion=Conclusion.UNKNOWN,
        evidence_source=EvidenceSource.NOT_REPRESENTED,
        method=AssessmentMethod.RULE,
        reason=(
            "the reference scope is generic, but the source applicability evidence is "
            f"{status.value}: a blank expression is not evidence of unconditionality when "
            "the relevant rule evidence was not supplied"
        ),
        evidence=evidence,
        missing_information=(*trace, f"source applicability evidence: {status.value}"),
    )


# --------------------------------------------------------------------------------------
# D7 — Usage context
# --------------------------------------------------------------------------------------


def compare_d7(context: ComparisonContext) -> ComparatorOutcome:
    """Classification alignment.

    Computable, and contextual only. ``Dimensions.role_in_correspondence`` states that D7 is
    retrieval and analysis context in 1.7-RC1 and must not change pair correspondence; the
    contract layer enforces that it never enters a predicate trace.
    """
    if context.classification is None:
        return _not_represented(
            DimensionId.D7.value,
            "a classification for the source occurrence",
            "the occurrence has not been classified, so context alignment is unknown",
        )

    comparisons = [
        ("role", context.classification.role.label, context.item.role),
        ("domain", context.classification.domain.label, context.item.domain),
        ("intent", context.classification.intent.label, context.item.intent),
    ]
    assigned = [(axis, source, reference) for axis, source, reference in comparisons if source]
    if not assigned:
        return _not_represented(
            DimensionId.D7.value,
            "at least one assigned classification axis",
            "no axis was assigned, so context alignment cannot be assessed",
        )

    agreements = [axis for axis, source, reference in assigned if source == reference]
    evidence = tuple(
        EvidencePointer(
            side="reference", attribute=axis, quote=f"source {source} vs reference {reference}"
        )
        for axis, source, reference in assigned
    )

    if len(agreements) == len(assigned):
        conclusion, reason = Conclusion.ALIGNED, "every assigned axis agrees"
    elif agreements:
        conclusion, reason = (
            Conclusion.DIFFERENT,
            f"{len(agreements)} of {len(assigned)} assigned axes agree",
        )
    else:
        conclusion, reason = Conclusion.DIFFERENT, "no assigned axis agrees"

    return ComparatorOutcome(
        conclusion=conclusion,
        evidence_source=EvidenceSource.USAGE_CONTEXT,
        method=AssessmentMethod.RULE,
        reason=reason + " (context only; never affects correspondence)",
        evidence=evidence,
    )


COMPARATORS = {
    DimensionId.D1: compare_d1,
    DimensionId.D2: compare_d2,
    DimensionId.D3: compare_d3,
    DimensionId.D4: compare_d4,
    DimensionId.D4Q: compare_d4q,
    DimensionId.D5: compare_d5,
    DimensionId.D6: compare_d6,
    DimensionId.D7: compare_d7,
}


def compare_dimension(dimension: DimensionId, context: ComparisonContext) -> ComparatorOutcome:
    """Run one dimension's comparator, then optionally consult model assistance.

    **This is the only place assistance enters the pipeline**, and it is unreachable when the
    deterministic comparator decided. That is the whole of the no-override guarantee: not a
    rule a provider is asked to respect, but a branch it cannot reach.

    Assistance runs when all of the following hold, and is recorded with its reason when any
    does not:

    * the deterministic comparator returned ``unknown``;
    * an assistant is configured and its provider is available and serves this dimension;
    * the dimension's own gate permits it — the evidence exists and could not be interpreted,
      rather than being absent (:mod:`judgement_assist`).
    """
    outcome = COMPARATORS[dimension](context)
    if context.assistant is None or dimension not in ASSISTED_DIMENSIONS:
        # D2, D4, D4q and D7 are never asked: D4 and D4q are structural, D2 is a source-owner
        # declaration, and D7 never enters correspondence. Recording a skip for them would be
        # noise in every pair's audit trail.
        return outcome

    deterministic_state = (
        None
        if outcome.conclusion is Conclusion.UNKNOWN
        else (context.state_policy or DimensionStatePolicy()).state_for(
            dimension, outcome.conclusion
        )
    )
    if deterministic_state is not None:
        # Not asked at all. Recording it costs nothing and makes "the rules decided" visible
        # in the run rather than inferable from an absence.
        return outcome

    request, why_not = build_request_for(
        dimension,
        item=context.item,
        permitted=context.model.permitted_values(
            VocabularyAxis.DIMENSION_STATE, dimension=dimension
        ),
        scientific_policy_hash=context.scientific_policy_hash,
        occurrence_id=context.normalised.occurrence_id,
        concept_view=context.concept_view,
        observation_view=context.observation_view,
        temporal_view=context.temporal_view,
        applicability_expression=(
            context.normalised.applicability.expression.original_expression
            if context.normalised.applicability is not None
            else None
        ),
        applicability_evidence_status=context.normalised.applicability_evidence_status,
    )
    if request is None:
        return replace(outcome, assistance=AssistanceOutcome(skipped_reason=why_not))

    assistance = context.assistant.assist(request, deterministic_state=None)
    if not assistance.resolved or assistance.state is None:
        return replace(
            outcome,
            assistance=assistance,
            missing_information=(
                *outcome.missing_information,
                *assistance.missing_information,
            ),
        )

    conclusion = conclusion_for_assisted_state(dimension, assistance.state, context.state_policy)
    if conclusion is Conclusion.UNKNOWN:
        # The provider named a state the policy cannot map. Nothing has been established, and
        # the deterministic outcome stands untouched.
        return replace(outcome, assistance=assistance)

    return ComparatorOutcome(
        conclusion=conclusion,
        evidence_source=assistance.evidence_source,
        method=assistance.method,
        reason=assistance.reason,
        evidence=assistance.evidence,
        missing_information=assistance.missing_information,
        rule_id=f"assist:{dimension.value}",
        assistance=assistance,
    )
