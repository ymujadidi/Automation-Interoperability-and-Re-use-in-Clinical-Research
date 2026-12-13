from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from ovg_crf_mapper.llm.base import LLMProvider
from ovg_crf_mapper.llm.mock_provider import MockLLMProvider

DEFAULT_CONFIG_PATH = Path("config.yaml")

OPENAI_COMPATIBLE_PROVIDERS = frozenset({"openai", "local"})


class ProviderProfile(BaseModel):
    base_url: str = ""
    api_key: str = ""
    api_key_env: str = ""
    model_id: str = ""
    num_ctx: int | None = None


class Settings(BaseModel):
    standard_dir: Path = Path("./standard")
    provider: str = "mock"
    model_id: str = ""
    base_url: str = ""
    api_key: str = ""
    api_key_env: str = ""
    temperature: float = 0
    num_ctx: int | None = None
    top_k_candidates: int = 6
    embedding_model: str = "all-MiniLM-L6-v2"
    embedding_cache_dir: Path = Path("data/cache/embeddings")
    llm_cache_dir: Path = Path("data/cache/llm")
    pii_guard: bool = True
    disable_thinking: bool = True
    concurrency: int = 1
    log_level: str = "INFO"
    llm_timeout_seconds: float = 1800.0
    llm_max_retries: int = 2
    two_pass: bool = False
    providers: dict[str, ProviderProfile] = Field(default_factory=dict)


def _resolve_api_key(profile: ProviderProfile) -> str:
    if profile.api_key:
        return profile.api_key
    if profile.api_key_env:
        return os.environ.get(profile.api_key_env, "")
    return ""


def _apply_provider_profile(settings: Settings) -> Settings:
    profile = settings.providers.get(settings.provider)
    if profile is None:
        return settings
    updates: dict[str, Any] = {}
    if profile.base_url:
        updates["base_url"] = profile.base_url
    if profile.model_id:
        updates["model_id"] = profile.model_id
    if profile.num_ctx is not None:
        updates["num_ctx"] = profile.num_ctx
    api_key = _resolve_api_key(profile)
    if api_key:
        updates["api_key"] = api_key
    if profile.api_key_env:
        updates["api_key_env"] = profile.api_key_env
    if not updates:
        return settings
    return settings.model_copy(update=updates)


def load_settings(config_path: str | Path = DEFAULT_CONFIG_PATH) -> Settings:
    path = Path(config_path)
    if not path.exists():
        return Settings()
    with path.open(encoding="utf-8") as fh:
        data: dict[str, Any] = yaml.safe_load(fh) or {}

    providers_raw = data.pop("providers", {}) or {}
    providers = {
        name: ProviderProfile(**cfg) for name, cfg in providers_raw.items()
    }
    settings = Settings(**data, providers=providers)
    settings = _apply_provider_profile(settings)

    if settings.api_key_env and not settings.api_key:
        key = os.environ.get(settings.api_key_env, "")
        if key:
            settings = settings.model_copy(update={"api_key": key})
    return settings


def create_provider(settings: Settings) -> LLMProvider:
    if settings.provider == "mock":
        provider = MockLLMProvider(settings.standard_dir / "ovg_suggester_examples.json")
        if settings.model_id:
            provider.model_id = settings.model_id
        return provider

    if settings.provider in OPENAI_COMPATIBLE_PROVIDERS:
        from ovg_crf_mapper.llm.openai_provider import OpenAICompatibleProvider

        disable_thinking = (
            settings.disable_thinking and settings.provider == "local"
        )
        return OpenAICompatibleProvider(
            name=settings.provider,
            model_id=settings.model_id,
            base_url=settings.base_url,
            api_key=settings.api_key,
            temperature=settings.temperature,
            num_ctx=settings.num_ctx,
            disable_thinking=disable_thinking,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )

    raise ValueError(f"Unknown provider: {settings.provider!r}")
