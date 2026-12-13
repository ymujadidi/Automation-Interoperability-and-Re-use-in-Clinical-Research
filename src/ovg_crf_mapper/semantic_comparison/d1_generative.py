"""Layer 3: the constrained generative fallback, for unresolved D1 cases only.

Optional, disabled unless explicitly configured, and local by default. No provider is wired
in, and nothing here makes a network call.

The prohibitions the stage specification lists are enforced **structurally**, not by prompt:

================================================  ==================================================
A generative model may not…                       …because
================================================  ==================================================
invent a reference item                           ``referenced_standard_id`` must equal the id it
                                                  was asked about, checked after parsing
change workbook vocabulary                        ``state`` is checked against the loaded model's
                                                  D1 vocabulary (DL-011)
choose a semantic correspondence relation         no relation field exists, and a payload carrying
                                                  one is rejected by name
determine transformation                          same: rejected by name
approve its own output                            same: rejected by name
================================================  ==================================================

Anything that fails becomes ``unknown``. Output is **never repaired** — a repaired proposal is
an assertion nobody made — and the raw text is retained for audit.

The schema follows the workbook's own ``LLM_Output_Schema`` sheet, narrowed to D1. It is a
sibling of :mod:`llm_provider`, which serves the same role for dimensions generally; this
module exists separately because D1's prompt may contain only the concept view, and mixing the
two would make it easy to hand a concept model a value set by accident.
"""

from __future__ import annotations

import json
from typing import Protocol, runtime_checkable

from pydantic import Field, ValidationError, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.provenance.hashing import canonical_json
from ovg_crf_mapper.semantic_comparison.d1_evidence import ConceptEvidence
from ovg_crf_mapper.semantic_comparison.d1_learned import build_pair_features

__all__ = [
    "D1_PROMPT_SCHEMA_VERSION",
    "FORBIDDEN_KEYS",
    "ConceptGenerator",
    "ConceptGeneratorUnavailableError",
    "ConceptProposal",
    "ConceptProposalRejection",
    "UnavailableConceptGenerator",
    "build_concept_prompt",
    "load_concept_generator",
    "validate_concept_proposal",
]

#: Bumped when the prompt or the response schema changes. Recorded on every proposal and
#: part of the decision cache key: a decision made under a different schema is a different
#: decision, even from the same model.
D1_PROMPT_SCHEMA_VERSION = "d1-concept-prompt-schema-1.0.0"

#: Keys that must never appear in a D1 response. Each corresponds to a decision the model is
#: forbidden to make. ``extra="forbid"`` would reject them anyway; they are named here so the
#: rejection says *which prohibition* was breached rather than "unexpected field".
FORBIDDEN_KEYS: dict[str, str] = {
    "relation": "a model may not choose the semantic correspondence relation",
    "semantic_relation": "a model may not choose the semantic correspondence relation",
    "correspondence": "a model may not choose the semantic correspondence relation",
    "correspondence_relation": "a model may not choose the semantic correspondence relation",
    "transformation": "a model may not determine transformation",
    "transformation_rule": "a model may not determine transformation",
    "transformation_rule_id": "a model may not determine transformation",
    "transformation_outcome": "a model may not determine transformation",
    "approved": "a model may not approve its own output",
    "approval": "a model may not approve its own output",
    "review_status": "a model may not approve its own output",
    "decision": "a model may not approve its own output",
    "decision_outcome": "a model may not approve its own output",
    "link_status": "a model may not approve its own output",
    "new_reference_item": "a model may not invent a reference item",
    "proposed_reference_item": "a model may not invent a reference item",
}


class ConceptGeneratorUnavailableError(RuntimeError):
    """The generative fallback was enabled and no provider can serve it.

    Raised rather than degrading to abstention, for the same reason the learned layer raises:
    a deployment that asked for the fallback and quietly did not get it would read its own
    unknown rate as a fact about the data.
    """


class ConceptProposalRejection(Contract):
    """Why a generative proposal was not used. The raw output is kept, never repaired."""

    reason: str = Field(min_length=1)
    raw_output: str | None = None
    #: Which prohibition or check the output failed, for the audit trail.
    breached: str | None = None


class ConceptProposal(Contract):
    """A generative model's D1 proposal for one pair.

    Carries exactly the six things the stage specification requires, and — because
    ``Contract`` forbids extra fields — nothing else.
    """

    #: A workbook D1 state. Checked against the loaded model before it is admitted.
    state: str = Field(min_length=1)
    evidence: tuple[EvidencePointer, ...] = ()
    reason: str = Field(
        min_length=1,
        description="Concise and evidence-grounded. Never hidden chain-of-thought.",
    )
    missing_information: tuple[str, ...] = ()
    model_identifier: str = Field(min_length=1)
    prompt_schema_version: str = Field(min_length=1)
    #: The item the model was asked about. Must match; this is what stops it answering about
    #: an item it made up.
    referenced_standard_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _a_proposal_must_cite_evidence(self) -> ConceptProposal:
        if not self.evidence:
            raise ValueError(
                "a generative D1 proposal must cite the text it rested on. A concept "
                "judgement supported only by the model's say-so is not admissible."
            )
        return self


@runtime_checkable
class ConceptGenerator(Protocol):
    """A locally executed, constrained generative model, consulted for D1 only."""

    @property
    def enabled(self) -> bool: ...

    @property
    def unavailable_reason(self) -> str | None: ...

    @property
    def model_identifier(self) -> str: ...

    def propose(self, prompt: str, permitted_states: frozenset[str]) -> str:
        """Return raw JSON. Validation happens in :func:`validate_concept_proposal`.

        Raw on purpose: a provider that validated its own output would be deciding what
        counts as admissible, which is the pipeline's job and not the provider's.
        """
        ...


class UnavailableConceptGenerator:
    """The generative fallback in force today: none."""

    def __init__(
        self, reason: str = "no generative concept model is configured or enabled"
    ) -> None:
        self._reason = reason

    @property
    def enabled(self) -> bool:
        return False

    @property
    def unavailable_reason(self) -> str | None:
        return self._reason

    @property
    def model_identifier(self) -> str:
        return "unavailable"

    def propose(
        self, prompt: str, permitted_states: frozenset[str]
    ) -> str:  # pragma: no cover - never called while disabled
        raise RuntimeError("the generative concept model is disabled and must not be called")


def build_concept_prompt(evidence: ConceptEvidence, permitted: frozenset[str]) -> str:
    """The prompt payload for one unresolved pair.

    Built from :func:`build_pair_features`, so a generative model sees exactly what a learned
    comparator would see and no more. Canonical JSON, so the same pair produces the same
    prompt byte for byte — which is what makes a cached decision reusable.
    """
    return canonical_json(
        {
            "task": (
                "Decide the D1 concept relationship between the source field and the "
                "reference item. D1 concerns only which proposition is collected. Do not "
                "consider value domains, timing, applicability, subject or usage context: "
                "other dimensions compare those, and repeating them here double-counts."
            ),
            "permitted_states": sorted(permitted),
            "response_schema": {
                "state": "one of permitted_states",
                "evidence": [{"side": "source|reference", "attribute": "…", "quote": "…"}],
                "reason": "concise, grounded in the quoted evidence",
                "missing_information": ["what could not be established"],
                "model_identifier": "…",
                "prompt_schema_version": D1_PROMPT_SCHEMA_VERSION,
                "referenced_standard_id": evidence.standard_id,
            },
            "prohibitions": sorted(set(FORBIDDEN_KEYS.values())),
            "pair": build_pair_features(evidence).model_dump(mode="json"),
        }
    )


def validate_concept_proposal(
    raw: str,
    *,
    evidence: ConceptEvidence,
    permitted: frozenset[str],
) -> ConceptProposal | ConceptProposalRejection:
    """Validate raw generative output, or reject it.

    Returns a rejection rather than raising: a bad proposal degrades one pair's D1 to
    `unknown` and is recorded, instead of failing a batch of five hundred.
    """
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as error:
        return ConceptProposalRejection(
            reason=f"the response was not valid JSON: {error}",
            raw_output=raw[:2000] if isinstance(raw, str) else None,
            breached="schema",
        )

    if not isinstance(parsed, dict):
        return ConceptProposalRejection(
            reason="the response was not a JSON object",
            raw_output=raw[:2000],
            breached="schema",
        )

    # Named prohibitions first, so the rejection says which rule was breached rather than
    # reporting a generic "unexpected field".
    for key in parsed:
        breach = FORBIDDEN_KEYS.get(str(key).casefold())
        if breach is not None:
            return ConceptProposalRejection(
                reason=f"the response contained {key!r}: {breach}",
                raw_output=raw[:2000],
                breached=breach,
            )

    try:
        proposal = ConceptProposal.model_validate(parsed)
    except ValidationError as error:
        return ConceptProposalRejection(
            reason=(
                f"the response did not match the required schema: "
                f"{error.error_count()} validation error(s)"
            ),
            raw_output=raw[:2000],
            breached="schema",
        )

    if proposal.referenced_standard_id != evidence.standard_id:
        return ConceptProposalRejection(
            reason=(
                f"the response is about {proposal.referenced_standard_id!r} but "
                f"{evidence.standard_id!r} was asked about; a model may not invent or "
                "substitute a reference item"
            ),
            raw_output=raw[:2000],
            breached=FORBIDDEN_KEYS["new_reference_item"],
        )

    if proposal.state not in permitted:
        return ConceptProposalRejection(
            reason=(
                f"state {proposal.state!r} is not a permitted D1 state in the loaded "
                "reference model; a model may not create workbook vocabulary (DL-011)"
            ),
            raw_output=raw[:2000],
            breached="a model may not change workbook vocabulary",
        )

    if proposal.prompt_schema_version != D1_PROMPT_SCHEMA_VERSION:
        return ConceptProposalRejection(
            reason=(
                f"the response declares prompt schema {proposal.prompt_schema_version!r}, "
                f"but {D1_PROMPT_SCHEMA_VERSION!r} was issued; a decision made under another "
                "schema is not this decision"
            ),
            raw_output=raw[:2000],
            breached="schema",
        )

    return proposal


def load_concept_generator(*, enabled: bool, provider: str | None = None) -> ConceptGenerator:
    """Load the generative fallback, or fail closed.

    Disabled is the normal state and returns the unavailable provider. Enabled with no
    accepted provider raises: there is no third behaviour in which the run continues while
    quietly not doing what it was configured to do.
    """
    if not enabled:
        return UnavailableConceptGenerator()
    raise ConceptGeneratorUnavailableError(
        f"the D1 generative fallback is enabled (provider {provider!r}) but no accepted "
        "provider is implemented. No substitute model will be used; disable "
        "`d1.generative_fallback` to run without the fallback."
    )
