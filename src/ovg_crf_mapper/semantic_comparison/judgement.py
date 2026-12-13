"""Stage 18 — the common interface for constrained model-assisted dimension judgement.

**One dimension state per call, and nothing else.** A provider is asked a single, narrow
question — "what is D3 for this pair?" — and may answer with a state from the workbook's
vocabulary for *that* dimension, or abstain. There is deliberately no generic "adjudicate this
pair" prompt: a question broad enough to invite a relation is a question that will eventually
get one.

**What a response may never carry**, enforced structurally rather than by prompt:

======================================  =============================================
Prohibited                              How it is refused
======================================  =============================================
``conformsTo`` / ``refines`` /          the four relation tokens are scanned for in
``closeMatch`` / ``doesNotMatch``       the whole payload, and any occurrence rejects
a transformation outcome                rejected by key name
a reference-model modification          rejected by key name; the referenced item must
                                        be the one that was asked about
an approval or review status            rejected by key name
another dimension's conclusion          the response schema has one ``state`` field,
                                        checked against *this* dimension's permitted
                                        values, and ``extra="forbid"`` refuses the rest
======================================  =============================================

**Provider-neutral.** No vendor name appears in this module or in any contract it defines.
:class:`ProviderIdentity` records whatever the deployment is actually running, and every field
of it is part of the cache key — a decision made by a different model, at a different
temperature, under a different prompt version, is a different decision.

**Deterministic where the provider allows it.** ``temperature`` defaults to 0 and the schema
and prompt versions are fixed constants. Whatever sampling parameters remain are recorded
verbatim rather than assumed away.

**No provider is bundled or selected.** :func:`load_judgement_provider` returns an unavailable
provider when none is configured, and raises when one is configured and cannot be used. It
never downloads, discovers or chooses a model.
"""

from __future__ import annotations

import json
from typing import Protocol, runtime_checkable

from pydantic import Field, ValidationError, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.contracts.enums import DimensionId
from ovg_crf_mapper.provenance.hashing import canonical_json, hash_mapping

__all__ = [
    "ASSISTED_DIMENSIONS",
    "FORBIDDEN_RESPONSE_KEYS",
    "JUDGEMENT_PROMPT_VERSION",
    "JUDGEMENT_SCHEMA_VERSION",
    "RELATION_TOKENS",
    "JudgementRejection",
    "JudgementRequest",
    "JudgementResponse",
    "ProviderIdentity",
    "ProviderUnavailableError",
    "SemanticJudgementProvider",
    "UnavailableJudgementProvider",
    "load_judgement_provider",
    "validate_response",
]

#: The response schema. Bumped when the shape of a response changes; part of the cache key,
#: because a decision made under another schema is not this decision.
JUDGEMENT_SCHEMA_VERSION = "semantic-judgement-schema-1.0.0"

#: The prompt template set. Bumped when any dimension's prompt wording changes. Also part of
#: the cache key: the same model asked a different question gives a different answer.
JUDGEMENT_PROMPT_VERSION = "semantic-judgement-prompts-1.0.0"

#: The dimensions model assistance may be asked about. D2, D4, D4q and D7 are absent: D4 and
#: D4q are structural and deterministic, D2 is a declaration by the source owner (DL-054), and
#: D7 never enters correspondence.
ASSISTED_DIMENSIONS: tuple[DimensionId, ...] = (
    DimensionId.D1,
    DimensionId.D3,
    DimensionId.D5,
    DimensionId.D6,
)

#: The four correspondence relations. Their appearance anywhere in a response is a refusal:
#: these are unambiguous tokens, so scanning for them costs no false positives.
RELATION_TOKENS: frozenset[str] = frozenset({"conformsto", "refines", "closematch", "doesnotmatch"})

#: Response keys that would carry a decision a model may not make.
FORBIDDEN_RESPONSE_KEYS: dict[str, str] = {
    "relation": "a model may not output a semantic correspondence relation",
    "semantic_relation": "a model may not output a semantic correspondence relation",
    "correspondence": "a model may not output a semantic correspondence relation",
    "correspondence_relation": "a model may not output a semantic correspondence relation",
    "transformation": "a model may not output a transformation outcome",
    "transformation_rule": "a model may not output a transformation outcome",
    "transformation_rule_id": "a model may not output a transformation outcome",
    "transformation_outcome": "a model may not output a transformation outcome",
    "reference_item": "a model may not modify the reference model",
    "new_reference_item": "a model may not modify the reference model",
    "proposed_reference_item": "a model may not modify the reference model",
    "reference_model": "a model may not modify the reference model",
    "approved": "a model may not set an approval status",
    "approval": "a model may not set an approval status",
    "approval_status": "a model may not set an approval status",
    "review_status": "a model may not set an approval status",
    "decision": "a model may not set an approval status",
    "decision_outcome": "a model may not set an approval status",
    "link_status": "a model may not set an approval status",
}


class ProviderUnavailableError(RuntimeError):
    """A provider was configured and cannot be used.

    Raised rather than swallowed. A deployment that asked for model assistance and silently
    received abstentions would read the resulting unknown rate as a property of its data.
    """


class ProviderIdentity(Contract):
    """Everything about the provider that could change an answer.

    Every field is part of the cache key. That is the point of recording them: two answers
    produced under different sampling settings are two different answers, and a cache that
    conflated them would serve one run's decision to another run's provenance.
    """

    provider: str = Field(min_length=1, description="Deployment name. Never a vendor constant.")
    model_identifier: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    prompt_version: str = JUDGEMENT_PROMPT_VERSION
    schema_version: str = JUDGEMENT_SCHEMA_VERSION
    #: 0 by default. Determinism is requested; whether the provider honours it is recorded
    #: rather than assumed (see `deterministic_claimed`).
    temperature: float = Field(default=0.0, ge=0.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    seed: int | None = None
    #: Everything else the provider was configured with, verbatim. Recorded because a
    #: parameter nobody wrote down is a parameter nobody can reproduce.
    sampling_parameters: dict[str, str] = Field(default_factory=dict)
    #: False where the provider states it cannot guarantee identical output for identical
    #: input. Reported; never silently treated as if it were true.
    deterministic_claimed: bool = True
    local_only: bool = True

    def digest(self) -> str:
        return hash_mapping(self.model_dump(mode="json"))


class JudgementRequest(Contract):
    """One dimension-specific question about one pair.

    The evidence is a mapping of named, dimension-authorised fields. It is built by the
    dimension's own request builder from that dimension's evidence view, so a provider cannot
    be shown something the deterministic comparator would not have looked at.
    """

    dimension: DimensionId
    schema_version: str = JUDGEMENT_SCHEMA_VERSION
    prompt_version: str = JUDGEMENT_PROMPT_VERSION
    #: The loaded workbook's vocabulary for this dimension. The provider does not own it.
    permitted_states: tuple[str, ...] = Field(min_length=2)
    #: Named evidence fields, dimension-authorised only.
    evidence: dict[str, str] = Field(default_factory=dict)
    question: str = Field(min_length=1)
    occurrence_id: str = Field(min_length=1)
    standard_id: str = Field(min_length=1)
    source_digest: str = Field(min_length=1)
    reference_digest: str = Field(min_length=1)
    scientific_policy_hash: str = Field(min_length=1)

    @model_validator(mode="after")
    def _only_assisted_dimensions(self) -> JudgementRequest:
        if self.dimension not in ASSISTED_DIMENSIONS:
            raise ValueError(
                f"{self.dimension.value} is not a dimension model assistance may be asked "
                "about: D4 and D4q are structural, D2 is a source-owner declaration, and D7 "
                "never enters correspondence."
            )
        return self

    def prompt(self) -> str:
        """The payload sent to the provider. Canonical JSON, so it is byte-stable."""
        return canonical_json(
            {
                "question": self.question,
                "dimension": self.dimension.value,
                "permitted_states": sorted(self.permitted_states),
                "response_schema": {
                    "state": "one of permitted_states, or 'unknown'",
                    "concise_reason": "short, grounded in the quoted evidence",
                    "source_evidence": [{"attribute": "…", "quote": "…"}],
                    "reference_evidence": [{"attribute": "…", "quote": "…"}],
                    "missing_information": ["what could not be established"],
                    "model_identifier": "…",
                    "prompt_version": self.prompt_version,
                    "schema_version": self.schema_version,
                    "referenced_standard_id": self.standard_id,
                },
                "prohibitions": sorted(
                    {
                        *FORBIDDEN_RESPONSE_KEYS.values(),
                        "do not state a conclusion about any other dimension",
                    }
                ),
                "evidence": self.evidence,
            }
        )

    def digest(self) -> str:
        return hash_mapping(
            {
                "dimension": self.dimension.value,
                "schema_version": self.schema_version,
                "prompt_version": self.prompt_version,
                "source_digest": self.source_digest,
                "reference_digest": self.reference_digest,
                "scientific_policy_hash": self.scientific_policy_hash,
                "evidence": self.evidence,
                "question": self.question,
            }
        )


class JudgementResponse(Contract):
    """A validated provider answer for one dimension of one pair.

    No relation field, no transformation field, no approval field — and ``extra="forbid"``,
    so a payload carrying one is refused rather than trimmed.
    """

    dimension: DimensionId
    #: A workbook state for this dimension, or None to abstain.
    state: str | None = None
    concise_reason: str = Field(min_length=1)
    source_evidence: tuple[EvidencePointer, ...] = ()
    reference_evidence: tuple[EvidencePointer, ...] = ()
    missing_information: tuple[str, ...] = ()
    model_identifier: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    schema_version: str = Field(min_length=1)
    referenced_standard_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _a_state_needs_both_sides_of_the_evidence(self) -> JudgementResponse:
        """A comparison rests on both sides, so a proposal must quote both.

        Without this the interface would accept "incompatible, because the source says X" with
        nothing about the reference item — which is an assertion about one artefact dressed as
        a comparison of two.
        """
        if self.state is not None and not (self.source_evidence and self.reference_evidence):
            raise ValueError(
                "a proposed dimension state must cite evidence from the source *and* from the "
                "reference item; a comparison supported by only one side is not a comparison."
            )
        return self

    @model_validator(mode="after")
    def _an_abstention_says_what_is_missing(self) -> JudgementResponse:
        if self.state is None and not self.missing_information:
            raise ValueError(
                "an abstention must record what could not be established; an abstention with "
                "no stated gap gives a reviewer nothing to resolve."
            )
        return self

    @property
    def abstained(self) -> bool:
        return self.state is None


class JudgementRejection(Contract):
    """Why a provider answer was not used. The raw output is retained, never repaired."""

    dimension: DimensionId
    reason: str = Field(min_length=1)
    raw_output: str | None = None
    #: Which prohibition or check the output failed, for the audit trail.
    breached: str | None = None


@runtime_checkable
class SemanticJudgementProvider(Protocol):
    """A constrained model, asked one dimension question at a time.

    **One pair per call, by construction.** The interface has no batch method, so there is no
    way to hand a provider a corpus. That is the structural half of "never submit the full
    corpus in one request"; the configured concurrency cap is the operational half.
    """

    @property
    def available(self) -> bool: ...

    @property
    def unavailable_reason(self) -> str | None: ...

    @property
    def identity(self) -> ProviderIdentity: ...

    def supports(self, dimension: DimensionId) -> bool:
        """Whether this provider will answer for a dimension at all."""
        ...

    def judge(self, request: JudgementRequest) -> str:
        """Return raw JSON for one request.

        Raw on purpose. A provider that validated its own output would be deciding what counts
        as admissible, which is the pipeline's job.
        """
        ...


class UnavailableJudgementProvider:
    """The provider in force today: none.

    Named for what it is rather than quietly abstaining from a real-looking implementation. A
    reader of a run's output can tell "no provider was configured" from "a provider ran and
    could not decide", and only the second is a fact about the data.
    """

    def __init__(self, reason: str | None = None) -> None:
        self._reason = reason or (
            "no semantic judgement provider is configured; no model has been accepted for "
            "this task, and none will be downloaded or selected automatically"
        )

    @property
    def available(self) -> bool:
        return False

    @property
    def unavailable_reason(self) -> str | None:
        return self._reason

    @property
    def identity(self) -> ProviderIdentity:
        return ProviderIdentity(
            provider="unavailable",
            model_identifier="unavailable",
            model_version="unavailable",
            deterministic_claimed=False,
        )

    def supports(self, dimension: DimensionId) -> bool:
        return False

    def judge(self, request: JudgementRequest) -> str:  # pragma: no cover - never called
        raise RuntimeError("no judgement provider is configured and none may be called")


def load_judgement_provider(
    *, enabled: bool, provider: str | None = None, endpoint: str | None = None
) -> SemanticJudgementProvider:
    """Load the configured provider, or fail closed.

    Three behaviours and no fourth:

    * disabled — the unavailable provider, and the run records that assistance was off;
    * enabled with no accepted provider — :class:`ProviderUnavailableError`;
    * enabled with an accepted provider — that provider.

    The third case has no implementation because no provider has been accepted for this task.
    Stage 18 is therefore scientifically **partial** by design rather than by omission, and it
    says so rather than reaching for whatever model happens to be installed.
    """
    if not enabled:
        return UnavailableJudgementProvider()
    raise ProviderUnavailableError(
        f"semantic judgement assistance is enabled (provider {provider!r}, endpoint "
        f"{endpoint!r}) but no accepted provider implementation exists. No model will be "
        "downloaded or selected automatically. Disable `judgement.enabled` to run with the "
        "deterministic comparators alone."
    )


def validate_response(
    raw: str,
    *,
    request: JudgementRequest,
    identity: ProviderIdentity,
) -> JudgementResponse | JudgementRejection:
    """Validate raw provider output against the schema, the vocabulary and the prohibitions.

    Returns a rejection rather than raising, so a bad answer degrades one dimension of one pair
    to `unknown` instead of failing a batch. Output is **never repaired**: a repaired answer is
    an assertion nobody made.
    """

    def reject(reason: str, breached: str | None = None) -> JudgementRejection:
        return JudgementRejection(
            dimension=request.dimension,
            reason=reason,
            raw_output=raw[:2000] if isinstance(raw, str) else None,
            breached=breached,
        )

    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as error:
        return reject(f"the response was not valid JSON: {error}", "schema")
    if not isinstance(parsed, dict):
        return reject("the response was not a JSON object", "schema")

    # Prohibited keys first, so a rejection names which rule was breached.
    for key in parsed:
        breach = FORBIDDEN_RESPONSE_KEYS.get(str(key).casefold())
        if breach is not None:
            return reject(f"the response contained {key!r}: {breach}", breach)

    # A relation token anywhere in the payload — including inside a reason — is a refusal.
    # The four are unambiguous, so this costs no legitimate answer.
    flattened = json.dumps(parsed).casefold()
    for token in sorted(RELATION_TOKENS):
        if token in flattened:
            return reject(
                f"the response mentions the correspondence relation {token!r}; a model may not "
                "output or reason toward a relation, which is derived from the full dimension "
                "set by the workbook's predicates",
                "a model may not output a semantic correspondence relation",
            )

    try:
        response = JudgementResponse.model_validate({**parsed, "dimension": request.dimension})
    except ValidationError as error:
        return reject(
            f"the response did not match the required schema: {error.error_count()} "
            "validation error(s)",
            "schema",
        )

    if response.referenced_standard_id != request.standard_id:
        return reject(
            f"the response is about {response.referenced_standard_id!r} but "
            f"{request.standard_id!r} was asked about; a model may not substitute or invent a "
            "reference item",
            FORBIDDEN_RESPONSE_KEYS["new_reference_item"],
        )
    if response.schema_version != request.schema_version:
        return reject(
            f"the response declares schema {response.schema_version!r} but "
            f"{request.schema_version!r} was issued",
            "schema",
        )
    if response.prompt_version != request.prompt_version:
        return reject(
            f"the response declares prompt {response.prompt_version!r} but "
            f"{request.prompt_version!r} was issued",
            "schema",
        )
    if response.model_identifier != identity.model_identifier:
        return reject(
            f"the response claims model {response.model_identifier!r} but the configured "
            f"provider is {identity.model_identifier!r}",
            "schema",
        )
    if response.state is not None and response.state not in request.permitted_states:
        return reject(
            f"state {response.state!r} is not a permitted {request.dimension.value} state in "
            "the loaded reference model; a model may not create workbook vocabulary (DL-011)",
            "a model may not change workbook vocabulary",
        )
    return response
