from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any
from urllib.parse import urljoin

import httpx

from ovg_crf_mapper.llm.base import LLMError

logger = logging.getLogger(__name__)

NO_THINK_SUFFIX = "/no_think"
DEFAULT_LLM_TIMEOUT_SECONDS = 1800.0
DEFAULT_LLM_MAX_RETRIES = 2


def apply_disable_thinking(
    system_prompt: str,
    *,
    model_id: str,
    disable_thinking: bool,
    provider_name: str = "",
) -> str:
    """Append Qwen /no_think when local thinking should be disabled."""
    if (
        disable_thinking
        and provider_name == "local"
        and model_id.startswith("qwen3")
    ):
        return f"{system_prompt.rstrip()}{NO_THINK_SUFFIX}"
    return system_prompt


def _schema_response_format(json_schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "ovg_suggester_output",
            "strict": True,
            "schema": json_schema,
        },
    }


def _ollama_api_base(base_url: str) -> str:
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        return root[: -len("/v1")]
    return root


def _is_retryable_error(exc: LLMError) -> bool:
    message = str(exc).lower()
    return any(
        token in message
        for token in ("timed out", "timeout", "connection", "503", "502", "504")
    )


class OpenAICompatibleProvider:
    """Chat completions via the OpenAI Python client (OpenAI, Ollama /v1, etc.)."""

    def __init__(
        self,
        *,
        name: str,
        model_id: str,
        base_url: str,
        api_key: str,
        temperature: float = 0,
        num_ctx: int | None = None,
        disable_thinking: bool = False,
        timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_LLM_MAX_RETRIES,
    ) -> None:
        if not model_id:
            raise LLMError(f"model_id is required for provider {name!r}")
        if not base_url:
            raise LLMError(f"base_url is required for provider {name!r}")
        self.name = name
        self.model_id = model_id
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key or "ollama"
        self.temperature = temperature
        self.num_ctx = num_ctx
        self.disable_thinking = disable_thinking
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(1, max_retries)
        self._prefer_native_state = threading.local()
        self._openai_client: Any | None = None
        self._httpx_client: httpx.Client | None = None
        self._client_lock = threading.Lock()

    @property
    def _prefer_native(self) -> bool | None:
        return getattr(self._prefer_native_state, "value", None)

    @_prefer_native.setter
    def _prefer_native(self, value: bool | None) -> None:
        self._prefer_native_state.value = value

    def suggest(
        self,
        system_prompt: str,
        user_payload: dict[str, Any],
        json_schema: dict[str, Any],
    ) -> dict[str, Any]:
        system_prompt = apply_disable_thinking(
            system_prompt,
            model_id=self.model_id,
            disable_thinking=self.disable_thinking,
            provider_name=self.name,
        )
        user_text = json.dumps(user_payload, ensure_ascii=False)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ]

        last_exc: LLMError | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                return self._suggest_once(messages, json_schema)
            except LLMError as exc:
                last_exc = exc
                if attempt >= self.max_retries or not _is_retryable_error(exc):
                    raise
                delay = min(2**attempt, 30)
                logger.warning(
                    "LLM attempt %d/%d failed (%s); retrying in %ds",
                    attempt,
                    self.max_retries,
                    exc,
                    delay,
                )
                time.sleep(delay)
        if last_exc is not None:
            raise last_exc
        raise LLMError("LLM request failed")

    def _suggest_once(
        self,
        messages: list[dict[str, str]],
        json_schema: dict[str, Any],
    ) -> dict[str, Any]:
        prefer = self._prefer_native
        if prefer is False:
            logger.debug("LLM request via OpenAI-compatible API")
            return self._suggest_openai(messages, json_schema)
        if prefer is True:
            logger.debug("LLM request via Ollama native /api/chat")
            return self._suggest_ollama_native(messages, json_schema)

        if self.name == "local":
            try:
                logger.debug("LLM request via Ollama native /api/chat")
                result = self._suggest_ollama_native(messages, json_schema)
                self._prefer_native = True
                return result
            except LLMError as exc:
                logger.info(
                    "Ollama native /api/chat failed (%s); "
                    "trying OpenAI-compatible API",
                    exc,
                )
                result = self._suggest_openai(messages, json_schema)
                self._prefer_native = False
                return result

        try:
            logger.debug("LLM request via OpenAI-compatible API")
            result = self._suggest_openai(messages, json_schema)
            self._prefer_native = False
            return result
        except LLMError as exc:
            logger.info(
                "OpenAI-compatible structured output failed (%s); "
                "falling back to Ollama native /api/chat",
                exc,
            )
            result = self._suggest_ollama_native(messages, json_schema)
            self._prefer_native = True
            return result

    def _http_timeout(self) -> httpx.Timeout:
        return httpx.Timeout(self.timeout_seconds, connect=30.0)

    def _client(self) -> Any:
        if self._openai_client is not None:
            return self._openai_client
        with self._client_lock:
            if self._openai_client is not None:
                return self._openai_client
            try:
                from openai import OpenAI
            except ImportError as exc:
                raise LLMError(
                    "openai package not installed; pip install 'ovg-crf-mapper[openai]'"
                ) from exc
            self._openai_client = OpenAI(
                base_url=self.base_url,
                api_key=self._api_key,
                timeout=self._http_timeout(),
            )
            return self._openai_client

    def _httpx(self) -> httpx.Client:
        if self._httpx_client is not None:
            return self._httpx_client
        with self._client_lock:
            if self._httpx_client is not None:
                return self._httpx_client
            self._httpx_client = httpx.Client(timeout=self._http_timeout())
            return self._httpx_client

    def _ollama_options(self) -> dict[str, Any] | None:
        if self.num_ctx is None:
            return None
        return {"num_ctx": self.num_ctx}

    def _suggest_openai(
        self,
        messages: list[dict[str, str]],
        json_schema: dict[str, Any],
    ) -> dict[str, Any]:
        client = self._client()
        kwargs: dict[str, Any] = {
            "model": self.model_id,
            "temperature": self.temperature,
            "messages": messages,
            "response_format": _schema_response_format(json_schema),
            "timeout": self._http_timeout(),
        }
        options = self._ollama_options()
        if options:
            kwargs["extra_body"] = {"options": options}

        try:
            response = client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise LLMError(str(exc)) from exc

        content = response.choices[0].message.content
        if not content:
            raise LLMError("Empty response from chat completions API")
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMError(f"Response was not valid JSON: {exc}") from exc

        if not _looks_like_suggestion(parsed):
            raise LLMError(
                "response_format json_schema was not honoured (missing required keys)"
            )
        return parsed

    def _suggest_ollama_native(
        self,
        messages: list[dict[str, str]],
        json_schema: dict[str, Any],
    ) -> dict[str, Any]:
        api_base = _ollama_api_base(self.base_url)
        url = urljoin(api_base + "/", "api/chat")
        body: dict[str, Any] = {
            "model": self.model_id,
            "messages": messages,
            "stream": False,
            "format": json_schema,
            "options": {"temperature": self.temperature},
        }
        if self.num_ctx is not None:
            body["options"]["num_ctx"] = self.num_ctx

        try:
            response = self._httpx().post(url, json=body)
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            raise LLMError(f"Ollama native /api/chat failed: {exc}") from exc

        message = data.get("message") or {}
        content = message.get("content")
        if not content:
            raise LLMError("Empty response from Ollama /api/chat")
        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMError(f"Ollama response was not valid JSON: {exc}") from exc


def _looks_like_suggestion(parsed: dict[str, Any]) -> bool:
    required = {
        "source_field",
        "candidate_standard_items",
        "suggested_link_type",
        "link_status",
        "classification",
    }
    return required.issubset(parsed.keys())
