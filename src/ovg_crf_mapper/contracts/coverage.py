"""Reference-model coverage.

Coverage is a source-level judgement about the reference model as a whole. It is not the
complement of retrieval failure, and it is not a semantic relationship.

``outOfScope`` never suppresses pair adjudication: a source may be out of scope for the
clinical reference layer while a named false-positive candidate is still adjudicated as
``doesNotMatch``.
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import EvidencePointer, WorkbookValidatedContract
from ovg_crf_mapper.contracts.enums import CoverageGapType, CoverageOutcome, VocabularyAxis

__all__ = ["CoverageDecision"]


class CoverageDecision(WorkbookValidatedContract):
    """Whether the reference model contains a defensible target for one occurrence."""

    __workbook_fields__: ClassVar[dict[str, VocabularyAxis]] = {
        "considered_candidates": VocabularyAxis.STANDARD_ID,
        "review_status": VocabularyAxis.LINK_STATUS,
    }

    occurrence_id: str = Field(min_length=1)
    outcome: CoverageOutcome
    rationale: str = Field(
        min_length=1,
        description="Why this outcome, tied to evidence. Not a similarity score.",
    )
    considered_candidates: tuple[str, ...] = Field(
        default=(),
        description="Reference items genuinely considered, whether or not any was accepted.",
    )
    coverage_gap_type: CoverageGapType | None = None
    evidence: tuple[EvidencePointer, ...] = ()
    review_status: str = Field(
        description=(
            "Link status governing this coverage decision. Automated output stays "
            "suggested or needs_review."
        )
    )

    @model_validator(mode="after")
    def _gap_type_matches_outcome(self) -> CoverageDecision:
        """A gap type is a claim about *why* the model does not cover the source.

        Recording one alongside ``candidate_found`` would assert a gap and its own
        refutation simultaneously.
        """
        if self.outcome is CoverageOutcome.CANDIDATE_FOUND and self.coverage_gap_type is not None:
            raise ValueError(
                "coverage_gap_type must be unset when outcome=candidate_found: a located "
                "candidate is not a coverage gap."
            )
        if self.outcome is CoverageOutcome.OUT_OF_SCOPE and self.coverage_gap_type is None:
            raise ValueError(
                "outcome=outOfScope requires a coverage_gap_type so the gap register "
                "records why the reference model does not cover this source."
            )
        if self.outcome is CoverageOutcome.CANDIDATE_FOUND and not self.considered_candidates:
            raise ValueError("outcome=candidate_found requires at least one considered candidate.")
        return self
