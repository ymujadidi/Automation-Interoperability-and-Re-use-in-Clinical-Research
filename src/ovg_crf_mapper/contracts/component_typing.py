"""Component typing: whether an occurrence may enter ordinary candidate retrieval."""

from __future__ import annotations

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.contracts.enums import ComponentKind, TypingDecision

__all__ = ["ComponentTyping"]

#: Kinds that record no substantive value and are therefore never linkable.
#: A calculated clinical value is deliberately absent: ``derived_value`` stays linkable
#: (implementation plan Stage 5 rule 4, design rule 8).
_NEVER_LINKABLE: frozenset[ComponentKind] = frozenset(
    {
        ComponentKind.SECTION_HEADING,
        ComponentKind.INSTRUCTION,
        ComponentKind.INTERFACE_CONTROL,
        ComponentKind.PRESENTATION_ONLY,
    }
)


class ComponentTyping(Contract):
    """The eligibility decision for one occurrence."""

    component_kind: ComponentKind
    decision: TypingDecision
    reason_codes: tuple[str, ...] = Field(
        default=(),
        description="Stable machine-readable reasons. Not free prose.",
    )
    evidence: tuple[EvidencePointer, ...] = ()

    @model_validator(mode="after")
    def _kind_and_decision_agree(self) -> ComponentTyping:
        """Prevent presentational constructs from being marked linkable.

        Stage 5 exists to stop interface controls contaminating retrieval; permitting
        ``section_heading`` plus ``linkable`` here would let that happen upstream of any
        rule engine.
        """
        if self.decision is TypingDecision.LINKABLE and self.component_kind in _NEVER_LINKABLE:
            raise ValueError(
                f"component_kind={self.component_kind.value} records no substantive value "
                "and cannot be decided linkable."
            )
        if self.decision is not TypingDecision.NEEDS_REVIEW and not self.reason_codes:
            raise ValueError(
                f"decision={self.decision.value} requires at least one reason code so the "
                "eligibility outcome is traceable."
            )
        return self

    @property
    def may_enter_retrieval(self) -> bool:
        """Only ``linkable`` proceeds to ordinary candidate retrieval."""
        return self.decision is TypingDecision.LINKABLE
