"""The coverage-gap registry.

Seeded from the workbook's ``Coverage_Gap_Decisions`` sheet, which records 17 authored
ADD / KEEP OUT / DEFER decisions about what belongs in the reference model.

The registry is a **record of decisions already taken by the framework's authors**, not a
matcher. Nothing here decides that a given source occurrence falls under a given entry: the
entries are prose about categories of evidence ("high-frequency operational metadata"), and
matching a CRF field to one is a scope judgement that Chapter 5 governs (DL-030).

Registering a *possible* gap is separate, and is what automation may do: record that a source
found no defensible target, without asserting why or proposing a reference item.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import CoverageGapType
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "AuthoredGapDecision",
    "GapDisposition",
    "GapRegistry",
    "PossibleGap",
    "build_gap_registry",
]


class GapDisposition(StrEnum):
    """What the workbook's authors decided about a category of evidence.

    Derived from the ``decision`` column, which is authored prose ("ADD", "KEEP OUT",
    "KEEP OUT AS REFERENCE ITEMS", "KEEP OUT FOR NOW", "DEFER"). The raw text is retained
    alongside, because the shading between those variants is the authors' and not this
    code's to flatten.
    """

    ADD = "add"
    KEEP_OUT = "keep_out"
    DEFER = "defer"
    UNRECOGNISED = "unrecognised"


class AuthoredGapDecision(BaseModel):
    """One row of ``Coverage_Gap_Decisions``, as authored."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    evidence_or_gap: str = Field(min_length=1)
    disposition: GapDisposition
    decision_raw: str = Field(min_length=1, description="The decision column, verbatim.")
    development_evidence: str | None = None
    handling: str | None = None
    rationale: str | None = None


class PossibleGap(BaseModel):
    """A source occurrence for which no defensible target was found.

    Registering one asserts only that retrieval and adjudication found nothing. It does not
    propose a reference item, does not claim the model is missing anything, and never
    modifies ``Standard_Items`` (design rule 12).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    occurrence_id: str = Field(min_length=1)
    source_form: str | None = None
    source_component_id: str | None = None
    source_text: str | None = None
    gap_type: CoverageGapType | None = Field(
        default=None,
        description=(
            "Why the model may not cover this source. None where automation could not "
            "establish it, which is the usual case."
        ),
    )
    registered_at: datetime
    registered_by: Actor
    notes: str | None = None
    proposed_reference_item: None = Field(
        default=None,
        description=(
            "Always None. Reference items are never proposed automatically; the field "
            "exists to make that explicit rather than merely absent."
        ),
    )


class GapRegistry(BaseModel):
    """Authored decisions plus any possible gaps registered during a run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    authored: tuple[AuthoredGapDecision, ...] = ()
    possible: tuple[PossibleGap, ...] = ()
    reference_model_version: str | None = None

    @property
    def kept_out(self) -> tuple[AuthoredGapDecision, ...]:
        return tuple(d for d in self.authored if d.disposition is GapDisposition.KEEP_OUT)

    @property
    def added(self) -> tuple[AuthoredGapDecision, ...]:
        return tuple(d for d in self.authored if d.disposition is GapDisposition.ADD)

    @property
    def deferred(self) -> tuple[AuthoredGapDecision, ...]:
        return tuple(d for d in self.authored if d.disposition is GapDisposition.DEFER)

    def with_possible(self, gap: PossibleGap) -> GapRegistry:
        """Return a copy with one more possible gap. The registry is immutable."""
        return self.model_copy(update={"possible": (*self.possible, gap)})


def _disposition(decision: str) -> GapDisposition:
    text = decision.strip().casefold()
    if text.startswith("add"):
        return GapDisposition.ADD
    if text.startswith("keep out"):
        return GapDisposition.KEEP_OUT
    if text.startswith("defer"):
        return GapDisposition.DEFER
    return GapDisposition.UNRECOGNISED


def build_gap_registry(model: LoadedReferenceModel) -> GapRegistry:
    """Load the authored gap decisions from the workbook."""
    return GapRegistry(
        authored=tuple(
            AuthoredGapDecision(
                evidence_or_gap=entry.evidence_or_gap,
                disposition=_disposition(entry.decision),
                decision_raw=entry.decision,
                development_evidence=entry.development_evidence,
                handling=entry.handling,
                rationale=entry.rationale,
            )
            for entry in model.coverage_gap_decisions
        ),
        reference_model_version=model.binding.framework_version,
    )
