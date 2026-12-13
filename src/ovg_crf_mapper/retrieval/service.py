"""Candidate retrieval.

Returns ranked reference-item candidates with every signal preserved separately. **No score
here creates a semantic relationship.** The highest-ranked candidate is a candidate; whether
it corresponds to the source is decided at Stage 10 from dimension states, never from a
similarity number.

Dense retrieval and reranking are provider interfaces. No local embedding model is available,
so both report unavailable and lexical plus exact retrieval carry the run (DL-029).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.classification import ClassificationResult
from ovg_crf_mapper.contracts.enums import ClinicalScopeRoute, TypingDecision
from ovg_crf_mapper.contracts.retrieval import (
    CandidateReference,
    CandidateRetrievalResult,
    RetrievalEvidence,
)
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.eligibility.engine import EligibilityResult
from ovg_crf_mapper.normalisation.service import NormalisationResult, NormalisedOccurrence
from ovg_crf_mapper.provenance.hashing import reproducible_digest
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.retrieval.documents import ReferenceDocument, build_documents
from ovg_crf_mapper.retrieval.signals import (
    SignalResult,
    classification_compatibility,
    datatype_compatibility,
    exact_name_match,
    lexical_scores,
    pattern_match,
    value_domain_compatibility,
)
from ovg_crf_mapper.scope.clinical_routing import (
    SCOPE_ROUTING_VERSION,
    ScopeRouteDecision,
    route_occurrence,
    view_for,
)

__all__ = [
    "RETRIEVAL_VERSION",
    "DenseRetriever",
    "Reranker",
    "RetrievalRun",
    "RetrievalWeights",
    "UnavailableDenseRetriever",
    "UnavailableReranker",
    "retrieve_for_form",
    "retrieve_for_occurrence",
]

RETRIEVAL_VERSION = "retrieval-1.0.0"


class RetrievalWeights(BaseModel):
    """How signals combine into the ranking score.

    Engineering weights for ordering candidates. They are not validated against any gold
    data, and no threshold over the combined score may create a semantic relation (DL-029).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    exact_name: float = 3.0
    match_pattern: float = 2.0
    lexical: float = 1.0
    dense: float = 1.0
    reranker: float = 2.0
    datatype_compatibility: float = 0.5
    value_domain_compatibility: float = 0.3
    classification_compatibility: float = 0.7

    def weight_for(self, signal: str) -> float:
        return float(getattr(self, signal, 0.0))


@runtime_checkable
class DenseRetriever(Protocol):
    """A locally executed embedding model scoring source text against reference documents."""

    @property
    def available(self) -> bool: ...

    @property
    def unavailable_reason(self) -> str | None: ...

    def score(
        self, occurrence: SourceOccurrence, documents: tuple[ReferenceDocument, ...]
    ) -> dict[str, float]: ...


@runtime_checkable
class Reranker(Protocol):
    """A pairwise cross-encoder reordering an existing shortlist."""

    @property
    def available(self) -> bool: ...

    @property
    def unavailable_reason(self) -> str | None: ...

    def rerank(
        self,
        occurrence: SourceOccurrence,
        documents: tuple[ReferenceDocument, ...],
    ) -> dict[str, float]: ...


class UnavailableDenseRetriever:
    """The dense provider used when no local embedding model is configured."""

    def __init__(self, reason: str = "no local embedding model is configured") -> None:
        self._reason = reason

    @property
    def available(self) -> bool:
        return False

    @property
    def unavailable_reason(self) -> str | None:
        return self._reason

    def score(
        self, occurrence: SourceOccurrence, documents: tuple[ReferenceDocument, ...]
    ) -> dict[str, float]:
        return {}


class UnavailableReranker:
    """The reranker used when no cross-encoder is configured."""

    def __init__(self, reason: str = "no cross-encoder reranker is configured") -> None:
        self._reason = reason

    @property
    def available(self) -> bool:
        return False

    @property
    def unavailable_reason(self) -> str | None:
        return self._reason

    def rerank(
        self, occurrence: SourceOccurrence, documents: tuple[ReferenceDocument, ...]
    ) -> dict[str, float]:
        return {}


class RetrievalRun(Contract):
    """Retrieval for every eligible occurrence in one form."""

    form_id: str = Field(min_length=1)
    results: tuple[CandidateRetrievalResult, ...] = ()
    retrieval_version: str = RETRIEVAL_VERSION
    top_k: int = Field(ge=1)
    patterns_used: bool
    dense_available: bool
    reranker_available: bool
    unavailable_signals: tuple[str, ...] = Field(
        default=(),
        description="Signals that did not contribute, with the reason, so a run is honest "
        "about what it actually used.",
    )
    reference_model_version: str
    weights: RetrievalWeights = Field(default_factory=RetrievalWeights)
    scope_routing_version: str = SCOPE_ROUTING_VERSION
    retrieved_at: datetime

    @model_validator(mode="after")
    def _ids_are_unique(self) -> RetrievalRun:
        ids = [r.occurrence_id for r in self.results]
        if len(set(ids)) != len(ids):
            raise ValueError("retrieval results must be unique per occurrence.")
        return self

    def by_id(self, occurrence_id: str) -> CandidateRetrievalResult | None:
        for result in self.results:
            if result.occurrence_id == occurrence_id:
                return result
        return None

    def canonical_digest(self) -> str:
        return reproducible_digest(self)


def _combine(signals: dict[str, SignalResult], weights: RetrievalWeights) -> float:
    """Combine contributing signals into a ranking score in [0, 1].

    Signals that returned ``None`` are excluded from both numerator and denominator, so a
    candidate is never penalised for evidence that does not exist. A candidate with no
    contributing signal scores zero.
    """
    numerator = 0.0
    denominator = 0.0
    for name, result in signals.items():
        if result.score is None:
            continue
        weight = weights.weight_for(name)
        numerator += weight * result.score
        denominator += weight
    return numerator / denominator if denominator else 0.0


def retrieve_for_occurrence(
    occurrence: SourceOccurrence,
    normalised: NormalisedOccurrence,
    documents: tuple[ReferenceDocument, ...],
    *,
    typing_decision: TypingDecision,
    classification: ClassificationResult | None = None,
    weights: RetrievalWeights | None = None,
    top_k: int = 5,
    dense: DenseRetriever | None = None,
    reranker: Reranker | None = None,
    reference_model_version: str | None = None,
    scope: ScopeRouteDecision | None = None,
) -> CandidateRetrievalResult:
    """Rank reference-item candidates for one occurrence.

    An ineligible occurrence returns no candidates: plan Stage 5 forbids one from entering
    ordinary retrieval, and the contract enforces it.

    A field routed to ``workflow_or_edc_operational`` returns no candidates for a different
    reason: it is value-bearing and eligible, but the clinical catalogue is not where its
    referent lives, so asking which clinical item ranks highest has no right answer (DL-083).
    Its occurrence and provenance are untouched; only the clinical search is skipped.
    """
    routing = scope if scope is not None else route_occurrence(view_for(occurrence))

    def result(candidates: tuple[CandidateReference, ...]) -> CandidateRetrievalResult:
        return CandidateRetrievalResult(
            occurrence_id=occurrence.occurrence_id,
            typing_decision=typing_decision,
            candidates=candidates,
            top_k=top_k,
            reference_model_version=reference_model_version,
            scope_route=routing.route,
            scope_rule_id=routing.rule_id,
            scope_rationale=routing.rationale,
            scope_evidence=routing.evidence,
        )

    if typing_decision is not TypingDecision.LINKABLE:
        return result(())

    if routing.route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL:
        return result(())

    active_weights = weights or RetrievalWeights()
    dense_provider = dense or UnavailableDenseRetriever()
    rerank_provider = reranker or UnavailableReranker()

    lexical = lexical_scores(occurrence, documents)
    dense_by_id = dense_provider.score(occurrence, documents) if dense_provider.available else {}
    rerank_by_id = (
        rerank_provider.rerank(occurrence, documents) if rerank_provider.available else {}
    )

    scored: list[tuple[float, str, dict[str, SignalResult]]] = []
    for document in documents:
        signals: dict[str, SignalResult] = {
            "exact_name": exact_name_match(occurrence, document),
            "match_pattern": pattern_match(occurrence, document),
            "lexical": lexical.get(document.standard_id, SignalResult(name="lexical", score=0.0)),
            "datatype_compatibility": datatype_compatibility(normalised, document),
            "value_domain_compatibility": value_domain_compatibility(normalised, document),
            "classification_compatibility": classification_compatibility(classification, document),
        }
        if dense_provider.available:
            signals["dense"] = SignalResult(
                name="dense", score=dense_by_id.get(document.standard_id, 0.0)
            )
        if rerank_provider.available:
            signals["reranker"] = SignalResult(
                name="reranker", score=rerank_by_id.get(document.standard_id, 0.0)
            )

        combined = _combine(signals, active_weights)
        if combined > 0.0:
            scored.append((combined, document.standard_id, signals))

    # Sort by score, then by id, so ties break deterministically rather than by dict order.
    scored.sort(key=lambda entry: (-entry[0], entry[1]))

    candidates = []
    for rank, (combined, standard_id, signals) in enumerate(scored[:top_k], start=1):
        candidates.append(
            CandidateReference(
                standard_id=standard_id,
                rank=rank,
                exact_match_score=signals["exact_name"].score,
                lexical_score=signals["lexical"].score,
                dense_score=signals["dense"].score if "dense" in signals else None,
                reranker_score=signals["reranker"].score if "reranker" in signals else None,
                classification_compatibility=signals["classification_compatibility"].score,
                datatype_compatibility=signals["datatype_compatibility"].score,
                value_domain_compatibility=signals["value_domain_compatibility"].score,
                combined_score=min(1.0, combined),
                retrieval_evidence=tuple(
                    RetrievalEvidence(
                        signal=result.name,
                        detail=result.detail,
                        matched_terms=result.matched_terms,
                    )
                    for result in signals.values()
                    if result.contributed
                ),
            )
        )

    return result(tuple(candidates))


def retrieve_for_form(
    occurrences: tuple[SourceOccurrence, ...],
    normalised: NormalisationResult,
    eligibility: EligibilityResult,
    *,
    model: LoadedReferenceModel,
    classifications: tuple[ClassificationResult, ...] = (),
    top_k: int = 5,
    weights: RetrievalWeights | None = None,
    dense: DenseRetriever | None = None,
    reranker: Reranker | None = None,
    include_match_patterns: bool = True,
) -> RetrievalRun:
    """Retrieve candidates for every eligible occurrence in one form."""
    documents = build_documents(model, include_match_patterns=include_match_patterns)
    dense_provider = dense or UnavailableDenseRetriever()
    rerank_provider = reranker or UnavailableReranker()

    normalised_by_id = {o.occurrence_id: o for o in normalised.occurrences}
    classification_by_id = {c.occurrence_id: c for c in classifications}
    decision_by_id = {a.occurrence_id: a.typing.decision for a in eligibility.assessments}

    results = []
    for occurrence in occurrences:
        decision = decision_by_id.get(occurrence.occurrence_id)
        if decision is None:
            continue
        match = normalised_by_id.get(occurrence.occurrence_id)
        if match is None:
            continue
        results.append(
            retrieve_for_occurrence(
                occurrence,
                match,
                documents,
                typing_decision=decision,
                classification=classification_by_id.get(occurrence.occurrence_id),
                weights=weights,
                top_k=top_k,
                dense=dense_provider,
                reranker=rerank_provider,
                reference_model_version=model.binding.framework_version,
                scope=route_occurrence(view_for(occurrence)),
            )
        )

    unavailable = []
    if not dense_provider.available:
        unavailable.append(f"dense: {dense_provider.unavailable_reason}")
    if not rerank_provider.available:
        unavailable.append(f"reranker: {rerank_provider.unavailable_reason}")
    if not include_match_patterns:
        unavailable.append("match_pattern: disabled for leakage control")

    return RetrievalRun(
        form_id=eligibility.form_id,
        results=tuple(results),
        top_k=top_k,
        patterns_used=include_match_patterns,
        dense_available=dense_provider.available,
        reranker_available=rerank_provider.available,
        unavailable_signals=tuple(unavailable),
        reference_model_version=model.binding.framework_version,
        weights=weights or RetrievalWeights(),
        retrieved_at=datetime.now(UTC),
    )
