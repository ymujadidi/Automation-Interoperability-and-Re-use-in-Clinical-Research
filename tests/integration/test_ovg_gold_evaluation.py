"""The supplied OVG reference tables, loaded and evaluated against.

These run on the real `data/gold/` tables, not fixtures. They are the regression net for the
post-gold evaluation: if a later change moves a headline figure, one of these fails and says
which.

Every figure asserted here is a **provisional reference evaluation** — the labels are
`provisional_high_confidence`, not curator-approved.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.enums import CoverageOutcome, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.evaluation.datasets import (
    LabelApproval,
    LabelledAxis,
)
from ovg_crf_mapper.evaluation.disagreements import (
    DisagreementKind,
    DisagreementReport,
    collect_disagreements,
)
from ovg_crf_mapper.evaluation.metrics import Prediction
from ovg_crf_mapper.evaluation.ovg_gold import load_ovg_gold, pair_gold_rows
from ovg_crf_mapper.evaluation.predicate_check import check_predicates
from ovg_crf_mapper.evaluation.reports import build_report
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun, RunStore
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
OCCURRENCE_GOLD = ROOT / "data" / "gold" / "OVG_instrument_occurrence_gold_v0_1.csv"
PAIR_GOLD = ROOT / "data" / "gold" / "OVG_instrument_semantic_pair_gold_v0_1.csv"


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def run(model, tmp_path_factory):
    with use_reference_model(model):
        pipeline = PipelineRun(
            SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
            model=model,
            store=RunStore(tmp_path_factory.mktemp("ovg-gold"), "RUN-ovg-gold"),
        )
        pipeline.execute()
        return pipeline


@pytest.fixture(scope="module")
def loaded(model, run):
    with use_reference_model(model):
        return load_ovg_gold(OCCURRENCE_GOLD, PAIR_GOLD, imported=run.imported)


@pytest.fixture(scope="module")
def report(model, run, loaded):
    gold, _ = loaded
    with use_reference_model(model):
        return build_report(
            run.outputs(),
            gold,
            reference_model_version=model.binding.framework_version,
            reference_model_checksum=model.binding.workbook_checksum,
            config_hash=Settings().config_hash(),
            predicate_check=check_predicates(pair_gold_rows(PAIR_GOLD), model=model),
        )


class TestLoading:
    def test_every_gold_row_resolves_to_an_imported_component(self, loaded) -> None:
        """A gold row naming a field the import did not produce is a denominator problem."""
        _, load_report = loaded
        assert load_report.unresolved_source_fields == ()
        assert load_report.occurrence_rows == 198
        assert load_report.pair_rows == 52

    def test_only_gold_ready_rows_become_labels(self, loaded) -> None:
        _, load_report = loaded
        assert load_report.skipped_not_ready == {"classification": 44, "retrieval": 66}

    def test_the_expected_number_of_labels_is_created(self, loaded) -> None:
        gold, load_report = loaded
        assert load_report.labels_created == 1677
        assert len(gold.labels) == 1677

    def test_the_labels_are_provisional_not_approved(self, loaded) -> None:
        """They are `provisional_high_confidence`; nothing may report them as final."""
        gold, _ = loaded
        assert gold.provisional is True
        assert gold.approval_counts == {LabelApproval.PROVISIONAL.value: 1677}

    def test_potential_gap_is_not_aliased_onto_a_pipeline_outcome(self, loaded) -> None:
        """The pipeline has no `potential_gap` coverage outcome; inventing an alias would
        manufacture agreement."""
        _, load_report = loaded
        assert load_report.unaliased_coverage_values == {"potential_gap": 17}

    def test_a_pair_case_id_is_the_pair_key(self, loaded) -> None:
        """Not the occurrence id. Re-joining the target onto it matches nothing."""
        gold, _ = loaded
        label = gold.for_axis(LabelledAxis.DIMENSION)[0]
        assert label.target_standard_id
        assert label.case_id.endswith(f"|{label.target_standard_id}")


@pytest.fixture(scope="module")
def checked(model):
    """The adjudicated dimension states, run through the workbook predicates."""
    with use_reference_model(model):
        return check_predicates(pair_gold_rows(PAIR_GOLD), model=model)


class TestPredicateCheck:
    """The result that separates a deriver defect from an evidence shortage."""

    def test_every_adjudicated_relation_is_reproduced(self, checked) -> None:
        """Specification section 8: states first, relation derived from the predicates."""
        agreement = checked.agreement()
        assert agreement.value == 1.0
        assert agreement.denominator == 52

    def test_no_row_failed_to_build(self, checked) -> None:
        assert checked.errors == ()

    def test_the_hard_negatives_are_reproduced_too(self, checked) -> None:
        """Six pairs whose adjudicated relation is doesNotMatch."""
        result = checked.agreement_on("hard_negative")
        assert result.value == 1.0
        assert result.denominator == 6

    def test_the_targets_are_reproduced(self, checked) -> None:
        result = checked.agreement_on("target")
        assert result.value == 1.0
        assert result.denominator == 46

    def test_the_gold_abstention_is_reproduced_as_an_abstention(self, checked) -> None:
        """P046: D2 unknown is relationship-determining, so the correct answer is no relation."""
        abstained = [c for c in checked.evaluated if c.gold_relation is None]
        assert len(abstained) == 1
        assert abstained[0].derived_relation is None
        assert abstained[0].agrees


class TestStageResults:
    """Headline figures. A change that moves one of these should have to say why."""

    def test_the_report_is_titled_provisional(self, report) -> None:
        assert report.title == "PROVISIONAL REFERENCE EVALUATION"
        assert "not curator-approved" in report.render()

    def test_eligibility_is_exact(self, report) -> None:
        stage = report.stage("eligibility")
        assert stage is not None
        accuracy = next(m for m in stage.correctness if m.name.endswith("decision_accuracy"))
        assert accuracy.value == 1.0
        assert accuracy.denominator == 198

    def test_neither_named_eligibility_failure_mode_occurs(self, report) -> None:
        stage = report.stage("eligibility")
        assert stage is not None
        for name in (
            "eligibility/false_inclusion_of_interface_controls",
            "eligibility/false_exclusion_of_derived_clinical_fields",
        ):
            metric = next(m for m in stage.correctness if m.name == name)
            assert metric.value == 0.0
            assert metric.denominator > 0

    def test_retrieval_is_scored_only_where_a_gold_target_exists(self, report) -> None:
        """66 components have no gold target; they are not retrieval misses."""
        stage = report.stage("retrieval")
        assert stage is not None
        recall = next(m for m in stage.correctness if m.name == "retrieval/recall_at_5")
        assert recall.denominator == 132

    def test_dimension_agreement_is_now_computable(self, report) -> None:
        """It was not: the pair key was being built twice, so nothing matched."""
        stage = report.stage("semantic_dimensions")
        assert stage is not None
        d4 = next(m for m in stage.correctness if m.name == "dimensions/D4/observed_agreement")
        assert d4.value is not None
        assert d4.denominator > 0

    def test_dimensions_agree_where_the_pipeline_had_evidence(self, report) -> None:
        """D5 splits by evidence source, and the split is the point.

        Before Stage 17 this asserted perfect agreement where evidence existed, on 10 pairs.
        Stage 17's structured temporal comparison resolves 12 and gets 11 right, so the
        assertion is now that agreement is high where evidence existed and separable from the
        unresolved remainder — not that it is perfect. A perfect score on a smaller denominator
        was a fact about the old comparator, not a property worth locking in.
        """
        stage = report.stage("semantic_dimensions")
        assert stage is not None
        with_evidence = next(
            m for m in stage.correctness if m.name == "dimensions/D5/agreement[evidence=ch3]"
        )
        without = next(
            m
            for m in stage.correctness
            if m.name == "dimensions/D5/agreement[evidence=not_represented]"
        )
        assert with_evidence.value is not None
        assert with_evidence.value >= 0.9
        assert with_evidence.denominator >= 12
        # The unresolved remainder is reported separately rather than averaged in.
        assert without.value == 0.0

    def test_the_relation_is_unmeasurable_because_the_pipeline_abstains(self, report) -> None:
        """Not a low score: no score. The pipeline asserted nothing to be wrong about."""
        stage = report.stage("correspondence")
        assert stage is not None
        accuracy = next(
            m for m in stage.correctness if m.name == "relations/accuracy_among_asserted"
        )
        assert accuracy.value is None
        assert "abstained" in (accuracy.not_evaluable_reason or "")


@pytest.fixture(scope="module")
def collected(model, run, loaded):
    """Row-by-row disagreements across three axes."""
    gold, _ = loaded
    typed = {a.occurrence_id: a for a in run._typed().assessments}
    classified = {c.occurrence_id: c for c in run._classified().results}
    covered = {d.occurrence_id: d for d in run._covered().decisions}
    fields = {o.occurrence_id: o.source_component_id for o in run.imported.occurrences}

    with use_reference_model(model):
        rows = list(
            collect_disagreements(
                LabelledAxis.ROLE,
                [
                    Prediction(case_id=k, gold=None, predicted=c.role.label)
                    for k, c in classified.items()
                ],
                gold,
                source_fields=fields,
            )
        )
        rows += collect_disagreements(
            LabelledAxis.ELIGIBILITY,
            [
                Prediction(case_id=k, gold=None, predicted=a.typing.decision.value)
                for k, a in typed.items()
            ],
            gold,
            source_fields=fields,
        )
        rows += collect_disagreements(
            LabelledAxis.COVERAGE,
            [
                Prediction(
                    case_id=k,
                    gold=None,
                    predicted=(None if d.outcome is CoverageOutcome.UNCERTAIN else d.outcome.value),
                )
                for k, d in covered.items()
            ],
            gold,
            source_fields=fields,
        )
    return DisagreementReport(rows=tuple(rows))


class TestDisagreements:
    def test_eligibility_has_no_disagreements_at_all(self, collected) -> None:
        assert collected.for_axis("eligibility") == ()

    def test_an_abstention_is_not_counted_as_a_disagreement(self, collected) -> None:
        """A cautious pipeline must not be scored as a wrong one."""
        coverage = collected.for_axis("coverage")
        assert any(row.kind is DisagreementKind.ABSTAINED for row in coverage)
        assert any(row.kind is DisagreementKind.DISAGREED for row in coverage)

    def test_role_disagreements_are_now_the_opposite_error(self, collected) -> None:
        """DL-051 turned 54 role disagreements into 10, and reversed their shape.

        Before: 52 of 54 had gold `screening` and a pipeline label read off the question
        wording. After: structural context supplies `screening` everywhere, and every
        remaining error is the converse -- a field the adjudicator judged administrative or
        concomitant-medication, which the form context has swept into `screening`.

        That residual is honest and is reported rather than tuned away: form context cannot
        distinguish an administrative field on a screening form from a screening one.
        """
        disagreed = [
            row for row in collected.for_axis("role") if row.kind is DisagreementKind.DISAGREED
        ]
        assert len(disagreed) == 10
        assert all(row.pipeline_value == "screening" for row in disagreed)
        assert {row.gold_value for row in disagreed} == {
            "study_administration",
            "concomitant_medication",
        }

    def test_role_no_longer_abstains(self, collected) -> None:
        """Structural context resolves every eligible occurrence (DL-051)."""
        assert not [
            row for row in collected.for_axis("role") if row.kind is DisagreementKind.ABSTAINED
        ]

    def test_disagreements_name_the_source_field_not_just_the_hash(self, collected) -> None:
        """`sc_age` is reviewable; `OCC-redcap-df1eb…` is not."""
        assert all(row.source_field for row in collected.rows)

    def test_the_report_groups_by_axis_and_kind(self, collected) -> None:
        counts = collected.counts()
        assert "role" in counts
        assert set(counts["role"]) <= {"disagreed", "abstained", "not_adjudicated"}
