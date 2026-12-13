"""Experiment configuration. Unknown required values stay as placeholders that block freeze."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ch5_llm_semantics import (
    LEGACY_DEVELOPMENT_ID,
    LEGACY_REVIEWED_REANALYSIS_ID,
    NEW_CHALLENGE_ID,
    PACKAGE_VERSION,
)

__all__ = [
    "CONDITIONS",
    "REQUIRED_DIMENSIONS",
    "BudgetConfig",
    "Condition",
    "DatasetMode",
    "ExperimentConfig",
    "ModelCandidate",
    "PermissionsConfig",
    "ProviderKind",
    "SourceScopeConfig",
    "UncertaintyConfig",
    "load_config",
]


class DatasetMode(StrEnum):
    NEW_CHALLENGE = "new_challenge"
    LEGACY_DEVELOPMENT = "legacy_development"
    LEGACY_REVIEWED_REANALYSIS = "legacy_reviewed_reanalysis"


class Condition(StrEnum):
    W = "W"
    F = "F"
    S = "S"


CONDITIONS: tuple[Condition, ...] = (Condition.W, Condition.F, Condition.S)

REQUIRED_DIMENSIONS: tuple[str, ...] = ("D1", "D2", "D3", "D4", "D4q", "D5", "D6")


class ProviderKind(StrEnum):
    MOCK = "mock"
    OLLAMA = "ollama"
    OPENAI = "openai"


class ModelCandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: ProviderKind
    requested_id: str
    display_name: str
    endpoint: str | None = None
    local: bool = True
    reasoning_effort: str | None = None
    max_output_tokens: int | None = Field(default=None, gt=0)
    context_length: int | None = Field(default=None, gt=0)
    disable_thinking: bool = True
    temperature: float = Field(default=0.0, ge=0.0)
    request_timeout_seconds: float = Field(default=600.0, gt=0)
    api_key_env: str | None = None
    #: Placeholder until verified on synthetic material and frozen.
    verified: bool = False


class BudgetConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    hosted_request_limit: int | None = None
    hosted_cost_usd_limit: float | None = None
    pricing_source: str | None = None
    pricing_accessed: str | None = None
    input_usd_per_million: float | None = None
    output_usd_per_million: float | None = None
    reasoning_usd_per_million: float | None = None
    assume_cached_input_discount: bool = False
    local_cost_model: str = "unavailable_unless_measured"


class PermissionsConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    live_execution: bool = False
    hosted_openai_approved: bool = False
    ollama_remote_endpoint_approved: bool = False
    send_research_metadata_to_hosted_model: bool = False
    budget_approved: bool = False


class UncertaintyConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reporting_mode: str = "descriptive"
    bootstrap_enabled: bool = False
    bootstrap_resamples: int = Field(default=5000, ge=1)
    bootstrap_seed: int = 20260909
    grouping: str = "lineage"
    grouping_approved: bool = False


class SourceScopeConfig(BaseModel):
    """Explicit local read-only primary source permission. Not a live-model approval."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    permission: str = "none"
    approved_by: str | None = None
    approved_at_utc: str | None = None
    participant_free_confirmed: bool = False
    classification_sources_included: bool = False
    live_model_permissions: bool = False
    openclinica_primary_files: tuple[Path, ...] = ()
    redcap_primary_directory: Path | None = None
    redcap_source_pack_zip: Path | None = None
    note: str | None = None


class ExperimentConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    experiment_package_version: str = PACKAGE_VERSION
    dataset_mode: DatasetMode
    experiment_id: str
    reference_model_path: Path | None = None
    authorised_source_roots: tuple[Path, ...] = ()
    restricted_boundary_roots: tuple[Path, ...] = ()
    work_dir: Path = Path("experiments/ch5_llm_semantics/work")
    pair_manifest_path: Path | None = None
    reference_version: str = "UNSET"
    framework_version: str = "UNSET"
    form_representation_version: str = "UNSET"
    comparison_framework_version: str = "UNSET"
    software_version: str = "UNSET"
    d4q_trigger_state: str = "incompatible"
    d7_enabled: bool = False
    primary_repetition: int = Field(default=0, ge=0)
    n_repetitions: int = Field(default=1, ge=1, le=3)
    schedule_seed: int = 20260909
    concurrency: int = Field(default=1, ge=1)
    models: tuple[ModelCandidate, ...]
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    permissions: PermissionsConfig = Field(default_factory=PermissionsConfig)
    uncertainty: UncertaintyConfig = Field(default_factory=UncertaintyConfig)
    placeholders: tuple[str, ...] = ()
    amendment_version: str | None = None
    reference_strategy: str | None = None
    new_human_review_required: bool | None = None
    wording_relative_reference_available: bool | None = None
    score_reviewers_separately: bool | None = None
    agreement_subset_is_secondary: bool = True
    derive_each_reviewer_separately: bool | None = None
    inference_population_filter_by_reviewer_agreement: bool = False
    selection_manifest_path: Path | None = None
    reference_analysis_root: Path | None = None
    original_adjudicated_reference_path: Path | None = None
    n_pairs_target: int | None = None
    secondary_classification_requested: bool = False
    secondary_classification_blocks_primary: bool = False
    evidence_compatibility_required: bool = False
    reference_model_sha256: str | None = None
    source_scope: SourceScopeConfig | None = None

    @model_validator(mode="after")
    def _mode_matches_identifier(self) -> ExperimentConfig:
        expected = {
            DatasetMode.NEW_CHALLENGE: NEW_CHALLENGE_ID,
            DatasetMode.LEGACY_DEVELOPMENT: LEGACY_DEVELOPMENT_ID,
            DatasetMode.LEGACY_REVIEWED_REANALYSIS: LEGACY_REVIEWED_REANALYSIS_ID,
        }[self.dataset_mode]
        if self.experiment_id != expected:
            raise ValueError(
                f"dataset_mode={self.dataset_mode.value} requires experiment_id={expected!r}; "
                "the modes must never fall back into each other or into Stage D."
            )
        stage_d_tokens = ("context_first_v1", "stage_d", "stage-d")
        lowered = self.experiment_id.casefold()
        if any(token in lowered for token in stage_d_tokens):
            raise ValueError(
                "legacy_reviewed_reanalysis is not the original Stage D cohort and must not "
                "reuse a Stage D experiment identifier."
            )
        if self.d7_enabled:
            raise ValueError("D7 is disabled initially and must not enter correspondence.")
        if self.n_repetitions > 1 and self.n_repetitions != 3:
            raise ValueError("repetitions are 1 by default, or 3 only when that plan is approved.")
        if self.dataset_mode is DatasetMode.LEGACY_REVIEWED_REANALYSIS:
            updates: dict[str, Any] = {}
            if self.new_human_review_required is None:
                updates["new_human_review_required"] = False
            if self.wording_relative_reference_available is None:
                updates["wording_relative_reference_available"] = False
            if self.score_reviewers_separately is None:
                updates["score_reviewers_separately"] = True
            if self.derive_each_reviewer_separately is None:
                updates["derive_each_reviewer_separately"] = True
            applied = self.model_copy(update=updates) if updates else self
            if applied.new_human_review_required:
                raise ValueError(
                    "legacy_reviewed_reanalysis uses the two existing reviewer streams; "
                    "it must not require a new human review."
                )
            if applied.wording_relative_reference_available:
                raise ValueError(
                    "legacy_reviewed_reanalysis has no W-relative reference; "
                    "wording_relative_reference_available must stay false."
                )
            if (
                applied.score_reviewers_separately is False
                or applied.derive_each_reviewer_separately is False
            ):
                raise ValueError(
                    "legacy_reviewed_reanalysis must derive and score reviewer A and B separately."
                )
            if applied.inference_population_filter_by_reviewer_agreement:
                raise ValueError(
                    "Do not filter the inference cohort to the reviewer-agreement subset."
                )
            if applied.secondary_classification_blocks_primary:
                raise ValueError(
                    "The secondary classification analysis must not block the primary semantic run."
                )
            if applied.source_scope and applied.source_scope.live_model_permissions:
                raise ValueError(
                    "source_scope cannot grant live model permissions; keep permissions.live_execution false."
                )
            return applied
        return self

    def authorised_file_allowlist(self) -> tuple[Path, ...]:
        scope = self.source_scope
        if scope is None:
            return ()
        files = [path.resolve() for path in scope.openclinica_primary_files]
        if scope.redcap_primary_directory is not None:
            directory = scope.redcap_primary_directory
            if directory.is_dir():
                files.extend(sorted(path.resolve() for path in directory.glob("*.csv")))
        return tuple(files)

    def effective_authorised_roots(self) -> tuple[Path, ...]:
        """Exact authorised files and the primary REDCap directory, not parent folders."""
        if self.authorised_source_roots:
            return tuple(path.resolve() for path in self.authorised_source_roots)
        scope = self.source_scope
        if scope is None:
            return ()
        roots = [path.resolve() for path in scope.openclinica_primary_files]
        if scope.redcap_primary_directory is not None:
            roots.append(scope.redcap_primary_directory.resolve())
        return tuple(roots)

    def effective_w_relative_available(self) -> bool:
        if self.wording_relative_reference_available is not None:
            return self.wording_relative_reference_available
        return self.dataset_mode is DatasetMode.NEW_CHALLENGE

    def blocking_placeholders(self) -> tuple[str, ...]:
        from ch5_llm_semantics.freeze import unresolved_freeze_prerequisites

        return unresolved_freeze_prerequisites(self)


def _normalise_config_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Accept the amendment overlay and the package yaml without silent mode aliasing."""
    data = dict(raw)
    models = []
    for item in data.get("models") or []:
        if not isinstance(item, dict):
            models.append(item)
            continue
        model = dict(item)
        model.setdefault("display_name", model.get("requested_id", "unnamed"))
        model.setdefault("local", model.get("provider") != "openai")
        models.append(model)
    if models:
        data["models"] = models

    execution = data.get("execution_permissions")
    if isinstance(execution, dict):
        permissions = dict(data.get("permissions") or {})
        permissions.setdefault("live_execution", bool(execution.get("live_execution", False)))
        permissions.setdefault(
            "send_research_metadata_to_hosted_model",
            bool(execution.get("hosted_metadata_approved", False)),
        )
        budget_block = data.get("budget") if isinstance(data.get("budget"), dict) else {}
        permissions.setdefault("budget_approved", bool(budget_block.get("approved", False)))
        data["permissions"] = permissions

    if isinstance(data.get("budget"), dict):
        budget = dict(data["budget"])
        budget.pop("approved", None)
        budget.pop("core_logical_requests_per_provider", None)
        budget.pop("optional_classification_requests_per_provider", None)
        budget.pop("actual_network_attempt_limit_per_provider", None)
        data["budget"] = budget

    metrics = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
    source_selection = (
        data.get("source_selection") if isinstance(data.get("source_selection"), dict) else {}
    )
    secondary = (
        data.get("secondary_classification")
        if isinstance(data.get("secondary_classification"), dict)
        else {}
    )
    if "score_reviewers_separately" in metrics:
        data.setdefault("score_reviewers_separately", bool(metrics["score_reviewers_separately"]))
    data.setdefault(
        "agreement_subset_is_secondary", bool(metrics.get("agreement_subset_is_secondary", True))
    )
    if "derive_each_reviewer_separately" in metrics:
        data.setdefault(
            "derive_each_reviewer_separately",
            bool(metrics["derive_each_reviewer_separately"]),
        )
    data.setdefault(
        "inference_population_filter_by_reviewer_agreement",
        bool(metrics.get("inference_population_filter_by_reviewer_agreement", False)),
    )
    if metrics.get("wording_relative_correctness") == "unavailable":
        data["wording_relative_reference_available"] = False
    if source_selection.get("n_pairs_target") is not None:
        data.setdefault("n_pairs_target", source_selection.get("n_pairs_target"))
    data.setdefault(
        "evidence_compatibility_required",
        bool(source_selection.get("evidence_compatibility_required", False)),
    )
    data.setdefault("secondary_classification_requested", bool(secondary.get("requested", False)))
    data.setdefault(
        "secondary_classification_blocks_primary",
        not bool(secondary.get("do_not_block_primary", True)),
    )
    if data.get("dataset_mode") == DatasetMode.LEGACY_REVIEWED_REANALYSIS.value:
        data.setdefault("new_human_review_required", False)
        data.setdefault("wording_relative_reference_available", False)
        data.setdefault("score_reviewers_separately", True)
        data.setdefault("derive_each_reviewer_separately", True)

    allowed = set(ExperimentConfig.model_fields)
    return {key: value for key, value in data.items() if key in allowed}


def load_config(path: str | Path) -> ExperimentConfig:
    raw: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path} did not contain a mapping")
    return ExperimentConfig.model_validate(_normalise_config_payload(raw))
