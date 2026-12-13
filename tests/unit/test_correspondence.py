"""Correspondence derivation and transformation assessment (Stage 10, DL-001)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import classify_form
from ovg_crf_mapper.contracts.enums import (
    DecisionOutcome,
    DimensionId,
    PreconditionState,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import (
    DerivationStatus,
    _derive_relation,
    _relation_rules,
    derive_run,
)
from ovg_crf_mapper.correspondence.expressions import (
    ExpressionSyntaxError,
    identifiers,
    parse_expression,
)
from ovg_crf_mapper.correspondence.flags import (
    FLAG_POLICY_VERSION,
    derive_known_mismatch_or_overlap,
    derive_narrowing_present,
    required_unknown_present,
    unresolved_defining_dimensions,
)
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.service import retrieve_for_form
from ovg_crf_mapper.semantic_comparison.orchestrator import assess_run
from ovg_crf_mapper.transformations.engine import assess_transformation, assess_transformations
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

ALL_SAME = {
    "D1": "same",
    "D2": "same",
    "D3": "compatible",
    "D4": "equivalent",
    "D5": "same",
    "D6": "same",
}


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bind(model):
    with use_reference_model(model):
        yield


@pytest.fixture(scope="module")
def rules(model):
    return _relation_rules(model)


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
        comparison = assess_run(normalised, retrieval, model=model, classification=classification)
        return comparison, derive_run(comparison, model=model)


def relation_for(states: dict[str, str], rules) -> str | None:
    return _derive_relation(states, rules)[0]


class TestWorkbookPredicatesAreTheRuleSource:
    def test_every_predicate_parses(self, model) -> None:
        for rule in model.correspondence_rules:
            if rule.logic_expression:
                parse_expression(rule.logic_expression)

    def test_the_evaluator_reads_the_workbook_not_reimplemented_rules(self, rules) -> None:
        names = {name for name, _, _ in rules}
        assert names == {"conformsTo", "refines", "closeMatch", "doesNotMatch"}

    def test_a_malformed_predicate_fails_loudly(self) -> None:
        with pytest.raises(ExpressionSyntaxError):
            parse_expression('D1 == "same"')

    def test_identifiers_are_reported(self, model) -> None:
        tree = parse_expression(model.correspondence_rule("refines").logic_expression)
        assert "NARROWING_PRESENT" in identifiers(tree)


class TestRelationDerivation:
    def test_all_same_yields_conforms_to(self, rules) -> None:
        assert relation_for(dict(ALL_SAME), rules) == "conformsTo"

    def test_a_narrower_source_yields_refines(self, rules) -> None:
        states = {**ALL_SAME, "D1": "source_narrower"}
        assert relation_for(states, rules) == "refines"

    def test_a_restricted_value_domain_yields_refines(self, rules) -> None:
        states = {**ALL_SAME, "D4": "source_restricted"}
        assert relation_for(states, rules) == "refines"

    def test_a_different_concept_yields_does_not_match(self, rules) -> None:
        states = {**ALL_SAME, "D1": "different"}
        assert relation_for(states, rules) == "doesNotMatch"

    def test_a_different_subject_yields_does_not_match(self, rules) -> None:
        states = {**ALL_SAME, "D2": "different"}
        assert relation_for(states, rules) == "doesNotMatch"

    def test_a_decisive_value_domain_mismatch_yields_does_not_match(self, rules) -> None:
        states = {**ALL_SAME, "D4": "incompatible", "D4q": "yes"}
        assert relation_for(states, rules) == "doesNotMatch"

    def test_an_overlapping_concept_yields_close_match(self, rules) -> None:
        states = {**ALL_SAME, "D1": "overlapping"}
        assert relation_for(states, rules) == "closeMatch"

    def test_a_non_decisive_incompatibility_yields_close_match(self, rules) -> None:
        states = {**ALL_SAME, "D4": "incompatible", "D4q": "no"}
        assert relation_for(states, rules) == "closeMatch"

    def test_outcomes_are_mutually_exclusive_across_the_state_space(self, rules, model) -> None:
        """Stage 0 analysed this; Stage 10 must assert it rather than assume it."""
        from itertools import product

        from ovg_crf_mapper.contracts.enums import VocabularyAxis

        options = {
            dimension.value: sorted(
                model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=dimension)
            )
            for dimension in (DimensionId.D1, DimensionId.D2, DimensionId.D3, DimensionId.D4)
        }
        for combination in product(*options.values()):
            states = {**ALL_SAME, **dict(zip(options, combination, strict=True))}
            if states["D4"] == "incompatible":
                states["D4q"] = "no"
            _, _, detail = _derive_relation(states, rules)
            fired = [
                name
                for name in ("conformsTo", "refines", "closeMatch", "doesNotMatch")
                if detail[name]["result"]
            ]
            assert len(fired) <= 1, f"{fired} all fired for {states}"


class TestDerivedFlags:
    """DL-001, as approved."""

    def test_narrowing_present_recognises_each_dimension(self) -> None:
        for dimension, state in (
            ("D1", "source_narrower"),
            ("D4", "source_more_granular"),
            ("D4", "source_restricted"),
            ("D5", "source_narrower"),
            ("D6", "source_narrower"),
        ):
            present, evidence = derive_narrowing_present({**ALL_SAME, dimension: state})
            assert present is True
            assert evidence

    def test_narrowing_is_absent_when_everything_is_same(self) -> None:
        assert derive_narrowing_present(dict(ALL_SAME))[0] is False

    def test_known_mismatch_requires_a_known_state(self) -> None:
        """An unknown never satisfies a *known* mismatch."""
        assert derive_known_mismatch_or_overlap({**ALL_SAME, "D1": "unknown"})[0] is False
        assert derive_known_mismatch_or_overlap({**ALL_SAME, "D1": "overlapping"})[0] is True

    def test_an_incompatible_d4_counts_only_when_qualified_by_d4q(self) -> None:
        """The refinement that keeps a decisive mismatch out of the closeMatch region."""
        decisive = {**ALL_SAME, "D4": "incompatible", "D4q": "yes"}
        non_decisive = {**ALL_SAME, "D4": "incompatible", "D4q": "no"}
        assert derive_known_mismatch_or_overlap(decisive)[0] is False
        assert derive_known_mismatch_or_overlap(non_decisive)[0] is True

    def test_d7_never_counts_as_unresolved(self) -> None:
        states = {**ALL_SAME, "D7": "unknown"}
        assert "D7" not in unresolved_defining_dimensions(states)

    def test_d4q_counts_only_when_d4_is_incompatible(self) -> None:
        assert "D4q" not in unresolved_defining_dimensions(dict(ALL_SAME))
        incompatible = {**ALL_SAME, "D4": "incompatible", "D4q": "unknown"}
        assert "D4q" in unresolved_defining_dimensions(incompatible)

    def test_the_policy_version_is_recorded(self, pipeline) -> None:
        _, derivation = pipeline
        assert derivation.flag_policy_version == FLAG_POLICY_VERSION
        assert all(
            d.correspondence.predicate_trace.flag_policy_version == FLAG_POLICY_VERSION
            for d in derivation.derivations
        )


class TestCounterfactualUnknownDetection:
    """REQUIRED_UNKNOWN_PRESENT is decided by enumerating resolutions, not by inspection."""

    def test_no_unknown_means_not_relationship_determining(self, model, rules) -> None:
        result = required_unknown_present(
            dict(ALL_SAME), _permitted(model), lambda s: relation_for(s, rules)
        )
        assert result.relationship_determining is False
        assert result.unresolved_dimensions == ()

    def test_an_unknown_that_changes_the_outcome_is_detected(self, model, rules) -> None:
        states = {**ALL_SAME, "D1": "unknown"}
        result = required_unknown_present(
            states, _permitted(model), lambda s: relation_for(s, rules)
        )
        assert result.relationship_determining is True
        assert len(result.distinct_outcomes) > 1

    def test_an_unknown_that_cannot_change_the_outcome_is_not_determining(
        self, model, rules
    ) -> None:
        """A decisive negative already fixes doesNotMatch, so other unknowns cannot matter."""
        states = {**ALL_SAME, "D1": "different", "D2": "unknown", "D3": "unknown"}
        result = required_unknown_present(
            states, _permitted(model), lambda s: relation_for(s, rules)
        )
        assert result.relationship_determining is False
        assert result.distinct_outcomes == ("doesNotMatch",)

    def test_every_combination_is_evaluated(self, model, rules) -> None:
        states = {**ALL_SAME, "D2": "unknown"}
        result = required_unknown_present(
            states, _permitted(model), lambda s: relation_for(s, rules)
        )
        assert result.combinations_evaluated == 2  # same, different


def _permitted(model):
    from ovg_crf_mapper.contracts.enums import CONTEXT_ONLY_DIMENSIONS, VocabularyAxis

    return {
        dimension.value: model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=dimension)
        for dimension in DimensionId
        if dimension not in CONTEXT_ONLY_DIMENSIONS
    }


class TestDerivationStatusesStayDistinct:
    def test_a_framework_gap_is_never_silently_an_abstention(self) -> None:
        from ovg_crf_mapper.contracts.correspondence import CorrespondenceDecision
        from ovg_crf_mapper.correspondence.deriver import PairDerivation

        with pytest.raises(ValueError, match="must set framework_gap"):
            PairDerivation(
                occurrence_id="OCC-x",
                target_standard_id="OVG-DMG-004",
                correspondence=CorrespondenceDecision(
                    decision_outcome=DecisionOutcome.ABSTAIN, abstention_reason="…"
                ),
                derivation_status=DerivationStatus.FRAMEWORK_GAP,
                derivation_rule_version="1.7-RC1",
            )

    def test_framework_gap_must_not_be_set_on_an_ordinary_abstention(self) -> None:
        from ovg_crf_mapper.contracts.correspondence import CorrespondenceDecision
        from ovg_crf_mapper.correspondence.deriver import PairDerivation

        with pytest.raises(ValueError, match="must not be set"):
            PairDerivation(
                occurrence_id="OCC-x",
                target_standard_id="OVG-DMG-004",
                correspondence=CorrespondenceDecision(
                    decision_outcome=DecisionOutcome.ABSTAIN,
                    abstention_reason="…",
                    framework_gap=True,
                ),
                derivation_status=DerivationStatus.ABSTAINED,
                derivation_rule_version="1.7-RC1",
            )

    def test_an_abstention_carries_no_relation(self, pipeline) -> None:
        _, derivation = pipeline
        assert all(d.correspondence.relation is None for d in derivation.abstained)


class TestRealCorpusOutcome:
    def test_every_pair_abstains_on_this_corpus(self, pipeline) -> None:
        """The direct consequence of DL-032: D1, D2 and D6 are unknown on every pair."""
        _, derivation = pipeline
        # 151: three data-management controls never reach pair derivation because
        # they left clinical scope before retrieval (DL-083).
        assert len(derivation.derivations) == 151
        assert len(derivation.abstained) == 151
        assert derivation.resolved == ()

    def test_no_relation_is_asserted(self, pipeline) -> None:
        _, derivation = pipeline
        assert set(Counter(d.correspondence.relation for d in derivation.derivations)) == {None}

    def test_each_abstention_names_its_unresolved_dimensions(self, pipeline) -> None:
        _, derivation = pipeline
        for record in derivation.abstained[:10]:
            assert record.unresolved_dimensions
            assert record.correspondence.abstention_reason

    def test_d7_never_enters_a_predicate_trace(self, pipeline) -> None:
        _, derivation = pipeline
        for record in derivation.derivations:
            assert DimensionId.D7 not in record.correspondence.predicate_trace.dimension_inputs

    def test_derivation_is_deterministic(self, model, pipeline) -> None:
        comparison, first = pipeline
        second = derive_run(comparison, model=model)
        assert first.canonical_digest() == second.canonical_digest()


class TestTransformationIsSeparate:
    def test_a_relation_does_not_imply_a_transformation(self, model, pipeline) -> None:
        """design rule 7. The assessor never reads the correspondence decision."""
        comparison, _ = pipeline
        run = assess_transformations(comparison, model=model)
        assert len(run.decisions) == len(comparison.assessments)
        # Every decision rests on the reference item's guidance, not on a relation.
        assert all(
            any(e.attribute == "transformation_guidance" for e in d.evidence) for d in run.decisions
        )

    def test_a_rule_is_proposed_only_where_the_workbook_names_one(self, model, pipeline) -> None:
        comparison, _ = pipeline
        run = assess_transformations(comparison, model=model)
        named = run.with_a_named_rule
        assert named
        assert all(rule_id.startswith("TR-") for rule_id in (d.candidate_rule_id for d in named))

    def test_preconditions_are_unknown_not_assumed(self, model, pipeline) -> None:
        comparison, _ = pipeline
        run = assess_transformations(comparison, model=model)
        assert all(d.precondition_status is PreconditionState.UNKNOWN for d in run.decisions)
        assert all(d.missing_preconditions for d in run.decisions)

    def test_no_positive_outcome_survives_unknown_preconditions(self, model, pipeline) -> None:
        """DL-085. Every rule in this workbook states its preconditions in prose, so every
        candidate reaches `unknown` while keeping the rule identifier a curator needs."""
        comparison, _ = pipeline
        run = assess_transformations(comparison, model=model)
        assert run.positive == ()
        assert all(d.final_transformation_outcome == "unknown" for d in run.decisions)
        assert run.with_a_named_rule

    def test_tr_015_is_never_executable(self, model, pipeline) -> None:
        """The workbook flags it as a development boundary."""
        assert model.is_executable("TR-015") is False

    def test_a_blocked_rule_records_why(self, model, pipeline) -> None:
        """A development-boundary rule is proposed, reported, and refused execution.

        No pair in this corpus happens to target the item that names TR-015, so the pair is
        constructed by retargeting an existing assessment rather than left untested.
        """
        comparison, _ = pipeline
        blocked_items = [
            item for item in model.items if "TR-015" in (item.transformation_guidance or "")
        ]
        assert blocked_items, "the workbook should name TR-015 on at least one item"

        retargeted = comparison.assessments[0].model_copy(
            update={"target_standard_id": blocked_items[0].standard_id}
        )
        decision = assess_transformation(retargeted, model=model)

        # This item names TR-006 *and* TR-015, so no rule is selected — see the ambiguity
        # test below — but the non-executable candidate is still reported.
        assert decision.blocked_reason
        assert "TR-015" in decision.blocked_reason

    def test_several_named_rules_are_not_silently_narrowed_to_one(self, model, pipeline) -> None:
        """20 of the 140 items name two rules. Taking the first would choose silently."""
        comparison, _ = pipeline
        multi = [
            item
            for item in model.items
            if len(set(re.findall(r"\bTR-\d{3}\b", item.transformation_guidance or ""))) > 1
        ]
        assert multi

        retargeted = comparison.assessments[0].model_copy(
            update={"target_standard_id": multi[0].standard_id}
        )
        decision = assess_transformation(retargeted, model=model)
        assert decision.candidate_rule_id is None
        # The candidates are preserved even though none was selected: which one applies is
        # the question a curator is being asked (DL-085).
        assert len(decision.candidate_rule_ids) > 1
        assert "more than one transformation rule" in decision.rationale

    def test_a_single_named_rule_is_proposed_with_its_status(self, model, pipeline) -> None:
        comparison, _ = pipeline
        single = [
            item
            for item in model.items
            if len(set(re.findall(r"\bTR-\d{3}\b", item.transformation_guidance or ""))) == 1
        ]
        retargeted = comparison.assessments[0].model_copy(
            update={"target_standard_id": single[0].standard_id}
        )
        decision = assess_transformation(retargeted, model=model)
        assert decision.candidate_rule_id is not None
        assert decision.rule_status

    def test_rule_status_is_preserved_on_the_decision(self, model, pipeline) -> None:
        comparison, _ = pipeline
        run = assess_transformations(comparison, model=model)
        assert all(d.rule_status for d in run.with_a_named_rule)

    def test_outcomes_are_workbook_values(self, model, pipeline) -> None:
        comparison, _ = pipeline
        run = assess_transformations(comparison, model=model)
        assert {
            d.final_transformation_outcome for d in run.decisions
        } <= model.transformation_outcomes
