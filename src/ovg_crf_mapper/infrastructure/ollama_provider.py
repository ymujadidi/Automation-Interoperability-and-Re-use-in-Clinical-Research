"""An adapter for a locally served Ollama runtime.

Infrastructure, not science. It knows an HTTP route and a request shape; it knows nothing about
dimensions, evidence or correspondence, and it decides nothing. Its contract is narrow:

* take one :class:`JudgementRequest`, send it, return the runtime's **raw** text;
* record what actually ran — digest, quantisation, context length, sampling parameters — by
  asking the runtime rather than by trusting the configuration;
* report itself **unavailable** when the configured model cannot be reached or is not present,
  and never substitute a different one.

**It does not repair output.** Validation, the vocabulary check and every prohibition live in
:func:`~ovg_crf_mapper.semantic_comparison.judgement.validate_response`. If the runtime returns
a reasoning preamble, a wrapper object or malformed JSON, that is returned as-is and counted as
an invalid response — which is a property of the candidate worth measuring, not a defect to
paper over.

**The response schema is passed to the runtime**, generated from the pipeline's own
:class:`JudgementResponse` contract so there is exactly one definition of the shape. Whether a
runtime honours it is, again, a property of the candidate.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from ovg_crf_mapper.contracts.enums import DimensionId
from ovg_crf_mapper.infrastructure.provider_config import CandidateProvider
from ovg_crf_mapper.semantic_comparison.judgement import (
    ASSISTED_DIMENSIONS,
    JudgementRequest,
    JudgementResponse,
    ProviderIdentity,
)

__all__ = ["OLLAMA_ADAPTER_VERSION", "OllamaProvider", "response_json_schema"]

#: Bumped when the request shape or the metadata read changes. Recorded in the freeze record:
#: a benchmark result belongs to the adapter that produced it as much as to the model.
OLLAMA_ADAPTER_VERSION = "ollama-adapter-1.0.0"

_CHAT = "/api/chat"
_SHOW = "/api/show"


def response_json_schema() -> dict[str, Any]:
    """The response shape, generated from the pipeline's own contract.

    ``dimension`` is removed: the pipeline supplies it when validating, and ``Contract`` forbids
    extra fields, so a payload carrying one would be rejected. Generating the schema rather than
    writing a second copy means the runtime is asked for exactly the shape the validator will
    accept.
    """
    schema = JudgementResponse.model_json_schema()
    schema.pop("$defs", None)
    properties = {
        name: {"type": "string"}
        if name != "missing_information"
        else {
            "type": "array",
            "items": {"type": "string"},
        }
        for name in (
            "state",
            "concise_reason",
            "model_identifier",
            "prompt_version",
            "schema_version",
            "referenced_standard_id",
            "missing_information",
        )
    }
    evidence = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "side": {"type": "string"},
                "attribute": {"type": "string"},
                "quote": {"type": "string"},
            },
            "required": ["side", "attribute"],
        },
    }
    properties["source_evidence"] = evidence
    properties["reference_evidence"] = evidence
    return {
        "type": "object",
        "properties": properties,
        "required": [
            "state",
            "concise_reason",
            "source_evidence",
            "reference_evidence",
            "model_identifier",
            "prompt_version",
            "schema_version",
            "referenced_standard_id",
        ],
    }


class OllamaProvider:
    """One configured Ollama model, reachable or not."""

    def __init__(self, config: CandidateProvider, *, transport: Any = None) -> None:
        self.config = config
        #: Injectable so the contract tests can drive the adapter without a running runtime.
        self._transport = transport or _urllib_transport
        self._unavailable: str | None = None
        self._identity: ProviderIdentity | None = None
        self._probe()

    # ------------------------------------------------------------------ availability

    def _probe(self) -> None:
        """Ask the runtime what it is actually running, or record why we could not.

        Read from the runtime rather than taken from the configuration, because the
        configuration says what was asked for and the digest says what answered.
        """
        try:
            shown = self._transport(
                f"{self.config.endpoint.rstrip('/')}{_SHOW}",
                {"model": self.config.model_identifier},
                self.config.request_timeout_seconds,
            )
        except Exception as error:
            self._unavailable = (
                f"the configured model {self.config.model_identifier!r} could not be reached at "
                f"{self.config.endpoint}: {type(error).__name__}: {error}. No substitute will "
                "be used."
            )
            return

        details = shown.get("details") or {}
        info = shown.get("model_info") or {}
        context = next(
            (int(value) for key, value in info.items() if key.endswith("context_length")), None
        )
        self._identity = ProviderIdentity(
            provider=f"ollama:{self.config.name}",
            model_identifier=self.config.model_identifier,
            model_version=(
                self.config.model_version
                or shown.get("digest")
                or details.get("parameter_size")
                or "unreported"
            ),
            temperature=self.config.temperature,
            top_p=self.config.top_p,
            max_output_tokens=self.config.max_output_tokens,
            seed=self.config.seed,
            sampling_parameters={
                "adapter": OLLAMA_ADAPTER_VERSION,
                "quantisation": str(details.get("quantization_level") or "unreported"),
                "parameter_size": str(details.get("parameter_size") or "unreported"),
                "context_length": str(self.config.context_length or context or "unreported"),
                "family": str(details.get("family") or "unreported"),
                "disable_thinking": str(self.config.disable_thinking),
                **self.config.options,
            },
            # Temperature 0 is requested. Whether the runtime is actually deterministic is
            # what the repetition measurement is for, so this does not claim it is.
            deterministic_claimed=False,
            local_only=self.config.local,
        )

    @property
    def available(self) -> bool:
        return self._unavailable is None

    @property
    def unavailable_reason(self) -> str | None:
        return self._unavailable

    @property
    def identity(self) -> ProviderIdentity:
        if self._identity is None:
            return ProviderIdentity(
                provider=f"ollama:{self.config.name}",
                model_identifier=self.config.model_identifier,
                model_version="unavailable",
                deterministic_claimed=False,
                local_only=self.config.local,
            )
        return self._identity

    def supports(self, dimension: DimensionId) -> bool:
        """Every dimension the pipeline is willing to ask about.

        Which of them assistance is *enabled* for is a routing decision the pipeline makes;
        an adapter has no business narrowing it.
        """
        return dimension in ASSISTED_DIMENSIONS

    # ------------------------------------------------------------------ the call

    def judge(self, request: JudgementRequest) -> str:
        """Send one request and return the runtime's raw text, whatever it is."""
        if self._unavailable is not None:
            raise RuntimeError(self._unavailable)

        options: dict[str, Any] = {"temperature": self.config.temperature}
        if self.config.top_p is not None:
            options["top_p"] = self.config.top_p
        if self.config.max_output_tokens is not None:
            options["num_predict"] = self.config.max_output_tokens
        if self.config.seed is not None:
            options["seed"] = self.config.seed
        if self.config.context_length is not None:
            options["num_ctx"] = self.config.context_length

        body: dict[str, Any] = {
            "model": self.config.model_identifier,
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"{request.prompt()}\n\nAnswer with a single JSON object matching the "
                        f"response_schema. Set model_identifier to "
                        f"{self.config.model_identifier!r}, prompt_version to "
                        f"{request.prompt_version!r}, schema_version to "
                        f"{request.schema_version!r} and referenced_standard_id to "
                        f"{request.standard_id!r}."
                    ),
                }
            ],
            "stream": False,
            "format": response_json_schema(),
            "options": options,
        }
        if self.config.disable_thinking:
            body["think"] = False

        payload = self._transport(
            f"{self.config.endpoint.rstrip('/')}{_CHAT}", body, self.config.request_timeout_seconds
        )
        message = payload.get("message") or {}
        content = message.get("content")
        # Returned exactly as received. A runtime that wrapped its answer, prefixed a reasoning
        # channel or emitted nothing produces an invalid response, which is a fact about the
        # candidate and is counted as one.
        return content if isinstance(content, str) else json.dumps(payload)


def _urllib_transport(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    """POST JSON and read JSON back, on the standard library alone.

    No HTTP dependency is added for this: the adapter makes one kind of request to one kind of
    endpoint, and a dependency that exists to save six lines is a dependency to maintain.
    """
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
