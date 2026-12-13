"""What a candidate provider must declare before it may be benchmarked.

**Nothing is discovered.** A candidate exists because someone wrote it into a configuration
file, naming the model and the endpoint. This module reads that file and nothing else: it does
not enumerate a server's models, does not download, and does not fall back to a different model
when the named one is absent. A configured model that cannot be loaded is reported
**unavailable**, and the benchmark records it as a candidate that could not run.

The declaration is deliberately verbose. Two answers produced under different quantisations, or
different context lengths, or different sampling parameters, are two different answers, and a
benchmark that could not say which produced what would not be a benchmark.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.provenance.hashing import hash_mapping

__all__ = [
    "PROVIDER_CONFIG_VERSION",
    "CandidateProvider",
    "CandidateSet",
    "load_candidates",
]

#: Bumped when the declaration's shape changes.
PROVIDER_CONFIG_VERSION = "judgement-provider-config-1.0.0"


class CandidateProvider(Contract):
    """One explicitly configured candidate. Never inferred from what a machine happens to have."""

    #: Which adapter serves it. Resolved through the registry; an unknown type is an error,
    #: never a fallback.
    provider_type: str = Field(min_length=1)
    #: A short name for this candidate in reports. The operator's own label.
    name: str = Field(min_length=1)
    #: The model as the serving runtime names it.
    model_identifier: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    local: bool = True
    #: Filled in by the adapter from the runtime where it can be read, so the record says what
    #: actually ran rather than what was asked for.
    model_digest: str | None = None
    model_version: str | None = None
    quantisation: str | None = None
    parameter_size: str | None = None
    context_length: int | None = Field(default=None, gt=0)

    temperature: float = Field(default=0.0, ge=0.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    #: Left unset on purpose for a stability benchmark. Fixing a seed would make three calls
    #: identical by construction and turn the agreement figure into an artefact of the
    #: configuration rather than a measurement of the provider.
    seed: int | None = None
    #: Anything else the runtime was given, recorded verbatim.
    options: dict[str, str] = Field(default_factory=dict)
    #: Whether the runtime is asked to suppress a reasoning channel, where it has one.
    disable_thinking: bool = True
    request_timeout_seconds: float = Field(default=600.0, gt=0)

    @model_validator(mode="after")
    def _remote_must_be_declared(self) -> CandidateProvider:
        """A remote endpoint declared as local would send study metadata off the deployment.

        Cheap to check and expensive to get wrong, so it is checked rather than trusted.
        """
        host = self.endpoint.split("//")[-1].split("/")[0].split(":")[0].casefold()
        looks_local = host in {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"}
        if self.local and not looks_local:
            raise ValueError(
                f"candidate {self.name!r} is declared local but its endpoint host {host!r} is "
                "not a loopback address. Declare `local: false` deliberately if study metadata "
                "is to leave this deployment."
            )
        return self

    def digest(self) -> str:
        return hash_mapping(self.model_dump(mode="json"))


class CandidateSet(Contract):
    """Every candidate the operator configured, in the order they were written."""

    config_version: str = PROVIDER_CONFIG_VERSION
    #: Names the material a benchmark of this set was run against, so a selection record can
    #: say what it was selected on.
    benchmark_dataset_id: str = Field(min_length=1)
    candidates: tuple[CandidateProvider, ...] = ()

    @model_validator(mode="after")
    def _names_are_unique(self) -> CandidateSet:
        names = [candidate.name for candidate in self.candidates]
        if len(set(names)) != len(names):
            raise ValueError(
                "candidate names must be unique: a report keyed on them cannot "
                "distinguish two candidates that share one."
            )
        return self


def load_candidates(path: str | Path) -> CandidateSet:
    """Read the configured candidates. Absent file is an error, not an empty set.

    An empty candidate list is a legitimate configuration — it says "benchmark nothing" — but a
    *missing* file is a mistake, and silently benchmarking nothing because a path was wrong is
    the kind of quiet failure that gets reported as a result.
    """
    location = Path(path)
    if not location.exists():
        raise FileNotFoundError(
            f"no candidate provider configuration at {location}. Candidates are declared, never "
            "discovered: write the file, or pass the path of one that exists."
        )
    raw: Any = yaml.safe_load(location.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise TypeError(f"{location} must contain a YAML mapping at the top level.")
    return CandidateSet.model_validate(raw)
