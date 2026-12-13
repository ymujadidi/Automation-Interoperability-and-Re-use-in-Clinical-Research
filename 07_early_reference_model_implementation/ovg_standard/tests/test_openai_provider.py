from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httpx

from ovg_crf_mapper.llm.openai_provider import (
    OpenAICompatibleProvider,
    apply_disable_thinking,
)


def _minimal_schema() -> dict:
    return {"type": "object", "properties": {"x": {"type": "string"}}}


def test_native_fallback_when_openai_route_not_honoured() -> None:
    provider = OpenAICompatibleProvider(
        name="openai",
        model_id="gpt-4o-mini",
        base_url="http://localhost:11434/v1",
        api_key="test",
        max_retries=1,
    )
    valid = {
        "source_field": {"label": "a", "variable": "v", "form": "f"},
        "candidate_standard_items": [],
        "suggested_link_type": "doesNotMatch",
        "link_status": "suggested",
        "classification": {
            "role": "study_administration",
            "domain": "DM",
            "domain_secondary": None,
            "intent": "administrative",
        },
    }

    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.choices = [
        MagicMock(message=MagicMock(content=json.dumps({"wrong": True})))
    ]
    mock_client.chat.completions.create.return_value = mock_response

    native_response = httpx.Response(
        200,
        json={"message": {"content": json.dumps({**valid, "rationale": "ok"})}},
        request=httpx.Request("POST", "http://localhost:11434/api/chat"),
    )
    with patch(
        "ovg_crf_mapper.llm.openai_provider.OpenAICompatibleProvider._client",
        return_value=mock_client,
    ):
        with patch.object(provider, "_httpx") as mock_httpx:
            client = MagicMock()
            client.post.return_value = native_response
            mock_httpx.return_value = client
            out = provider.suggest("sys", {"source_field": {}}, _minimal_schema())

    assert out["link_status"] == "suggested"
    assert provider._prefer_native is True
    mock_client.chat.completions.create.assert_called_once()


def test_local_uses_native_chat_first() -> None:
    provider = OpenAICompatibleProvider(
        name="local",
        model_id="qwen3:8b",
        base_url="http://localhost:11434/v1",
        api_key="ollama",
        max_retries=1,
    )
    valid = {
        "source_field": {"label": "a", "variable": "v", "form": "f"},
        "candidate_standard_items": [],
        "suggested_link_type": "doesNotMatch",
        "link_status": "suggested",
        "classification": {
            "role": "study_administration",
            "domain": "DM",
            "domain_secondary": None,
            "intent": "administrative",
        },
    }
    mock_client = MagicMock()
    native_response = httpx.Response(
        200,
        json={"message": {"content": json.dumps(valid)}},
        request=httpx.Request("POST", "http://localhost:11434/api/chat"),
    )
    with patch.object(provider, "_client", return_value=mock_client):
        with patch.object(provider, "_httpx") as mock_httpx:
            client = MagicMock()
            client.post.return_value = native_response
            mock_httpx.return_value = client
            out = provider.suggest("sys", {"source_field": {}}, _minimal_schema())

    assert out["link_status"] == "suggested"
    assert provider._prefer_native is True
    mock_client.chat.completions.create.assert_not_called()
    call_kwargs = mock_client.chat.completions.create.call_args
    assert call_kwargs is None


def test_disable_thinking_appends_no_think_for_local_qwen3() -> None:
    provider = OpenAICompatibleProvider(
        name="local",
        model_id="qwen3:8b",
        base_url="http://localhost:11434/v1",
        api_key="ollama",
        disable_thinking=True,
        max_retries=1,
    )
    valid = {
        "source_field": {"label": "a", "variable": "v", "form": "f"},
        "candidate_standard_items": [],
        "suggested_link_type": "doesNotMatch",
        "link_status": "suggested",
        "classification": {
            "role": "study_administration",
            "domain": "DM",
            "domain_secondary": None,
            "intent": "administrative",
        },
    }
    native_response = httpx.Response(
        200,
        json={"message": {"content": json.dumps(valid)}},
        request=httpx.Request("POST", "http://localhost:11434/api/chat"),
    )
    with patch.object(provider, "_httpx") as mock_httpx:
        client = MagicMock()
        client.post.return_value = native_response
        mock_httpx.return_value = client
        provider.suggest("System rules.", {"source_field": {}}, _minimal_schema())

    body = client.post.call_args.kwargs["json"]
    assert body["messages"][0]["content"].endswith("/no_think")


def test_apply_disable_thinking_skips_non_qwen3() -> None:
    prompt = apply_disable_thinking(
        "System rules.",
        model_id="llama3.2",
        disable_thinking=True,
        provider_name="local",
    )
    assert prompt == "System rules."
