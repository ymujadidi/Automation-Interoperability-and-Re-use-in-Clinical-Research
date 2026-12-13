"""The constrained generative-model provider interface.

Optional, local by default, and **disabled unless explicitly configured**. No cloud calls are
enabled by default (``DESIGN_RULES.md``), and none are made here.

What such a model may do, per plan Stage 9, is propose a dimension state with evidence
pointers and explicit missing information, in a strict JSON schema. What it may never do:

* create a new reference item;
* create a new dimension state;
* select the final correspondence relation;
* create a transformation rule;
* reinterpret missing evidence as absence;
* approve its own output.

Every one of those is enforced here rather than trusted to a prompt. Output that fails
validation becomes ``needs_review``; it is never repaired.

The response schema follows the workbook's own ``LLM_Output_Schema`` sheet, which specifies
this contract — so it is read from the framework rather than invented.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.contracts.enums import DimensionId

__all__ = [
    "DimensionProposal",
    "GenerativeAssistant",
    "ProposalRejection",
    "UnavailableAssistant",
    "validate_proposal",
]


class ProposalRejection(BaseModel):
    """Why a generative proposal was not used."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: str = Field(min_length=1)
    raw_output: str | None = Field(
        default=None, description="The provider's output, retained for audit. Never repaired."
    )


class DimensionProposal(BaseModel):
    """A proposed dimension state, with the evidence behind it.

    Shaped after the workbook's ``LLM_Output_Schema``. A proposal is a *suggestion for a
    reviewer*; nothing consumes it as a verdict.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    dimension: DimensionId
    state: str = Field(min_length=1)
    evidence: tuple[EvidencePointer, ...] = ()
    reason: str = Field(
        min_length=1,
        description="A concise evidence-grounded reason. Never hidden chain-of-thought.",
    )
    missing_information: tuple[str, ...] = ()
    model_name: str | None = None
    model_version: str | None = None
    prompt_version: str | None = None

    @model_validator(mode="after")
    def _a_proposal_must_cite_evidence(self) -> DimensionProposal:
        """A state with no evidence pointer is an opinion, and opinions are not evidence."""
        if not self.evidence and not self.missing_information:
            raise ValueError(
                "a dimension proposal must carry either evidence pointers or an explicit "
                "statement of what information is missing."
            )
        return self


@runtime_checkable
class GenerativeAssistant(Protocol):
    """A locally executed constrained generative model.

    Consulted only where deterministic methods cannot resolve a permitted state, and only
    where sufficient evidence has been supplied.
    """

    @property
    def enabled(self) -> bool: ...

    @property
    def unavailable_reason(self) -> str | None: ...

    def propose(
        self,
        dimension: DimensionId,
        prompt_context: str,
        permitted_states: frozenset[str],
    ) -> str:
        """Return the provider's raw JSON output.

        Raw on purpose: validation happens in :func:`validate_proposal`, so a malformed
        response is caught by this code rather than by whatever the provider chose to return.
        """
        ...


class UnavailableAssistant:
    """The provider used when no generative model is configured.

    The default everywhere. Reports disabled and proposes nothing.
    """

    def __init__(self, reason: str = "no generative model is configured or enabled") -> None:
        self._reason = reason

    @property
    def enabled(self) -> bool:
        return False

    @property
    def unavailable_reason(self) -> str | None:
        return self._reason

    def propose(
        self,
        dimension: DimensionId,
        prompt_context: str,
        permitted_states: frozenset[str],
    ) -> str:  # pragma: no cover - never called while disabled
        raise RuntimeError("the generative assistant is disabled and must not be called")


def validate_proposal(
    raw: str,
    *,
    dimension: DimensionId,
    permitted_states: frozenset[str],
) -> DimensionProposal | ProposalRejection:
    """Validate a provider's raw output against the schema and the workbook vocabulary.

    Returns a rejection rather than raising, so a bad proposal degrades one dimension to
    ``needs_review`` instead of failing a whole run. The raw output is retained.

    Invalid output is **never repaired** — plan Stage 9 says so explicitly, and a repaired
    proposal is an assertion nobody made.
    """
    try:
        proposal = DimensionProposal.model_validate_json(raw)
    except ValidationError as error:
        return ProposalRejection(
            reason=f"the response did not match the required schema: {error.error_count()} "
            f"validation error(s)",
            raw_output=raw[:2000],
        )

    if proposal.dimension is not dimension:
        return ProposalRejection(
            reason=(
                f"the response is for {proposal.dimension.value} but "
                f"{dimension.value} was requested"
            ),
            raw_output=raw[:2000],
        )

    if proposal.state not in permitted_states:
        return ProposalRejection(
            reason=(
                f"state {proposal.state!r} is not permitted for {dimension.value}; a model "
                "may not create a dimension state"
            ),
            raw_output=raw[:2000],
        )

    return proposal
