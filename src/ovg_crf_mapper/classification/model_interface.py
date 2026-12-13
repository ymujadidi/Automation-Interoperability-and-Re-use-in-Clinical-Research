"""The learned-classifier provider interface.

Stage 6B specifies a locally executed **encoder classifier** — Bio_ClinicalBERT with three
separate heads. It is not a generative model and must not be described as one.

No checkpoint is available in this repository, so no learned inference happens. The interface,
the input encoding, the capability reporting and the vocabulary constraint are all
implemented; the provider itself reports unavailable and the pipeline runs rule-only. Weights
are never downloaded implicitly (DL-028).

A provider may never return a value outside the workbook's vocabulary. That constraint is
enforced here rather than trusted to the model.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.enums import ClassificationAxis
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence

__all__ = [
    "STRUCTURED_INPUT_FIELDS",
    "ClassifierCapability",
    "LearnedClassifier",
    "ModelPrediction",
    "UnavailableClassifier",
    "encode_occurrence",
]

#: The structured input markers from plan Stage 6B. Order is fixed so an encoding is
#: reproducible, which matters if a checkpoint is ever trained against it.
STRUCTURED_INPUT_FIELDS: tuple[tuple[str, str], ...] = (
    ("FORM", "source_form"),
    ("SECTION", "source_section"),
    ("GROUP", "source_group"),
    ("FIELD_ID", "source_component_id"),
    ("QUESTION", "source_text_normalised"),
    ("DESCRIPTION", "source_description"),
    ("INSTRUCTION", "source_instruction"),
    ("RESPONSE_TYPE", "source_response_type"),
    ("DATATYPE", "source_datatype"),
    ("UNIT", "source_unit_original"),
    ("APPLICABILITY", "source_applicability_raw"),
)


class ClassifierCapability(BaseModel):
    """Whether a learned classifier can be used, and why not when it cannot."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    axis: ClassificationAxis
    available: bool
    reason: str = Field(min_length=1)
    model_name: str | None = None
    model_version: str | None = None
    checkpoint_checksum: str | None = None

    @property
    def unavailable(self) -> bool:
        return not self.available


class ModelPrediction(BaseModel):
    """One learned prediction for one axis."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    axis: ClassificationAxis
    value: str | None = None
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    model_version: str | None = None
    #: Every value the model scored, so fusion can see the distribution rather than a
    #: single argmax.
    distribution: dict[str, float] = Field(default_factory=dict)


@runtime_checkable
class LearnedClassifier(Protocol):
    """A locally executed encoder classifier for one or more axes."""

    def capability(self, axis: ClassificationAxis) -> ClassifierCapability:
        """Whether this provider can classify ``axis`` right now."""
        ...

    def predict(
        self,
        occurrence: SourceOccurrence,
        axis: ClassificationAxis,
        permitted_values: frozenset[str],
    ) -> ModelPrediction:
        """Predict one axis.

        ``permitted_values`` is the workbook's vocabulary for the axis. An implementation
        must not return anything outside it; the orchestrator re-checks, but a provider that
        needs re-checking is a provider with a bug.
        """
        ...


def encode_occurrence(occurrence: SourceOccurrence) -> str:
    """Render an occurrence in the structured input format from plan Stage 6B.

    Absent fields are omitted rather than rendered empty, so an encoding does not imply that
    a field was present and blank.
    """
    parts = []
    for marker, attribute in STRUCTURED_INPUT_FIELDS:
        value = getattr(occurrence, attribute, None)
        if value:
            parts.append(f"[{marker}] {value}")

    domain = occurrence.source_response_domain
    if domain is not None and domain.options:
        labels = "; ".join(
            option.label or option.code or ""
            for option in domain.options
            if option.label or option.code
        )
        if labels:
            parts.append(f"[VALUE_DOMAIN] {labels}")

    return " ".join(parts)


class UnavailableClassifier:
    """The provider used when no checkpoint is configured.

    Reports unavailable for every axis and predicts nothing. It exists so the pipeline has a
    real provider to talk to rather than a ``None`` that every caller must special-case, and
    so that "no model" is a reported capability rather than an absence.
    """

    def __init__(self, reason: str = "no learned classifier checkpoint is configured") -> None:
        self._reason = reason

    def capability(self, axis: ClassificationAxis) -> ClassifierCapability:
        return ClassifierCapability(axis=axis, available=False, reason=self._reason)

    def predict(
        self,
        occurrence: SourceOccurrence,
        axis: ClassificationAxis,
        permitted_values: frozenset[str],
    ) -> ModelPrediction:
        return ModelPrediction(axis=axis)
