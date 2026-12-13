"""Configuration.

Policies that *reference* workbook vocabulary live here rather than in code. Two
invariants the pipeline must enforce — "D4q applies only when D4 is incompatible" and
"automation may not promote its own output to a curated or approved status" — depend on
knowing particular vocabulary values. Naming them in configuration keeps them out of the
code, makes them versioned through the config hash, and lets them be checked against the
loaded reference model at runtime. See design decision DL-013.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ovg_crf_mapper.contracts.enums import DimensionId, VocabularyAxis
from ovg_crf_mapper.contracts.validation import (
    InvalidVocabularyValueError,
    ReferenceModelValidator,
)
from ovg_crf_mapper.provenance.hashing import hash_mapping

__all__ = [
    "ClassificationPolicy",
    "GenerativeModelPolicy",
    "GovernancePolicy",
    "ReferenceModelSettings",
    "SemanticPolicy",
    "Settings",
    "get_settings",
    "use_settings",
]


def _require_permitted(
    validator: ReferenceModelValidator,
    axis: VocabularyAxis,
    value: str,
    context: str,
    *,
    dimension: DimensionId | None = None,
) -> None:
    """Raise unless ``value`` is permitted for ``axis`` by ``validator``'s model.

    Policy references are checked against the model that is being validated, not against
    the ambient binding, so the loader can verify a model before binding it.
    """
    permitted = validator.permitted_values(axis, dimension=dimension)
    if value not in permitted:
        raise InvalidVocabularyValueError(
            axis,
            value,
            validator.identity,
            dimension=dimension,
            permitted=permitted,
            context=context,
        )


class ReferenceModelSettings(BaseModel):
    """Where the reference model comes from and how strictly it is required."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    workbook_path: Path | None = None
    require_frozen: bool = Field(
        default=False,
        description=(
            "Whether processing requires a dated freeze. False for 1.7-RC1, which is a "
            "final content candidate with the human freeze pending (DL-009). Stage 13 "
            "final evaluation must set this True."
        ),
    )
    expected_checksum: str | None = Field(
        default=None,
        description="When set, loading a workbook with a different checksum is an error.",
    )


class SemanticPolicy(BaseModel):
    """Policy over workbook-owned semantic vocabulary.

    Values here are validated against the loaded reference model, so a typo or a workbook
    revision produces an error rather than a silently disabled rule.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    d4q_trigger_state: str = Field(
        default="incompatible",
        description=(
            "The D4 state that makes D4q applicable. Named here rather than hard-coded so "
            "the dependency on a workbook value stays visible and checkable."
        ),
    )
    correspondence_flag_policy_version: str = Field(
        default="DL-001-deferred",
        description=(
            "Version of the derivation for NARROWING_PRESENT, KNOWN_MISMATCH_OR_OVERLAP "
            "and REQUIRED_UNKNOWN_PRESENT. Deferred to Stage 10; intended definitions are "
            "recorded in design decision DL-001 and are not implemented at Stage 1."
        ),
    )
    executable_transformation_rule_statuses: tuple[str, ...] = Field(
        default=("active",),
        description=(
            "Transformation-rule statuses that may be executed. Existing in the workbook is "
            "not sufficient: a development-boundary, blocked, or reopened rule is loaded and "
            "preserved but never executed. Validated against the statuses the workbook "
            "actually uses, since rule status has no published vocabulary sheet."
        ),
    )
    policy_version: str = Field(
        default="semantic-policy-1",
        description=(
            "Version of this policy set, retained on the reference-model binding and on "
            "affected assessment records so the policy in force is reconstructable (DL-013)."
        ),
    )

    def validate_against(self, validator: ReferenceModelValidator) -> None:
        """Check that every named vocabulary value exists in ``validator``'s model.

        Validates against the supplied model rather than whatever happens to be bound, so a
        model can be checked before it is bound — which is exactly what the loader does.
        """
        _require_permitted(
            validator,
            VocabularyAxis.DIMENSION_STATE,
            self.d4q_trigger_state,
            "semantic.d4q_trigger_state",
            dimension=DimensionId.D4,
        )


class GovernancePolicy(BaseModel):
    """Which link statuses require human action.

    design rule 10 forbids automated output from being persisted as curated or
    approved. Enforcing that requires naming those statuses; they are policy inputs
    validated against ``Link_Statuses``, not a code-side copy of the vocabulary.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    automated_default_status: str = Field(default="suggested")
    review_required_status: str = Field(default="needs_review")
    human_only_statuses: tuple[str, ...] = Field(default=("curated", "approved"))
    reviewed_statuses: tuple[str, ...] = Field(
        default=("curated", "approved", "rejected"),
        description="Statuses that require reviewer identity and review timestamp.",
    )

    @model_validator(mode="after")
    def _human_only_statuses_are_reviewed(self) -> GovernancePolicy:
        missing = set(self.human_only_statuses) - set(self.reviewed_statuses)
        if missing:
            raise ValueError(
                f"statuses {sorted(missing)} are human-only but not listed as reviewed; a "
                "human-only status must carry reviewer provenance."
            )
        return self

    def validate_against(self, validator: ReferenceModelValidator) -> None:
        """Check every named status exists in ``validator``'s ``Link_Statuses``."""
        for status in sorted(
            {
                self.automated_default_status,
                self.review_required_status,
                *self.human_only_statuses,
                *self.reviewed_statuses,
            }
        ):
            _require_permitted(
                validator, VocabularyAxis.LINK_STATUS, status, "governance link status"
            )


class ClassificationPolicy(BaseModel):
    """Stage 6 fusion baseline.

    These are the Chapter 5 baseline settings, reproduced as configurable defaults. They
    are a starting point, not universal truths, and they may not be described as
    reproducing a Chapter 5 result until Chapter 5 is available (DL-002).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_accept_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    rule_weight: float = Field(default=0.70, ge=0.0, le=1.0)
    model_weight: float = Field(default=0.30, ge=0.0, le=1.0)
    fused_accept_threshold: float | None = Field(
        default=None,
        description=(
            "Threshold a fused score must clear to be assigned. Plan Stage 6C distinguishes "
            "the rule accept threshold from the review policy that governs a fused result, "
            "but fixes only the former. None means 'use rule_accept_threshold'. This is a "
            "policy knob, not a value any accepted source specifies (DL-027)."
        ),
        ge=0.0,
        le=1.0,
    )

    #: The values that mean "administered in this study". DL-053 suppresses these where the
    #: occurrence records a *prior* vaccination. Named here rather than hard-coded so the
    #: vocabulary stays the workbook's (DL-011/DL-013); both are validated against it.
    current_administration_domain: str = Field(default="EX")
    current_administration_role: str = Field(default="vaccination")

    def validate_against(self, validator: ReferenceModelValidator) -> None:
        """Check that the values this policy names exist in the loaded model."""
        _require_permitted(
            validator,
            VocabularyAxis.DOMAIN,
            self.current_administration_domain,
            "classification.current_administration_domain",
        )
        _require_permitted(
            validator,
            VocabularyAxis.ROLE,
            self.current_administration_role,
            "classification.current_administration_role",
        )

    @property
    def effective_fused_threshold(self) -> float:
        """The threshold a fused score must clear."""
        return (
            self.rule_accept_threshold
            if self.fused_accept_threshold is None
            else self.fused_accept_threshold
        )

    @model_validator(mode="after")
    def _weights_sum_to_one(self) -> ClassificationPolicy:
        total = self.rule_weight + self.model_weight
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"rule_weight + model_weight must equal 1.0; got {total}.")
        return self


class GenerativeModelPolicy(BaseModel):
    """Constrained generative model. Disabled by default and local when enabled."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(
        default=False,
        description="No cloud calls are enabled by default; enabling requires explicit approval.",
    )
    allow_remote: bool = Field(default=False)
    provider: str | None = None
    model_name: str | None = None
    prompt_version: str | None = None

    @model_validator(mode="after")
    def _remote_requires_enabled(self) -> GenerativeModelPolicy:
        if self.allow_remote and not self.enabled:
            raise ValueError("allow_remote cannot be set while the generative model is disabled.")
        return self


class ConceptComparatorPolicy(BaseModel):
    """The D1 concept comparator (Stage 16).

    The deterministic layer always runs and has nothing to configure. The other two are opt-in
    and both fail closed: a checkpoint that cannot be loaded raises rather than silently
    abstaining, because an operator who asked for a learned comparator and got abstentions
    would read the resulting unknown rate as a property of their data.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Path to a trained pair-classification checkpoint. ``None`` runs the deterministic
    #: layer alone, which is the deployment in force: no checkpoint has been trained or
    #: accepted for this task.
    checkpoint: Path | None = None
    #: Below this routing score a learned proposal is treated as insufficient and the next
    #: layer is consulted. A routing device, not a calibrated probability (DL-027), and left
    #: at 0.0 because no calibration data exists to set it from.
    routing_floor: float = Field(default=0.0, ge=0.0, le=1.0)
    #: Whether the constrained generative fallback may be consulted for unresolved pairs.
    #: Separate from ``generative_model.enabled``: a deployment may permit a generative model
    #: for other purposes and still decline to let it near concept identity.
    generative_fallback: bool = Field(default=False)


class JudgementPolicy(BaseModel):
    """Optional model-assisted dimension judgement (Stage 18).

    Disabled by default, provider-neutral, and conservative where it is not. Enabling it with
    no accepted provider raises rather than degrading: a deployment that asked for assistance
    and silently got abstentions would read its own unknown rate as a fact about its data.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(
        default=False,
        description="No provider is bundled, discovered or downloaded. Enabling requires one.",
    )
    #: The deployment's own name for what it runs. Never a vendor constant: nothing in the
    #: scientific contracts names a model family.
    provider: str | None = None
    endpoint: str | None = None
    allow_remote: bool = Field(
        default=False,
        description="No cloud calls are enabled by default; enabling requires explicit approval.",
    )
    #: Independent calls per question. 1 measures nothing about stability.
    repetitions: int = Field(default=3, ge=1, le=16)
    #: Admit a state only where every repetition returned it.
    require_unanimous: bool = True
    #: The operational half of "never submit the whole corpus in one request"; the structural
    #: half is that the provider interface takes one pair per call.
    max_calls_per_batch: int = Field(default=200, ge=0)
    max_concurrent_calls: int = Field(default=1, ge=1, le=32)

    @model_validator(mode="after")
    def _remote_requires_enabled(self) -> JudgementPolicy:
        if self.allow_remote and not self.enabled:
            raise ValueError("allow_remote cannot be set while judgement assistance is disabled.")
        return self


class Settings(BaseSettings):
    """Top-level configuration, loadable from YAML and environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="OVG_",
        env_nested_delimiter="__",
        frozen=True,
        extra="forbid",
    )

    reference_model: ReferenceModelSettings = Field(default_factory=ReferenceModelSettings)
    semantic: SemanticPolicy = Field(default_factory=SemanticPolicy)
    governance: GovernancePolicy = Field(default_factory=GovernancePolicy)
    classification: ClassificationPolicy = Field(default_factory=ClassificationPolicy)
    generative_model: GenerativeModelPolicy = Field(default_factory=GenerativeModelPolicy)
    d1: ConceptComparatorPolicy = Field(default_factory=ConceptComparatorPolicy)
    judgement: JudgementPolicy = Field(default_factory=JudgementPolicy)

    random_seed: int = Field(default=20260820, description="Deterministic seed for sampling.")
    work_dir: Path | None = None

    @classmethod
    def from_yaml(cls, path: str | Path, **overrides: Any) -> Settings:
        """Load settings from a YAML file, with environment variables still applied."""
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise TypeError(f"{path} must contain a YAML mapping at the top level.")
        return cls(**{**raw, **overrides})

    def config_hash(self) -> str:
        """Deterministic hash of the effective configuration, for audit records."""
        return hash_mapping(self.model_dump(mode="json"))

    def validate_against_reference_model(self, validator: ReferenceModelValidator) -> None:
        """Check every policy value that names workbook vocabulary.

        Called once a reference model is loaded. Failing here is preferable to discovering
        at Stage 10 that a policy silently referenced a state the workbook does not define.
        """
        self.semantic.validate_against(validator)
        self.governance.validate_against(validator)
        self.classification.validate_against(validator)
        if self.reference_model.require_frozen and not validator.identity.frozen:
            raise ValueError(
                f"reference_model.require_frozen is set but the loaded model "
                f"{validator.identity.version} is not a dated freeze."
            )
        if (
            self.reference_model.expected_checksum is not None
            and self.reference_model.expected_checksum != validator.identity.checksum
        ):
            raise ValueError(
                "loaded reference model checksum does not match reference_model.expected_checksum."
            )


_ENV_SETTINGS_PATH = "OVG_SETTINGS_FILE"
_override: list[Settings] = []


def get_settings() -> Settings:
    """Return the active settings.

    Reads ``OVG_SETTINGS_FILE`` when set. Not cached: configuration participates in audit
    hashes, and a stale cache would make a run manifest describe a configuration that was
    not the one used.
    """
    if _override:
        return _override[-1]
    path = os.environ.get(_ENV_SETTINGS_PATH)
    if path:
        return Settings.from_yaml(path)
    return Settings()


@contextmanager
def use_settings(settings: Settings) -> Iterator[Settings]:
    """Bind ``settings`` for the duration of the block."""
    _override.append(settings)
    try:
        yield settings
    finally:
        _override.pop()
