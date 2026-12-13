"""Gold data discipline: absence, weak labels, lineage partitioning, and leakage."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovg_crf_mapper.evaluation.datasets import (
    DatasetAvailability,
    GoldDataset,
    GoldLabel,
    LabelledAxis,
    LabelProvenance,
    LabelStrength,
    Split,
    load_gold_dataset,
    no_gold_dataset,
)
from ovg_crf_mapper.evaluation.partitions import check_leakage, partition_by_lineage

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "evaluation" / "synthetic_gold"
LABELS = FIXTURES / "labels.json"
LEAKY = FIXTURES / "leaky_labels.json"

PROVENANCE = LabelProvenance(adjudicator="test", independent_of_pipeline_output=True)


def label(**kwargs) -> GoldLabel:
    defaults = {
        "case_id": "OCC-1",
        "axis": LabelledAxis.ROLE,
        "value": "baseline",
        "strength": LabelStrength.ADJUDICATED,
        "split": Split.DEVELOPMENT,
        "form_lineage": "LIN-A",
        "provenance": PROVENANCE,
    }
    return GoldLabel(**{**defaults, **kwargs})


class TestAbsence:
    def test_no_path_is_an_absent_dataset_not_an_empty_one(self) -> None:
        dataset = load_gold_dataset(None)
        assert dataset.availability is DatasetAvailability.ABSENT
        assert dataset.absence_reason
        assert dataset.labels == ()

    def test_a_missing_file_is_absent_rather_than_an_error(self, tmp_path) -> None:
        """The normal state of this repository. Every caller has to handle it."""
        dataset = load_gold_dataset(tmp_path / "nothing.json")
        assert dataset.availability is DatasetAvailability.ABSENT
        assert "nothing.json" in (dataset.absence_reason or "")

    def test_an_unreadable_file_does_raise(self, tmp_path) -> None:
        """A silently skipped evaluation is worse than a failed one."""
        broken = tmp_path / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        with pytest.raises(ValueError, match=r"Expecting|JSON|delimiter"):
            load_gold_dataset(broken)

    def test_a_file_with_no_labels_is_absent(self, tmp_path) -> None:
        empty = tmp_path / "empty.json"
        empty.write_text(json.dumps({"labels": []}), encoding="utf-8")
        assert load_gold_dataset(empty).availability is DatasetAvailability.ABSENT

    def test_absence_must_be_explained(self) -> None:
        with pytest.raises(ValueError, match="must say why"):
            GoldDataset(availability=DatasetAvailability.ABSENT)

    def test_an_absent_dataset_cannot_carry_labels(self) -> None:
        with pytest.raises(ValueError, match="must not carry labels"):
            GoldDataset(
                availability=DatasetAvailability.ABSENT,
                absence_reason="none",
                labels=(label(),),
            )

    def test_an_available_dataset_cannot_be_empty(self) -> None:
        """An empty available dataset would be scored as though it had been evaluated."""
        with pytest.raises(ValueError, match="must carry labels"):
            GoldDataset(availability=DatasetAvailability.AVAILABLE)

    def test_the_absence_helper_produces_a_valid_dataset(self) -> None:
        assert no_gold_dataset("nothing configured").absence_reason


class TestLabelDiscipline:
    def test_a_weak_label_cannot_enter_the_final_split(self) -> None:
        """Dataset discipline rule 5, enforced by the contract."""
        with pytest.raises(ValueError, match="weak label in the final"):
            label(strength=LabelStrength.WEAK, split=Split.FINAL)

    def test_a_weak_label_is_fine_in_development(self) -> None:
        assert label(strength=LabelStrength.WEAK, split=Split.DEVELOPMENT).value == "baseline"

    def test_a_dimension_label_must_name_its_dimension(self) -> None:
        with pytest.raises(ValueError, match="which dimension"):
            label(axis=LabelledAxis.DIMENSION, value="equivalent")

    def test_a_dimension_label_with_its_dimension_is_accepted(self) -> None:
        entry = label(axis=LabelledAxis.DIMENSION, value="equivalent", dimension_id="D1")
        assert entry.dimension_id == "D1"

    def test_a_null_value_is_a_label_that_the_answer_is_nothing(self) -> None:
        """Distinguished from a missing label, which is simply absent from the dataset."""
        entry = label(axis=LabelledAxis.REFERENCE_TARGET, value=None)
        assert entry.value is None


class TestSyntheticFixture:
    def test_it_loads(self) -> None:
        dataset = load_gold_dataset(LABELS)
        assert dataset.availability is DatasetAvailability.AVAILABLE
        assert len(dataset.labels) == 22

    def test_it_is_documented_as_synthetic(self) -> None:
        """DL-003: a synthetic fixture that is not labelled as one is a liability."""
        readme = (FIXTURES / "README.md").read_text(encoding="utf-8")
        assert "not real adjudications" in readme.lower()
        assert "excluded from empirical evaluation denominators" in readme

    def test_every_label_says_it_is_synthetic(self) -> None:
        dataset = load_gold_dataset(LABELS)
        assert all(
            "synthetic" in (entry.provenance.notes or "").lower() for entry in dataset.labels
        )

    def test_it_covers_every_labelled_axis(self) -> None:
        """A code path with no fixture is a code path that has never run."""
        dataset = load_gold_dataset(LABELS)
        assert {entry.axis for entry in dataset.labels} == set(LabelledAxis)

    def test_lookups_work_per_axis_and_split(self) -> None:
        dataset = load_gold_dataset(LABELS)
        roles = dataset.as_lookup(LabelledAxis.ROLE, Split.DEVELOPMENT)
        assert roles["OCC-1"] == "baseline"
        assert "OCC-9" not in roles


class TestPartitioning:
    def test_a_lineage_lands_in_exactly_one_split(self) -> None:
        dataset = load_gold_dataset(LABELS)
        plan = partition_by_lineage(dataset)
        assert set(plan.assignment) == set(dataset.lineages)
        assert sum(plan.counts().values()) == len(dataset.lineages)

    def test_the_assignment_is_reproducible_from_the_seed(self) -> None:
        dataset = load_gold_dataset(LABELS)
        assert partition_by_lineage(dataset, seed=7).assignment == (
            partition_by_lineage(dataset, seed=7).assignment
        )

    def test_a_different_seed_can_assign_differently(self) -> None:
        dataset = load_gold_dataset(LABELS)
        assignments = {
            tuple(sorted(partition_by_lineage(dataset, seed=seed).assignment.items()))
            for seed in range(20)
        }
        assert len(assignments) > 1

    def test_fractions_that_leave_nothing_for_final_are_refused(self) -> None:
        dataset = load_gold_dataset(LABELS)
        with pytest.raises(ValueError, match="nothing for final"):
            partition_by_lineage(dataset, development_fraction=0.8, calibration_fraction=0.3)

    def test_cases_without_a_lineage_are_reported_not_assigned(self) -> None:
        dataset = load_gold_dataset(LEAKY)
        plan = partition_by_lineage(dataset)
        assert "OCC-22" in plan.unassignable
        assert "OCC-22" not in plan.assignment


class TestLeakage:
    def test_a_clean_dataset_reports_clean(self) -> None:
        dataset = load_gold_dataset(LABELS)
        report = check_leakage(dataset.labels)
        assert report.clean
        assert "no leakage" in report.summary()

    def test_a_lineage_spanning_splits_is_detected(self) -> None:
        """Run rather than assumed: a silent leak looks entirely healthy."""
        dataset = load_gold_dataset(LEAKY)
        report = check_leakage(dataset.labels)
        assert not report.clean
        assert "LIN-SHARED" in report.lineages_in_multiple_splits

    def test_a_case_spanning_splits_is_detected(self) -> None:
        labels = (
            label(case_id="OCC-X", split=Split.DEVELOPMENT),
            label(case_id="OCC-X", split=Split.FINAL, axis=LabelledAxis.DOMAIN, value="VS"),
        )
        assert "OCC-X" in check_leakage(labels).cases_in_multiple_splits

    def test_labels_without_a_lineage_are_counted_as_uncheckable(self) -> None:
        report = check_leakage(load_gold_dataset(LEAKY).labels)
        assert report.labels_without_lineage == 1
        assert "cannot be checked" in report.summary()
