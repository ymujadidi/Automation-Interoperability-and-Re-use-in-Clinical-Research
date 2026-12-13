"""An explicit test double for :class:`ReferenceModelValidator`.

This is **test scaffolding, not a reference-model loader**. The vocabularies below are
hand-written fixtures chosen to exercise contract validation; they are deliberately small
and are not a substitute for the workbook. Stage 2 provides the real implementation.

It lives under ``tests/`` rather than in the package so it can never be imported by
production code. Production processing fails closed when no validated model is bound.
"""

from __future__ import annotations

from datetime import UTC, datetime

from ovg_crf_mapper.contracts.enums import DimensionId, VocabularyAxis
from ovg_crf_mapper.contracts.validation import ReferenceModelIdentity

__all__ = ["FakeReferenceModelValidator"]

# Shaped after reference model 1.7-RC1 but intentionally trimmed. Only the values the
# contract tests need are present, so a test that passes because a vocabulary was
# permissive would be visible here.
_AXIS_VALUES: dict[VocabularyAxis, frozenset[str]] = {
    VocabularyAxis.ROLE: frozenset(
        {"study_administration", "screening", "baseline", "vaccination"}
    ),
    # EX is present because the default classification policy names it (DL-053).
    VocabularyAxis.DOMAIN: frozenset({"DM", "IE", "VS", "LB", "AE", "CO", "EX"}),
    VocabularyAxis.INTENT: frozenset({"demographics", "administrative", "eligibility"}),
    VocabularyAxis.VALUE_SET_ID: frozenset({"OVG-VS-AGE", "OVG-VS-YESNO", "OVG-VS-FREETEXT"}),
    VocabularyAxis.SEMANTIC_LINK_TYPE: frozenset(
        {
            "conformsTo",
            "refines",
            "closeMatch",
            "doesNotMatch",
            "none",
            "normalisesTo",
            "canDerive",
            "noSafeTransform",
            "unknown",
            "derivedFrom",
        }
    ),
    VocabularyAxis.CORRESPONDENCE_RELATION: frozenset(
        {"conformsTo", "refines", "closeMatch", "doesNotMatch"}
    ),
    VocabularyAxis.TRANSFORMATION_OUTCOME: frozenset(
        {"none", "normalisesTo", "canDerive", "noSafeTransform", "unknown"}
    ),
    VocabularyAxis.TRANSFORMATION_RULE_ID: frozenset({"TR-005", "TR-012", "TR-013", "TR-015"}),
    VocabularyAxis.ITEM_STATUS: frozenset(
        {"authored", "draft", "curated", "approved", "deprecated"}
    ),
    VocabularyAxis.LINK_STATUS: frozenset(
        {"suggested", "needs_review", "curated", "approved", "rejected", "deprecated"}
    ),
    VocabularyAxis.STANDARD_ID: frozenset(
        {"OVG-DMG-003", "OVG-DMG-004", "OVG-VSP-008", "OVG-ADQ-001"}
    ),
    VocabularyAxis.MODULE_CODE: frozenset({"DMG", "VSP", "ADQ", "LAB"}),
}

# Per-dimension states, mirroring Dimensions.adjudicator_verdicts. The asymmetry is the
# point: D1 admits "overlapping" and D2 does not, so a flat state vocabulary would let a
# nonsensical D2 verdict through.
_DIMENSION_STATES: dict[DimensionId, frozenset[str]] = {
    DimensionId.D1: frozenset({"same", "source_narrower", "overlapping", "different", "unknown"}),
    DimensionId.D2: frozenset({"same", "different", "unknown"}),
    DimensionId.D3: frozenset({"compatible", "incompatible", "unknown"}),
    DimensionId.D4: frozenset(
        {"equivalent", "source_more_granular", "source_restricted", "incompatible", "unknown"}
    ),
    DimensionId.D4Q: frozenset({"yes", "no", "unknown", "not_applicable"}),
    DimensionId.D5: frozenset(
        {"same", "source_narrower", "different", "not_applicable", "unknown"}
    ),
    DimensionId.D6: frozenset({"same", "source_narrower", "different", "unknown"}),
    DimensionId.D7: frozenset({"aligned", "different", "unknown"}),
}


class FakeReferenceModelValidator:
    """In-memory validator for unit and integration tests."""

    def __init__(
        self,
        *,
        version: str = "1.7-RC1",
        checksum: str = "0" * 64,
        frozen: bool = False,
    ) -> None:
        self._identity = ReferenceModelIdentity(
            version=version,
            checksum=checksum,
            frozen=frozen,
            loaded_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
            source_path="tests/support/fake_validator.py",
        )

    @property
    def identity(self) -> ReferenceModelIdentity:
        return self._identity

    def permitted_values(
        self,
        axis: VocabularyAxis,
        *,
        dimension: DimensionId | None = None,
    ) -> frozenset[str]:
        if axis is VocabularyAxis.DIMENSION_STATE:
            if dimension is None:
                raise ValueError(
                    "dimension is required when validating a dimension state: permitted "
                    "states differ per dimension."
                )
            return _DIMENSION_STATES[dimension]
        return _AXIS_VALUES[axis]

    def dimension_ids(self) -> frozenset[str]:
        return frozenset(dimension.value for dimension in _DIMENSION_STATES)
