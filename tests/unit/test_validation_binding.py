"""Runtime validation of workbook-owned vocabulary, and the fail-closed default."""

from __future__ import annotations

import pytest

from ovg_crf_mapper.contracts.enums import (
    ClassificationAxis,
    DimensionId,
    VocabularyAxis,
)
from ovg_crf_mapper.contracts.validation import (
    InvalidVocabularyValueError,
    ReferenceModelNotLoadedError,
    active_reference_model,
    require_reference_model,
    use_reference_model,
    validate_vocabulary_value,
)
from tests.support import builders
from tests.support.fake_validator import FakeReferenceModelValidator


class TestFailsClosed:
    """No bound reference model means no validation, and therefore no construction."""

    def test_require_reference_model_raises_when_nothing_is_bound(self) -> None:
        assert active_reference_model() is None
        with pytest.raises(ReferenceModelNotLoadedError):
            require_reference_model()

    def test_contract_with_workbook_values_cannot_be_built_unbound(self) -> None:
        with pytest.raises(ReferenceModelNotLoadedError):
            builders.classification_result()

    def test_contract_without_workbook_values_builds_unbound(self) -> None:
        """Contracts owning only pipeline vocabulary do not need a reference model."""
        assert builders.component_typing().may_enter_retrieval is True

    def test_a_source_occurrence_requires_a_binding(self) -> None:
        """Stage 3 made SourceOccurrence workbook-bound.

        Column mapping comes from Source_Profile_Mapping, so an occurrence imported without
        a loaded reference model could not say which mapping produced it (DL-018).
        """
        with pytest.raises(ReferenceModelNotLoadedError):
            builders.source_occurrence()

    def test_binding_is_restored_after_the_block(self) -> None:
        with use_reference_model(FakeReferenceModelValidator()):
            assert active_reference_model() is not None
        assert active_reference_model() is None

    def test_nested_binding_restores_the_outer_model(self) -> None:
        outer = FakeReferenceModelValidator(version="outer", checksum="a" * 64)
        inner = FakeReferenceModelValidator(version="inner", checksum="b" * 64)
        with use_reference_model(outer):
            with use_reference_model(inner):
                assert require_reference_model().identity.version == "inner"
            assert require_reference_model().identity.version == "outer"


@pytest.mark.usefixtures("bound_model")
class TestVocabularyValidation:
    def test_permitted_value_is_accepted_and_returns_a_binding(self) -> None:
        value, binding = validate_vocabulary_value(VocabularyAxis.DOMAIN, "DM")
        assert value == "DM"
        assert binding.reference_model_version == "1.7-RC1"
        assert binding.reference_model_frozen is False

    def test_unknown_value_is_rejected(self) -> None:
        with pytest.raises(InvalidVocabularyValueError) as excinfo:
            validate_vocabulary_value(VocabularyAxis.DOMAIN, "NOT_A_DOMAIN")
        assert "NOT_A_DOMAIN" in str(excinfo.value)
        assert "1.7-RC1" in str(excinfo.value)

    def test_dimension_states_are_validated_per_dimension(self) -> None:
        """D1 admits 'overlapping'; D2 does not.

        A flat state vocabulary would accept a D2 verdict that the workbook forbids.
        """
        validate_vocabulary_value(
            VocabularyAxis.DIMENSION_STATE, "overlapping", dimension=DimensionId.D1
        )
        with pytest.raises(InvalidVocabularyValueError):
            validate_vocabulary_value(
                VocabularyAxis.DIMENSION_STATE, "overlapping", dimension=DimensionId.D2
            )

    def test_classification_label_is_validated_against_its_own_axis(self) -> None:
        """A valid intent must not be accepted in the role slot."""
        builders.axis_classification(ClassificationAxis.INTENT, "demographics")
        with pytest.raises(InvalidVocabularyValueError):
            builders.axis_classification(ClassificationAxis.ROLE, "demographics")

    def test_binding_is_retained_on_the_contract(self) -> None:
        result = builders.classification_result()
        assert result.vocabulary_binding.reference_model_version == "1.7-RC1"
        assert len(result.vocabulary_binding.reference_model_checksum) == 64

    def test_axes_cannot_be_transposed(self) -> None:
        with pytest.raises(ValueError, match="must not be transposed"):
            builders.classification_result(
                role=builders.axis_classification(ClassificationAxis.DOMAIN, "DM"),
            )


class TestRevalidationOnReload:
    """Persisted values are re-validated against the model that is loaded now."""

    def test_stored_binding_survives_a_round_trip(self) -> None:
        with use_reference_model(FakeReferenceModelValidator()):
            payload = builders.classification_result().model_dump_json()

        with use_reference_model(FakeReferenceModelValidator()):
            from ovg_crf_mapper.contracts.classification import ClassificationResult

            restored = ClassificationResult.model_validate_json(payload)
        assert restored.vocabulary_binding.reference_model_version == "1.7-RC1"

    def test_value_invalid_under_the_loaded_model_is_rejected_on_reload(self) -> None:
        """A value blessed by an older workbook is not silently re-blessed."""
        with use_reference_model(FakeReferenceModelValidator()):
            payload = builders.coverage_decision().model_dump()

        narrowed = FakeReferenceModelValidator()
        original = narrowed.permitted_values

        def without_the_target(
            axis: VocabularyAxis, *, dimension: DimensionId | None = None
        ) -> frozenset[str]:
            values = original(axis, dimension=dimension)
            if axis is VocabularyAxis.STANDARD_ID:
                return values - {builders.TARGET_ID}
            return values

        narrowed.permitted_values = without_the_target  # type: ignore[method-assign]

        from ovg_crf_mapper.contracts.coverage import CoverageDecision

        with use_reference_model(narrowed), pytest.raises(InvalidVocabularyValueError):
            CoverageDecision.model_validate(payload)
