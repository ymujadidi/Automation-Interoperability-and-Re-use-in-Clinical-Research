"""Candidate retrieval.

Retrieval returns ranked candidates and nothing more. A candidate is not a match, and the
highest-ranked candidate is not an accepted semantic link. There is deliberately no
relation field on any model in this module.
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer, WorkbookValidatedContract
from ovg_crf_mapper.contracts.enums import ClinicalScopeRoute, TypingDecision, VocabularyAxis

__all__ = ["CandidateReference", "CandidateRetrievalResult", "RetrievalEvidence"]


class RetrievalEvidence(Contract):
    """Why a candidate surfaced."""

    signal: str = Field(min_length=1, description="e.g. exact_name, match_pattern, bm25, dense.")
    detail: str | None = None
    matched_terms: tuple[str, ...] = ()


class CandidateReference(WorkbookValidatedContract):
    """One ranked reference-item candidate for a source occurrence."""

    __workbook_fields__: ClassVar[dict[str, VocabularyAxis]] = {
        "standard_id": VocabularyAxis.STANDARD_ID,
    }

    standard_id: str = Field(min_length=1)
    rank: int = Field(ge=1)

    exact_match_score: float | None = Field(default=None, ge=0.0, le=1.0)
    lexical_score: float | None = Field(default=None, ge=0.0, le=1.0)
    dense_score: float | None = Field(default=None, ge=0.0, le=1.0)
    reranker_score: float | None = Field(default=None, ge=0.0, le=1.0)

    classification_compatibility: float | None = Field(default=None, ge=0.0, le=1.0)
    datatype_compatibility: float | None = Field(default=None, ge=0.0, le=1.0)
    value_domain_compatibility: float | None = Field(default=None, ge=0.0, le=1.0)

    combined_score: float = Field(ge=0.0, le=1.0)
    retrieval_evidence: tuple[RetrievalEvidence, ...] = ()

    @model_validator(mode="after")
    def _combined_score_is_explainable(self) -> CandidateReference:
        """Every candidate must be explainable by its component scores.

        A combined score with no contributing signal cannot be audited or ablated, which
        would defeat the Stage 7 evaluation entirely.
        """
        components = (
            self.exact_match_score,
            self.lexical_score,
            self.dense_score,
            self.reranker_score,
            self.classification_compatibility,
            self.datatype_compatibility,
            self.value_domain_compatibility,
        )
        if all(component is None for component in components):
            raise ValueError(
                "combined_score is set but no component score is recorded; a candidate must "
                "be explainable by the signals that produced it."
            )
        return self


class CandidateRetrievalResult(Contract):
    """Ranked candidates for one occurrence.

    Enforces the rule that ineligible components cannot enter ordinary retrieval: a
    ``notApplicable`` occurrence carries no candidates.
    """

    occurrence_id: str = Field(min_length=1)
    typing_decision: TypingDecision
    candidates: tuple[CandidateReference, ...] = ()
    top_k: int | None = Field(default=None, ge=1)
    reference_model_version: str | None = None
    retrieval_config_hash: str | None = None

    scope_route: ClinicalScopeRoute = Field(
        default=ClinicalScopeRoute.CLINICAL_CANDIDATE_SEARCH,
        description=(
            "Whether the clinical catalogue was the right place to look. Decided before "
            "retrieval, so it is recorded on the result rather than inferred from it."
        ),
    )
    scope_rule_id: str | None = Field(
        default=None,
        description="Identifier of the routing rule that decided the scope, e.g. SCOPE-R01.",
    )
    scope_rationale: str | None = None
    scope_evidence: tuple[EvidencePointer, ...] = Field(
        default=(),
        description=(
            "Markers that produced the route. An automated exclusion with no recoverable "
            "evidence is not reviewable, which would be worse than no exclusion (DL-084)."
        ),
    )

    @model_validator(mode="after")
    def _operational_scope_carries_no_candidates(self) -> CandidateRetrievalResult:
        """A field routed out of clinical scope has no clinical top-K, by construction."""
        if self.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL and self.candidates:
            raise ValueError(
                "scope_route=workflow_or_edc_operational cannot carry retrieval candidates: "
                "the clinical retriever must not have been called."
            )
        return self

    @model_validator(mode="after")
    def _automated_scope_route_is_evidenced(self) -> CandidateRetrievalResult:
        if self.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL and not (
            self.scope_rule_id and self.scope_evidence
        ):
            raise ValueError(
                "a workflow_or_edc_operational route must record the rule that decided it and "
                "the evidence that fired; an unreviewable automated exclusion is not permitted."
            )
        return self

    @model_validator(mode="after")
    def _not_applicable_carries_no_candidates(self) -> CandidateRetrievalResult:
        if self.typing_decision is TypingDecision.NOT_APPLICABLE and self.candidates:
            raise ValueError(
                "typing_decision=notApplicable cannot carry retrieval candidates: an "
                "ineligible component must not enter ordinary candidate retrieval."
            )
        return self

    @model_validator(mode="after")
    def _ranks_are_dense_and_unique(self) -> CandidateRetrievalResult:
        """Deterministic top-K requires a well-formed ranking.

        Duplicate or gapped ranks would make recall@k ambiguous at evaluation time.
        """
        ranks = [candidate.rank for candidate in self.candidates]
        if sorted(ranks) != list(range(1, len(ranks) + 1)):
            raise ValueError(
                f"candidate ranks must be 1..n without gaps or duplicates; got {sorted(ranks)}."
            )
        seen: set[str] = set()
        for candidate in self.candidates:
            if candidate.standard_id in seen:
                raise ValueError(
                    f"standard_id {candidate.standard_id!r} appears more than once in one "
                    "retrieval result."
                )
            seen.add(candidate.standard_id)
        return self
