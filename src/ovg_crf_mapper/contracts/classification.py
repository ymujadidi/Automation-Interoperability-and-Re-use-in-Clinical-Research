"""Role, domain, and intent classification.

The three axes are independent. Combined labels such as ``screening_DM_eligibility`` are
not representable here, by design.

Label values are workbook-owned (``Classification_Vocab``) and validated at runtime, so a
model cannot invent a category.
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import EvidencePointer, WorkbookValidatedContract
from ovg_crf_mapper.contracts.enums import (
    ClassificationAxis,
    ClassificationSource,
    ClassificationStatus,
    VocabularyAxis,
)

__all__ = ["AxisClassification", "ClassificationResult"]

_AXIS_TO_VOCABULARY: dict[ClassificationAxis, VocabularyAxis] = {
    ClassificationAxis.ROLE: VocabularyAxis.ROLE,
    ClassificationAxis.DOMAIN: VocabularyAxis.DOMAIN,
    ClassificationAxis.INTENT: VocabularyAxis.INTENT,
}


class AxisClassification(WorkbookValidatedContract):
    """The outcome for one classification axis, with its full decision trace."""

    axis: ClassificationAxis
    label: str | None = Field(
        default=None,
        description="Value from Classification_Vocab. None where unclassified.",
    )
    source: ClassificationSource
    status: ClassificationStatus

    rule_score: float | None = Field(default=None, ge=0.0, le=1.0)
    model_score: float | None = Field(default=None, ge=0.0, le=1.0)
    fused_score: float | None = Field(default=None, ge=0.0, le=1.0)

    routing_reason: str | None = Field(
        default=None,
        description="Why this path was taken, e.g. rule threshold met, model escalated.",
    )
    model_version: str | None = None
    rule_version: str | None = None
    evidence: tuple[EvidencePointer, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def _validate_label_against_axis(cls, data: object) -> object:
        """Validate the label against the vocabulary for *its own* axis.

        Cannot use ``__workbook_fields__`` because the axis is chosen per instance: a role
        label must not be accepted merely because it happens to be a valid intent.
        """
        if not isinstance(data, dict):
            return data
        label = data.get("label")
        axis = data.get("axis")
        if label is not None and axis is not None:
            from ovg_crf_mapper.contracts.validation import validate_vocabulary_value

            axis_enum = ClassificationAxis(axis)
            _, binding = validate_vocabulary_value(_AXIS_TO_VOCABULARY[axis_enum], str(label))
            data.setdefault("vocabulary_binding", binding)
        return data

    @model_validator(mode="after")
    def _status_and_label_agree(self) -> AxisClassification:
        if self.status is ClassificationStatus.ASSIGNED and self.label is None:
            raise ValueError("status=assigned requires a label.")
        if self.status is ClassificationStatus.UNCLASSIFIED and self.label is not None:
            raise ValueError("status=unclassified cannot carry a label.")
        if self.source is ClassificationSource.FUSED and self.fused_score is None:
            raise ValueError("source=fused requires fused_score so the fusion is reconstructable.")
        return self


class ClassificationResult(WorkbookValidatedContract):
    """The three axes for one occurrence.

    Classification supports organisation, retrieval, and interpretation. It never
    establishes semantic correspondence (``Classification_Vocab.role_in_semantic_linking``).
    """

    __workbook_fields__: ClassVar[dict[str, VocabularyAxis]] = {
        "domain_secondary": VocabularyAxis.DOMAIN,
    }

    occurrence_id: str = Field(min_length=1)
    role: AxisClassification
    domain: AxisClassification
    intent: AxisClassification
    domain_secondary: str | None = Field(
        default=None,
        description="Optional secondary domain. Used only where a single value is indefensible.",
    )

    @model_validator(mode="after")
    def _axes_are_in_their_own_slots(self) -> ClassificationResult:
        """Guard against a role landing in the domain slot.

        The three axes are structurally identical, so a transposition would otherwise pass
        every field-level check and corrupt every downstream retrieval feature.
        """
        for field_name, expected in (
            ("role", ClassificationAxis.ROLE),
            ("domain", ClassificationAxis.DOMAIN),
            ("intent", ClassificationAxis.INTENT),
        ):
            actual = getattr(self, field_name).axis
            if actual is not expected:
                raise ValueError(
                    f"field {field_name!r} holds an AxisClassification for "
                    f"{actual.value!r}; the three axes must not be transposed."
                )
        if self.domain_secondary is not None and self.domain_secondary == self.domain.label:
            raise ValueError(
                "domain_secondary duplicates the primary domain; leave it unset instead."
            )
        return self
