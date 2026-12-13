"""Mapping comparator conclusions onto workbook dimension states.

A comparator reaches a conclusion in its own terms — "the source's value domain is a strict
subset of the reference item's". Recording that conclusion requires naming a workbook state,
and workbook vocabulary must not be hard-coded (design rule 13, DL-011).

So conclusions are a pipeline-owned enum, and the mapping from conclusion to workbook state
is an explicit, versioned policy validated against the loaded model before use — the same
shape as the governance and D4q policies (DL-013, DL-031).

If a workbook renames a state, the mapping fails validation loudly instead of silently
producing a value the model does not permit.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.enums import DimensionId, VocabularyAxis
from ovg_crf_mapper.contracts.validation import InvalidVocabularyValueError
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = ["Conclusion", "DimensionStatePolicy"]


class Conclusion(StrEnum):
    """What a comparator concluded, in pipeline terms.

    Deliberately not workbook vocabulary. These are the shapes a comparison can take; which
    workbook state each corresponds to is the policy's business.
    """

    SAME = "same"
    SOURCE_NARROWER = "source_narrower"
    OVERLAPPING = "overlapping"
    DIFFERENT = "different"
    COMPATIBLE = "compatible"
    INCOMPATIBLE = "incompatible"
    EQUIVALENT = "equivalent"
    SOURCE_MORE_GRANULAR = "source_more_granular"
    SOURCE_RESTRICTED = "source_restricted"
    ALIGNED = "aligned"
    NOT_APPLICABLE = "not_applicable"
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


class DimensionStatePolicy(BaseModel):
    """Which workbook state each conclusion is recorded as, per dimension.

    Defaults name the 1.7-RC1 states. They are policy references to workbook vocabulary, not
    a code-side copy of it, and every one is validated against the loaded model.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = "dimension-state-policy-1"
    mapping: dict[str, dict[str, str]] = Field(
        default_factory=lambda: {
            DimensionId.D1.value: {
                Conclusion.SAME.value: "same",
                Conclusion.SOURCE_NARROWER.value: "source_narrower",
                Conclusion.OVERLAPPING.value: "overlapping",
                Conclusion.DIFFERENT.value: "different",
                Conclusion.UNKNOWN.value: "unknown",
            },
            DimensionId.D2.value: {
                Conclusion.SAME.value: "same",
                Conclusion.DIFFERENT.value: "different",
                Conclusion.UNKNOWN.value: "unknown",
            },
            DimensionId.D3.value: {
                Conclusion.COMPATIBLE.value: "compatible",
                Conclusion.INCOMPATIBLE.value: "incompatible",
                Conclusion.UNKNOWN.value: "unknown",
            },
            DimensionId.D4.value: {
                Conclusion.EQUIVALENT.value: "equivalent",
                Conclusion.SOURCE_MORE_GRANULAR.value: "source_more_granular",
                Conclusion.SOURCE_RESTRICTED.value: "source_restricted",
                Conclusion.INCOMPATIBLE.value: "incompatible",
                Conclusion.UNKNOWN.value: "unknown",
            },
            DimensionId.D4Q.value: {
                Conclusion.YES.value: "yes",
                Conclusion.NO.value: "no",
                Conclusion.NOT_APPLICABLE.value: "not_applicable",
                Conclusion.UNKNOWN.value: "unknown",
            },
            DimensionId.D5.value: {
                Conclusion.SAME.value: "same",
                Conclusion.SOURCE_NARROWER.value: "source_narrower",
                Conclusion.DIFFERENT.value: "different",
                Conclusion.NOT_APPLICABLE.value: "not_applicable",
                Conclusion.UNKNOWN.value: "unknown",
            },
            DimensionId.D6.value: {
                Conclusion.SAME.value: "same",
                Conclusion.SOURCE_NARROWER.value: "source_narrower",
                Conclusion.DIFFERENT.value: "different",
                Conclusion.UNKNOWN.value: "unknown",
            },
            DimensionId.D7.value: {
                Conclusion.ALIGNED.value: "aligned",
                Conclusion.DIFFERENT.value: "different",
                Conclusion.UNKNOWN.value: "unknown",
            },
        }
    )

    def state_for(self, dimension: DimensionId, conclusion: Conclusion) -> str:
        """The workbook state recording ``conclusion`` for ``dimension``.

        Falls back to the dimension's unknown state where the conclusion has no mapping,
        because an unmapped conclusion is exactly a case where nothing has been established.
        """
        per_dimension = self.mapping.get(dimension.value, {})
        return per_dimension.get(conclusion.value) or per_dimension.get(
            Conclusion.UNKNOWN.value, "unknown"
        )

    def conclusion_for(self, dimension: DimensionId, state: str) -> Conclusion:
        """The conclusion a workbook state records, inverting :meth:`state_for`.

        Needed where a layer proposes a workbook state directly — a learned or generative D1
        provider names a state, and the comparator that consumes it works in conclusions. An
        unmapped state becomes ``UNKNOWN``: a state the policy does not recognise has
        established nothing, and guessing which conclusion it meant would invent a reading.
        """
        for conclusion, mapped in self.mapping.get(dimension.value, {}).items():
            if mapped == state:
                return Conclusion(conclusion)
        return Conclusion.UNKNOWN

    def validate_against(self, model: LoadedReferenceModel) -> None:
        """Check every mapped state exists for its dimension in the loaded model."""
        for dimension_value, conclusions in self.mapping.items():
            dimension = DimensionId(dimension_value)
            permitted = model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=dimension)
            for conclusion, state in conclusions.items():
                if state not in permitted:
                    raise InvalidVocabularyValueError(
                        VocabularyAxis.DIMENSION_STATE,
                        state,
                        model.identity,
                        dimension=dimension,
                        permitted=permitted,
                        context=(
                            f"dimension state policy {self.version} maps conclusion "
                            f"{conclusion!r} for {dimension.value}"
                        ),
                    )
