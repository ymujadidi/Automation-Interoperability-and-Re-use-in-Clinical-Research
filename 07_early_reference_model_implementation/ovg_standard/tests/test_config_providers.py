from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.config import (
    ProviderProfile,
    Settings,
    create_provider,
    load_settings,
)
from ovg_crf_mapper.llm.mock_provider import MockLLMProvider
from ovg_crf_mapper.llm.openai_provider import OpenAICompatibleProvider

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_load_settings_applies_local_profile() -> None:
    settings = load_settings(REPO_ROOT / "config.yaml")
    assert settings.provider == "local"
    assert settings.base_url == "http://localhost:11434/v1"
    assert settings.api_key == "ollama"
    assert settings.model_id == "qwen3:8b"
    assert settings.num_ctx == 8192
    assert settings.temperature == 0
    assert settings.disable_thinking is True
    assert settings.concurrency == 4
    assert settings.log_level == "INFO"
    assert settings.llm_timeout_seconds == 3600.0
    assert settings.llm_max_retries == 2


def test_create_local_provider_from_config() -> None:
    settings = load_settings(REPO_ROOT / "config.yaml")
    provider = create_provider(settings)
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.name == "local"
    assert provider.model_id == "qwen3:8b"
    assert provider.base_url == "http://localhost:11434/v1"
    assert provider.num_ctx == 8192
    assert provider.disable_thinking is True
    assert provider.timeout_seconds == 3600.0
    assert provider.max_retries == 2


def test_mock_provider_still_works(tmp_path: Path) -> None:
    settings = Settings(
        provider="mock",
        standard_dir=REPO_ROOT / "standard",
        model_id="mock-v1",
        providers={"mock": {"model_id": "mock-v1"}},
    )
    provider = create_provider(settings)
    assert isinstance(provider, MockLLMProvider)


def test_openai_profile_resolution() -> None:
    from ovg_crf_mapper.config import _apply_provider_profile

    settings = Settings(
        provider="openai",
        providers={
            "openai": ProviderProfile(
                base_url="https://api.openai.com/v1",
                api_key_env="OPENAI_API_KEY",
                model_id="gpt-4o-mini",
            )
        },
    )
    resolved = _apply_provider_profile(settings)
    assert resolved.base_url.endswith("/v1")
    assert resolved.model_id == "gpt-4o-mini"
