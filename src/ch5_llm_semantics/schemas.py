"""Typed request, response, and run contracts for the experiment."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ch5_llm_semantics.config import REQUIRED_DIMENSIONS, Condition

__all__ = [
    "ArmRendering",
    "AssessmentRequest",
    "AssessmentResponse",
    "CaseLedgerEntry",
    "ClassificationReferenceRecord",
    "D4qWrapper",
    "DimensionOutput",
    "EvidenceFact",
    "ExecutionStatus",
    "InferenceBundle",
    "ProviderCallResult",
    "ReferenceRecord",
    "ReferenceStatus",
    "ReviewerStream",
    "RunState",
    "TransportStatus",
]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RunState(StrEnum):
    DRAFT = "draft"
    PILOT = "pilot"
    READY_FOR_APPROVAL = "ready_for_approval"
    FROZEN = "frozen"
    EXECUTING = "executing"
    PREDICTIONS_LOCKED = "predictions_locked"
    ANALYSED = "analysed"


class TransportStatus(StrEnum):
    OK = "ok"
    REFUSAL = "refusal"
    MALFORMED = "malformed"
    TRUNCATED = "truncated"
    INCOMPLETE = "incomplete"
    RATE_LIMIT = "rate_limit"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    UNSUPPORTED_PARAMETER = "unsupported_parameter"
    SCHEMA_FAILURE = "schema_failure"
    UNAUTHORISED = "unauthorised"
    SKIPPED = "skipped"


class ExecutionStatus(StrEnum):
    VALID = "valid"
    INSTRUMENT_OUTPUT_FAILURE = "instrument_output_failure"
    INVALID_EVIDENCE_POINTER = "invalid_evidence_pointer"
    PREDICATE_FAILURE = "predicate_failure"
    PREDICATE_UNAVAILABLE = "predicate_unavailable"
    TRANSPORT_FAILURE = "transport_failure"
    REFUSAL = "refusal"


class D4qWrapper(StrEnum):
    INVOKED = "invoked"
    NOT_INVOKED = "not_invoked"


class ReviewerStream(StrEnum):
    A = "A"
    B = "B"
    JOINT = "joint"


class ReferenceStatus(StrEnum):
    OK = "ok"
    REFERENCE_DISAGREEMENT = "reference_disagreement"
    MISSING_DERIVATION = "missing_derivation"
    SOURCE_EVIDENCE_MISMATCH = "source_evidence_mismatch"
    MISSING_SOURCE = "missing_source"


class EvidenceFact(_Frozen):
    """One canonical source fact. Identifiers in prompts are opaque."""

    fact_id: str = Field(min_length=1)
    object: str = Field(min_length=1)
    property: str = Field(min_length=1)
    value: Any
    value_type: str
    origin: str
    evidence_category: str
    source_locator: str
    availability: str
    w_visible: bool
    fs_visible: bool


class ArmRendering(_Frozen):
    condition: Condition
    text: str
    fact_ids: tuple[str, ...]
    field_manifest: tuple[str, ...]
    character_count: int
    token_count_estimate: int
    rendering_hash: str
    truncated: bool = False


class AssessmentRequest(_Frozen):
    """One independent model request. Contains no gold labels or other arms."""

    pair_id: str
    condition: Condition
    model_revision: str
    repetition: int = Field(ge=0)
    prompt_version: str
    schema_version: str
    source_projection: ArmRendering
    reference_candidate: dict[str, Any]
    instrument: dict[str, Any]
    visible_fact_ids: tuple[str, ...]
    request_hash: str
    source_hash: str
    reference_hash: str


class DimensionOutput(_Frozen):
    dimension: str
    invocation: D4qWrapper | None = None
    state: str | None = None
    evidence_category: str | None = None
    fact_refs: tuple[str, ...] = ()
    justification: str | None = None

    @model_validator(mode="after")
    def _d4q_null_state_when_not_invoked(self) -> DimensionOutput:
        if self.dimension != "D4q":
            if self.invocation is not None:
                raise ValueError("invocation wrappers apply only to D4q")
            if not self.state:
                raise ValueError(f"{self.dimension} requires a state")
            return self
        if self.invocation is D4qWrapper.NOT_INVOKED:
            if self.state is not None:
                raise ValueError("non-invoked D4q must have a null state, not unknown")
        elif self.invocation is D4qWrapper.INVOKED and not self.state:
            raise ValueError("invoked D4q requires a state")
        return self


class AssessmentResponse(_Frozen):
    dimensions: tuple[DimensionOutput, ...]

    @model_validator(mode="after")
    def _required_dimensions_once(self) -> AssessmentResponse:
        seen = [item.dimension for item in self.dimensions]
        if tuple(seen) != REQUIRED_DIMENSIONS and set(seen) != set(REQUIRED_DIMENSIONS):
            missing = [name for name in REQUIRED_DIMENSIONS if name not in seen]
            extra = [name for name in seen if name not in REQUIRED_DIMENSIONS]
            if missing or extra or len(seen) != len(set(seen)):
                raise ValueError(
                    f"response must contain each required dimension once; missing={missing} "
                    f"extra={extra} duplicates={[n for n in seen if seen.count(n) > 1]}"
                )
        if "D7" in seen:
            raise ValueError("D7 is disabled and must not appear in the assessment")
        return self


class ProviderCallResult(_Frozen):
    transport_status: TransportStatus
    raw_text: str | None = None
    parsed: AssessmentResponse | None = None
    provider: str
    requested_model: str
    returned_model: str | None = None
    request_id: str | None = None
    usage: dict[str, Any] = Field(default_factory=dict)
    response_hash: str | None = None
    error: str | None = None
    attempt: int = 1
    started_at: datetime | None = None
    ended_at: datetime | None = None


class InferenceBundle(_Frozen):
    """What the inference process may read. No human reference, strata, or other arms."""

    pair_id: str
    source_version: str | None = None
    reference_version: str | None = None
    candidate: dict[str, Any]
    inventory_hash: str
    renderings: dict[str, ArmRendering]
    prompt_hash: str
    schema_hash: str


class ReferenceRecord(_Frozen):
    """Human reference. Scoring-only; never imported by the inference runner."""

    pair_id: str
    evidence_scope: str
    source_version: str | None = None
    reference_version: str | None = None
    dimensions: dict[str, str | None]
    d4q_invocation: str
    d4q_state: str | None = None
    derived_outcome: str | None = None
    decision_outcome: str
    reviewer_provenance: dict[str, Any] = Field(default_factory=dict)
    freeze_hash: str
    reviewer_stream: ReviewerStream | None = None
    analysis_id: str | None = None
    raw_d4q_state: str | None = None
    reference_status: ReferenceStatus = ReferenceStatus.OK
    d7_state: str | None = None
    target_standard_id: str | None = None


class ClassificationReferenceRecord(_Frozen):
    """Occurrence-level human classification. Secondary; never a semantic gold label."""

    analysis_id: str
    reviewer_stream: ReviewerStream
    role: str | None = None
    domain_primary: str | None = None
    intent: str | None = None
    role_decision_basis: str | None = None
    domain_decision_basis: str | None = None
    intent_decision_basis: str | None = None
    reference_decision: str | None = None
    freeze_hash: str
    reviewer_provenance: dict[str, Any] = Field(default_factory=dict)


class CaseLedgerEntry(_Frozen):
    pair_id: str
    inclusion: str
    exclusion_reason: str | None = None
    duplicate_group: str | None = None
    lineage_id: str | None = None
    prior_exposure: str = "unknown"
    reviewer_provenance: str | None = None
    source_occurrence_id: str | None = None
    reference_id: str | None = None
    study: str | None = None
    platform: str | None = None
    form_design_lineage: str | None = None
