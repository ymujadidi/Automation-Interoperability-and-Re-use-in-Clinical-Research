"""Reference-model load failures.

The hierarchy keeps three failure kinds apart, because they mean different things to a
caller and must not be handled interchangeably:

* :class:`WorkbookStructureError` — the file could not be *parsed* as the expected
  workbook. A sheet or a required column is absent, or no header row could be located.
  The workbook is malformed as an artefact.
* :class:`WorkbookValidationError` — the workbook parsed, but its *content* is
  inconsistent: a dangling value-set reference, a duplicate identifier, a reserved value
  used where it is forbidden.
* :class:`FrameworkCompatibilityError` — the workbook is well formed and internally
  consistent, but describes a framework this code does not implement. A new or renamed
  dimension is the canonical case.

:class:`PolicyReferenceError` is separate again: the workbook is fine and the *policy*
configuration names something the workbook does not contain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ovg_crf_mapper.reference_model.models import ValidationReport

__all__ = [
    "FrameworkCompatibilityError",
    "PolicyReferenceError",
    "ReferenceModelLoadError",
    "WorkbookStructureError",
    "WorkbookValidationError",
]


class ReferenceModelLoadError(Exception):
    """Base class for any failure to load a usable reference model."""


class WorkbookStructureError(ReferenceModelLoadError):
    """The workbook could not be parsed into the expected tables.

    Structural corruption is a hard failure: there is no conservative degradation from a
    missing sheet or column, because every downstream stage depends on the content.
    """


class WorkbookValidationError(ReferenceModelLoadError):
    """The workbook parsed but its content is internally inconsistent."""

    def __init__(self, message: str, report: ValidationReport | None = None) -> None:
        super().__init__(message)
        self.report = report


class FrameworkCompatibilityError(ReferenceModelLoadError):
    """The workbook describes a framework this code does not implement.

    Raised when the workbook's dimension identifiers differ from the code-supported set.
    Loading must not continue: silently accepting a new dimension would mean every
    correspondence decision was derived over a framework the evaluator does not understand.
    """

    def __init__(
        self,
        message: str,
        *,
        added: frozenset[str] = frozenset(),
        removed: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(message)
        self.added = added
        self.removed = removed


class PolicyReferenceError(ReferenceModelLoadError):
    """Configured policy names a value the loaded workbook does not contain.

    Fails closed. A policy that silently references a value the workbook does not define
    is a rule that has quietly stopped being enforced (DL-013).
    """
