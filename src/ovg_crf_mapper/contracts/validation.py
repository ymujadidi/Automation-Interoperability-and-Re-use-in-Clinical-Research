"""Runtime validation of workbook-owned vocabularies.

Stage 1 defines the *interface* only. Stage 2 implements it over the reference workbook.
No vocabulary values are loaded, cached, or defaulted here: the point of this module is
that the contracts cannot invent permitted values.

Production processing fails closed. If a contract carries a workbook-owned value and no
validated reference model is bound, construction raises
:class:`ReferenceModelNotLoadedError` rather than accepting the value unchecked. Tests may
bind an explicit fake through :func:`use_reference_model`.

See design decision DL-011.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.enums import DimensionId, VocabularyAxis

__all__ = [
    "InvalidVocabularyValueError",
    "ReferenceModelIdentity",
    "ReferenceModelNotLoadedError",
    "ReferenceModelValidator",
    "VocabularyBinding",
    "active_reference_model",
    "require_reference_model",
    "use_reference_model",
    "validate_vocabulary_value",
]


class ReferenceModelError(Exception):
    """Base class for reference-model validation failures."""


class ReferenceModelNotLoadedError(ReferenceModelError):
    """Raised when a workbook-owned value is validated with no reference model bound.

    This is a hard failure by design. Degrading to "accept anything" would let an
    unvalidated vocabulary value reach a persisted assertion, which no later stage could
    detect.
    """


class ReferenceModelMismatchError(ReferenceModelError):
    """A persisted record was validated by a different workbook from the one now loaded.

    Added at Stage 2 for requirement 13. Re-validating a record's values against the loaded
    model is necessary but not sufficient: without this check the record would keep its
    stored binding, claiming the authority of a workbook that did not authorise this load.

    Deliberate re-binding is possible through :func:`allow_reference_model_rebinding`, which
    makes a migration an explicit act rather than a silent one.
    """

    def __init__(self, stored: VocabularyBinding, active: ReferenceModelIdentity) -> None:
        self.stored = stored
        self.active = active
        super().__init__(
            f"record was validated by reference model {stored.reference_model_version} "
            f"(checksum {stored.reference_model_checksum[:12]}) but the loaded model is "
            f"{active.version} (checksum {active.checksum[:12]}). A record must not silently "
            "inherit validation from a different workbook. Re-bind deliberately with "
            "allow_reference_model_rebinding() if this is an intended migration."
        )


class InvalidVocabularyValueError(ReferenceModelError):
    """Raised when a value is not permitted by the loaded reference model."""

    def __init__(
        self,
        axis: VocabularyAxis,
        value: str,
        identity: ReferenceModelIdentity,
        *,
        dimension: DimensionId | None = None,
        permitted: frozenset[str] | None = None,
        context: str | None = None,
    ) -> None:
        self.axis = axis
        self.value = value
        self.identity = identity
        self.dimension = dimension
        self.permitted = permitted
        self.context = context

        where = f"{axis.value}" if dimension is None else f"{axis.value}[{dimension.value}]"
        detail = ""
        if permitted is not None:
            shown = ", ".join(sorted(permitted)[:12])
            if len(permitted) > 12:
                shown += ", ..."
            detail = f" Permitted: {{{shown}}}."
        prefix = f"{context}: " if context else ""
        super().__init__(
            f"{prefix}{value!r} is not a permitted {where} value in reference model "
            f"{identity.version} (checksum {identity.checksum[:12]}).{detail}"
        )


class ReferenceModelIdentity(BaseModel):
    """Identity of the reference model that answered a validation request.

    Retained alongside every validation result so an assertion can be traced to the exact
    workbook that authorised its vocabulary. See DL-011.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = Field(min_length=1)
    checksum: str = Field(min_length=1)
    frozen: bool = Field(
        description=(
            "Whether this is a dated freeze. 1.7-RC1 is a final content candidate with a "
            "human freeze pending and must load as False. See DL-009."
        )
    )
    loaded_at: datetime
    source_path: str | None = None


class VocabularyBinding(BaseModel):
    """Records which reference model validated a contract's workbook-owned values.

    Embedded in every contract that carries such values, so the binding travels with the
    data rather than living only in a run manifest.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    reference_model_version: str = Field(min_length=1)
    reference_model_checksum: str = Field(min_length=1)
    reference_model_frozen: bool

    @classmethod
    def from_identity(cls, identity: ReferenceModelIdentity) -> VocabularyBinding:
        return cls(
            reference_model_version=identity.version,
            reference_model_checksum=identity.checksum,
            reference_model_frozen=identity.frozen,
        )


@runtime_checkable
class ReferenceModelValidator(Protocol):
    """Answers "is this value permitted by the reference model?".

    Stage 2 implements this over the workbook loader. Implementations must be read-only
    and must not modify the workbook.
    """

    @property
    def identity(self) -> ReferenceModelIdentity:
        """Version, checksum, and freeze state of the loaded model."""
        ...

    def permitted_values(
        self,
        axis: VocabularyAxis,
        *,
        dimension: DimensionId | None = None,
    ) -> frozenset[str]:
        """Return every value the loaded model permits for ``axis``.

        ``dimension`` is required for :attr:`VocabularyAxis.DIMENSION_STATE`, whose
        permitted states differ per dimension: D1 admits ``overlapping`` while D2 does not.
        """
        ...

    def dimension_ids(self) -> frozenset[str]:
        """Dimension identifiers present in the loaded model.

        Lets a caller detect drift between the workbook and
        :class:`~ovg_crf_mapper.contracts.enums.DimensionId`.
        """
        ...


# --------------------------------------------------------------------------------------
# Binding
# --------------------------------------------------------------------------------------

_state = threading.local()


def active_reference_model() -> ReferenceModelValidator | None:
    """Return the bound validator, or ``None`` when nothing is bound."""
    return getattr(_state, "validator", None)


def require_reference_model() -> ReferenceModelValidator:
    """Return the bound validator, or raise if there is none.

    Fails closed: production processing must not proceed without a validated model.
    """
    validator = active_reference_model()
    if validator is None:
        raise ReferenceModelNotLoadedError(
            "No reference model is bound, so workbook-owned vocabulary cannot be "
            "validated. Load and bind a validated reference model with "
            "use_reference_model() before constructing contracts that carry role, "
            "domain, intent, dimension states, value-set ids, semantic-link types, "
            "item/link statuses, or transformation outcomes and rule ids."
        )
    return validator


@contextmanager
def use_reference_model(validator: ReferenceModelValidator) -> Iterator[ReferenceModelValidator]:
    """Bind ``validator`` for the duration of the block.

    Binding is thread-local, so concurrent batch workers cannot leak one study's
    reference model into another's validation.
    """
    previous = active_reference_model()
    _state.validator = validator
    try:
        yield validator
    finally:
        if previous is None:
            del _state.validator
        else:
            _state.validator = previous


# --------------------------------------------------------------------------------------
# Validation entry point
# --------------------------------------------------------------------------------------


def validate_vocabulary_value(
    axis: VocabularyAxis,
    value: str,
    *,
    dimension: DimensionId | None = None,
) -> tuple[str, VocabularyBinding]:
    """Validate one workbook-owned value against the bound reference model.

    Returns the value together with the binding that authorised it, so callers can retain
    the workbook version and checksum with the result.

    Raises:
        ReferenceModelNotLoadedError: no reference model is bound.
        InvalidVocabularyValueError: the value is not permitted by the loaded model.
    """
    validator = require_reference_model()
    permitted = validator.permitted_values(axis, dimension=dimension)
    if value not in permitted:
        raise InvalidVocabularyValueError(
            axis,
            value,
            validator.identity,
            dimension=dimension,
            permitted=permitted,
        )
    return value, VocabularyBinding.from_identity(validator.identity)


def current_binding() -> VocabularyBinding:
    """Binding for the currently loaded model. Raises if nothing is bound."""
    return VocabularyBinding.from_identity(require_reference_model().identity)


@contextmanager
def allow_reference_model_rebinding() -> Iterator[None]:
    """Permit records bound to another workbook to be re-validated under the loaded one.

    Use only for a deliberate migration. Outside this block, a stored binding whose checksum
    differs from the loaded model raises :class:`ReferenceModelMismatchError`.
    """
    previous = getattr(_state, "allow_rebinding", False)
    _state.allow_rebinding = True
    try:
        yield
    finally:
        _state.allow_rebinding = previous


def rebinding_allowed() -> bool:
    return bool(getattr(_state, "allow_rebinding", False))


def check_binding_matches_active_model(stored: VocabularyBinding) -> None:
    """Reject a record carrying a binding from a different workbook.

    Checksum is the comparison, not version: two workbooks may share a version string while
    differing in content, and the checksum is what makes a record reproducible.
    """
    if rebinding_allowed():
        return
    active = require_reference_model().identity
    if stored.reference_model_checksum != active.checksum:
        raise ReferenceModelMismatchError(stored, active)
