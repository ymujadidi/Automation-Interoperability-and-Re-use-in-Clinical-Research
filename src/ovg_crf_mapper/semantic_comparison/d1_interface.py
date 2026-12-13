"""The D1 concept-comparison interface. Prepared, unavailable, and firewalled.

D1 asks what proposition is being collected, and it is the one dimension a CRF cannot answer
from structure: the evidence is wording, and wording alone may not assert correspondence
(design rule 1). It is also, after DL-049a and DL-054, the largest remaining blocker —
D1 is relationship-determining on nearly every pair.

So the interface exists and no provider is wired to it. What matters is the shape of the
contract, because the shape is what prevents the obvious mistake.

**A provider proposes a D1 state. It cannot propose a relation.**

* :class:`ConceptAssessment` has a `state` field drawn from the workbook's D1 vocabulary and
  **no relation field**. There is no place to put one.
* The relation is derived from the full dimension set by the workbook's correspondence
  predicates, exactly as now. A D1 provider feeds Stage 9; Stage 10 is unchanged and does not
  know a provider exists.
* Every assessment must carry evidence pointing at represented facts, and a provider that
  cannot produce evidence must abstain. A concept judgement whose only support is "the model
  said so" is the thing this pipeline exists not to record.
* Abstention is always available and is the default. `UnavailableConceptAssessor` is what runs
  today, and it abstains with a reason.

The generative-model rule is therefore structural rather than a policy someone must remember:
there is no code path from a provider's output to a semantic relation.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.contracts.enums import AssessmentMethod, EvidenceSource
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence
from ovg_crf_mapper.reference_model.models import StandardItem

__all__ = [
    "D1_INTERFACE_VERSION",
    "ConceptAssessment",
    "ConceptAssessor",
    "ConceptAssessorCapability",
    "UnavailableConceptAssessor",
]

D1_INTERFACE_VERSION = "d1-concept-interface-1.0.0"


class ConceptAssessorCapability(Contract):
    """Whether a provider can serve D1 at all, and on what basis."""

    available: bool = False
    #: Why not, where it cannot. Reported rather than silently degrading.
    reason: str = Field(min_length=1)
    provider: str | None = None
    model_version: str | None = None
    #: True only where the provider is local. Study metadata does not leave the deployment by
    #: default (specification section 6, security rule 2).
    local_only: bool = True


class ConceptAssessment(Contract):
    """One provider's D1 proposal for one pair.

    Deliberately has no relation field, and never will. A provider that wanted to assert
    `refines` would have nowhere to put it, which is the point: the relation is derived from
    the dimension set by the workbook's predicates, and a concept assessor is one input to
    that derivation rather than a shortcut around it.
    """

    interface_version: str = D1_INTERFACE_VERSION
    #: A workbook D1 state, or None to abstain. Validated against the loaded model by the
    #: caller before it becomes a `DimensionAssessment`; the provider is not trusted to know
    #: the vocabulary.
    state: str | None = None
    #: Never a probability. design rule 11: no calibration has been demonstrated, so a
    #: score here is a routing signal and is documented as one (DL-027).
    routing_score: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence: tuple[EvidencePointer, ...] = ()
    #: What the provider could not establish. Required when abstaining.
    missing_information: tuple[str, ...] = ()
    concise_reason: str | None = Field(
        default=None,
        description="Short, evidence-grounded. Never hidden chain-of-thought.",
    )
    provider: str | None = None
    model_version: str | None = None
    #: CLASSIFIER by default. A constrained generative provider would record
    #: CONSTRAINED_LLM, which is what makes its contribution visible in the audit trail.
    method: AssessmentMethod = AssessmentMethod.CLASSIFIER
    evidence_source: EvidenceSource = EvidenceSource.JUDGEMENT

    @model_validator(mode="after")
    def _a_state_needs_evidence(self) -> ConceptAssessment:
        """A proposed concept state must point at something represented.

        Without this the interface would accept "same, because the model said so", which is
        exactly the assertion the pipeline must never store.
        """
        if self.state is not None and not self.evidence:
            raise ValueError(
                "a D1 concept assessment that proposes a state must cite evidence. A concept "
                "judgement supported only by the provider's say-so is not admissible."
            )
        return self

    @model_validator(mode="after")
    def _an_abstention_says_what_is_missing(self) -> ConceptAssessment:
        if self.state is None and not self.missing_information:
            raise ValueError(
                "a D1 abstention must record what could not be established; an abstention "
                "with no stated gap gives a reviewer nothing to resolve."
            )
        return self

    @property
    def abstained(self) -> bool:
        return self.state is None


@runtime_checkable
class ConceptAssessor(Protocol):
    """What a D1 provider must offer.

    Two methods, and neither returns a relation. A future implementation — a local encoder, a
    local generative model under specification section 6's constraints, or a human-curated
    lookup — satisfies this Protocol without any other stage changing.
    """

    def capability(self) -> ConceptAssessorCapability:
        """Whether this provider can serve D1, and why not if it cannot."""
        ...

    def assess(
        self, occurrence: NormalisedOccurrence, item: StandardItem, permitted: frozenset[str]
    ) -> ConceptAssessment:
        """Propose a D1 state for one pair, or abstain.

        ``permitted`` is the workbook's D1 vocabulary. A provider returning anything outside
        it must have its output discarded by the caller — the vocabulary belongs to the
        workbook (DL-011), not to the provider.
        """
        ...


class UnavailableConceptAssessor:
    """The provider in force today: none.

    Named for what it is rather than quietly returning `unknown` from a real-looking
    implementation. A reader of a run's output can tell the difference between "assessed and
    undecidable" and "never assessed", and that difference matters to a curator deciding
    where to spend effort.
    """

    def __init__(self, reason: str | None = None) -> None:
        self.reason = reason or (
            "no D1 concept assessor is configured; concept identity is not decidable from "
            "question wording alone (design rule 1) and no accepted provider exists"
        )

    def capability(self) -> ConceptAssessorCapability:
        return ConceptAssessorCapability(available=False, reason=self.reason)

    def assess(
        self, occurrence: NormalisedOccurrence, item: StandardItem, permitted: frozenset[str]
    ) -> ConceptAssessment:
        return ConceptAssessment(
            state=None,
            missing_information=(self.reason,),
            concise_reason="no concept assessor is available",
            method=AssessmentMethod.RULE,
            evidence_source=EvidenceSource.NOT_REPRESENTED,
        )


def admissible_state(
    assessment: ConceptAssessment, permitted: frozenset[str]
) -> tuple[str | None, str]:
    """The state a caller may use, and why.

    A provider's value is admitted only when it is in the workbook's vocabulary and carries
    evidence. Anything else is discarded and the reason is recorded, so a provider that
    invents a category leaves a trace rather than a wrong assessment.
    """
    if assessment.state is None:
        return None, "the provider abstained"
    if assessment.state not in permitted:
        return None, (
            f"the provider returned {assessment.state!r}, which is not a permitted D1 state "
            f"in the loaded reference model; the output was discarded (DL-011)"
        )
    if not assessment.evidence:
        return None, "the provider proposed a state without evidence; the output was discarded"
    return assessment.state, "the provider proposed a state supported by cited evidence"
