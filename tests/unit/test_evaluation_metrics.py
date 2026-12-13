"""Metric primitives.

These test the arithmetic and, more importantly, the refusals: what happens when there is
nothing to measure. A metric that quietly returns 0.0 over an empty set is the single most
dangerous thing this module could do, so most of these tests are about that.
"""

from __future__ import annotations

import math

import pytest

from ovg_crf_mapper.evaluation.calibration import expected_calibration_error, reliability
from ovg_crf_mapper.evaluation.metrics import (
    MetricResult,
    Prediction,
    accuracy,
    cohens_kappa,
    confusion_matrix,
    macro_f1,
    mean_reciprocal_rank,
    not_evaluable,
    observed_agreement,
    per_class_scores,
    recall_at_k,
    risk_coverage,
)


def p(case: str, gold: str | None, predicted: str | None, confidence: float | None = None):
    return Prediction(case_id=case, gold=gold, predicted=predicted, confidence=confidence)


class TestEmptyIsNotZero:
    def test_accuracy_over_nothing_is_not_evaluable(self) -> None:
        result = accuracy([])
        assert result.value is None
        assert result.denominator == 0
        assert "no case" in (result.not_evaluable_reason or "")

    def test_accuracy_over_ungraded_cases_is_not_evaluable(self) -> None:
        """Predictions with no gold label are not wrong answers; there is nothing to compare."""
        result = accuracy([p("a", None, "x"), p("b", None, "y")])
        assert result.value is None

    def test_total_abstention_is_reported_as_such(self) -> None:
        result = accuracy([p("a", "x", None), p("b", "y", None)])
        assert result.value is None
        assert "abstained" in (result.not_evaluable_reason or "")
        assert result.denominator == 2

    def test_macro_f1_over_nothing_is_not_evaluable(self) -> None:
        assert macro_f1([]).value is None

    def test_recall_without_gold_targets_is_not_evaluable(self) -> None:
        result = recall_at_k([("a", ("X", "Y"))], {}, 5)
        assert result.value is None
        assert result.denominator == 0

    def test_mrr_without_gold_targets_is_not_evaluable(self) -> None:
        assert mean_reciprocal_rank([("a", ("X",))], {}).value is None

    def test_agreement_without_shared_ratings_is_not_evaluable(self) -> None:
        assert observed_agreement([None, None], ["a", "b"]).value is None

    def test_a_not_evaluable_result_always_carries_its_reason(self) -> None:
        result = not_evaluable("x", "because")
        assert result.value is None
        assert result.not_evaluable_reason == "because"


class TestAbstentionIsNotError:
    def test_abstentions_leave_the_accuracy_denominator(self) -> None:
        predictions = [p("a", "x", "x"), p("b", "y", "y"), p("c", "z", None)]
        result = accuracy(predictions)
        assert result.value == 1.0
        assert result.denominator == 2
        assert result.detail["abstained"] == 1.0

    def test_the_abstention_rate_travels_with_the_accuracy(self) -> None:
        result = accuracy([p("a", "x", "x"), p("b", "y", None)])
        assert result.detail["abstention_rate"] == 0.5

    def test_abstentions_are_not_a_confusion_matrix_class(self) -> None:
        matrix = confusion_matrix([p("a", "x", None), p("b", "x", "x")])
        assert matrix.labels == ("x",)
        assert matrix.abstained == {"x": 1}
        assert matrix.scored == 1
        assert matrix.attempted == 2

    def test_an_abstention_does_not_count_as_a_false_positive(self) -> None:
        scores = per_class_scores([p("a", "x", None), p("b", "x", "x")])
        assert scores["x"].false_positive == 0
        assert scores["x"].true_positive == 1


class TestArithmetic:
    def test_accuracy(self) -> None:
        result = accuracy([p("a", "x", "x"), p("b", "y", "x"), p("c", "y", "y")])
        assert result.value == pytest.approx(2 / 3)

    def test_per_class_precision_and_recall(self) -> None:
        scores = per_class_scores(
            [p("a", "x", "x"), p("b", "y", "x"), p("c", "x", "y"), p("d", "x", "x")]
        )
        assert scores["x"].true_positive == 2
        assert scores["x"].false_positive == 1
        assert scores["x"].false_negative == 1
        assert scores["x"].precision == pytest.approx(2 / 3)
        assert scores["x"].recall == pytest.approx(2 / 3)

    def test_a_class_never_predicted_has_no_precision(self) -> None:
        scores = per_class_scores([p("a", "x", "y"), p("b", "y", "y")])
        assert scores["x"].precision is None
        assert scores["x"].recall == 0.0

    def test_macro_f1_averages_over_gold_classes_only(self) -> None:
        """A class the system invented cannot move the headline number."""
        result = macro_f1([p("a", "x", "x"), p("b", "x", "invented")])
        assert result.detail["classes_in_gold"] == 1.0
        assert result.detail["classes_averaged"] == 1.0

    def test_recall_at_k_respects_k(self) -> None:
        ranked = [("a", ("W", "X", "Y")), ("b", ("Z", "Q"))]
        gold = {"a": "Y", "b": "Z"}
        assert recall_at_k(ranked, gold, 1).value == pytest.approx(0.5)
        assert recall_at_k(ranked, gold, 3).value == pytest.approx(1.0)

    def test_cases_without_a_gold_target_leave_the_recall_denominator(self) -> None:
        result = recall_at_k([("a", ("X",)), ("b", ("Y",))], {"a": "X"}, 1)
        assert result.denominator == 1
        assert result.value == 1.0
        assert result.detail["cases_without_a_gold_target"] == 1.0

    def test_mrr_counts_a_miss_as_zero(self) -> None:
        result = mean_reciprocal_rank([("a", ("X", "Y")), ("b", ("Q",))], {"a": "Y", "b": "Z"})
        assert result.value == pytest.approx(0.25)
        assert result.detail["cases_where_gold_was_retrieved"] == 1.0

    def test_observed_agreement(self) -> None:
        result = observed_agreement(["a", "b", "c"], ["a", "b", "x"])
        assert result.value == pytest.approx(2 / 3)


class TestKappa:
    def test_perfect_agreement_over_two_categories(self) -> None:
        result = cohens_kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"])
        assert result.value == pytest.approx(1.0)

    def test_chance_agreement_is_corrected_for(self) -> None:
        result = cohens_kappa(["a", "a", "b", "b"], ["a", "b", "a", "b"])
        assert result.value == pytest.approx(0.0)
        assert result.detail["observed"] == pytest.approx(0.5)

    def test_a_single_category_makes_kappa_undefined(self) -> None:
        """Expected in this data: dimension states are dominated by `unknown`."""
        result = cohens_kappa(["unknown"] * 5, ["unknown"] * 5)
        assert result.value is None
        assert "single category" in (result.not_evaluable_reason or "")
        assert result.denominator == 5

    def test_mismatched_lengths_are_refused(self) -> None:
        with pytest.raises(ValueError, match="equal-length"):
            cohens_kappa(["a"], ["a", "b"])


class TestRiskCoverage:
    def test_without_confidence_the_curve_cannot_be_drawn(self) -> None:
        results = risk_coverage([p("a", "x", "x"), p("b", "y", "y")])
        assert len(results) == 1
        assert results[0].value is None
        assert "confidence" in (results[0].not_evaluable_reason or "")

    def test_error_rises_as_coverage_grows(self) -> None:
        predictions = [p(f"c{i}", "x", "x", 1.0 - i * 0.05) for i in range(10)]
        predictions.extend(p(f"w{i}", "x", "y", 0.4 - i * 0.05) for i in range(10))
        results = risk_coverage(predictions)
        values = [r.value for r in results if r.value is not None]
        assert values == sorted(values)


class TestCalibration:
    def test_no_claim_means_no_calibration_figure(self) -> None:
        result = expected_calibration_error([p("a", "x", "x", 0.9)], calibration_claimed=False)
        assert result.value is None
        assert "calibrated probabilities" in (result.not_evaluable_reason or "")

    def test_no_claim_means_no_reliability_diagram_either(self) -> None:
        assert reliability([p("a", "x", "x", 0.9)], calibration_claimed=False) == ()

    def test_a_claimed_and_perfectly_calibrated_set_has_no_error(self) -> None:
        predictions = [p(f"c{i}", "x", "x", 0.95) for i in range(10)]
        result = expected_calibration_error(predictions, calibration_claimed=True)
        assert result.value == pytest.approx(0.05)

    def test_overconfidence_shows_as_a_positive_gap(self) -> None:
        predictions = [p("a", "x", "x", 0.95), p("b", "x", "y", 0.95)]
        bands = reliability(predictions, calibration_claimed=True)
        populated = [band for band in bands if band.count]
        assert populated[0].gap == pytest.approx(0.45)


class TestMetricResultContract:
    def test_a_value_and_a_denominator_render_together(self) -> None:
        result = MetricResult(name="m", value=0.5, denominator=4)
        assert str(result) == "m: 0.5000 (n=4)"

    def test_a_missing_value_renders_its_reason(self) -> None:
        assert "not evaluable" in str(not_evaluable("m", "nothing to measure"))

    def test_a_negative_denominator_is_refused(self) -> None:
        with pytest.raises(ValueError, match="greater than or equal to 0"):
            MetricResult(name="m", value=0.0, denominator=-1)

    def test_a_metric_is_frozen(self) -> None:
        result = MetricResult(name="m", value=0.5, denominator=1)
        with pytest.raises(ValueError, match=r"frozen"):
            result.value = 0.9

    def test_values_are_finite(self) -> None:
        result = MetricResult(name="m", value=0.5, denominator=1)
        assert math.isfinite(result.value or 0.0)
