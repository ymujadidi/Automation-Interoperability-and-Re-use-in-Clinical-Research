"""Resolving a declared provider type to its adapter.

A table, not a search. An unknown type raises: falling back to some other adapter would be the
silent substitution the stage forbids, and a benchmark whose candidates were quietly swapped is
worse than one that refused to start.
"""

from __future__ import annotations

from collections.abc import Callable

from ovg_crf_mapper.infrastructure.ollama_provider import OllamaProvider
from ovg_crf_mapper.infrastructure.provider_config import CandidateProvider
from ovg_crf_mapper.semantic_comparison.judgement import SemanticJudgementProvider

__all__ = ["ADAPTERS", "UnknownProviderTypeError", "build_provider"]


class UnknownProviderTypeError(ValueError):
    """A configuration named a provider type no adapter serves."""


#: Declared type -> adapter. Adding a runtime means adding a line here and an adapter module;
#: it never means the code guessing which runtime a configuration meant.
ADAPTERS: dict[str, Callable[[CandidateProvider], SemanticJudgementProvider]] = {
    "ollama": OllamaProvider,
}


def build_provider(config: CandidateProvider) -> SemanticJudgementProvider:
    """The adapter for one configured candidate.

    An adapter that cannot reach its model returns an **unavailable** provider rather than
    raising: an unreachable candidate is a benchmark result, and the run should report it
    alongside the others rather than stopping.
    """
    adapter = ADAPTERS.get(config.provider_type.strip().casefold())
    if adapter is None:
        raise UnknownProviderTypeError(
            f"candidate {config.name!r} declares provider type "
            f"{config.provider_type!r}, which no adapter serves. Known types: "
            f"{', '.join(sorted(ADAPTERS))}. Nothing will be substituted."
        )
    return adapter(config)
