"""Reference-model coverage.

Coverage is separate from retrieval, and automation may not assert ``outOfScope``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import classify_form
from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import (
    ActorKind,
    CoverageGapType,
    CoverageOutcome,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.coverage.gap_registry import GapDisposition, build_gap_registry
from ovg_crf_mapper.coverage.service import (
    CoveragePolicy,
    CuratedCoverageDecision,
    assess_coverage,
)
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.service import retrieve_for_form
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

# Properties of the supplied workbook.
AUTHORED_GAP_DECISIONS = 17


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
        retrieval = retrieve_for_form(
            imported.occurrences,
            normalised,
            eligibility,
            model=model,
            classifications=classification.results,
        )
        registry = build_gap_registry(model)
        run = assess_coverage(imported.occurrences, retrieval, registry)
        return imported, retrieval, registry, run


class TestGapRegistry:
    def test_authored_decisions_load_from_the_workbook(self, pipeline) -> None:
        _, _, registry, _ = pipeline
        assert len(registry.authored) == AUTHORED_GAP_DECISIONS

    def test_dispositions_are_classified_with_the_raw_text_kept(self, pipeline) -> None:
        _, _, registry, _ = pipeline
        assert registry.added
        assert registry.kept_out
        assert registry.deferred
        assert all(d.decision_raw for d in registry.authored)

    def test_keep_out_variants_are_recognised(self, pipeline) -> None:
        """'KEEP OUT AS REFERENCE ITEMS' and 'KEEP OUT FOR NOW' are both keep-out."""
        _, _, registry, _ = pipeline
        raw = {d.decision_raw for d in registry.kept_out}
        assert any("FOR NOW" in text for text in raw)

    def test_an_unrecognised_decision_is_not_forced(self) -> None:
        from ovg_crf_mapper.coverage.gap_registry import _disposition

        assert _disposition("something else entirely") is GapDisposition.UNRECOGNISED


class TestAutomationNeverAssertsOutOfScope:
    """DL-030, and plan Stage 8 rules 2 and 7."""

    def test_no_automated_decision_is_out_of_scope(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert run.out_of_scope == ()

    def test_no_candidate_becomes_uncertain_rather_than_out_of_scope(self, pipeline) -> None:
        """A low or absent retrieval result is uncertainty, not deliberate exclusion."""
        _, _, _, run = pipeline
        assert run.uncertain
        assert all(d.outcome is CoverageOutcome.UNCERTAIN for d in run.uncertain)

    def test_the_rationale_says_why_out_of_scope_was_not_asserted(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert all("DL-030" in d.rationale for d in run.uncertain)

    def test_the_policy_default_forbids_it(self) -> None:
        assert CoveragePolicy().automation_may_assert_out_of_scope is False


class TestCoverageIsNotRetrieval:
    def test_lexical_overlap_alone_does_not_establish_coverage(self, pipeline) -> None:
        """Plan Stage 8 rule 3: a high retrieval score does not prove coverage."""
        _, retrieval, _, run = pipeline
        lexical_only = [
            d
            for d in run.uncertain
            if (result := retrieval.by_id(d.occurrence_id)) is not None and result.candidates
        ]
        assert lexical_only
        assert all("lexical overlap alone" in d.rationale for d in lexical_only)

    def test_candidate_found_requires_non_lexical_evidence(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert run.candidate_found
        assert all("beyond lexical" in d.rationale for d in run.candidate_found)

    def test_the_policy_can_relax_that_requirement(self, pipeline) -> None:
        imported, retrieval, registry, baseline = pipeline
        relaxed = assess_coverage(
            imported.occurrences,
            retrieval,
            registry,
            policy=CoveragePolicy(require_non_lexical_evidence=False),
        )
        assert len(relaxed.candidate_found) > len(baseline.candidate_found)


class TestPossibleGaps:
    def test_uncertain_outcomes_register_a_possible_gap(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert len(run.registry.possible) == len(run.uncertain)

    def test_a_possible_gap_never_proposes_a_reference_item(self, pipeline) -> None:
        """design rule 12: no reference item is created automatically."""
        _, _, _, run = pipeline
        assert all(gap.proposed_reference_item is None for gap in run.registry.possible)

    def test_a_possible_gap_records_who_registered_it(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert all(gap.registered_by.kind is ActorKind.AUTOMATED for gap in run.registry.possible)

    def test_a_gap_type_is_not_invented(self, pipeline) -> None:
        """Automation could not establish why, so it does not say."""
        _, _, _, run = pipeline
        assert all(gap.gap_type is None for gap in run.registry.possible)

    def test_the_registry_is_immutable(self, pipeline) -> None:
        _, _, registry, run = pipeline
        assert registry.possible == ()
        assert run.registry.possible != ()


class TestCuratedDecisions:
    def test_a_curator_can_assert_out_of_scope(self, pipeline) -> None:
        imported, retrieval, registry, run = pipeline
        target = run.uncertain[0].occurrence_id
        curated = CuratedCoverageDecision(
            occurrence_id=target,
            outcome=CoverageOutcome.OUT_OF_SCOPE,
            rationale="operational metadata, outside the clinical reference layer",
            gap_type=CoverageGapType.WORKFLOW_OR_SYSTEM_METADATA,
            decided_by=Actor(kind=ActorKind.HUMAN, identifier="curator@ovg"),
            decided_at=datetime(2026, 8, 21, tzinfo=UTC),
        )
        result = assess_coverage(imported.occurrences, retrieval, registry, curated=(curated,))
        decision = next(d for d in result.decisions if d.occurrence_id == target)
        assert decision.outcome is CoverageOutcome.OUT_OF_SCOPE
        assert decision.review_status == "curated"

    def test_automation_cannot_curate_out_of_scope(self) -> None:
        with pytest.raises(ValueError, match="requires a human actor"):
            CuratedCoverageDecision(
                occurrence_id="OCC-x",
                outcome=CoverageOutcome.OUT_OF_SCOPE,
                rationale="…",
                gap_type=CoverageGapType.OUTSIDE_CLINICAL_SCOPE,
                decided_by=Actor(kind=ActorKind.AUTOMATED, identifier="bot"),
                decided_at=datetime(2026, 8, 21, tzinfo=UTC),
            )

    def test_out_of_scope_requires_a_gap_type(self) -> None:
        with pytest.raises(ValueError, match="requires a gap type"):
            CuratedCoverageDecision(
                occurrence_id="OCC-x",
                outcome=CoverageOutcome.OUT_OF_SCOPE,
                rationale="…",
                decided_by=Actor(kind=ActorKind.HUMAN, identifier="curator"),
                decided_at=datetime(2026, 8, 21, tzinfo=UTC),
            )

    def test_out_of_scope_still_leaves_candidates_named(self, pipeline) -> None:
        """A source may be out of scope while a named candidate is still adjudicated."""
        imported, retrieval, registry, run = pipeline
        target = next(d.occurrence_id for d in run.candidate_found if d.considered_candidates)
        curated = CuratedCoverageDecision(
            occurrence_id=target,
            outcome=CoverageOutcome.OUT_OF_SCOPE,
            rationale="deliberately outside the clinical layer",
            gap_type=CoverageGapType.OUTSIDE_CLINICAL_SCOPE,
            decided_by=Actor(kind=ActorKind.HUMAN, identifier="curator@ovg"),
            decided_at=datetime(2026, 8, 21, tzinfo=UTC),
        )
        result = assess_coverage(imported.occurrences, retrieval, registry, curated=(curated,))
        decision = next(d for d in result.decisions if d.occurrence_id == target)
        assert decision.outcome is CoverageOutcome.OUT_OF_SCOPE
        assert decision.considered_candidates


class TestScope:
    def test_only_eligible_components_are_assessed(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert len(run.decisions) == 154

    def test_automated_output_is_never_curated_or_approved(self, pipeline) -> None:
        _, _, _, run = pipeline
        assert {d.review_status for d in run.decisions} <= {"suggested", "needs_review"}

    def test_coverage_is_deterministic(self, pipeline) -> None:
        imported, retrieval, registry, baseline = pipeline
        again = assess_coverage(imported.occurrences, retrieval, registry)
        assert again.canonical_digest() == baseline.canonical_digest()
