"""Candidate retrieval.

The central assertion of this file is negative: nothing retrieval produces is a semantic
relationship, and no score creates one.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import classify_form
from ovg_crf_mapper.contracts.enums import (
    ClinicalScopeRoute,
    SourcePlatform,
    TypingDecision,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.documents import build_documents
from ovg_crf_mapper.retrieval.service import (
    RetrievalWeights,
    UnavailableDenseRetriever,
    UnavailableReranker,
    retrieve_for_form,
)
from ovg_crf_mapper.retrieval.signals import exact_name_match, lexical_scores, pattern_match
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bind(model):
    with use_reference_model(model):
        yield


@pytest.fixture(scope="module")
def pipeline(model):
    with use_reference_model(model):
        imported = import_source_package(
            SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
            model=model,
        )
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        classification = classify_form(imported.occurrences, eligibility, model=model)
        run = retrieve_for_form(
            imported.occurrences,
            normalised,
            eligibility,
            model=model,
            classifications=classification.results,
        )
        return imported, normalised, eligibility, run


def occurrence_id(imported, component_id: str) -> str:
    return next(
        o.occurrence_id for o in imported.occurrences if o.source_component_id == component_id
    )


class StubDense:
    """An explicit test double for a dense retriever. Not a model."""

    available = True
    unavailable_reason = None

    def __init__(self, favoured: str) -> None:
        self.favoured = favoured

    def score(self, occurrence, documents) -> dict[str, float]:
        return {d.standard_id: (1.0 if d.standard_id == self.favoured else 0.1) for d in documents}


class TestNoSemanticAssertion:
    """The rule this whole stage exists to respect."""

    def test_no_result_carries_a_relation_field(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert "relation" not in run.results[0].model_dump()

    def test_no_relation_name_appears_anywhere(self, pipeline) -> None:
        _, _, _, run = pipeline
        dumped = str(run.model_dump())
        for relation in ("conformsTo", "refines", "closeMatch", "doesNotMatch"):
            assert relation not in dumped

    def test_a_perfect_score_is_still_only_a_candidate(self, pipeline) -> None:
        imported, _, _, run = pipeline
        result = run.by_id(occurrence_id(imported, "sc_dob"))
        top = result.candidates[0]
        assert top.combined_score == 1.0
        # A score of 1.0 buys a rank and nothing else.
        assert "relation" not in top.model_dump()


class TestSignalsArePreservedSeparately:
    def test_component_scores_survive_into_the_candidate(self, pipeline) -> None:
        imported, _, _, run = pipeline
        top = run.by_id(occurrence_id(imported, "sc_dob")).candidates[0]
        assert top.exact_match_score is not None
        assert top.lexical_score is not None
        assert top.datatype_compatibility is not None

    def test_evidence_names_every_contributing_signal(self, pipeline) -> None:
        imported, _, _, run = pipeline
        top = run.by_id(occurrence_id(imported, "sc_dob")).candidates[0]
        signals = {e.signal for e in top.retrieval_evidence}
        assert "exact_name" in signals
        assert "lexical" in signals

    def test_a_combined_score_without_components_is_refused(self) -> None:
        """The contract will not accept an unexplainable score."""
        from ovg_crf_mapper.contracts.retrieval import CandidateReference

        with pytest.raises(ValueError, match="explainable"):
            CandidateReference(standard_id="OVG-DMG-004", rank=1, combined_score=0.9)


class TestSignals:
    def test_exact_match_requires_equality_not_similarity(self, model, pipeline) -> None:
        imported, _, _, _ = pipeline
        documents = build_documents(model)
        dob_document = next(d for d in documents if d.standard_id == "OVG-DMG-003")
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        assert exact_name_match(occurrence, dob_document).score == 1.0

        age_document = next(d for d in documents if d.standard_id == "OVG-DMG-004")
        assert exact_name_match(occurrence, age_document).score == 0.0

    def test_a_pattern_hit_is_labelled_as_authoring_evidence(self, model, pipeline) -> None:
        imported, _, _, _ = pipeline
        documents = build_documents(model)
        document = next(d for d in documents if d.standard_id == "OVG-DMG-003")
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        result = pattern_match(occurrence, document)
        assert result.score == 1.0
        assert "evidence only" in (result.detail or "")

    def test_an_item_without_a_pattern_scores_none_not_zero(self, model, pipeline) -> None:
        imported, _, _, _ = pipeline
        documents = build_documents(model, include_match_patterns=False)
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        assert pattern_match(occurrence, documents[0]).score is None

    def test_lexical_scores_are_normalised_and_traceable(self, model, pipeline) -> None:
        imported, _, _, _ = pipeline
        documents = build_documents(model)
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        scores = lexical_scores(occurrence, documents)
        assert max(s.score for s in scores.values()) == 1.0
        best = max(scores.values(), key=lambda s: s.score or 0.0)
        assert best.matched_terms
        assert "bm25 raw" in (best.detail or "")

    def test_unknown_evidence_scores_none_not_zero(self, model, pipeline) -> None:
        """A candidate is never penalised for evidence that does not exist."""
        from ovg_crf_mapper.retrieval.signals import datatype_compatibility

        imported, normalised, _, _ = pipeline
        documents = build_documents(model)
        heading = next(o for o in imported.occurrences if o.source_component_id == "sc_hd")
        match = normalised.by_id(heading.occurrence_id)
        assert datatype_compatibility(match, documents[0]).score is None


class TestRanking:
    def test_ranks_are_dense_and_ordered(self, pipeline) -> None:
        imported, _, _, run = pipeline
        result = run.by_id(occurrence_id(imported, "sc_dob"))
        assert [c.rank for c in result.candidates] == list(range(1, len(result.candidates) + 1))
        scores = [c.combined_score for c in result.candidates]
        assert scores == sorted(scores, reverse=True)

    def test_top_k_is_respected(self, model, pipeline) -> None:
        imported, normalised, eligibility, _ = pipeline
        run = retrieve_for_form(imported.occurrences, normalised, eligibility, model=model, top_k=3)
        assert all(len(r.candidates) <= 3 for r in run.results)

    def test_ties_break_deterministically(self, model, pipeline) -> None:
        imported, normalised, eligibility, _ = pipeline
        first = retrieve_for_form(imported.occurrences, normalised, eligibility, model=model)
        second = retrieve_for_form(imported.occurrences, normalised, eligibility, model=model)
        assert first.canonical_digest() == second.canonical_digest()

    def test_a_plausible_candidate_is_found_for_a_known_field(self, pipeline) -> None:
        """Plan Example A: an age field should retrieve the age reference item."""
        imported, _, _, run = pipeline
        result = run.by_id(occurrence_id(imported, "sc_age"))
        assert result.candidates[0].standard_id == "OVG-DMG-004"


class TestIneligibleComponentsAreExcluded:
    def test_a_not_applicable_component_gets_no_candidates(self, pipeline) -> None:
        imported, _, _, run = pipeline
        result = run.by_id(occurrence_id(imported, "sc_hd"))
        assert result.typing_decision is TypingDecision.NOT_APPLICABLE
        assert result.candidates == ()

    def test_the_count_matches_eligibility(self, pipeline) -> None:
        """Every linkable occurrence still in clinical scope carries candidates.

        Eligibility alone no longer settles this. A linkable occurrence may carry no
        candidates because it was routed to `workflow_or_edc_operational` before retrieval
        (DL-083), so the invariant is stated against the occurrences that actually entered
        the clinical search, and the routed-out ones must account for the whole difference.
        """
        _, _, eligibility, run = pipeline
        linkable_ids = {a.occurrence_id for a in eligibility.linkable}
        searched = [
            r
            for r in run.results
            if r.occurrence_id in linkable_ids
            and r.scope_route is ClinicalScopeRoute.CLINICAL_CANDIDATE_SEARCH
        ]
        routed_out = [
            r
            for r in run.results
            if r.occurrence_id in linkable_ids
            and r.scope_route is ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
        ]
        assert all(r.candidates for r in searched)
        assert all(r.candidates == () for r in routed_out)
        assert len(searched) + len(routed_out) == len(eligibility.linkable)


class TestProviders:
    def test_dense_and_reranker_report_unavailable(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert run.dense_available is False
        assert run.reranker_available is False
        assert len(run.unavailable_signals) == 2

    def test_unavailable_providers_return_nothing(self) -> None:
        assert UnavailableDenseRetriever().score(None, ()) == {}  # type: ignore[arg-type]
        assert UnavailableReranker().rerank(None, ()) == {}  # type: ignore[arg-type]

    def test_a_dense_provider_contributes_when_available(self, model, pipeline) -> None:
        imported, normalised, eligibility, _ = pipeline
        run = retrieve_for_form(
            imported.occurrences,
            normalised,
            eligibility,
            model=model,
            dense=StubDense("OVG-ADQ-001"),
        )
        assert run.dense_available is True
        result = run.by_id(occurrence_id(imported, "sc_age"))
        assert any(c.dense_score is not None for c in result.candidates)

    def test_lexical_retrieval_works_without_any_model(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert any(r.candidates for r in run.results)


class TestLeakageControl:
    def test_patterns_can_be_disabled(self, model, pipeline) -> None:
        imported, normalised, eligibility, _ = pipeline
        run = retrieve_for_form(
            imported.occurrences,
            normalised,
            eligibility,
            model=model,
            include_match_patterns=False,
        )
        assert run.patterns_used is False
        assert any("leakage control" in s for s in run.unavailable_signals)

    def test_disabling_patterns_changes_the_ranking(self, model, pipeline) -> None:
        imported, normalised, eligibility, with_patterns = pipeline
        without = retrieve_for_form(
            imported.occurrences,
            normalised,
            eligibility,
            model=model,
            include_match_patterns=False,
        )
        assert without.canonical_digest() != with_patterns.canonical_digest()

    def test_retrieval_still_works_without_patterns(self, model, pipeline) -> None:
        imported, normalised, eligibility, _ = pipeline
        without = retrieve_for_form(
            imported.occurrences,
            normalised,
            eligibility,
            model=model,
            include_match_patterns=False,
        )
        assert any(r.candidates for r in without.results)


class TestWeights:
    def test_weights_are_recorded_on_the_run(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert run.weights.exact_name > run.weights.lexical

    def test_changing_weights_changes_the_ranking(self, model, pipeline) -> None:
        imported, normalised, eligibility, baseline = pipeline
        altered = retrieve_for_form(
            imported.occurrences,
            normalised,
            eligibility,
            model=model,
            weights=RetrievalWeights(exact_name=0.1, lexical=5.0),
        )
        assert altered.canonical_digest() != baseline.canonical_digest()
