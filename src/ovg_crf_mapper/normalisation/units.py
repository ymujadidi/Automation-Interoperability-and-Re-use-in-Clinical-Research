"""Unit recognition.

Recognises the unit a source states and normalises its *spelling*. It does not convert
values, and it does not infer a unit from a label. Conversion requires a named transformation
rule from the workbook (Stage 10); recognising ``cm`` here says nothing about whether a
``cm`` value may become ``mm``.

The original text is always retained. An unrecognised unit stays unrecognised.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["NormalisedUnit", "UnitDimension", "normalise_unit"]


class UnitDimension(StrEnum):
    """What kind of quantity a unit measures.

    Recorded because two units of different dimensions are never comparable, which is a
    conclusion available without any conversion rule.
    """

    LENGTH = "length"
    MASS = "mass"
    TEMPERATURE = "temperature"
    TIME = "time"
    PRESSURE = "pressure"
    FREQUENCY = "frequency"
    VOLUME = "volume"
    CONCENTRATION = "concentration"
    DIMENSIONLESS = "dimensionless"
    UNKNOWN = "unknown"


class NormalisedUnit(BaseModel):
    """A recognised unit, with the source spelling retained."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    original: str = Field(min_length=1)
    canonical: str | None = Field(
        default=None, description="Canonical symbol, or None where unrecognised."
    )
    dimension: UnitDimension = UnitDimension.UNKNOWN
    recognised: bool = False
    note: str | None = Field(
        default=None,
        description="Why a unit was not recognised, or what about it is unusual.",
    )


#: alias (casefolded, whitespace-stripped) -> (canonical symbol, dimension).
#: Deliberately small: it covers what the supplied fixtures contain. An alias that is not
#: here produces an unrecognised unit rather than a guess.
_ALIASES: dict[str, tuple[str, UnitDimension]] = {
    "mm": ("mm", UnitDimension.LENGTH),
    "cm": ("cm", UnitDimension.LENGTH),
    "m": ("m", UnitDimension.LENGTH),
    "kg": ("kg", UnitDimension.MASS),
    "g": ("g", UnitDimension.MASS),
    "mg": ("mg", UnitDimension.MASS),
    "lb": ("lb", UnitDimension.MASS),
    "lbs": ("lb", UnitDimension.MASS),
    "°c": ("degC", UnitDimension.TEMPERATURE),
    "degc": ("degC", UnitDimension.TEMPERATURE),
    "c": ("degC", UnitDimension.TEMPERATURE),
    "celsius": ("degC", UnitDimension.TEMPERATURE),
    "°f": ("degF", UnitDimension.TEMPERATURE),
    "degf": ("degF", UnitDimension.TEMPERATURE),
    "mmhg": ("mmHg", UnitDimension.PRESSURE),
    "bpm": ("bpm", UnitDimension.FREQUENCY),
    "beats/min": ("bpm", UnitDimension.FREQUENCY),
    "breaths/min": ("breaths/min", UnitDimension.FREQUENCY),
    "years": ("a", UnitDimension.TIME),
    "year": ("a", UnitDimension.TIME),
    "months": ("mo", UnitDimension.TIME),
    "month": ("mo", UnitDimension.TIME),
    "days": ("d", UnitDimension.TIME),
    "day": ("d", UnitDimension.TIME),
    "hours": ("h", UnitDimension.TIME),
    "ml": ("mL", UnitDimension.VOLUME),
    "l": ("L", UnitDimension.VOLUME),
    "%": ("%", UnitDimension.DIMENSIONLESS),
}

#: Text that appears in a units column but describes a *format*, not a unit of measure.
_FORMAT_NOT_UNIT = {"hh:mm 24h clock", "hh:mm", "dd/mm/yyyy", "yyyy-mm-dd", "text"}


def normalise_unit(original: str | None) -> NormalisedUnit | None:
    """Recognise a unit's spelling. Returns ``None`` for an absent unit.

    Absence is not an unrecognised unit: a field with no unit is a different thing from a
    field whose unit could not be read.
    """
    if original is None or not original.strip():
        return None

    text = original.strip()
    key = text.casefold()

    if key in _FORMAT_NOT_UNIT:
        return NormalisedUnit(
            original=text,
            dimension=UnitDimension.UNKNOWN,
            recognised=False,
            note=(
                "the units column holds a display format rather than a unit of measure; it "
                "is retained but not treated as a unit"
            ),
        )

    mapped = _ALIASES.get(key)
    if mapped is None:
        return NormalisedUnit(
            original=text,
            dimension=UnitDimension.UNKNOWN,
            recognised=False,
            note="not in the recognised alias set; retained verbatim and not interpreted",
        )

    canonical, dimension = mapped
    return NormalisedUnit(original=text, canonical=canonical, dimension=dimension, recognised=True)


def same_dimension(left: NormalisedUnit | None, right: NormalisedUnit | None) -> bool | None:
    """Whether two units measure the same kind of quantity.

    Returns ``None`` where either unit is unrecognised — an unknown dimension cannot be
    compared, and returning ``False`` would assert a difference that has not been shown.
    """
    if left is None or right is None:
        return None
    if not left.recognised or not right.recognised:
        return None
    return left.dimension is right.dimension
