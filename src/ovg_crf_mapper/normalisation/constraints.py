"""Numeric and structural constraints, as stated by the source.

A constraint here is a *platform validation rule* read into a common shape. Whether a
platform validation bound is also a semantic value constraint is a Chapter 3 question, so
each constraint records where it came from and nothing promotes a validation rule into a
semantic claim (DL-023).

Bounds are parsed only when they are unambiguously numeric or ISO dates. A bound written as
prose is retained verbatim and marked unparsed.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["ConstraintOrigin", "ConstraintSet", "NumericRange", "normalise_constraints"]

_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_DATE = re.compile(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$")


class ConstraintOrigin(StrEnum):
    """Where a constraint came from.

    Load-bearing: a platform validation rule and a stated semantic constraint are different
    kinds of evidence, and a later comparison must be able to tell them apart.
    """

    PLATFORM_VALIDATION = "platform_validation"
    RESPONSE_DOMAIN = "response_domain"
    REQUIREDNESS = "requiredness"
    DYNAMIC = "dynamic"
    UNPARSED = "unparsed"


#: Bounds REDCap evaluates at data-entry time rather than stating as a constant.
_DYNAMIC_KEYWORDS = frozenset({"today", "now"})


def _is_dynamic(text: str | None) -> bool:
    """Whether a bound is evaluated at entry time rather than fixed.

    ``today`` and a field reference such as ``[sc_date]`` are perfectly well-formed bounds;
    they are simply not constants. Calling them unparsed would misreport a readable source as
    an unreadable one.
    """
    if text is None:
        return False
    stripped = text.strip()
    return stripped.casefold() in _DYNAMIC_KEYWORDS or (
        stripped.startswith("[") and stripped.endswith("]")
    )


class NumericRange(BaseModel):
    """A numeric bound pair, where both bounds could be read as numbers."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    minimum: float | None = None
    maximum: float | None = None
    minimum_raw: str | None = None
    maximum_raw: str | None = None

    @property
    def is_bounded(self) -> bool:
        return self.minimum is not None or self.maximum is not None

    def contains(self, value: float) -> bool:
        if self.minimum is not None and value < self.minimum:
            return False
        return not (self.maximum is not None and value > self.maximum)

    def is_within(self, other: NumericRange) -> bool | None:
        """Whether this range is entirely inside ``other``.

        ``None`` where either side is unbounded in a direction that makes the comparison
        undecidable, rather than a ``False`` that would assert a difference not shown.
        """
        if not self.is_bounded or not other.is_bounded:
            return None
        if other.minimum is not None:
            if self.minimum is None:
                return None
            if self.minimum < other.minimum:
                return False
        if other.maximum is not None:
            if self.maximum is None:
                return None
            if self.maximum > other.maximum:
                return False
        return True


class ConstraintSet(BaseModel):
    """Every constraint read from one occurrence, with its origin."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    numeric_range: NumericRange | None = None
    date_range_raw: tuple[str | None, str | None] | None = None
    required: bool | None = None
    max_length: int | None = None
    decimal_places: int | None = None
    origins: tuple[ConstraintOrigin, ...] = ()
    dynamic_bounds: tuple[str, ...] = Field(
        default=(),
        description=(
            "Bounds evaluated at entry time rather than stated as constants, e.g. 'today' or "
            "'[other_field]'. Well-formed, but not comparable without a data context."
        ),
    )
    unparsed: tuple[str, ...] = Field(
        default=(), description="Bounds retained verbatim because they are not machine-readable."
    )
    raw: dict[str, str] = Field(
        default_factory=dict, description="The source validation cells, unmodified."
    )


def _as_number(text: str | None) -> float | None:
    if text is None:
        return None
    stripped = text.strip()
    return float(stripped) if _NUMBER.match(stripped) else None


def _is_date(text: str | None) -> bool:
    if text is None:
        return False
    stripped = text.strip()
    return bool(_ISO_DATE.match(stripped) or _DMY_DATE.match(stripped))


def normalise_constraints(
    *,
    validation: dict[str, Any] | None,
    required: bool | None = None,
    width_decimal: str | None = None,
) -> ConstraintSet:
    """Read a source's validation metadata into the common shape.

    Numeric bounds are parsed only where both look numeric. A date bound is recognised but
    kept as text, because date comparison needs a calendar convention the source does not
    always state.
    """
    raw = {str(k): str(v) for k, v in (validation or {}).items() if v is not None}
    origins: list[ConstraintOrigin] = []
    unparsed: list[str] = []

    minimum_raw = raw.get("minimum")
    maximum_raw = raw.get("maximum")

    numeric: NumericRange | None = None
    dates: tuple[str | None, str | None] | None = None

    dynamic: list[str] = []
    if minimum_raw or maximum_raw:
        origins.append(ConstraintOrigin.PLATFORM_VALIDATION)
        dynamic.extend(b for b in (minimum_raw, maximum_raw) if b and _is_dynamic(b))
        if dynamic:
            origins.append(ConstraintOrigin.DYNAMIC)

        if _is_date(minimum_raw) or _is_date(maximum_raw):
            dates = (minimum_raw, maximum_raw)
        else:
            static = [b for b in (minimum_raw, maximum_raw) if b and not _is_dynamic(b)]
            minimum = _as_number(minimum_raw) if not _is_dynamic(minimum_raw) else None
            maximum = _as_number(maximum_raw) if not _is_dynamic(maximum_raw) else None
            unreadable = [b for b in static if _as_number(b) is None]
            if unreadable:
                unparsed.extend(unreadable)
                origins.append(ConstraintOrigin.UNPARSED)
            if minimum is not None or maximum is not None:
                numeric = NumericRange(
                    minimum=minimum,
                    maximum=maximum,
                    minimum_raw=minimum_raw,
                    maximum_raw=maximum_raw,
                )

    decimal_places: int | None = None
    max_length: int | None = None
    if width_decimal:
        # OpenClinica writes WIDTH_DECIMAL as "width(decimal)", e.g. "5(2)".
        match = re.match(r"^\s*(\d+)\s*(?:\(\s*(\d+)\s*\))?\s*$", width_decimal)
        if match:
            max_length = int(match.group(1))
            decimal_places = int(match.group(2)) if match.group(2) else None
            origins.append(ConstraintOrigin.PLATFORM_VALIDATION)
        else:
            unparsed.append(width_decimal)
            origins.append(ConstraintOrigin.UNPARSED)

    if required is not None:
        origins.append(ConstraintOrigin.REQUIREDNESS)

    return ConstraintSet(
        numeric_range=numeric,
        date_range_raw=dates,
        required=required,
        max_length=max_length,
        decimal_places=decimal_places,
        origins=tuple(dict.fromkeys(origins)),
        dynamic_bounds=tuple(dynamic),
        unparsed=tuple(unparsed),
        raw=raw,
    )
