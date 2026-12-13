"""Assess a source-candidate pair across D1–D7.

Runs each comparator independently, records the result as a workbook state through the
versioned mapping policy, and assembles a :class:`DimensionAssessmentSet`.

Two structural rules are enforced here rather than left to the comparators:

* **D4q runs only where D4 holds the configured trigger state.** Assessing it otherwise
  would produce a qualifier for a dimension that is not incompatible.
* **D7 is assessed but never enters correspondence.** The contract layer refuses it in a
  predicate trace; this module simply records it alongside the rest.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from pydantic import Field, model_validator

from ovg_crf_mapper.classification.service import ClassificationRun
from ovg_crf_mapper.config.settings import SemanticPolicy
from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.dimensions import DimensionAssessment, DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import DimensionId
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.normalisation.datatypes import CanonicalDatatype, ResponseInteraction
from ovg_crf_mapper.normalisation.service import NormalisationResult, NormalisedOccurrence
from ovg_crf_mapper.normalisation.units import UnitDimension
from ovg_crf_mapper.provenance.hashing import reproducible_digest
from ovg_crf_mapper.provenance.scientific_policy import scientific_policy_hash
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.retrieval.service import RetrievalRun
from ovg_crf_mapper.semantic_comparison.comparators import ComparisonContext, compare_dimension
from ovg_crf_mapper.semantic_comparison.d1_evidence import (
    ConceptSourceView,
    is_concept_bearing_instruction,
)
from ovg_crf_mapper.semantic_comparison.d1_service import (
    D1_COMPARATOR_VERSION,
    ConceptLayer,
    D1Resolver,
)
from ovg_crf_mapper.semantic_comparison.d3_observation import ObservationSourceView
from ovg_crf_mapper.semantic_comparison.d5_temporal import TemporalSourceView
from ovg_crf_mapper.semantic_comparison.judgement_router import JudgementAssistant
from ovg_crf_mapper.semantic_comparison.llm_provider import (
    GenerativeAssistant,
    UnavailableAssistant,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion, DimensionStatePolicy
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

__all__ = [
    "COMPARISON_VERSION",
    "ComparisonRun",
    "PairAssessment",
    "assess_pair",
    "assess_run",
    "concept_view_for",
    "observation_view_for",
    "temporal_view_for",
]

#: Bumped when comparator behaviour changes, so a cached assessment from the previous
#: reading is not reused. 1.1.0 added the DL-049 D6 reading and DL-054 D2 resolution; 1.2.0
#: added the Stage 16 D1 concept comparator; 1.3.0 adds the Stage 17 D3, D4q, D5 and D6
#: comparators; 1.4.0 adds the Stage 18 optional model-assisted layer.
COMPARISON_VERSION = "semantic-comparison-1.4.0"

#: The order dimensions are assessed in. D4q comes after D4 because it is conditional on it.
_ORDER: tuple[DimensionId, ...] = (
    DimensionId.D1,
    DimensionId.D2,
    DimensionId.D3,
    DimensionId.D4,
    DimensionId.D4Q,
    DimensionId.D5,
    DimensionId.D6,
    DimensionId.D7,
)


class ConceptResolution(Contract):
    """How D1 was reached for one pair.

    Recorded alongside the assessment rather than inside the reason string, so coverage by
    layer and by rule can be counted without parsing prose. ``layer = "none"`` means no layer
    established a state, which is a result and not a failure.
    """

    layer: str = Field(min_length=1)
    #: The deterministic rule that decided it, where one did. The audit handle.
    rule_id: str | None = None
    #: Other rules that also fired. A pair where two families disagree is worth review.
    also_fired: tuple[str, ...] = ()
    #: Where the guard rule ran: the dimension that owns the difference D1 declined to report.
    owning_dimension: str | None = None
    #: Layers consulted, in order, and why each skipped layer was skipped.
    layers_attempted: tuple[str, ...] = ()
    layers_skipped: tuple[str, ...] = ()
    #: True where an expensive layer's decision came from the pair-decision cache.
    cached: bool = False
    comparator_version: str = D1_COMPARATOR_VERSION


class AssistanceRecord(Contract):
    """What model assistance did for one dimension of one pair.

    Recorded whether or not it established anything, and whether or not it ran. A run that
    reports only the states it settled cannot be asked how often the provider contradicted
    itself, which is the question that decides whether to trust the states at all.
    """

    dimension: DimensionId
    #: True where an admitted state came from assistance rather than from the rules.
    resolved: bool = False
    state: str | None = None
    #: Why assistance did not run. Absent where it did.
    skipped_reason: str | None = None
    repetitions: int = 0
    distinct_states: tuple[str, ...] = ()
    abstentions: int = 0
    rejections: int = 0
    #: Repetitions beyond the first distinct answer. 0 where the provider repeated itself.
    disagreements: int = 0
    calls_served_from_cache: int = 0
    calls_issued: int = 0
    router_version: str = ""


class PairAssessment(Contract):
    """One source-candidate pair, assessed across the dimensions."""

    occurrence_id: str = Field(min_length=1)
    target_standard_id: str = Field(min_length=1)
    candidate_rank: int = Field(ge=1)
    dimensions: DimensionAssessmentSet
    comparison_version: str = COMPARISON_VERSION
    state_policy_version: str
    generative_assistant_used: bool = False
    #: Absent only where D1 was never run, which cannot happen through :func:`assess_pair`.
    concept_resolution: ConceptResolution | None = None
    #: One entry per dimension where model assistance was considered (Stage 18).
    assistance: tuple[AssistanceRecord, ...] = ()

    @property
    def unresolved_dimensions(self) -> tuple[DimensionId, ...]:
        """Defining dimensions still holding an unknown state."""
        return tuple(
            assessment.dimension
            for assessment in self.dimensions.defining
            if assessment.state == "unknown"
        )


class ComparisonRun(Contract):
    """Every pair assessed for one form."""

    form_id: str = Field(min_length=1)
    assessments: tuple[PairAssessment, ...] = ()
    comparison_version: str = COMPARISON_VERSION
    state_policy_version: str
    generative_assistant_enabled: bool = False
    generative_assistant_reason: str | None = None
    reference_model_version: str
    assessed_at: datetime
    #: Which D1 layers were available for this run. Recorded so a zero learned-coverage
    #: figure reads as "no checkpoint was configured" rather than "the model found nothing".
    concept_layers_available: tuple[str, ...] = (ConceptLayer.DETERMINISTIC.value,)
    concept_comparator_version: str = D1_COMPARATOR_VERSION
    #: Whether a judgement provider was available for this run, and which. Recorded so a zero
    #: assisted-coverage figure reads as "no provider was configured" rather than "the model
    #: found nothing" -- different facts, and only the second is about the data.
    assistance_available: bool = False
    assistance_provider: str | None = None
    assistance_unavailable_reason: str | None = None

    @model_validator(mode="after")
    def _pairs_are_unique(self) -> ComparisonRun:
        keys = [(a.occurrence_id, a.target_standard_id) for a in self.assessments]
        if len(set(keys)) != len(keys):
            raise ValueError("each source-candidate pair may be assessed only once per run.")
        return self

    def for_occurrence(self, occurrence_id: str) -> tuple[PairAssessment, ...]:
        return tuple(a for a in self.assessments if a.occurrence_id == occurrence_id)

    def canonical_digest(self) -> str:
        return reproducible_digest(self)


def concept_view_for(occurrence: SourceOccurrence) -> ConceptSourceView:
    """The D1 view of one source occurrence.

    The original displayed text is carried, not the normalised search form: evidence pointers
    must quote what was authored, and the comparator normalises for itself. An instruction is
    admitted only where it says *what* is being asked rather than how to type it, because a
    formatting note is noise a concept rule might otherwise match on.
    """
    instruction = occurrence.source_instruction
    return ConceptSourceView(
        occurrence_id=occurrence.occurrence_id,
        question_text=occurrence.source_text_original or occurrence.source_text_normalised,
        instruction=instruction if is_concept_bearing_instruction(instruction) else None,
        description=occurrence.source_description,
        component_id=occurrence.source_component_id,
    )


def observation_view_for(
    occurrence: SourceOccurrence, normalised: NormalisedOccurrence | None
) -> ObservationSourceView:
    """The D3 view of one occurrence.

    Production evidence only: wording, the platform's own field type, whether a derivation
    parsed, and the unit's physical dimension. No value set, no applicability, no
    classification — D3 asks how the value came to be, not what it may contain.
    """
    unit = normalised.unit if normalised else None
    return ObservationSourceView(
        occurrence_id=occurrence.occurrence_id,
        question_text=occurrence.source_text_original or occurrence.source_text_normalised,
        instruction=occurrence.source_instruction,
        description=occurrence.source_description,
        native_field_type=occurrence.source_native_field_type,
        interaction=(
            normalised.datatype.interaction if normalised else ResponseInteraction.UNKNOWN
        ),
        datatype=normalised.datatype.datatype if normalised else CanonicalDatatype.UNKNOWN,
        has_derivation=bool(normalised and normalised.derivation is not None),
        derivation_quote=(
            normalised.derivation.original_expression
            if normalised and normalised.derivation
            else occurrence.source_derivation_raw
        ),
        unit_dimension=unit.dimension if unit and unit.recognised else UnitDimension.UNKNOWN,
        unit_quote=occurrence.source_unit_original,
    )


def temporal_view_for(occurrence: SourceOccurrence) -> TemporalSourceView:
    """The D5 view of one occurrence.

    Wording plus the section heading and repeat context: a CRF states a field's timing in the
    visit structure far more often than in the field itself. No datatype and no value domain —
    that a field stores a date does not say what period it describes.
    """
    return TemporalSourceView(
        occurrence_id=occurrence.occurrence_id,
        question_text=occurrence.source_text_original or occurrence.source_text_normalised,
        instruction=occurrence.source_instruction,
        description=occurrence.source_description,
        section=occurrence.source_section,
        repeat_context=occurrence.source_repeat_context,
    )


def assess_pair(
    context: ComparisonContext,
    *,
    candidate_rank: int,
    policy: DimensionStatePolicy,
    semantic_policy: SemanticPolicy,
    assistant: GenerativeAssistant | None = None,
) -> PairAssessment:
    """Assess one pair across D1–D7, plus D4q where D4 triggers it."""
    provider = assistant or UnavailableAssistant()
    assessments: list[DimensionAssessment] = []
    d4_state: str | None = None
    concept_resolution: ConceptResolution | None = None
    assistance_records: list[AssistanceRecord] = []

    for dimension in _ORDER:
        # D4q is conditional on D4. Assessing it otherwise would qualify a dimension that is
        # not incompatible.
        if dimension is DimensionId.D4Q and d4_state != semantic_policy.d4q_trigger_state:
            continue

        outcome = compare_dimension(dimension, context)
        state = policy.state_for(dimension, outcome.conclusion)

        if outcome.assistance is not None:
            assisted = outcome.assistance
            assistance_records.append(
                AssistanceRecord(
                    dimension=dimension,
                    resolved=assisted.resolved,
                    state=assisted.state,
                    skipped_reason=assisted.skipped_reason,
                    repetitions=assisted.stability.repetitions,
                    distinct_states=assisted.stability.distinct_states,
                    abstentions=assisted.stability.abstentions,
                    rejections=assisted.stability.rejections,
                    disagreements=assisted.stability.disagreements,
                    calls_served_from_cache=assisted.stability.cached,
                    calls_issued=assisted.stability.calls_issued,
                    router_version=assisted.router_version,
                )
            )

        if dimension is DimensionId.D4:
            d4_state = state
            # The workbook makes D4q conditional on D4, so the dependency is governed rather
            # than a leak. What travels is the *shape* of the incompatibility, which is what
            # deciding decisiveness needs; D4's verdict is not copied into D4q's answer.
            context = replace(context, value_domain=outcome.value_domain)
        if dimension is DimensionId.D1 and outcome.concept is not None:
            decision = outcome.concept
            concept_resolution = ConceptResolution(
                layer=decision.layer.value,
                rule_id=decision.rule_id,
                also_fired=decision.also_fired,
                owning_dimension=decision.owning_dimension,
                layers_attempted=decision.layers_attempted,
                layers_skipped=decision.layers_skipped,
                cached=decision.cached,
                comparator_version=decision.comparator_version,
            )

        assessments.append(
            DimensionAssessment(
                dimension=dimension,
                state=state,
                evidence_source=outcome.evidence_source,
                evidence_pointers=outcome.evidence,
                concise_reason=outcome.reason,
                missing_information=outcome.missing_information,
                method=outcome.method,
                rule_id=outcome.rule_id,
                model_or_rule_version=(
                    outcome.concept.comparator_version
                    if dimension is DimensionId.D1 and outcome.concept is not None
                    else COMPARISON_VERSION
                ),
                # D7 is contextual; the contract refuses to let it be marked determining.
                correspondence_determining=(
                    dimension is not DimensionId.D7 and outcome.conclusion is not Conclusion.UNKNOWN
                ),
            )
        )

    return PairAssessment(
        occurrence_id=context.normalised.occurrence_id,
        target_standard_id=context.item.standard_id,
        candidate_rank=candidate_rank,
        dimensions=DimensionAssessmentSet(
            occurrence_id=context.normalised.occurrence_id,
            target_standard_id=context.item.standard_id,
            assessments=tuple(assessments),
            d4q_trigger_state=semantic_policy.d4q_trigger_state,
        ),
        state_policy_version=policy.version,
        generative_assistant_used=provider.enabled,
        concept_resolution=concept_resolution,
        assistance=tuple(assistance_records),
    )


def _layers_available(resolver: D1Resolver) -> tuple[str, ...]:
    """Which D1 layers could have run. The denominator behind any coverage figure."""
    layers = [ConceptLayer.DETERMINISTIC.value]
    if resolver.classifier.capability().available:
        layers.append(ConceptLayer.LEARNED.value)
    if resolver.generator.enabled:
        layers.append(ConceptLayer.GENERATIVE.value)
    return tuple(layers)


def assess_run(
    normalised: NormalisationResult,
    retrieval: RetrievalRun,
    *,
    model: LoadedReferenceModel,
    imported: CanonicalImportResult | None = None,
    classification: ClassificationRun | None = None,
    policy: DimensionStatePolicy | None = None,
    semantic_policy: SemanticPolicy | None = None,
    assistant: GenerativeAssistant | None = None,
    concept_resolver: D1Resolver | None = None,
    judgement_assistant: JudgementAssistant | None = None,
    max_candidates: int = 1,
) -> ComparisonRun:
    """Assess the top candidates for every occurrence that retrieved any.

    ``max_candidates`` bounds how many candidates per occurrence are adjudicated. The bound is
    recorded implicitly in each assessment's ``candidate_rank``, so a reader can see that
    lower-ranked candidates were not considered rather than assuming they were rejected.
    """
    active_policy = policy or DimensionStatePolicy()
    active_policy.validate_against(model)
    active_semantic = semantic_policy or SemanticPolicy()
    provider = assistant or UnavailableAssistant()
    # Deterministic-only unless a caller supplies otherwise. The resolver holds the state
    # policy because layers 2 and 3 name workbook states and the comparator works in
    # conclusions; without it their answers could not be recorded.
    resolver = concept_resolver or D1Resolver(policy=active_policy)
    # Computed once per run: it is a pure function of the accepted readings in force, and it
    # travels onto every judgement request so a cached answer cannot outlive a change to one.
    policy_hash = scientific_policy_hash()

    normalised_by_id = {o.occurrence_id: o for o in normalised.occurrences}
    # D2 needs the owner's subject declaration and the source text that might name another
    # entity. Both come from the import; without it D2 simply stays unresolved.
    subject_scope = imported.subject_scope if imported else SubjectScope.UNKNOWN
    texts_by_id: dict[str, tuple[str, ...]] = (
        {
            o.occurrence_id: tuple(
                part
                for part in (
                    o.source_text_normalised or o.source_text_original,
                    o.source_section,
                    o.source_instruction,
                    o.source_description,
                )
                if part
            )
            for o in imported.occurrences
        }
        if imported
        else {}
    )
    classification_by_id = (
        {c.occurrence_id: c for c in classification.results} if classification else {}
    )
    concept_by_id = (
        {o.occurrence_id: concept_view_for(o) for o in imported.occurrences} if imported else {}
    )
    observation_by_id = (
        {
            o.occurrence_id: observation_view_for(o, normalised_by_id.get(o.occurrence_id))
            for o in imported.occurrences
        }
        if imported
        else {}
    )
    temporal_by_id = (
        {o.occurrence_id: temporal_view_for(o) for o in imported.occurrences} if imported else {}
    )

    assessments: list[PairAssessment] = []
    for result in retrieval.results:
        source = normalised_by_id.get(result.occurrence_id)
        if source is None:
            continue
        for candidate in result.candidates[:max_candidates]:
            item = model.item(candidate.standard_id)
            if item is None:
                continue
            assessments.append(
                assess_pair(
                    ComparisonContext(
                        normalised=source,
                        item=item,
                        model=model,
                        classification=classification_by_id.get(result.occurrence_id),
                        subject_scope=subject_scope,
                        source_texts=texts_by_id.get(result.occurrence_id, ()),
                        concept_view=concept_by_id.get(result.occurrence_id),
                        concept_resolver=resolver,
                        observation_view=observation_by_id.get(result.occurrence_id),
                        temporal_view=temporal_by_id.get(result.occurrence_id),
                        assistant=judgement_assistant,
                        state_policy=active_policy,
                        scientific_policy_hash=policy_hash,
                    ),
                    candidate_rank=candidate.rank,
                    policy=active_policy,
                    semantic_policy=active_semantic,
                    assistant=provider,
                )
            )

    return ComparisonRun(
        form_id=retrieval.form_id,
        assessments=tuple(assessments),
        state_policy_version=active_policy.version,
        generative_assistant_enabled=provider.enabled,
        generative_assistant_reason=provider.unavailable_reason,
        reference_model_version=model.binding.framework_version,
        assessed_at=datetime.now(UTC),
        concept_layers_available=_layers_available(resolver),
        assistance_available=bool(judgement_assistant and judgement_assistant.available),
        assistance_provider=(
            judgement_assistant.provider.identity.model_identifier
            if judgement_assistant and judgement_assistant.available
            else None
        ),
        assistance_unavailable_reason=(
            None
            if judgement_assistant and judgement_assistant.available
            else (
                judgement_assistant.provider.unavailable_reason
                if judgement_assistant
                else "no judgement assistant was supplied to this run"
            )
        ),
    )
