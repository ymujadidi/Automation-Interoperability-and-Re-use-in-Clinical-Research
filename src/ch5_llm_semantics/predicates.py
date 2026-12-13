"""Wrap the established correspondence deriver. Never reimplement predicates from prose."""

from __future__ import annotations

from typing import Any

from ch5_llm_semantics.errors import InstrumentOutputError, UnavailableAdapterError
from ch5_llm_semantics.schemas import AssessmentResponse, D4qWrapper, ExecutionStatus
from ovg_crf_mapper.contracts.dimensions import DimensionAssessment, DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import AssessmentMethod, DimensionId, EvidenceSource
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import (
    DERIVER_VERSION,
    PairDerivation,
    derive_for_pair,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.orchestrator import PairAssessment
from ovg_crf_mapper.semantic_comparison.states import DimensionStatePolicy

__all__ = [
    "PREDICATE_ADAPTER_VERSION",
    "PredicateOutcome",
    "apply_predicates",
    "validate_instrument_output",
]

PREDICATE_ADAPTER_VERSION = "ch5-predicate-adapter-1.0.0"


class PredicateOutcome:
    def __init__(
        self,
        *,
        status: ExecutionStatus,
        derivation: PairDerivation | None = None,
        invoked_predicates: tuple[str, ...] = (),
        error: str | None = None,
    ) -> None:
        self.status = status
        self.derivation = derivation
        self.invoked_predicates = invoked_predicates
        self.error = error
        self.adapter_version = PREDICATE_ADAPTER_VERSION
        self.deriver_version = DERIVER_VERSION

    def as_dict(self) -> dict[str, Any]:
        relation = None
        decision = None
        framework_gap = False
        if self.derivation is not None:
            relation = self.derivation.correspondence.relation
            decision = self.derivation.correspondence.decision_outcome.value
            framework_gap = self.derivation.correspondence.framework_gap
        return {
            "status": self.status.value,
            "relation": relation,
            "decision_outcome": decision,
            "framework_gap": framework_gap,
            "derivation_status": (
                self.derivation.derivation_status.value if self.derivation else None
            ),
            "invoked_predicates": list(self.invoked_predicates),
            "deriver_version": self.deriver_version,
            "adapter_version": self.adapter_version,
            "error": self.error,
        }


def validate_instrument_output(
    response: AssessmentResponse, *, d4q_trigger_state: str, visible_fact_ids: tuple[str, ...]
) -> ExecutionStatus | None:
    """Return a failure status, or None if the output may enter the deriver."""
    by_dim = {item.dimension: item for item in response.dimensions}
    d4 = by_dim["D4"]
    d4q = by_dim["D4q"]
    should_invoke = d4.state == d4q_trigger_state
    invoked = d4q.invocation is D4qWrapper.INVOKED
    if should_invoke != invoked:
        return ExecutionStatus.INSTRUMENT_OUTPUT_FAILURE
    visible = set(visible_fact_ids)
    for item in response.dimensions:
        if any(ref not in visible for ref in item.fact_refs):
            return ExecutionStatus.INVALID_EVIDENCE_POINTER
    return None


def apply_predicates(
    response: AssessmentResponse,
    *,
    model: LoadedReferenceModel | None,
    occurrence_id: str,
    target_standard_id: str,
    d4q_trigger_state: str,
    visible_fact_ids: tuple[str, ...],
) -> PredicateOutcome:
    failure = validate_instrument_output(
        response, d4q_trigger_state=d4q_trigger_state, visible_fact_ids=visible_fact_ids
    )
    if failure is not None:
        return PredicateOutcome(
            status=failure,
            error="instrument output cannot enter correspondence derivation",
        )
    if model is None:
        raise UnavailableAdapterError(
            "LoadedReferenceModel",
            "correspondence derivation",
            "Load the authorised workbook. Predicates are not replaced by a fallback.",
        )
    try:
        with use_reference_model(model):
            assessments = _as_assessments(
                response, occurrence_id=occurrence_id, target_standard_id=target_standard_id
            )
            pair = PairAssessment(
                occurrence_id=occurrence_id,
                target_standard_id=target_standard_id,
                candidate_rank=1,
                dimensions=DimensionAssessmentSet(
                    occurrence_id=occurrence_id,
                    target_standard_id=target_standard_id,
                    assessments=assessments,
                    d4q_trigger_state=d4q_trigger_state,
                ),
                state_policy_version=DimensionStatePolicy().version,
            )
            derivation = derive_for_pair(pair, model=model)
    except (ValueError, InstrumentOutputError) as error:
        return PredicateOutcome(status=ExecutionStatus.PREDICATE_FAILURE, error=str(error))
    invoked = tuple(derivation.correspondence.predicate_trace.evaluated_rules)
    return PredicateOutcome(
        status=ExecutionStatus.VALID,
        derivation=derivation,
        invoked_predicates=invoked,
    )


def _as_assessments(
    response: AssessmentResponse, *, occurrence_id: str, target_standard_id: str
) -> tuple[DimensionAssessment, ...]:
    items: list[DimensionAssessment] = []
    for output in response.dimensions:
        if output.dimension == "D4q" and output.invocation is D4qWrapper.NOT_INVOKED:
            continue
        if output.state is None:
            raise InstrumentOutputError(f"{output.dimension} has no state")
        items.append(
            DimensionAssessment(
                dimension=DimensionId(output.dimension),
                state=output.state,
                evidence_source=EvidenceSource.JUDGEMENT,
                method=AssessmentMethod.CONSTRAINED_LLM,
                concise_reason=output.justification,
                correspondence_determining=output.dimension != "D7",
            )
        )
    return tuple(items)
