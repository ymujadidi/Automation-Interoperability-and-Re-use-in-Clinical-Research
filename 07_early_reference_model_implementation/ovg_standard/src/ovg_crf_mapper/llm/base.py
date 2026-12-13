from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


class LLMError(Exception):
    """Raised when an LLM provider call fails (transport, auth, etc.)."""


@runtime_checkable
class LLMProvider(Protocol):
    name: str
    model_id: str

    def suggest(
        self,
        system_prompt: str,
        user_payload: dict[str, Any],
        json_schema: dict[str, Any],
    ) -> dict[str, Any]:
        """Return the model's JSON output as a dict.

        Use the provider's native structured-output / tool-use feature bound to
        json_schema. Temperature 0. Raise LLMError on transport failure.
        Do NOT validate here; the caller validates.
        """
