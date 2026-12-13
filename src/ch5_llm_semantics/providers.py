"""Provider interface. Mock is available; live adapters refuse until authorised."""

from __future__ import annotations

import json
import urllib.request
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from ch5_llm_semantics.config import ModelCandidate, ProviderKind
from ch5_llm_semantics.errors import AuthorisationError, UnavailableAdapterError
from ch5_llm_semantics.prompts import request_messages
from ch5_llm_semantics.schemas import (
    AssessmentRequest,
    AssessmentResponse,
    D4qWrapper,
    ProviderCallResult,
    TransportStatus,
)
from ovg_crf_mapper.provenance.hashing import hash_mapping, hash_text

__all__ = [
    "PROVIDER_INTERFACE_VERSION",
    "REQUIRED_OLLAMA_ID",
    "SemanticProvider",
    "json_schema",
    "load_provider",
    "ollama_chat_assessment",
    "parse_response_text",
    "probe_ollama_identity",
    "probe_ollama_tags",
    "verify_ollama_synthetic_inference",
]

PROVIDER_INTERFACE_VERSION = "ch5-provider-interface-1.2.0"
REQUIRED_OLLAMA_ID = "qwen3.6:27b"
_OLLAMA_SHOW = "/api/show"
_OLLAMA_TAGS = "/api/tags"
_OLLAMA_CHAT = "/api/chat"

_RELATION_TOKENS = ("conformsto", "refines", "closematch", "doesnotmatch")


@runtime_checkable
class SemanticProvider(Protocol):
    kind: ProviderKind
    requested_id: str

    def assess(self, request: AssessmentRequest) -> ProviderCallResult: ...


def _string_or_null(*enum: str) -> dict[str, Any]:
    """JSON Schema nulls without putting null inside ``enum`` (Ollama/llama.cpp)."""
    typed: dict[str, Any] = {"type": "string"}
    if enum:
        typed["enum"] = list(enum)
    return {"anyOf": [typed, {"type": "null"}]}


def json_schema() -> dict[str, Any]:
    shared_properties = {
        "state": _string_or_null(),
        "evidence_category": _string_or_null(),
        "fact_refs": {"type": "array", "items": {"type": "string"}},
        "justification": _string_or_null(),
    }
    shared_required = [
        "dimension",
        "state",
        "evidence_category",
        "fact_refs",
        "justification",
    ]
    non_d4q = {
        "type": "object",
        "additionalProperties": False,
        "required": shared_required,
        "properties": {
            "dimension": {
                "type": "string",
                "enum": ["D1", "D2", "D3", "D4", "D5", "D6"],
            },
            "invocation": {"type": "null"},
            **shared_properties,
        },
    }
    d4q = {
        "type": "object",
        "additionalProperties": False,
        "required": [*shared_required, "invocation"],
        "properties": {
            "dimension": {"type": "string", "enum": ["D4q"]},
            "invocation": {"type": "string", "enum": ["invoked", "not_invoked"]},
            **shared_properties,
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["dimensions"],
        "properties": {
            "dimensions": {
                "type": "array",
                "minItems": 7,
                "maxItems": 7,
                "items": {"anyOf": [non_d4q, d4q]},
            }
        },
    }


def parse_response_text(text: str) -> AssessmentResponse:
    payload = json.loads(text)
    if any(token in json.dumps(payload).casefold() for token in _RELATION_TOKENS):
        raise ValueError("response contained a correspondence relation token")
    return AssessmentResponse.model_validate(payload)


class MockProvider:
    """Deterministic offline provider. Makes zero network calls."""

    kind = ProviderKind.MOCK
    requested_id = "mock"

    def __init__(self, script: dict[str, dict[str, Any]] | None = None) -> None:
        self.script = script or {}
        self.network_calls = 0

    def assess(self, request: AssessmentRequest) -> ProviderCallResult:
        started = datetime.now(UTC)
        key = f"{request.pair_id}:{request.condition.value}:{request.repetition}"
        if key in self.script:
            raw = json.dumps(self.script[key], sort_keys=True)
        else:
            raw = json.dumps(_default_unknown(request), sort_keys=True)
        try:
            parsed = parse_response_text(raw)
            status = TransportStatus.OK
            error = None
        except (ValueError, json.JSONDecodeError) as exc:
            parsed = None
            status = TransportStatus.MALFORMED
            error = str(exc)
        ended = datetime.now(UTC)
        return ProviderCallResult(
            transport_status=status,
            raw_text=raw,
            parsed=parsed,
            provider="mock",
            requested_model="mock",
            returned_model="mock",
            response_hash=hash_text(raw),
            error=error,
            started_at=started,
            ended_at=ended,
        )


def _default_unknown(request: AssessmentRequest) -> dict[str, Any]:
    visible = list(request.visible_fact_ids[:1])
    dimensions = []
    for name in ("D1", "D2", "D3", "D4", "D4q", "D5", "D6"):
        if name == "D4q":
            dimensions.append(
                {
                    "dimension": name,
                    "invocation": "not_invoked",
                    "state": None,
                    "evidence_category": "unavailable",
                    "fact_refs": visible,
                    "justification": "D4 is not incompatible; D4q is not invoked.",
                }
            )
        else:
            dimensions.append(
                {
                    "dimension": name,
                    "invocation": None,
                    "state": "unknown",
                    "evidence_category": "unavailable",
                    "fact_refs": visible,
                    "justification": "synthetic mock: evidence does not settle this dimension",
                }
            )
    return {"dimensions": dimensions}


class OllamaProvider:
    kind = ProviderKind.OLLAMA

    def __init__(self, candidate: ModelCandidate, *, live: bool = False, transport: Any = None) -> None:
        self.candidate = candidate
        self.requested_id = candidate.requested_id
        self._live = live
        self._transport = transport
        host = (candidate.endpoint or "http://127.0.0.1:11434").split("//")[-1].split("/")[0]
        hostname = host.split(":")[0].casefold()
        if "cloud" in candidate.requested_id.casefold() or hostname.endswith(".ollama.com"):
            raise AuthorisationError(
                "cloud-routed Ollama model tags are rejected; use a loopback endpoint"
            )
        if not candidate.local and hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise AuthorisationError(
                "remote Ollama endpoints require explicit approval; default is loopback only"
            )

    def assess(self, request: AssessmentRequest) -> ProviderCallResult:
        if not self._live:
            raise AuthorisationError(
                "Ollama live calls are disabled until freeze + --execute + authorisation"
            )
        poster = self._transport or _ollama_json_post
        return ollama_chat_assessment(self.candidate, request, post=poster)


class OpenAIProvider:
    kind = ProviderKind.OPENAI

    def __init__(self, candidate: ModelCandidate, *, live: bool = False, client: Any = None) -> None:
        self.candidate = candidate
        self.requested_id = candidate.requested_id
        self._live = live
        self._client = client
        if candidate.requested_id.endswith("latest"):
            raise AuthorisationError("moving latest aliases are forbidden; use a dated snapshot")

    def assess(self, request: AssessmentRequest) -> ProviderCallResult:
        if not self._live:
            raise AuthorisationError(
                "OpenAI live calls are disabled until freeze + --execute + authorisation"
            )
        if self._client is None:
            raise UnavailableAdapterError(
                "OpenAI client",
                "live assessment",
                "Set OPENAI_API_KEY in the environment of a standalone local session. "
                "Keys are not read inside an editor session.",
            )
        messages = request_messages(request)
        started = datetime.now(UTC)
        kwargs: dict[str, Any] = {
            "model": self.candidate.requested_id,
            "input": messages,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "ch5_llm_semantics_assessment",
                    "strict": True,
                    "schema": json_schema(),
                }
            },
            "store": False,
        }
        if self.candidate.reasoning_effort:
            kwargs["reasoning"] = {"effort": self.candidate.reasoning_effort}
        if self.candidate.max_output_tokens:
            kwargs["max_output_tokens"] = self.candidate.max_output_tokens
        response = self._client.responses.create(**kwargs)
        raw = getattr(response, "output_text", None) or json.dumps(response, default=str)
        ended = datetime.now(UTC)
        try:
            parsed = parse_response_text(raw)
            status = TransportStatus.OK
            error = None
        except Exception as exc:
            parsed = None
            status = TransportStatus.MALFORMED
            error = str(exc)
        usage = {}
        if getattr(response, "usage", None) is not None:
            usage = json.loads(json.dumps(response.usage, default=str))
        return ProviderCallResult(
            transport_status=status,
            raw_text=raw,
            parsed=parsed,
            provider="openai",
            requested_model=self.candidate.requested_id,
            returned_model=getattr(response, "model", None),
            request_id=getattr(response, "id", None),
            usage=usage,
            response_hash=hash_text(raw),
            error=error,
            started_at=started,
            ended_at=ended,
        )


def probe_ollama_identity(
    candidate: ModelCandidate, *, transport: Any = None
) -> dict[str, Any]:
    """POST /api/show only. No CRF payload and no /api/chat."""
    if candidate.requested_id != REQUIRED_OLLAMA_ID:
        raise AuthorisationError(
            f"synthetic Ollama verification is for {REQUIRED_OLLAMA_ID!r} only; "
            "no substitution or download"
        )
    endpoint = (candidate.endpoint or "http://127.0.0.1:11434").rstrip("/")
    host = endpoint.split("//")[-1].split("/")[0]
    hostname = host.split(":")[0].casefold()
    if hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise AuthorisationError("Ollama identity probe is loopback-only")
    poster = transport or _ollama_json_post
    shown = poster(
        f"{endpoint}{_OLLAMA_SHOW}",
        {"model": candidate.requested_id},
        candidate.request_timeout_seconds,
    )
    if not isinstance(shown, dict):
        raise UnavailableAdapterError(
            candidate.requested_id,
            "/api/show",
            "Ollama /api/show did not return a JSON object",
        )
    details = shown.get("details") or {}
    info = shown.get("model_info") or {}
    return {
        "route": "/api/show",
        "chat_called": False,
        "generate_called": False,
        "research_payload_sent": False,
        "requested_id": candidate.requested_id,
        "returned_modelfile_present": bool(shown.get("modelfile")),
        "digest": shown.get("digest"),
        "quantization_level": details.get("quantization_level"),
        "parameter_size": details.get("parameter_size"),
        "family": details.get("family"),
        "context_length": next(
            (value for key, value in info.items() if str(key).endswith("context_length")),
            None,
        ),
        "endpoint": endpoint,
    }


def probe_ollama_tags(
    candidate: ModelCandidate, *, transport: Any = None
) -> dict[str, Any]:
    """GET /api/tags and resolve the exact installed qwen3.6:27b digest."""
    if candidate.requested_id != REQUIRED_OLLAMA_ID:
        raise AuthorisationError(
            f"synthetic Ollama verification is for {REQUIRED_OLLAMA_ID!r} only; "
            "no substitution or download"
        )
    endpoint = (candidate.endpoint or "http://127.0.0.1:11434").rstrip("/")
    host = endpoint.split("//")[-1].split("/")[0]
    hostname = host.split(":")[0].casefold()
    if hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise AuthorisationError("Ollama identity probe is loopback-only")
    getter = transport or _ollama_json_get
    payload = getter(f"{endpoint}{_OLLAMA_TAGS}", candidate.request_timeout_seconds)
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise UnavailableAdapterError(
            candidate.requested_id,
            "/api/tags",
            "Ollama /api/tags did not return a models list",
        )
    matches = [
        item
        for item in models
        if isinstance(item, dict)
        and str(item.get("name") or item.get("model") or "") == candidate.requested_id
    ]
    if not matches:
        raise UnavailableAdapterError(
            candidate.requested_id,
            "/api/tags",
            f"{candidate.requested_id} is not installed; no substitution or download",
        )
    digests = {str(item.get("digest") or "") for item in matches}
    if len(digests) > 1:
        raise UnavailableAdapterError(
            candidate.requested_id,
            "/api/tags",
            "installed name matched more than one digest; no substitution",
        )
    chosen = matches[0]
    digest = chosen.get("digest")
    if not digest:
        raise UnavailableAdapterError(
            candidate.requested_id,
            "/api/tags",
            "installed model entry has no digest",
        )
    return {
        "route": "/api/tags",
        "chat_called": False,
        "generate_called": False,
        "research_payload_sent": False,
        "requested_id": candidate.requested_id,
        "installed_name": chosen.get("name") or chosen.get("model"),
        "digest": digest,
        "size": chosen.get("size"),
        "modified_at": chosen.get("modified_at"),
        "details": chosen.get("details") or {},
        "endpoint": endpoint,
        "match_n": len(matches),
    }


def ollama_chat_assessment(
    candidate: ModelCandidate,
    request: AssessmentRequest,
    *,
    post: Any = None,
) -> ProviderCallResult:
    """POST /api/chat using the experimental schema and prompt builder."""
    endpoint = (candidate.endpoint or "http://127.0.0.1:11434").rstrip("/")
    poster = post or _ollama_json_post
    schema = json_schema()
    messages = [dict(item) for item in request_messages(request)]
    if messages and messages[0].get("role") == "system":
        messages[0]["content"] = (
            f"{messages[0]['content']}\n{json.dumps(schema, sort_keys=True)}"
        )
    options: dict[str, Any] = {"temperature": candidate.temperature}
    if candidate.context_length:
        options["num_ctx"] = candidate.context_length
    if candidate.max_output_tokens:
        options["num_predict"] = candidate.max_output_tokens
    body: dict[str, Any] = {
        "model": candidate.requested_id,
        "messages": messages,
        "stream": False,
        "format": schema,
        "options": options,
    }
    if candidate.disable_thinking:
        body["think"] = False
    started = datetime.now(UTC)
    try:
        shown = poster(
            f"{endpoint}{_OLLAMA_CHAT}",
            body,
            candidate.request_timeout_seconds,
        )
    except Exception as exc:
        ended = datetime.now(UTC)
        return ProviderCallResult(
            transport_status=TransportStatus.SERVER_ERROR,
            raw_text=None,
            parsed=None,
            provider="ollama",
            requested_model=candidate.requested_id,
            returned_model=None,
            error=str(exc),
            started_at=started,
            ended_at=ended,
        )
    ended = datetime.now(UTC)
    message = shown.get("message") if isinstance(shown, dict) else None
    raw = ""
    thinking_present = False
    if isinstance(message, dict):
        raw = str(message.get("content") or "")
        thinking_present = bool(message.get("thinking"))
    done_reason = shown.get("done_reason") if isinstance(shown, dict) else None
    usage: dict[str, Any] = {}
    if isinstance(shown, dict):
        for key in ("prompt_eval_count", "eval_count", "total_duration", "eval_duration"):
            if key in shown:
                usage[key] = shown[key]
        if done_reason is not None:
            usage["done_reason"] = done_reason
        if "done" in shown:
            usage["done"] = shown["done"]
        usage["thinking_present"] = thinking_present
        usage["temperature"] = candidate.temperature
    status = TransportStatus.OK
    parsed = None
    error = None
    if done_reason == "length":
        status = TransportStatus.TRUNCATED
        error = "output truncated (done_reason=length)"
    try:
        parsed = parse_response_text(raw) if raw else None
        if parsed is None and status is TransportStatus.OK:
            status = TransportStatus.MALFORMED
            error = (
                "empty message.content; thinking was not parsed"
                if thinking_present
                else "empty chat content"
            )
    except Exception as exc:
        parsed = None
        if status is TransportStatus.OK:
            status = TransportStatus.MALFORMED
        error = str(exc)
    return ProviderCallResult(
        transport_status=status,
        raw_text=raw,
        parsed=parsed,
        provider="ollama",
        requested_model=candidate.requested_id,
        returned_model=shown.get("model") if isinstance(shown, dict) else None,
        usage=usage,
        response_hash=hash_text(raw) if raw else None,
        error=error,
        started_at=started,
        ended_at=ended,
    )


def verify_ollama_synthetic_inference(
    candidate: ModelCandidate,
    request: AssessmentRequest,
    *,
    get: Any = None,
    post: Any = None,
) -> dict[str, Any]:
    """Metadata lookup plus one synthetic /api/chat assessment. Not research inference."""
    tags = probe_ollama_tags(candidate, transport=get)
    show = probe_ollama_identity(candidate, transport=post)
    call = ollama_chat_assessment(candidate, request, post=post)
    schema = json_schema()
    structured_valid = call.parsed is not None and call.transport_status in {
        TransportStatus.OK,
        TransportStatus.TRUNCATED,
    }
    if call.transport_status is TransportStatus.TRUNCATED:
        structured_valid = False
    returned_ok = call.returned_model in {None, candidate.requested_id}
    inference_completed = (
        call.transport_status is TransportStatus.OK
        and call.parsed is not None
        and returned_ok
    )
    elapsed_ms = None
    if call.started_at and call.ended_at:
        elapsed_ms = int((call.ended_at - call.started_at).total_seconds() * 1000)
    error = call.error
    if not returned_ok:
        error = (
            f"returned model {call.returned_model!r} is not {candidate.requested_id!r}; "
            "no substitution"
        )
    return {
        "verification_status": (
            "verified_synthetic_inference"
            if inference_completed
            else "inference_incomplete"
        ),
        "metadata_only": False,
        "verified": inference_completed,
        "metadata_lookup": "success",
        "inference_attempted": True,
        "inference_completed": inference_completed,
        "structured_output_valid": structured_valid and inference_completed,
        "truncated": call.transport_status is TransportStatus.TRUNCATED,
        "done_reason": call.usage.get("done_reason") if call.usage else None,
        "clinical_correctness_assessed": False,
        "research_payload_sent": False,
        "research_inference_enabled": False,
        "synthetic_only": True,
        "synthetic_pair_id": request.pair_id,
        "requested_id": candidate.requested_id,
        "installed_digest": tags["digest"],
        "show_digest": show.get("digest"),
        "tags": tags,
        "show": show,
        "configured_context_length": candidate.context_length,
        "advertised_context_length": show.get("context_length"),
        "configured_max_output_tokens": candidate.max_output_tokens,
        "temperature": candidate.temperature,
        "think": not candidate.disable_thinking,
        "disable_thinking": candidate.disable_thinking,
        "response_text": call.raw_text,
        "prompt_version": request.prompt_version,
        "schema_version": request.schema_version,
        "request_hash": request.request_hash,
        "schema_hash": hash_mapping(schema),
        "chat_route": "/api/chat",
        "chat_called": True,
        "generate_called": False,
        "transport_status": call.transport_status.value,
        "returned_model": call.returned_model,
        "response_hash": call.response_hash,
        "usage": call.usage,
        "elapsed_ms": elapsed_ms,
        "error": error,
        "parsed_dimension_n": len(call.parsed.dimensions) if call.parsed is not None else 0,
        "unknown_or_not_invoked_n": (
            sum(
                1
                for item in call.parsed.dimensions
                if item.state == "unknown" or item.invocation is D4qWrapper.NOT_INVOKED
            )
            if call.parsed is not None
            else 0
        ),
    }


def _ollama_json_get(url: str, timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        decoded = json.loads(response.read().decode("utf-8"))
    if not isinstance(decoded, dict):
        raise TypeError(f"{url} returned {type(decoded).__name__}, expected a JSON object")
    return decoded


def _ollama_json_post(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        decoded = json.loads(response.read().decode("utf-8"))
    if not isinstance(decoded, dict):
        raise TypeError(f"{url} returned {type(decoded).__name__}, expected a JSON object")
    return decoded


def load_provider(
    candidate: ModelCandidate, *, live: bool = False, mock_script: dict[str, dict[str, Any]] | None = None
) -> SemanticProvider:
    if candidate.provider is ProviderKind.MOCK:
        return MockProvider(script=mock_script)
    if candidate.provider is ProviderKind.OLLAMA:
        return OllamaProvider(candidate, live=live)
    if candidate.provider is ProviderKind.OPENAI:
        return OpenAIProvider(candidate, live=live)
    raise UnavailableAdapterError(
        candidate.provider.value,
        "provider load",
        "Supported providers are mock, ollama, and openai.",
    )
