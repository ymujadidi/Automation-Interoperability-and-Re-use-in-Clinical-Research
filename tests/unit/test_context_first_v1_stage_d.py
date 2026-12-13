"""Stage D reports only what the reference set can support (DL-098).

The tests that matter here are the ones that would catch Stage D claiming more than the reference pairs
support: a relation-class metric for a class with no instances, a kappa where chance agreement is
undefined, or a score computed against a human state nobody recorded.
"""

from __future__ import annotations

import pytest

from ovg_crf_mapper.experiments.context_first_v1.stage_d import (
    CORRESPONDENCE_DIMENSIONS,
    DIMENSIONS,
    NOT_ESTIMABLE,
    NOT_ESTIMABLE_NO_ASSERTIONS,
    STAGE_D_ARMS,
    RelationClass,
    cohens_kappa,
    score_conditional_dimension,
    score_correspondence,
    score_dimension,
)


# ======================================================================================
# Absent classes are recorded as absent, never estimated
# ======================================================================================


class TestAbsentClassesAreNotEstimated:
    def test_a_class_with_no_instances_yields_the_marker(self) -> None:
        score = score_correspondence(
            arm="test",
            human_relations=["abstain", "abstain"],
            system_relations=[None, None],
            pair_ids=["a", "b"],
        )
        assert score.does_not_match_recall == NOT_ESTIMABLE
        assert RelationClass.DOES_NOT_MATCH.value in score.not_estimable_classes


# ======================================================================================
# Kappa and macro F1 refuse to be computed where they are undefined
# ======================================================================================


class TestUndefinedStatisticsAreRefused:
    def test_a_constant_rater_gives_a_defined_kappa_of_zero(self) -> None:
        """DL-099. A constant rater does not make kappa undefined; it makes it zero.

        Expected agreement equals observed agreement, so kappa is 0.0 -- the correct reading,
        since a constant rater carries no information beyond chance. An earlier version returned
        the not-estimable marker here and hid a real zero behind it.
        """
        assert cohens_kappa(["a", "a", "a"], ["a", "b", "a"]) == pytest.approx(0.0)
        assert cohens_kappa(["a", "b", "a"], ["c", "c", "c"]) == pytest.approx(0.0)
        assert cohens_kappa(["a", "b", "c"], ["z"] * 3) == pytest.approx(0.0)

    def test_kappa_is_not_estimable_only_where_the_denominator_vanishes(self) -> None:
        """Both raters constant on the same state: every quantity degenerates."""
        assert cohens_kappa(["a", "a", "a"], ["a", "a", "a"]) == NOT_ESTIMABLE

    def test_kappa_is_computed_where_it_is_defined(self) -> None:
        value = cohens_kappa(["a", "a", "b", "b"], ["a", "b", "b", "a"])
        assert isinstance(value, float)
        assert -1.0 <= value <= 1.0

    def test_perfect_agreement_on_two_states_is_kappa_one(self) -> None:
        assert cohens_kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"]) == pytest.approx(1.0)

    def test_macro_f1_is_not_estimable_over_a_single_human_class(self) -> None:
        score = score_dimension(
            arm="t",
            dimension="D1",
            human_states=["different", "different"],
            system_states=["different", "unknown"],
            constructions=["near_lexical", "distant_control"],
        )
        assert score.macro_f1 == NOT_ESTIMABLE

    def test_a_blank_human_state_is_not_scored_against(self) -> None:
        """No ground truth means nothing to be right or wrong about."""
        score = score_dimension(
            arm="t",
            dimension="D1",
            human_states=["same", "", "different"],
            system_states=["same", "same", "unknown"],
            constructions=["near_lexical"] * 3,
        )
        assert score.n == 2
        assert score.exact_agreement_all_n == 1
        assert score.exact_agreement_all_rate == pytest.approx(0.5)


# ======================================================================================
# Determinate and unknown outcomes are never merged
# ======================================================================================


class TestDeterminateAndUnknownAreSeparated:
    def test_agreeing_on_unknown_is_not_counted_as_substantive_assessment(self) -> None:
        """The correction that matters: two parties declining is not agreement about the pair."""
        score = score_dimension(
            arm="t",
            dimension="D1",
            human_states=["unknown", "unknown", "different", "same"],
            system_states=["unknown", "unknown", "unknown", "same"],
            constructions=["near_lexical"] * 4,
        )
        # Three of four match, but two of those matches are both sides abstaining.
        assert score.exact_agreement_all_n == 3
        assert score.exact_agreement_all_rate == pytest.approx(0.75)
        assert score.system_determinate_n == 1
        assert score.agreement_among_system_determinate_n == 1
        assert score.agreement_among_system_determinate_rate == pytest.approx(1.0)
        assert score.human_unknown_n == 2

    def test_a_wholly_abstaining_system_has_no_determinate_agreement_to_report(self) -> None:
        score = score_dimension(
            arm="t",
            dimension="D1",
            human_states=["different", "same"],
            system_states=["unknown", "unknown"],
            constructions=["near_lexical"] * 2,
        )
        assert score.system_determinate_n == 0
        assert score.agreement_among_system_determinate_rate == NOT_ESTIMABLE_NO_ASSERTIONS
        assert score.constant_system_output is True

    def test_constant_system_output_is_flagged(self) -> None:
        score = score_dimension(
            arm="t",
            dimension="D3",
            human_states=["compatible", "incompatible"],
            system_states=["compatible", "compatible"],
            constructions=["near_lexical"] * 2,
        )
        assert score.constant_system_output is True
        assert isinstance(score.kappa, float)


# ======================================================================================
# D4q is scored on the denominator that defines it
# ======================================================================================


class TestD4qIsConditional:
    def test_only_cases_where_d4_triggered_are_eligible(self) -> None:
        score = score_conditional_dimension(
            arm="t",
            human_d4=["incompatible", "equivalent", "incompatible"],
            human_d4q=["yes", "not_applicable", "no"],
            system_d4q=["yes", "", "unknown"],
        )
        assert score.eligible_n == 2
        assert score.exact_agreement_n == 1
        assert score.exact_agreement_rate == pytest.approx(0.5)

    def test_not_applicable_is_counted_and_never_treated_as_abstention(self) -> None:
        """It is the correct answer to a question that did not arise."""
        score = score_conditional_dimension(
            arm="t",
            human_d4=["equivalent", "equivalent"],
            human_d4q=["not_applicable", "not_applicable"],
            system_d4q=["", ""],
        )
        assert score.not_applicable_n == 2
        assert score.eligible_n == 0
        assert score.system_unknown_n == 0
        assert score.exact_agreement_rate == NOT_ESTIMABLE


# ======================================================================================
# The conditions and dimensions fixed before the run
# ======================================================================================


class TestTheDefinedConditions:
    def test_d7_stays_outside_correspondence_derivation(self) -> None:
        assert "D7" in DIMENSIONS
        assert "D7" not in CORRESPONDENCE_DIMENSIONS

    def test_the_arms_are_the_pre_specified_ones(self) -> None:
        assert [arm.name for arm in STAGE_D_ARMS] == ["D-A", "D-B", "D-C", "D-D"]
        assert STAGE_D_ARMS[0].wording_only is True
        assert STAGE_D_ARMS[1].wording_only is False
        assert STAGE_D_ARMS[1].dimension_views is False
        assert STAGE_D_ARMS[2].dimension_views is True
        assert STAGE_D_ARMS[3].assistance is True


# ======================================================================================
# False-positive linking is counted, because it is the number that matters
# ======================================================================================


class TestUnsupportedPositiveAssertions:
    def test_a_positive_relation_against_a_human_does_not_match_is_unsupported(self) -> None:
        score = score_correspondence(
            arm="t",
            human_relations=["doesNotMatch", "doesNotMatch", "doesNotMatch"],
            system_relations=["conformsTo", "doesNotMatch", None],
            pair_ids=["a", "b", "c"],
        )
        assert score.positive_relation_assertions == 1
        assert score.unsupported_positive_assertions == 1
        assert score.unsupported_positive_assertions_per_pair == pytest.approx(1 / 3)
        assert score.unsupported_positive_examples == (("a", "conformsTo"),)
        assert score.positive_assertion_precision == pytest.approx(0.0)
        assert score.vacuity_note == ""
        assert score.does_not_match_recall == pytest.approx(1 / 3)

    def test_zero_unsupported_assertions_is_vacuous_where_nothing_was_asserted(self) -> None:
        """The correction that stops a refusal reading as precision."""
        score = score_correspondence(
            arm="t",
            human_relations=["doesNotMatch", "doesNotMatch"],
            system_relations=[None, None],
            pair_ids=["a", "b"],
        )
        assert score.positive_relation_assertions == 0
        assert score.unsupported_positive_assertions == 0
        assert score.positive_assertion_precision == NOT_ESTIMABLE_NO_ASSERTIONS
        assert "VACUOUS" in score.vacuity_note
        assert score.does_not_match_recall == pytest.approx(0.0)

    def test_abstention_sensitivity_and_precision_are_both_reported(self) -> None:
        """Sensitivity alone would flatter a system that abstains on everything."""
        score = score_correspondence(
            arm="t",
            human_relations=["abstain", "doesNotMatch", "doesNotMatch", "doesNotMatch"],
            system_relations=[None, None, None, None],
            pair_ids=["a", "b", "c", "d"],
        )
        assert score.abstention_sensitivity == pytest.approx(1.0)
        assert score.abstention_precision == pytest.approx(0.25)
