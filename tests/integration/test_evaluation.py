"""Evaluating the real pipeline over `instrument.csv`.

There is no gold dataset for this project, so the point of most of these tests is that the
report says so — clearly, per stage, with a reason — rather than reporting zeros. The
synthetic fixture is used only to exercise the with-gold code paths; nothing computed from it
is a claim about the pipeline.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.evaluation.cli_entry import evaluate_package, run_mode_study
from ovg_crf_mapper.evaluation.datasets import (
    DatasetAvailability,
    LabelledAxis,
    Split,
    load_gold_dataset,
    no_gold_dataset,
)
from ovg_crf_mapper.evaluation.modes import (
    CONTEXT_FIELDS,
    STRUCTURED_FIELDS,
    EvaluationMode,
    apply_mode,
    opaque_identifier,
)
from ovg_crf_mapper.evaluation.reports import build_report
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun, RunStore
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
SYNTHETIC_GOLD = ROOT / "tests" / "fixtures" / "evaluation" / "synthetic_gold" / "labels.json"


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def package():
    return SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT)


@pytest.fixture(scope="module")
def outputs(model, package, tmp_path_factory):
    """One completed run, reused by every report test."""
    with use_reference_model(model):
        run = PipelineRun(
            package, model=model, store=RunStore(tmp_path_factory.mktemp("eval"), "RUN-eval")
        )
        run.execute()
        return run.outputs()


@pytest.fixture(scope="module")
def report_without_gold(outputs, model):
    with use_reference_model(model):
        return build_report(
            outputs,
            no_gold_dataset("no gold dataset was configured"),
            reference_model_version=model.binding.framework_version,
            reference_model_checksum=model.binding.workbook_checksum,
            config_hash=Settings().config_hash(),
        )


class TestNoGoldData:
    def test_the_report_is_still_produced(self, report_without_gold) -> None:
        assert report_without_gold.stages

    def test_it_says_there_is_no_gold_data(self, report_without_gold) -> None:
        assert report_without_gold.gold_availability is DatasetAvailability.ABSENT
        assert "GOLD DATA: NONE" in report_without_gold.render()

    def test_it_warns_against_reading_fidelity_as_correctness(self, report_without_gold) -> None:
        rendered = report_without_gold.render()
        assert "not whether it was right" in rendered

    def test_no_correctness_figure_has_a_value(self, report_without_gold) -> None:
        """The whole point. Not one accuracy, agreement, recall, or F1 is computed."""
        for stage in report_without_gold.stages:
            assert all(metric.value is None for metric in stage.correctness), stage.stage

    def test_every_unevaluable_metric_gives_a_reason(self, report_without_gold) -> None:
        for stage in report_without_gold.stages:
            for metric in stage.correctness:
                assert metric.not_evaluable_reason, f"{stage.stage}/{metric.name}"

    def test_reproducibility_figures_are_real(self, report_without_gold) -> None:
        stage = report_without_gold.stage("import")
        assert stage is not None
        assert any(metric.value is not None for metric in stage.reproducibility)

    def test_calibration_refuses_because_nothing_claims_it(self, report_without_gold) -> None:
        stage = report_without_gold.stage("classification")
        assert stage is not None
        ece = next(m for m in stage.correctness if m.name == "calibration/ece")
        assert "calibrated probabilities" in (ece.not_evaluable_reason or "")


class TestNoCollapsedScore:
    def test_the_report_has_no_overall_score_field(self, report_without_gold) -> None:
        """Plan Stage 13 acceptance: no end-to-end score hides stage-specific failure."""
        fields = set(type(report_without_gold).model_fields)
        assert not {"overall", "overall_score", "score", "accuracy"} & fields

    def test_every_stage_is_reported_separately(self, report_without_gold) -> None:
        names = [stage.stage for stage in report_without_gold.stages]
        assert names == [
            "import",
            "eligibility",
            "normalisation",
            "classification",
            "retrieval",
            "coverage",
            "semantic_dimensions",
            "correspondence",
            "transformation",
        ]

    def test_every_metric_states_its_denominator(self, report_without_gold) -> None:
        """Plan Stage 13 acceptance: every metric has a defined denominator."""
        for stage in report_without_gold.stages:
            for metric in (*stage.reproducibility, *stage.correctness):
                assert metric.denominator >= 0
                if metric.value is not None:
                    assert metric.denominator > 0, metric.name

    def test_reproducibility_and_correctness_are_separated(self, report_without_gold) -> None:
        rendered = report_without_gold.render()
        assert "reproducibility (properties of this run)" in rendered
        assert "correctness (requires adjudicated answers)" in rendered


class TestWhatTheRunActuallyShows:
    def test_the_abstention_rate_is_reported_beside_the_unknown_dimensions(
        self, report_without_gold
    ) -> None:
        """DL-032 made checkable: near-total unknowns, hence total abstention."""
        dimensions = report_without_gold.stage("semantic_dimensions")
        correspondence = report_without_gold.stage("correspondence")
        assert dimensions is not None
        assert correspondence is not None
        d2 = next(m for m in dimensions.reproducibility if m.name == "dimensions/D2/unknown_rate")
        abstention = next(
            m for m in correspondence.reproducibility if m.name == "relations/abstention_rate"
        )
        assert d2.value == 1.0
        assert abstention.value == 1.0

    def test_automation_never_asserted_out_of_scope(self, report_without_gold) -> None:
        """DL-030, checked as a number rather than trusted."""
        coverage = report_without_gold.stage("coverage")
        assert coverage is not None
        violations = next(
            m
            for m in coverage.reproducibility
            if m.name == "coverage/violations_automation_asserted_out_of_scope"
        )
        assert violations.value == 0.0

    def test_no_conversion_was_asserted_against_a_failed_precondition(
        self, report_without_gold
    ) -> None:
        transformation = report_without_gold.stage("transformation")
        assert transformation is not None
        unsafe = next(
            m
            for m in transformation.reproducibility
            if m.name == "transformation/unsafe_transform_rate"
        )
        assert unsafe.value == 0.0

    def test_no_outcome_is_asserted_with_unknown_preconditions(self, report_without_gold) -> None:
        """Zero, and it is the point of DL-085.

        This metric was written to measure the defect: it counted 16 of 154 pairs asserting
        `canDerive` or `normalisesTo` while recording that the rule's preconditions were
        unknown. The contract now refuses such a record, so the count is structurally zero and
        the metric has become a regression guard rather than a measurement.

        The denominator is 151, not 154: the three routed-out data-management controls form no
        pair at all, so they are absent from it rather than counted as established (DL-083).
        """
        transformation = report_without_gold.stage("transformation")
        assert transformation is not None
        unestablished = next(
            m
            for m in transformation.reproducibility
            if m.name == "transformation/outcome_asserted_with_unestablished_preconditions"
        )
        assert unestablished.numerator == 0
        assert unestablished.denominator == 151

    def test_retrieval_reports_that_nothing_is_scorable(self, report_without_gold) -> None:
        retrieval = report_without_gold.stage("retrieval")
        assert retrieval is not None
        scorable = next(
            m for m in retrieval.reproducibility if m.name == "retrieval/scorable_cases"
        )
        assert scorable.value == 0.0
        assert scorable.detail["cases_without_a_gold_target"] == 198.0


@pytest.fixture(scope="module")
def report(outputs, model):
    """The same run evaluated against the synthetic fixture."""
    with use_reference_model(model):
        return build_report(
            outputs,
            load_gold_dataset(SYNTHETIC_GOLD),
            split=Split.DEVELOPMENT,
            reference_model_version=model.binding.framework_version,
            reference_model_checksum=model.binding.workbook_checksum,
            config_hash=Settings().config_hash(),
        )


class TestWithSyntheticGold:
    """Exercises the with-gold code paths. Not a measurement of anything."""

    def test_the_gold_summary_appears(self, report) -> None:
        assert report.gold_availability is DatasetAvailability.AVAILABLE
        assert "GOLD DATA:" in report.render()
        assert report.gold_summary["axis/role"] == 4

    def test_the_leakage_check_runs(self, report) -> None:
        assert "no leakage" in report.leakage.summary()

    def test_labels_that_name_no_real_occurrence_are_ungraded_not_wrong(self, report) -> None:
        """The synthetic case ids do not exist in instrument.csv, so nothing is scored."""
        eligibility = report.stage("eligibility")
        assert eligibility is not None
        assert all(m.value is None for m in eligibility.correctness)

    def test_a_frozen_model_mismatch_would_be_flagged(self, outputs, model) -> None:
        with use_reference_model(model):
            gold = load_gold_dataset(SYNTHETIC_GOLD).model_copy(
                update={"frozen_reference_model_checksum": "a-different-model"}
            )
            report = build_report(
                outputs,
                gold,
                reference_model_checksum=model.binding.workbook_checksum,
            )
        assert report.frozen_model_matches_run is False
        assert "not a final evaluation" in report.render()

    def test_a_matching_frozen_model_is_not_flagged(self, outputs, model) -> None:
        with use_reference_model(model):
            gold = load_gold_dataset(SYNTHETIC_GOLD).model_copy(
                update={"frozen_reference_model_checksum": model.binding.workbook_checksum}
            )
            report = build_report(
                outputs, gold, reference_model_checksum=model.binding.workbook_checksum
            )
        assert report.frozen_model_matches_run is True
        assert "not a final evaluation" not in report.render()


@pytest.fixture(scope="module")
def occurrence(outputs) -> SourceOccurrence:
    """A component rich enough that restricting it visibly removes something."""
    return next(o for o in outputs.imported.occurrences if o.source_response_domain)


class TestModeRestriction:
    def test_the_full_mode_changes_nothing(self, occurrence) -> None:
        assert apply_mode(occurrence, EvaluationMode.FULL_STRUCTURED_REPRESENTATION) is occurrence

    def test_wording_plus_context_drops_structured_metadata(self, occurrence) -> None:
        restricted = apply_mode(occurrence, EvaluationMode.WORDING_PLUS_CONTEXT)
        assert restricted.source_datatype is None
        assert restricted.source_response_domain is None
        assert restricted.platform_profile == {}

    def test_wording_plus_context_keeps_the_context(self, occurrence) -> None:
        restricted = apply_mode(occurrence, EvaluationMode.WORDING_PLUS_CONTEXT)
        assert restricted.source_form == occurrence.source_form
        assert restricted.source_text_original == occurrence.source_text_original

    def test_wording_only_drops_the_context_too(self, occurrence) -> None:
        restricted = apply_mode(occurrence, EvaluationMode.WORDING_ONLY)
        assert restricted.source_section is None
        assert restricted.source_description is None
        assert restricted.source_form == "form"

    def test_wording_only_hashes_the_identifier(self, occurrence) -> None:
        """`sc_temp_degc` is structured metadata wearing a variable name."""
        restricted = apply_mode(occurrence, EvaluationMode.WORDING_ONLY)
        assert restricted.source_component_id != occurrence.source_component_id
        assert restricted.source_component_id.startswith("ID-")

    def test_the_opaque_identifier_is_stable(self) -> None:
        assert opaque_identifier("sc_temp") == opaque_identifier("sc_temp")
        assert opaque_identifier("sc_temp") != opaque_identifier("sc_pulse")

    def test_restriction_keeps_the_occurrence_id_so_pairing_holds(self, occurrence) -> None:
        for mode in EvaluationMode:
            assert apply_mode(occurrence, mode).occurrence_id == occurrence.occurrence_id

    def test_the_ablation_lists_name_real_fields(self, occurrence) -> None:
        """A typo here would silently stop ablating that field."""
        for field in (*STRUCTURED_FIELDS, *CONTEXT_FIELDS):
            assert field in type(occurrence).model_fields, field

    def test_the_two_lists_do_not_overlap(self) -> None:
        assert not set(STRUCTURED_FIELDS) & set(CONTEXT_FIELDS)


@pytest.fixture(scope="module")
def study(model, package):
    """Retrieval under all three RQ1 modes over the same package."""
    with use_reference_model(model):
        return run_mode_study(
            package, model=model, settings=Settings(), gold=no_gold_dataset("none")
        )


class TestRq1ModeStudy:
    def test_every_mode_retrieves_for_the_same_components(self, study) -> None:
        """The gate is held fixed, so a restricted mode retrieves worse, not nothing."""
        runs, _ = study
        counts = {mode: sum(1 for r in run.results if r.candidates) for mode, run in runs.items()}
        # Every mode retrieves for the same components: the point of the assertion is
        # that the count is identical across modes, and scope routing runs before any
        # of them, so it shifts all three equally (DL-083).
        assert set(counts.values()) == {151}

    def test_the_comparison_is_paired(self, study) -> None:
        _, comparisons = study
        assert all(c.paired_cases == 198 for c in comparisons)

    def test_the_buckets_account_for_every_paired_case(self, study) -> None:
        _, comparisons = study
        for comparison in comparisons:
            total = (
                comparison.same_top_candidate
                + comparison.different_top_candidate
                + comparison.only_a_retrieved_anything
                + comparison.only_b_retrieved_anything
                + comparison.neither_retrieved_anything
            )
            assert total == comparison.paired_cases

    def test_more_metadata_changes_more_answers(self, study) -> None:
        """Sensitivity, not improvement. Recorded because it is what the run shows."""
        _, comparisons = study
        by_pair = {(c.mode_a, c.mode_b): c for c in comparisons}
        context_only = by_pair[(EvaluationMode.WORDING_ONLY, EvaluationMode.WORDING_PLUS_CONTEXT)]
        extremes = by_pair[
            (EvaluationMode.WORDING_ONLY, EvaluationMode.FULL_STRUCTURED_REPRESENTATION)
        ]
        assert (extremes.agreement or 1.0) < (context_only.agreement or 0.0)

    def test_a_difference_is_never_called_an_improvement(self, study) -> None:
        _, comparisons = study
        for comparison in comparisons:
            assert "not an improvement" in comparison.summary()
            assert comparison.a_hit_b_missed is None

    def test_agreement_is_over_cases_where_both_retrieved(self, study) -> None:
        _, comparisons = study
        comparison = comparisons[0]
        compared = comparison.same_top_candidate + comparison.different_top_candidate
        assert comparison.agreement == pytest.approx(comparison.same_top_candidate / compared)


class TestReportSerialisation:
    def test_the_report_serialises_to_json(self, report_without_gold) -> None:
        payload = json.loads(report_without_gold.to_json())
        assert payload["report_version"] == "evaluation-report-1.0.0"
        assert len(payload["stages"]) == 9

    def test_the_json_keeps_the_not_evaluable_reasons(self, report_without_gold) -> None:
        payload = json.loads(report_without_gold.to_json())
        reasons = [
            metric["not_evaluable_reason"]
            for stage in payload["stages"]
            for metric in stage["correctness"]
        ]
        assert all(reasons)


class TestEvaluatePackage:
    def test_it_runs_end_to_end(self, model, package, tmp_path) -> None:
        with use_reference_model(model):
            report, _run, _load = evaluate_package(
                package, model=model, settings=Settings(), work_dir=tmp_path
            )
        assert report.gold_availability is DatasetAvailability.ABSENT
        assert len(report.stages) == 9

    def test_a_gold_path_is_honoured(self, model, package, tmp_path) -> None:
        with use_reference_model(model):
            report, _run, _load = evaluate_package(
                package,
                model=model,
                settings=Settings(),
                gold_path=SYNTHETIC_GOLD,
                work_dir=tmp_path,
            )
        assert report.gold_availability is DatasetAvailability.AVAILABLE
        assert report.gold_summary[f"axis/{LabelledAxis.ROLE.value}"] == 4
