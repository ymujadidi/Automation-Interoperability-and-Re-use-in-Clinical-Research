"""The loaded workbook driving the Stage 1 contracts.

This is where the two stages meet: contracts that failed closed at Stage 1 now validate
against the real reference model, and a record bound to one workbook cannot silently
inherit validation from another.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.classification import AxisClassification, ClassificationResult
from ovg_crf_mapper.contracts.coverage import CoverageDecision
from ovg_crf_mapper.contracts.dimensions import DimensionAssessment
from ovg_crf_mapper.contracts.enums import (
    AssessmentMethod,
    ClassificationAxis,
    ClassificationSource,
    ClassificationStatus,
    CoverageOutcome,
    DimensionId,
    EvidenceSource,
)
from ovg_crf_mapper.contracts.transformation import TransformationDecision
from ovg_crf_mapper.contracts.validation import (
    InvalidVocabularyValueError,
    ReferenceModelMismatchError,
    ReferenceModelNotLoadedError,
    allow_reference_model_rebinding,
    use_reference_model,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support import builders
from tests.support.workbook import WORKBOOK_PATH, write_workbook

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture
def bound(model):
    with use_reference_model(model) as active:
        yield active


class TestContractsValidateAgainstTheRealWorkbook:
    def test_a_contract_that_failed_closed_now_builds(self, bound) -> None:
        result = builders.classification_result()
        assert result.role.label == "screening"
        assert result.vocabulary_binding.reference_model_version == "1.7-RC1"
        assert result.vocabulary_binding.reference_model_frozen is False

    def test_the_binding_carries_the_real_checksum(self, bound, model) -> None:
        result = builders.classification_result()
        assert result.vocabulary_binding.reference_model_checksum == model.binding.workbook_checksum

    def test_a_real_role_from_the_workbook_is_accepted(self, bound) -> None:
        assert (
            AxisClassification(
                axis=ClassificationAxis.ROLE,
                label="reactogenicity_follow_up",
                source=ClassificationSource.RULE,
                status=ClassificationStatus.ASSIGNED,
            ).label
            == "reactogenicity_follow_up"
        )

    def test_a_value_absent_from_the_workbook_is_rejected(self, bound) -> None:
        with pytest.raises(InvalidVocabularyValueError):
            AxisClassification(
                axis=ClassificationAxis.ROLE,
                label="not_a_real_role",
                source=ClassificationSource.RULE,
                status=ClassificationStatus.ASSIGNED,
            )

    def test_an_intent_is_not_accepted_as_a_role(self, bound) -> None:
        """Axis-specific validation against the real vocabularies."""
        with pytest.raises(InvalidVocabularyValueError):
            AxisClassification(
                axis=ClassificationAxis.ROLE,
                label="immunogenicity",
                source=ClassificationSource.RULE,
                status=ClassificationStatus.ASSIGNED,
            )

    def test_dimension_states_are_validated_per_dimension(self, bound) -> None:
        DimensionAssessment(
            dimension=DimensionId.D1,
            state="overlapping",
            evidence_source=EvidenceSource.JUDGEMENT,
            method=AssessmentMethod.HUMAN,
        )
        with pytest.raises(InvalidVocabularyValueError):
            DimensionAssessment(
                dimension=DimensionId.D2,
                state="overlapping",
                evidence_source=EvidenceSource.JUDGEMENT,
                method=AssessmentMethod.HUMAN,
            )

    def test_a_real_standard_id_is_accepted(self, bound) -> None:
        decision = CoverageDecision(
            occurrence_id="OCC-redcap-0000000000000000",
            outcome=CoverageOutcome.CANDIDATE_FOUND,
            rationale="An age item exists.",
            considered_candidates=("OVG-DMG-004",),
            review_status="suggested",
        )
        assert decision.considered_candidates == ("OVG-DMG-004",)

    def test_an_invented_standard_id_is_rejected(self, bound) -> None:
        with pytest.raises(InvalidVocabularyValueError):
            CoverageDecision(
                occurrence_id="OCC-redcap-0000000000000000",
                outcome=CoverageOutcome.CANDIDATE_FOUND,
                rationale="…",
                considered_candidates=("OVG-XXX-999",),
                review_status="suggested",
            )

    def test_a_real_transformation_rule_id_is_accepted(self, bound) -> None:
        from ovg_crf_mapper.contracts.enums import PreconditionState

        decision = TransformationDecision(
            final_transformation_outcome="canDerive",
            candidate_rule_id="TR-013",
            candidate_rule_ids=("TR-013",),
            precondition_status=PreconditionState.YES,
            evidence=(),
            rule_status="active",
        )
        assert decision.candidate_rule_id == "TR-013"

    def test_a_full_governed_assertion_builds(self, bound) -> None:
        assertion = builders.governed_assertion()
        assert assertion.correspondence is not None
        assert assertion.correspondence.relation == "conformsTo"


class TestRecordsCannotInheritAnotherWorkbooksValidation:
    """Requirement 13."""

    def test_a_record_from_another_workbook_is_rejected(self, model, tmp_path: Path) -> None:
        with use_reference_model(model):
            payload = builders.classification_result().model_dump()

        other = load_reference_model(write_workbook(tmp_path))
        assert other.binding.workbook_checksum != model.binding.workbook_checksum

        with use_reference_model(other), pytest.raises(ReferenceModelMismatchError) as excinfo:
            ClassificationResult.model_validate(payload)
        assert "1.7-RC1" in str(excinfo.value)

    def test_the_error_names_both_workbooks(self, model, tmp_path: Path) -> None:
        with use_reference_model(model):
            payload = builders.coverage_decision().model_dump()
        other = load_reference_model(write_workbook(tmp_path))
        with use_reference_model(other), pytest.raises(ReferenceModelMismatchError) as excinfo:
            CoverageDecision.model_validate(payload)
        assert excinfo.value.stored.reference_model_checksum == model.binding.workbook_checksum
        assert excinfo.value.active.checksum == other.binding.workbook_checksum

    def test_the_same_workbook_round_trips(self, model) -> None:
        with use_reference_model(model):
            payload = builders.classification_result().model_dump_json()
            restored = ClassificationResult.model_validate_json(payload)
        assert restored.vocabulary_binding.reference_model_checksum == (
            model.binding.workbook_checksum
        )

    def test_rebinding_is_possible_but_must_be_explicit(self, model, tmp_path: Path) -> None:
        """A migration is an act, not a side effect."""
        with use_reference_model(model):
            payload = builders.coverage_decision().model_dump()
        other = load_reference_model(write_workbook(tmp_path))

        with use_reference_model(other), allow_reference_model_rebinding():
            restored = CoverageDecision.model_validate(payload)
        # The stored binding is preserved, so the record still shows which workbook
        # originally authorised it.
        assert restored.vocabulary_binding.reference_model_checksum == (
            model.binding.workbook_checksum
        )

    def test_rebinding_still_validates_the_values(self, model, tmp_path: Path) -> None:
        """Permitting a re-bind does not permit an unknown value through."""
        with use_reference_model(model):
            payload = builders.coverage_decision(
                considered_candidates=("OVG-RCT-001",)
            ).model_dump()

        # The synthetic workbook does not contain OVG-RCT-001.
        other = load_reference_model(write_workbook(tmp_path))
        with (
            use_reference_model(other),
            allow_reference_model_rebinding(),
            pytest.raises(InvalidVocabularyValueError),
        ):
            CoverageDecision.model_validate(payload)

    def test_unbinding_restores_fail_closed(self, model) -> None:
        with use_reference_model(model):
            builders.classification_result()
        with pytest.raises(ReferenceModelNotLoadedError):
            builders.classification_result()


class TestPolicyIsCheckedAgainstTheRealWorkbook:
    def test_default_governance_statuses_exist_in_the_workbook(self, model) -> None:
        link_statuses = {entry.value for entry in model.link_statuses}
        assert {"curated", "approved", "rejected", "suggested", "needs_review"} <= link_statuses

    def test_the_d4q_trigger_state_exists_for_d4(self, model) -> None:
        from ovg_crf_mapper.contracts.enums import VocabularyAxis

        assert "incompatible" in model.permitted_values(
            VocabularyAxis.DIMENSION_STATE, dimension=DimensionId.D4
        )

    def test_the_policy_version_is_retained_on_the_binding(self, model) -> None:
        assert model.binding.compatibility.policy_version == "semantic-policy-1"

    def test_checked_references_are_recorded(self, model) -> None:
        checked = model.binding.compatibility.policy_references_checked
        assert any("d4q_trigger_state" in entry for entry in checked)
        assert any("human_only_statuses" in entry for entry in checked)


class TestWorkbookIsNeverModified:
    def test_a_full_load_leaves_the_file_unchanged(self) -> None:
        from ovg_crf_mapper.provenance.hashing import hash_file

        before = hash_file(WORKBOOK_PATH)
        load_reference_model(WORKBOOK_PATH)
        assert hash_file(WORKBOOK_PATH) == before


class TestStage1FixtureAgreesWithTheRealWorkbook:
    """The Stage 1 fake must not have drifted from the vocabularies it stands in for.

    A fake permitting values the workbook forbids would let Stage 1 tests pass on data the
    real model rejects.
    """

    def test_the_fakes_dimension_states_are_a_subset(self, model) -> None:
        from ovg_crf_mapper.contracts.enums import VocabularyAxis
        from tests.support.fake_validator import FakeReferenceModelValidator

        fake = FakeReferenceModelValidator()
        for dimension in DimensionId:
            fake_states = fake.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=dimension)
            real_states = model.permitted_values(
                VocabularyAxis.DIMENSION_STATE, dimension=dimension
            )
            assert fake_states <= real_states, f"{dimension.value} fake states exceed the workbook"

    def test_the_fakes_other_vocabularies_are_subsets(self, model) -> None:
        from ovg_crf_mapper.contracts.enums import VocabularyAxis
        from tests.support.fake_validator import FakeReferenceModelValidator

        fake = FakeReferenceModelValidator()
        for axis in VocabularyAxis:
            if axis is VocabularyAxis.DIMENSION_STATE:
                continue
            assert fake.permitted_values(axis) <= model.permitted_values(axis), (
                f"{axis.value} fake vocabulary exceeds the workbook"
            )

    def test_the_fake_reports_the_same_dimension_ids(self, model) -> None:
        from tests.support.fake_validator import FakeReferenceModelValidator

        assert FakeReferenceModelValidator().dimension_ids() == model.dimension_ids()
