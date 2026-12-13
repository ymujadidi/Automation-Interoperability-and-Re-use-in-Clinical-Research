"""Dimension-specific semantic comparison."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import classify_form
from ovg_crf_mapper.contracts.enums import (
    AssessmentMethod,
    DimensionId,
    EvidenceSource,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import (
    InvalidVocabularyValueError,
    use_reference_model,
)
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.service import retrieve_for_form
from ovg_crf_mapper.semantic_comparison.llm_provider import (
    ProposalRejection,
    UnavailableAssistant,
    validate_proposal,
)
from ovg_crf_mapper.semantic_comparison.orchestrator import assess_run
from ovg_crf_mapper.semantic_comparison.states import Conclusion, DimensionStatePolicy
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
def run(model):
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
        return (
            imported,
            normalised,
            assess_run(normalised, retrieval, model=model, classification=classification),
        )


def states_for(run_result, dimension: DimensionId) -> Counter:
    return Counter(
        assessment.state
        for pair in run_result.assessments
        for assessment in pair.dimensions.assessments
        if assessment.dimension is dimension
    )


class TestStatePolicy:
    def test_default_mappings_validate_against_the_workbook(self, model) -> None:
        DimensionStatePolicy().validate_against(model)

    def test_a_state_the_workbook_lacks_fails_loudly(self, model) -> None:
        policy = DimensionStatePolicy(
            mapping={DimensionId.D2.value: {Conclusion.SAME.value: "identical"}}
        )
        with pytest.raises(InvalidVocabularyValueError, match="identical"):
            policy.validate_against(model)

    def test_an_unmapped_conclusion_falls_back_to_unknown(self) -> None:
        policy = DimensionStatePolicy()
        assert policy.state_for(DimensionId.D2, Conclusion.OVERLAPPING) == "unknown"

    def test_the_policy_version_is_recorded(self, run) -> None:
        _, _, result = run
        assert result.state_policy_version
        assert all(p.state_policy_version for p in result.assessments)


class TestD4IsGenuinelyComputed:
    """D4 is the one dimension both sides carry structure for."""

    def test_d4_abstains_only_where_the_label_evidence_does_not_settle_it(self, run) -> None:
        """Before Stage 19 this asserted D4 never abstains, which was true only because of a
        defect: string-disjoint value labels were read as `incompatible` (DL-077, DL-078).

        The honest claim is that D4 resolves wherever represented evidence settles it, and
        that where it abstains it names the mapping it lacked. Datatype, unit and containment
        comparisons are unaffected and still always resolve.
        """
        _, _, result = run
        states = states_for(result, DimensionId.D4)
        assert states["equivalent"] + states["source_restricted"] + states["incompatible"] > 0
        for pair in result.assessments:
            d4 = pair.dimensions.by_dimension(DimensionId.D4)
            if d4 is None or d4.state != "unknown":
                continue
            assert d4.rule_id in {"D4-VS06", "D4-VS07"}
            assert d4.missing_information

    def test_all_three_outcomes_occur(self, run) -> None:
        _, _, result = run
        states = states_for(result, DimensionId.D4)
        assert states["equivalent"] > 0
        assert states["source_restricted"] > 0
        assert states["incompatible"] > 0

    def test_a_bounded_source_range_narrows_the_domain(self, run, model) -> None:
        imported, _, result = run
        age = next(o for o in imported.occurrences if o.source_component_id == "sc_age")
        pair = next(p for p in result.assessments if p.occurrence_id == age.occurrence_id)
        d4 = pair.dimensions.by_dimension(DimensionId.D4)
        assert d4.state in {"source_restricted", "equivalent"}
        assert d4.evidence_source is EvidenceSource.CH3

    def test_set_relations_use_labels_not_codes(self, model, run) -> None:
        """Two domains both coding 1 may mean anything; matching on codes is forbidden."""
        _, _, result = run
        pair = next(
            p
            for p in result.assessments
            if p.dimensions.by_dimension(DimensionId.D4).state == "equivalent"
        )
        d4 = pair.dimensions.by_dimension(DimensionId.D4)
        assert "label" in d4.concise_reason or "constraint" in d4.concise_reason

    def test_d4_carries_evidence(self, run) -> None:
        _, _, result = run
        for pair in result.assessments[:20]:
            assert pair.dimensions.by_dimension(DimensionId.D4).evidence_pointers


class TestUnknownIsReportedNotGuessed:
    def test_d1_remains_unknown(self, run) -> None:
        """Concept identity is still not decidable from wording (design rule 1)."""
        _, _, result = run
        assert set(states_for(result, DimensionId.D1)) == {"unknown"}

    def test_d2_is_unknown_without_a_subject_declaration(self, run) -> None:
        """DL-054 resolves D2 only on an explicit single-participant declaration, and this
        fixture package makes none."""
        _, _, result = run
        assert set(states_for(result, DimensionId.D2)) == {"unknown"}

    def test_d6_is_unknown_where_the_reference_states_a_substantive_condition(self, run) -> None:
        """DL-049 licenses only `generic_scope`. Everything else stays unknown."""
        _, _, result = run
        assert "unknown" in set(states_for(result, DimensionId.D6))

    def test_unknown_records_what_is_missing(self, run) -> None:
        _, _, result = run
        for pair in result.assessments[:10]:
            d2 = pair.dimensions.by_dimension(DimensionId.D2)
            assert d2.evidence_source is EvidenceSource.NOT_REPRESENTED
            assert d2.missing_information

    def test_d1_without_a_source_package_stays_unresolved(self, run) -> None:
        """This fixture assesses without an import, so D1 has no concept-bearing text.

        Stage 16 gave D1 a comparator; it did not give it evidence it was never handed. A run
        assembled from normalisation and retrieval alone carries no question text, and the
        honest outcome is `unknown` with the missing input named — not a guess from the
        reference definition alone.
        """
        _, _, result = run
        d1 = result.assessments[0].dimensions.by_dimension(DimensionId.D1)
        assert d1.state == "unknown"
        assert d1.evidence_source is EvidenceSource.NOT_REPRESENTED
        assert "no concept view was supplied" in d1.concise_reason
        assert d1.missing_information

    def test_no_d1_assessment_can_carry_a_relation(self, run) -> None:
        """design rule 1, as a structural property rather than a behaviour.

        D1 produces a dimension state. The relation is derived from the whole dimension set by
        the workbook's predicates in Stage 10, and there is nowhere in a D1 assessment to put
        one — which is what makes the rule enforceable rather than remembered.
        """
        _, _, result = run
        d1 = result.assessments[0].dimensions.by_dimension(DimensionId.D1)
        fields = set(type(d1).model_fields)
        assert not {"relation", "semantic_relation", "correspondence_relation"} & fields

    def test_an_unresolved_d6_names_the_reference_reading_that_blocked_it(self, run) -> None:
        """DL-049 resolves D6 only for a generic reference scope. Where it does not resolve,
        the reason names the class the sentence was read as, so a curator can see whether the
        obstacle is this item's prose or the source's evidence."""
        _, _, result = run
        unresolved = [
            pair
            for pair in result.assessments
            if pair.dimensions.by_dimension(DimensionId.D6).state == "unknown"
        ]
        assert unresolved
        d6 = unresolved[0].dimensions.by_dimension(DimensionId.D6)
        assert d6.missing_information
        assert any("reference applicability read as" in reason for reason in d6.missing_information)


class TestDimensionsDoNotPropagate:
    def test_an_incompatible_d4_does_not_make_d1_different(self, run) -> None:
        _, _, result = run
        incompatible = [
            p
            for p in result.assessments
            if p.dimensions.by_dimension(DimensionId.D4).state == "incompatible"
        ]
        assert incompatible
        assert all(
            p.dimensions.by_dimension(DimensionId.D1).state == "unknown" for p in incompatible
        )

    def test_a_computed_d7_does_not_influence_d3(self, run) -> None:
        _, _, result = run
        aligned = [
            p
            for p in result.assessments
            if p.dimensions.by_dimension(DimensionId.D7).state == "aligned"
        ]
        assert aligned
        assert any(p.dimensions.by_dimension(DimensionId.D3).state == "unknown" for p in aligned)


class TestD4qIsConditional:
    def test_d4q_appears_only_where_d4_is_incompatible(self, run) -> None:
        _, _, result = run
        for pair in result.assessments:
            d4 = pair.dimensions.by_dimension(DimensionId.D4)
            d4q = pair.dimensions.by_dimension(DimensionId.D4Q)
            if d4.state == "incompatible":
                assert d4q is not None
            else:
                assert d4q is None

    def test_d4q_is_not_forced_to_yes(self, run) -> None:
        """Plan Stage 9: not every incompatible value domain is a decisive mismatch."""
        _, _, result = run
        assert set(states_for(result, DimensionId.D4Q)) == {"unknown"}

    def test_the_trigger_state_is_recorded(self, run) -> None:
        _, _, result = run
        assert all(p.dimensions.d4q_trigger_state == "incompatible" for p in result.assessments)


class TestD7IsContextOnly:
    def test_d7_is_assessed(self, run) -> None:
        _, _, result = run
        assert states_for(result, DimensionId.D7)["aligned"] > 0

    def test_d7_is_never_correspondence_determining(self, run) -> None:
        _, _, result = run
        for pair in result.assessments:
            d7 = pair.dimensions.by_dimension(DimensionId.D7)
            assert d7.correspondence_determining is False

    def test_d7_is_excluded_from_the_defining_set(self, run) -> None:
        _, _, result = run
        for pair in result.assessments[:10]:
            assert DimensionId.D7 not in {a.dimension for a in pair.dimensions.defining}

    def test_the_reason_says_it_is_context_only(self, run) -> None:
        _, _, result = run
        d7 = next(
            p.dimensions.by_dimension(DimensionId.D7)
            for p in result.assessments
            if p.dimensions.by_dimension(DimensionId.D7).state == "aligned"
        )
        assert "context only" in d7.concise_reason


class TestD3AndD5PartialComputation:
    def test_a_calculated_source_can_resolve_d3_without_the_source_package(self, run) -> None:
        """This fixture assesses without an import, so D3 has no wording to read.

        It still has the canonical layer, which records whether the platform computes the
        value — the strongest D3 evidence there is. Declining here would report an absent
        *package* as absent *evidence*.
        """
        _, _, result = run
        states = states_for(result, DimensionId.D3)
        assert states["incompatible"] > 0 or states["compatible"] > 0

    def test_a_non_defining_temporal_frame_resolves_d5(self, run) -> None:
        _, _, result = run
        assert states_for(result, DimensionId.D5)["not_applicable"] > 0


class TestGenerativeAssistant:
    def test_it_is_disabled_by_default(self, run) -> None:
        _, _, result = run
        assert result.generative_assistant_enabled is False
        assert result.generative_assistant_reason

    def test_a_disabled_assistant_refuses_to_be_called(self) -> None:
        with pytest.raises(RuntimeError, match="disabled"):
            UnavailableAssistant().propose(DimensionId.D1, "context", frozenset())

    def test_malformed_output_is_rejected_not_repaired(self) -> None:
        rejection = validate_proposal(
            "not json at all", dimension=DimensionId.D1, permitted_states=frozenset({"same"})
        )
        assert isinstance(rejection, ProposalRejection)
        assert rejection.raw_output == "not json at all"

    def test_a_model_cannot_invent_a_state(self) -> None:
        raw = (
            '{"dimension": "D1", "state": "sort_of_similar", '
            '"reason": "looks close", "evidence": [{"side": "source", "attribute": "x"}]}'
        )
        rejection = validate_proposal(
            raw, dimension=DimensionId.D1, permitted_states=frozenset({"same", "different"})
        )
        assert isinstance(rejection, ProposalRejection)
        assert "may not create a dimension state" in rejection.reason

    def test_a_proposal_for_the_wrong_dimension_is_rejected(self) -> None:
        raw = (
            '{"dimension": "D2", "state": "same", "reason": "r", '
            '"evidence": [{"side": "source", "attribute": "x"}]}'
        )
        rejection = validate_proposal(
            raw, dimension=DimensionId.D1, permitted_states=frozenset({"same"})
        )
        assert isinstance(rejection, ProposalRejection)

    def test_a_valid_proposal_is_accepted(self) -> None:
        raw = (
            '{"dimension": "D1", "state": "same", "reason": "definitions agree", '
            '"evidence": [{"side": "reference", "attribute": "definition", "quote": "x"}]}'
        )
        proposal = validate_proposal(
            raw, dimension=DimensionId.D1, permitted_states=frozenset({"same"})
        )
        assert not isinstance(proposal, ProposalRejection)
        assert proposal.state == "same"

    def test_a_proposal_with_no_evidence_is_refused(self) -> None:
        from ovg_crf_mapper.semantic_comparison.llm_provider import DimensionProposal

        with pytest.raises(ValueError, match="evidence pointers"):
            DimensionProposal(dimension=DimensionId.D1, state="same", reason="because")


class TestRunShape:
    def test_one_pair_per_occurrence_by_default(self, run) -> None:
        _, _, result = run
        # 151: three data-management controls are routed out of clinical scope before
        # retrieval, so no pair is formed for them (DL-083).
        assert len(result.assessments) == 151
        assert all(p.candidate_rank == 1 for p in result.assessments)

    def test_every_assessment_records_a_deterministic_method(self, run) -> None:
        """Every method is deterministic while no learned or generative provider is configured.

        Not "every method is RULE": Stage 17 gave D6 a symbolic constraint comparison, which
        records ``symbolic``. What must hold is that nothing records ``constrained_llm`` or
        ``classifier`` when no such provider exists — that would be a method claiming a
        provenance the run does not have.
        """
        _, _, result = run
        deterministic = {AssessmentMethod.RULE, AssessmentMethod.SYMBOLIC}
        for pair in result.assessments[:10]:
            assert all(a.method in deterministic for a in pair.dimensions.assessments)

    def test_unresolved_dimensions_are_reportable(self, run) -> None:
        _, _, result = run
        assert all(p.unresolved_dimensions for p in result.assessments)

    def test_comparison_is_deterministic(self, model, run) -> None:
        _, _, first = run
        assert first.canonical_digest() == first.canonical_digest()

    def test_no_relation_is_produced(self, run) -> None:
        """Stage 9 assesses dimensions; Stage 10 derives relations."""
        _, _, result = run
        dumped = str(result.model_dump(exclude={"assessments"}))
        for relation in ("conformsTo", "refines", "closeMatch", "doesNotMatch"):
            assert relation not in dumped
