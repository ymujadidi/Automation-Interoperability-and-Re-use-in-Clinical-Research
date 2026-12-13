"""Explicit failures. Missing scientific artefacts are never papered over."""

from __future__ import annotations


class ExperimentError(Exception):
    """Base error for the supplementary experiment."""


class UnavailableAdapterError(ExperimentError):
    """A required project artefact or adapter is not available.

    Distinct from the deliberately simulated mock provider, which is available and
    returns synthetic assessments without network access.
    """

    def __init__(self, artefact: str, operation: str, resolution: str) -> None:
        self.artefact = artefact
        self.operation = operation
        self.resolution = resolution
        super().__init__(
            f"{artefact} is unavailable; {operation} cannot proceed. {resolution}"
        )


class AuthorisationError(ExperimentError):
    """Live execution was requested without a valid freeze, flag, or approval."""


class BudgetError(ExperimentError):
    """A hosted request would exceed the approved budget or request limit."""


class FreezeError(ExperimentError):
    """The run is not in a state that permits the requested transition."""


class InstrumentOutputError(ExperimentError):
    """The model output violated the instrument (for example D4q invocation)."""


class PredicateBlockedError(UnavailableAdapterError):
    """Correspondence predicates or D4q definitions were not recovered."""
