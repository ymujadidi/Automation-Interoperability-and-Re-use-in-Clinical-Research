"""Mauro Data Mapper: the interface, an HTTP implementation, and test doubles.

**No Mauro credentials are available to this project.** The HTTP client is therefore written
against the documented API shape and has never been executed against a live server. It is
marked as such, its tests use a stub transport, and nothing anywhere claims it is verified.
Writing it anyway is worth doing: the interface it implements is what the pipeline depends on,
and an interface with no concrete implementation tends to be an interface that cannot be
implemented.

The pipeline depends on :class:`MauroClient`, never on the HTTP details. Swapping Mauro for
another governed repository means writing one class.

Secrets come from the environment. Nothing here reads a credential from a file in the
repository, and nothing logs one.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from ovg_crf_mapper.contracts.governance import GovernedAssertion

__all__ = [
    "CLIENT_VERSION",
    "InMemoryMauroClient",
    "MauroClient",
    "MauroConfig",
    "MauroError",
    "MauroNotConfiguredError",
    "RestMauroClient",
    "UnavailableMauroClient",
]

#: Bumped when the request shapes change.
CLIENT_VERSION = "mauro-client-1.0.0"

#: Environment variables the configuration reads. Named here so an offline deployment can see
#: exactly what it would need to set, and so nothing reads a credential from anywhere else.
ENV_BASE_URL = "OVG_MAURO_BASE_URL"
ENV_API_KEY = "OVG_MAURO_API_KEY"
ENV_FOLDER = "OVG_MAURO_FOLDER_ID"


class MauroError(RuntimeError):
    """A Mauro operation failed."""


class MauroNotConfiguredError(MauroError):
    """No Mauro endpoint or credential is configured.

    Raised rather than defaulting to a local stub: silently writing governed assertions
    somewhere other than the governed repository would be worse than failing.
    """


class MauroConfig(BaseModel):
    """Where Mauro is and how to authenticate. Never committed, never logged."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    base_url: str | None = None
    api_key: SecretStr | None = None
    folder_id: str | None = Field(
        default=None, description="Mauro folder the pipeline's models are written into."
    )
    timeout_seconds: float = Field(default=30.0, gt=0.0)
    verify_only: bool = Field(
        default=False,
        description="Validate and serialise without sending. Useful with no credentials.",
    )

    @classmethod
    def from_environment(cls) -> MauroConfig:
        """Read configuration from the environment, or return an unconfigured instance."""
        key = os.environ.get(ENV_API_KEY)
        return cls(
            base_url=os.environ.get(ENV_BASE_URL),
            api_key=SecretStr(key) if key else None,
            folder_id=os.environ.get(ENV_FOLDER),
        )

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key)

    def require(self) -> tuple[str, str]:
        """The base URL and key, or a clear failure naming what is missing."""
        if not self.base_url or not self.api_key:
            missing = [
                name
                for name, value in ((ENV_BASE_URL, self.base_url), (ENV_API_KEY, self.api_key))
                if not value
            ]
            raise MauroNotConfiguredError(
                f"Mauro is not configured: {', '.join(missing)} not set. Set them in the "
                "environment; they are never read from the repository."
            )
        return self.base_url.rstrip("/"), self.api_key.get_secret_value()

    def __repr__(self) -> str:
        """Never renders the key, even in a traceback."""
        return f"MauroConfig(base_url={self.base_url!r}, configured={self.configured})"


@runtime_checkable
class MauroClient(Protocol):
    """What the pipeline needs from a governed repository.

    Deliberately small. Everything the pipeline does with Mauro is: put approved assertions
    there, get them back, and find out whether it is reachable.
    """

    def available(self) -> bool:
        """Whether the repository can be reached and authenticated."""
        ...

    def publish(self, assertions: Sequence[GovernedAssertion]) -> tuple[str, ...]:
        """Publish assertions, returning the repository's identifier for each."""
        ...

    def fetch(self, assertion_id: str) -> GovernedAssertion | None:
        """One assertion by its pipeline identifier."""
        ...

    def fetch_all(self) -> tuple[GovernedAssertion, ...]:
        """Every assertion the repository holds for this pipeline."""
        ...


class UnavailableMauroClient:
    """The client used when Mauro is not configured.

    Every operation fails with the reason, rather than succeeding locally and letting a caller
    believe governed assertions reached the governed repository.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def available(self) -> bool:
        return False

    def publish(self, assertions: Sequence[GovernedAssertion]) -> tuple[str, ...]:
        raise MauroNotConfiguredError(self.reason)

    def fetch(self, assertion_id: str) -> GovernedAssertion | None:
        raise MauroNotConfiguredError(self.reason)

    def fetch_all(self) -> tuple[GovernedAssertion, ...]:
        raise MauroNotConfiguredError(self.reason)


class InMemoryMauroClient:
    """A test double. Holds assertions in a dict and records every call.

    Named for what it is. It is not a Mauro server, it is not a fallback, and production code
    never constructs one: `client_from_config` returns :class:`UnavailableMauroClient` when
    nothing is configured.
    """

    def __init__(self, *, reachable: bool = True) -> None:
        self.reachable = reachable
        self.stored: dict[str, GovernedAssertion] = {}
        self.calls: list[tuple[str, int]] = []

    def available(self) -> bool:
        self.calls.append(("available", 0))
        return self.reachable

    def publish(self, assertions: Sequence[GovernedAssertion]) -> tuple[str, ...]:
        self.calls.append(("publish", len(assertions)))
        if not self.reachable:
            raise MauroError("the stub was configured as unreachable")
        for assertion in assertions:
            self.stored[assertion.assertion_id] = assertion
        return tuple(assertion.assertion_id for assertion in assertions)

    def fetch(self, assertion_id: str) -> GovernedAssertion | None:
        self.calls.append(("fetch", 1))
        return self.stored.get(assertion_id)

    def fetch_all(self) -> tuple[GovernedAssertion, ...]:
        self.calls.append(("fetch_all", len(self.stored)))
        return tuple(self.stored[key] for key in sorted(self.stored))


class RestMauroClient:
    """Mauro over its REST API.

    **Never executed against a live Mauro instance.** No credentials exist for this project,
    so this class is written from the documented API shape and exercised only against a stub
    transport. Treat every request shape here as unverified until someone runs it.

    Built on :mod:`urllib` rather than a third-party HTTP library, so an offline deployment
    needs no additional dependency.
    """

    #: Set true only by someone who has actually run this against a Mauro server.
    verified_against_a_live_server = False

    def __init__(self, config: MauroConfig, *, opener: Any = None) -> None:
        self.config = config
        # Injected in tests. Production leaves it None and uses urllib's default.
        self._opener = opener

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        base, key = self.config.require()
        request = urllib.request.Request(
            url=f"{base}/{path.lstrip('/')}",
            method=method,
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers={
                "apiKey": key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        if request.type not in {"http", "https"}:
            raise MauroError(f"refusing a non-HTTP Mauro URL: {request.full_url!r}")

        opener = self._opener or urllib.request.urlopen
        try:
            with opener(request, timeout=self.config.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            # The URL is included; the key never is, and it is only ever a header.
            raise MauroError(f"{method} {path} failed: HTTP {error.code}") from error
        except urllib.error.URLError as error:
            raise MauroError(f"{method} {path} failed: {error.reason}") from error
        return json.loads(body) if body else None

    def available(self) -> bool:
        try:
            self._request("GET", "/api/session/isAuthenticated")
        except MauroError:
            return False
        return True

    def publish(self, assertions: Sequence[GovernedAssertion]) -> tuple[str, ...]:
        from ovg_crf_mapper.persistence.mauro_mapping import assertion_to_mauro

        if self.config.verify_only:
            # Serialise and validate without sending. The only way to exercise the mapping
            # end to end without credentials, and it never pretends a publish happened.
            for assertion in assertions:
                assertion_to_mauro(assertion)
            return ()

        published: list[str] = []
        for assertion in assertions:
            self._request(
                "POST",
                f"/api/folders/{self.config.folder_id}/assertions",
                assertion_to_mauro(assertion),
            )
            published.append(assertion.assertion_id)
        return tuple(published)

    def fetch(self, assertion_id: str) -> GovernedAssertion | None:
        from ovg_crf_mapper.persistence.mauro_mapping import mauro_to_assertion

        payload = self._request("GET", f"/api/assertions/{assertion_id}")
        return mauro_to_assertion(payload) if payload else None

    def fetch_all(self) -> tuple[GovernedAssertion, ...]:
        from ovg_crf_mapper.persistence.mauro_mapping import mauro_to_assertion

        payload = self._request("GET", f"/api/folders/{self.config.folder_id}/assertions")
        items = payload.get("items", []) if isinstance(payload, dict) else (payload or [])
        return tuple(mauro_to_assertion(item) for item in items)


def client_from_config(config: MauroConfig | None = None) -> MauroClient:
    """The client for the current configuration.

    Returns :class:`UnavailableMauroClient` when nothing is configured, so a caller that
    forgets to check gets a clear failure rather than a silent local write.
    """
    active = config or MauroConfig.from_environment()
    if not active.configured and not active.verify_only:
        return UnavailableMauroClient(
            f"Mauro is not configured; set {ENV_BASE_URL} and {ENV_API_KEY}."
        )
    return RestMauroClient(active)


class _ConfigSelfCheck(BaseModel):
    """Guards against a credential reaching a serialised record."""

    model_config = ConfigDict(frozen=True)

    config: MauroConfig

    @model_validator(mode="after")
    def _the_key_is_never_plain(self) -> _ConfigSelfCheck:
        if self.config.api_key is not None and not isinstance(self.config.api_key, SecretStr):
            raise ValueError("the Mauro API key must be a SecretStr so it cannot be dumped.")
        return self
