"""Supervised and generative classification providers, and the resource controls around them.

Two absolute rules, both enforced rather than documented:

**Nothing is downloaded or substituted silently.** A provider is constructed from an explicit
declaration naming the model. If the named model is absent the provider reports itself
unavailable with the reason; it never reaches for another one. This is the Stage 20 discipline
(DL-080) applied to classification.

**A provider proposes and never decides.** Its output is fused, validated against the workbook
vocabulary, and discarded if it names a value the workbook does not define.

Both providers here are **fail-closed shells**. Neither has a model configured in this
repository, so both report unavailable and contribute nothing — which is the honest state, and
distinguishable in every artefact from *the model found nothing*.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from pydantic import ConfigDict, Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.experiments.context_first_v1.classification import (
    AxisPrediction,
    ClassificationMethod,
)
from ovg_crf_mapper.experiments.context_first_v1.scopes import ArmId, arm_name
from ovg_crf_mapper.experiments.context_first_v1.serialisation import (
    SERIALISER_VERSION,
    serialise_view,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import ClassificationAxis
from ovg_crf_mapper.experiments.context_first_v1.views import (
    ProceduralRoleView,
    SemanticIntentView,
    StandardsDomainView,
)

__all__ = [
    "PROVIDERS_VERSION",
    "BioClinicalBertProvider",
    "EncoderDeclaration",
    "LlmDeclaration",
    "LlmDryRun",
    "OllamaClassificationProvider",
    "ProviderUnavailableError",
    "TrainingRecord",
    "dry_run_llm_benchmark",
    "response_schema",
]

PROVIDERS_VERSION = "context-first-v1-providers-1.0.0"


class ProviderUnavailableError(RuntimeError):
    """Raised where a caller demands a provider that is not configured."""


# ======================================================================================
# Supervised encoder
# ======================================================================================


class EncoderDeclaration(Contract):
    """An explicitly declared supervised encoder. Nothing is discovered."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    base_model_identifier: str = Field(
        min_length=1, description="e.g. emilyalsentzer/Bio_ClinicalBERT"
    )
    base_model_digest: str | None = Field(
        default=None, description="Required before any result is reported."
    )
    checkpoint_path: Path | None = Field(
        default=None, description="A trained head. None means untrained."
    )
    checkpoint_digest: str | None = None
    #: Three heads or three models -- never one combined class over the three axes.
    heads: tuple[str, ...] = (
        "procedural_role",
        "standards_domain",
        "semantic_intent",
    )
    max_sequence_length: int = Field(default=256, ge=16, le=512)
    calibrated: bool = False

    @model_validator(mode="after")
    def _heads_are_the_three_axes(self) -> EncoderDeclaration:
        if set(self.heads) != {axis.value for axis in ClassificationAxis}:
            raise ValueError(
                "heads must be exactly procedural_role, standards_domain and "
                "semantic_intent, evaluated separately. A combined class over the "
                "three axes is not representable."
            )
        return self


class TrainingRecord(Contract):
    """Everything needed to reproduce or refuse a trained checkpoint."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    base_model_identifier: str
    base_model_digest: str | None = None
    training_dataset_version: str
    human_label_count: int = Field(ge=0)
    weak_label_count: int = Field(ge=0)
    lineage_split: dict[str, tuple[str, ...]]
    class_weights: dict[str, dict[str, float]] = Field(default_factory=dict)
    max_sequence_length: int = Field(ge=16)
    learning_rate: float = Field(gt=0.0)
    batch_size: int = Field(ge=1)
    epochs: int = Field(ge=1)
    random_seed: int
    early_stopping_rule: str
    calibration_method: str
    checkpoint_digest: str | None = None
    library_versions: dict[str, str] = Field(default_factory=dict)
    serialiser_version: str = SERIALISER_VERSION

    @model_validator(mode="after")
    def _training_and_evaluation_lineages_are_disjoint(self) -> TrainingRecord:
        train = set(self.lineage_split.get("train", ()))
        evaluate = set(self.lineage_split.get("evaluate", ()))
        overlap = train & evaluate
        if overlap:
            raise ValueError(
                f"training and evaluation share lineage(s) {sorted(overlap)}; partitioning is "
                "by study/form lineage, never by random rows, and an overlap leaks."
            )
        return self


class BioClinicalBertProvider:
    """A supervised encoder provider that fails closed.

    Construction declares the model; it does not fetch it. Where no checkpoint is configured
    the provider is unavailable and says why, and `predict` returns nothing. There is no code
    path that downloads a model or substitutes a different one — the absence is the guarantee.
    """

    method = ClassificationMethod.CLASSIFIER

    def __init__(self, declaration: EncoderDeclaration | None) -> None:
        self.declaration = declaration
        self.name = (
            f"encoder:{declaration.base_model_identifier}"
            if declaration
            else "encoder:not-configured"
        )
        if declaration is None:
            self._reason: str | None = (
                "no supervised encoder is declared; nothing is discovered or downloaded"
            )
        elif declaration.checkpoint_path is None:
            self._reason = (
                f"{declaration.base_model_identifier} is declared but no trained checkpoint "
                "is configured; an untrained encoder has no head to predict with"
            )
        elif not declaration.checkpoint_path.exists():
            self._reason = (
                f"the declared checkpoint {declaration.checkpoint_path} does not exist; the "
                "provider will not substitute another model"
            )
        else:
            self._reason = None

    @property
    def available(self) -> bool:
        return self._reason is None

    @property
    def unavailable_reason(self) -> str | None:
        return self._reason

    def predict(
        self,
        axis: ClassificationAxis,
        view: ProceduralRoleView | StandardsDomainView | SemanticIntentView,
        permitted: frozenset[str],
    ) -> AxisPrediction | None:
        if not self.available:
            return None
        raise ProviderUnavailableError(
            "a trained checkpoint was declared but no inference backend is installed in this "
            "repository. Reaching here means a checkpoint exists that this build cannot run, "
            "which must fail loudly rather than return a silent abstention."
        )


# ======================================================================================
# Local generative model
# ======================================================================================


class LlmDeclaration(Contract):
    """An explicitly named local model on an explicitly named endpoint."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    model_identifier: str = Field(min_length=1, description="e.g. qwen3:8b")
    endpoint: str = Field(default="http://127.0.0.1:11434")
    model_digest: str | None = None
    approved_for_benchmark: bool = Field(
        default=False,
        description=(
            "A resource-intensive model must not run without explicit approval after a "
            "projected duration and memory report."
        ),
    )
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=384, ge=32)


def response_schema(axis: ClassificationAxis, permitted: Sequence[str]) -> dict[str, object]:
    """The only shape a response may take.

    `abstain` is a first-class enum member, so declining is expressible without inventing a
    value. The three axes are requested separately, so no response can carry more than one.
    """
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["axis", "label", "evidence", "rationale", "missing_information"],
        "properties": {
            "axis": {"type": "string", "enum": [axis.value]},
            "label": {"type": "string", "enum": [*sorted(permitted), "abstain"]},
            "evidence": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["attribute", "quote"],
                    "properties": {
                        "attribute": {"type": "string"},
                        "quote": {"type": "string"},
                    },
                },
            },
            "rationale": {"type": "string", "maxLength": 400},
            "missing_information": {"type": "array", "items": {"type": "string"}},
        },
    }


class OllamaClassificationProvider:
    """A local generative provider that fails closed and is requested one axis at a time.

    Nothing here enumerates a runtime's models, downloads one, or substitutes when the named
    one is absent. A declaration that has not been approved for benchmarking is treated as
    unavailable, so a resource-intensive sweep cannot start by accident.
    """

    method = ClassificationMethod.LLM

    def __init__(self, declaration: LlmDeclaration | None) -> None:
        self.declaration = declaration
        self.name = (
            f"ollama:{declaration.model_identifier}" if declaration else "ollama:not-configured"
        )
        if declaration is None:
            self._reason: str | None = (
                "no local model is declared; nothing is discovered or downloaded"
            )
        elif not declaration.approved_for_benchmark:
            self._reason = (
                f"{declaration.model_identifier} is declared but not approved for benchmarking; "
                "a dry run reporting projected calls, duration and memory must be accepted first"
            )
        else:
            self._reason = None

    @property
    def available(self) -> bool:
        return self._reason is None

    @property
    def unavailable_reason(self) -> str | None:
        return self._reason

    def build_request(
        self,
        axis: ClassificationAxis,
        view: ProceduralRoleView | StandardsDomainView | SemanticIntentView,
        permitted: frozenset[str],
    ) -> dict[str, object]:
        """The request, built from the **view** so an arm cannot leak excluded evidence."""
        return {
            "axis": axis.value,
            "evidence": serialise_view(view),
            "permitted_labels": sorted(permitted),
            "schema": response_schema(axis, sorted(permitted)),
            "instruction": (
                f"Classify the {axis.value} of this CRF field using only the evidence shown. "
                "Quote the evidence you used. Answer 'abstain' where the evidence shown does "
                "not settle it. Do not infer study context that is not shown. Plausibility is "
                "not evidence."
            ),
        }

    def predict(
        self,
        axis: ClassificationAxis,
        view: ProceduralRoleView | StandardsDomainView | SemanticIntentView,
        permitted: frozenset[str],
    ) -> AxisPrediction | None:
        if not self.available:
            return None
        raise ProviderUnavailableError(
            "a local model was declared and approved but no Ollama transport is wired into "
            "this experiment build. Reaching here must fail loudly rather than return a "
            "silent abstention that would read as the model finding nothing."
        )


# ======================================================================================
# Resource control
# ======================================================================================


class LlmDryRun(Contract):
    """What a benchmark would cost, reported before it is allowed to start."""

    model_identifier: str
    arms: tuple[str, ...]
    axes: tuple[str, ...] = tuple(axis.value for axis in ClassificationAxis)
    targets: int = Field(ge=0)
    eligible_calls_by_axis: dict[str, int] = Field(default_factory=dict)
    total_calls: int = Field(ge=0)

    measured_warm_latency_seconds: float | None = Field(
        default=None,
        description="None where no call has ever been timed. An estimate then has no basis.",
    )
    estimated_duration_seconds: float | None = None
    estimated_peak_memory_gb: float | None = None

    stratified_sample_size: int | None = Field(
        default=None,
        description="The cap applied unless a larger run is explicitly authorised.",
    )
    approved: bool = False
    refusal_reason: str | None = None
    providers_version: str = PROVIDERS_VERSION

    @property
    def may_run(self) -> bool:
        return self.approved and self.refusal_reason is None


def dry_run_llm_benchmark(
    declaration: LlmDeclaration | None,
    *,
    arms: Sequence[ArmId],
    targets: int,
    measured_warm_latency_seconds: float | None = None,
    stratified_sample_size: int | None = 150,
) -> LlmDryRun:
    """Project the cost of an LLM benchmark. Always run before the benchmark itself.

    Refuses rather than estimates where no latency has ever been measured: multiplying an
    invented per-call time by thousands of calls produces a number that looks like a projection
    and is not one.
    """
    if declaration is None:
        return LlmDryRun(
            model_identifier="not-configured",
            arms=(),
            targets=targets,
            total_calls=0,
            approved=False,
            refusal_reason="no local model is declared, so no benchmark can be projected",
        )

    per_axis = len(arms) * (stratified_sample_size or targets)
    total = per_axis * 3
    duration = (
        total * measured_warm_latency_seconds if measured_warm_latency_seconds is not None else None
    )
    refusal = (
        None
        if measured_warm_latency_seconds is not None
        else (
            "no warm latency has been measured for this model, so no duration can be "
            "projected. Time one call before projecting thousands."
        )
    )
    return LlmDryRun(
        model_identifier=declaration.model_identifier,
        arms=tuple(arm_name(arm) for arm in arms),
        targets=targets,
        eligible_calls_by_axis={axis.value: per_axis for axis in ClassificationAxis},
        total_calls=total,
        measured_warm_latency_seconds=measured_warm_latency_seconds,
        estimated_duration_seconds=duration,
        stratified_sample_size=stratified_sample_size,
        approved=declaration.approved_for_benchmark and refusal is None,
        refusal_reason=refusal,
    )


def load_declarations(path: Path | None) -> tuple[EncoderDeclaration | None, LlmDeclaration | None]:
    """Read explicit declarations from a config file. A missing file declares nothing."""
    if path is None or not path.exists():
        return None, None
    payload = json.loads(path.read_text(encoding="utf-8"))
    encoder = EncoderDeclaration(**payload["encoder"]) if payload.get("encoder") else None
    llm = LlmDeclaration(**payload["llm"]) if payload.get("llm") else None
    return encoder, llm
