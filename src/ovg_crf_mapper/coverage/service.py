"""Reference-model coverage, kept separate from retrieval.

Coverage asks a different question from retrieval. Retrieval asks "what looks similar?";
coverage asks "does the reference model, taken as a whole, contain a defensible target for
this source?". A low retrieval score answers neither.

Two rules from plan Stage 8 shape the implementation, and both are negative:

* Rule 2 — a low retrieval score does not prove ``outOfScope``.
* Rule 3 — a high retrieval score does not prove coverage.

So automation here produces ``candidate_found`` or ``uncertain``, never ``outOfScope``.
Asserting that the reference model deliberately excludes a source is a scope judgement about
the clinical layer, which requires Chapter 5 and the clinical/administrative distinction that
Stage 5 could not settle (DL-025, DL-030). ``outOfScope`` is reachable only through an
explicit curated decision supplied by a reviewer.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Actor, Contract, EvidencePointer
from ovg_crf_mapper.contracts.coverage import CoverageDecision
from ovg_crf_mapper.contracts.enums import (
    ActorKind,
    ClinicalScopeRoute,
    CoverageGapType,
    CoverageOutcome,
    TypingDecision,
)
from ovg_crf_mapper.contracts.retrieval import CandidateRetrievalResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.coverage.gap_registry import GapRegistry, PossibleGap
from ovg_crf_mapper.provenance.hashing import reproducible_digest
from ovg_crf_mapper.retrieval.service import RetrievalRun

__all__ = [
    "COVERAGE_VERSION",
    "CoveragePolicy",
    "CoverageRun",
    "CuratedCoverageDecision",
    "assess_coverage",
]

#: 1.1.0 adds potential_gap as a first-class outcome (DL-055).
COVERAGE_VERSION = "coverage-1.1.0"


class CoveragePolicy(Contract):
    """What automation is permitted to conclude about coverage.

    ``automation_may_assert_out_of_scope`` defaults to ``False`` and should stay there until
    an approved scope policy exists. Plan Stage 8 rule 7 permits automated resolution only
    where such a policy resolves it deterministically; none does.
    """

    automation_may_assert_out_of_scope: bool = False
    #: A candidate needs evidence beyond lexical similarity before coverage is claimed.
    #: Lexical overlap alone is what rule 3 warns against.
    require_non_lexical_evidence: bool = True
    policy_version: str = "coverage-policy-1"


class CuratedCoverageDecision(Contract):
    """A reviewer's explicit coverage decision for one occurrence.

    The only route to ``outOfScope``. Requires a human actor and a rationale, because it is
    an assertion about the reference model's deliberate scope.
    """

    occurrence_id: str = Field(min_length=1)
    outcome: CoverageOutcome
    rationale: str = Field(min_length=1)
    gap_type: CoverageGapType | None = None
    decided_by: Actor
    decided_at: datetime

    @model_validator(mode="after")
    def _out_of_scope_requires_a_human_and_a_gap_type(self) -> CuratedCoverageDecision:
        if self.outcome is CoverageOutcome.OUT_OF_SCOPE:
            if self.decided_by.kind is not ActorKind.HUMAN:
                raise ValueError(
                    "outOfScope is a scope judgement about the reference model and requires "
                    "a human actor."
                )
            if self.gap_type is None:
                raise ValueError("outOfScope requires a gap type.")
        return self


class CoverageRun(Contract):
    """Coverage decisions for one form."""

    form_id: str = Field(min_length=1)
    decisions: tuple[CoverageDecision, ...] = ()
    registry: GapRegistry
    policy: CoveragePolicy
    coverage_version: str = COVERAGE_VERSION
    assessed_at: datetime

    @model_validator(mode="after")
    def _ids_are_unique(self) -> CoverageRun:
        ids = [d.occurrence_id for d in self.decisions]
        if len(set(ids)) != len(ids):
            raise ValueError("coverage decisions must be unique per occurrence.")
        return self

    @property
    def candidate_found(self) -> tuple[CoverageDecision, ...]:
        return tuple(d for d in self.decisions if d.outcome is CoverageOutcome.CANDIDATE_FOUND)

    @property
    def uncertain(self) -> tuple[CoverageDecision, ...]:
        return tuple(d for d in self.decisions if d.outcome is CoverageOutcome.UNCERTAIN)

    @property
    def out_of_scope(self) -> tuple[CoverageDecision, ...]:
        return tuple(d for d in self.decisions if d.outcome is CoverageOutcome.OUT_OF_SCOPE)

    def canonical_digest(self) -> str:
        return reproducible_digest(self)


def _has_non_lexical_evidence(result: CandidateRetrievalResult) -> bool:
    """Whether any candidate is supported by more than lexical overlap.

    Exact name equality or a workbook match pattern is evidence about the *identity* of the
    concept. A BM25 score is evidence about word overlap, which plan Stage 8 rule 3 says does
    not prove coverage.
    """
    return any(
        (candidate.exact_match_score or 0.0) > 0.0
        or any(e.signal == "match_pattern" for e in candidate.retrieval_evidence)
        for candidate in result.candidates
    )


def _decide(
    occurrence: SourceOccurrence,
    result: CandidateRetrievalResult,
    policy: CoveragePolicy,
    curated: CuratedCoverageDecision | None,
) -> CoverageDecision:
    """Decide coverage for one occurrence."""
    considered = tuple(candidate.standard_id for candidate in result.candidates)

    if curated is not None:
        return CoverageDecision(
            occurrence_id=occurrence.occurrence_id,
            outcome=curated.outcome,
            rationale=curated.rationale,
            considered_candidates=considered,
            coverage_gap_type=curated.gap_type,
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="curated_coverage_decision",
                    quote=curated.decided_by.identifier,
                ),
            ),
            review_status="curated",
        )

    if result.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL:
        # The clinical retriever was never called, so there is nothing here for the
        # candidate/gap/uncertain ladder below to reason about.
        #
        # The outcome is `uncertain`, not `outOfScope`. DL-030 and
        # `CoveragePolicy.automation_may_assert_out_of_scope` are unchanged by the routing
        # correction: asserting that the reference model deliberately excludes a source
        # remains a curatorial judgement, and the router establishes only that the clinical
        # catalogue was the wrong place to look. The gap *type* likewise stays unset, per
        # DL-055 — saying `workflow_or_system_metadata` here would be automation naming the
        # reason a curator is being asked to supply.
        #
        # What makes the record reviewable is the routing evidence: the rule that fired and
        # the markers it matched travel with the decision, and `scope_route` on the
        # retrieval result carries the typed marker a future operational repository layer
        # would bind to (DL-083).
        return CoverageDecision(
            occurrence_id=occurrence.occurrence_id,
            outcome=CoverageOutcome.UNCERTAIN,
            rationale=(
                "the clinical reference layer was not searched for this occurrence: it was "
                f"routed to workflow_or_edc_operational before retrieval [{result.scope_rule_id}] "
                f"because {result.scope_rationale}. Whether the reference model deliberately "
                "excludes it is undecided; automation does not assert outOfScope (DL-030), no "
                "curator has approved an exclusion, no reference item was created, and the "
                "source occurrence is retained in full."
            ),
            considered_candidates=(),
            coverage_gap_type=None,
            evidence=result.scope_evidence,
            review_status="needs_review",
        )

    if considered and (
        _has_non_lexical_evidence(result) or not policy.require_non_lexical_evidence
    ):
        return CoverageDecision(
            occurrence_id=occurrence.occurrence_id,
            outcome=CoverageOutcome.CANDIDATE_FOUND,
            rationale=(
                "at least one retrieved candidate is supported by evidence beyond lexical "
                "overlap; whether it corresponds semantically is decided at pair adjudication"
            ),
            considered_candidates=considered,
            evidence=(
                EvidencePointer(
                    side="reference",
                    attribute="retrieval_evidence",
                    quote=", ".join(considered[:3]),
                ),
            ),
            review_status="suggested",
        )

    # Nothing defensible was retrieved. Two outcomes are possible, and they say different
    # things: `potential_gap` is "the model appears not to cover this", `uncertain` is "we
    # could not tell". Neither is `outOfScope`, which asserts the model deliberately excludes
    # the source and is a curation judgement automation cannot make (DL-030).
    if not considered:
        # Retrieval, having looked at the whole catalogue, found nothing at all. That is the
        # positive shape of a possible gap, and it is still only a proposal: DL-055 keeps
        # every automated potential_gap at needs_review and grants no authority to add an item.
        return CoverageDecision(
            occurrence_id=occurrence.occurrence_id,
            outcome=CoverageOutcome.POTENTIAL_GAP,
            rationale=(
                "retrieval considered the reference catalogue and returned no candidate, so "
                "the model appears not to represent this proposition. Recorded as a possible "
                "gap for curation: it is not a semantic relation, not a retrieval failure, "
                "and not authority to create a reference item (DL-055)."
            ),
            considered_candidates=considered,
            # The gap *type* stays unset. Choosing between genuine_missing_proposition,
            # outside_clinical_scope and workflow_or_system_metadata is exactly the
            # curatorial judgement DL-055 withholds from automation.
            coverage_gap_type=None,
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="source_text_normalised",
                    quote=(occurrence.source_text_normalised or "")[:120] or None,
                ),
            ),
            review_status="needs_review",
        )

    reason = (
        "candidates were retrieved on lexical overlap alone, which does not establish "
        "that the reference model covers this source"
    )
    return CoverageDecision(
        occurrence_id=occurrence.occurrence_id,
        outcome=CoverageOutcome.UNCERTAIN,
        rationale=(
            f"{reason}. This is not a potential gap: candidates exist, so whether the model "
            "covers the source is undecided rather than apparently absent. Automation does "
            "not assert outOfScope either (DL-030)."
        ),
        considered_candidates=considered,
        coverage_gap_type=None,
        evidence=(
            EvidencePointer(
                side="source",
                attribute="source_text_normalised",
                quote=(occurrence.source_text_normalised or "")[:120] or None,
            ),
        ),
        review_status="needs_review",
    )


def assess_coverage(
    occurrences: tuple[SourceOccurrence, ...],
    retrieval: RetrievalRun,
    registry: GapRegistry,
    *,
    policy: CoveragePolicy | None = None,
    curated: tuple[CuratedCoverageDecision, ...] = (),
    registrar: Actor | None = None,
) -> CoverageRun:
    """Assess coverage for every occurrence that entered retrieval.

    Occurrences with no retrieval result — the ineligible ones — are skipped: coverage is a
    question about components that could have a target, and an ineligible component is
    already ``notApplicable`` at Stage 5.
    """
    active_policy = policy or CoveragePolicy()
    actor = registrar or Actor(kind=ActorKind.AUTOMATED, identifier="coverage-service")
    curated_by_id = {decision.occurrence_id: decision for decision in curated}

    decisions = []
    updated_registry = registry
    now = datetime.now(UTC)

    for occurrence in occurrences:
        result = retrieval.by_id(occurrence.occurrence_id)
        if result is None or result.typing_decision is not TypingDecision.LINKABLE:
            continue

        decision = _decide(
            occurrence, result, active_policy, curated_by_id.get(occurrence.occurrence_id)
        )
        decisions.append(decision)

        if decision.outcome is not CoverageOutcome.CANDIDATE_FOUND:
            updated_registry = updated_registry.with_possible(
                PossibleGap(
                    occurrence_id=occurrence.occurrence_id,
                    source_form=occurrence.source_form,
                    source_component_id=occurrence.source_component_id,
                    source_text=occurrence.source_text_normalised,
                    gap_type=decision.coverage_gap_type,
                    registered_at=now,
                    registered_by=actor,
                    notes=decision.rationale,
                )
            )

    return CoverageRun(
        form_id=retrieval.form_id,
        decisions=tuple(decisions),
        registry=updated_registry,
        policy=active_policy,
        assessed_at=now,
    )
