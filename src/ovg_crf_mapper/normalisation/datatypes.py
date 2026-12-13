"""Canonical datatype representation.

Two rules shape this module.

**UI response type and stored datatype are separate.** A REDCap ``radio`` and a ``dropdown``
present differently and store identically; treating the presentation as the type would make
two identical value domains look different.

**Partial-date precision is preserved.** A source collecting year-and-month only is not
collecting a full date, and flattening both to ``date`` would lose the distinction a later
value-domain comparison depends on.

Mappings cover the native types the supplied fixtures actually contain. An unrecognised
native type yields ``UNKNOWN`` with the original retained — never a guess.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.enums import SourcePlatform

__all__ = [
    "CanonicalDatatype",
    "DatePrecision",
    "NormalisedDatatype",
    "ResponseInteraction",
    "normalise_datatype",
]


class CanonicalDatatype(StrEnum):
    """How a value is stored, independent of how it is collected."""

    STRING = "string"
    TEXT = "text"
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    TIME = "time"
    CODED = "coded"
    FILE = "file"
    UNKNOWN = "unknown"


class ResponseInteraction(StrEnum):
    """How a value is collected, independent of how it is stored."""

    FREE_TEXT = "free_text"
    LONG_TEXT = "long_text"
    SINGLE_SELECT = "single_select"
    MULTI_SELECT = "multi_select"
    CALCULATED = "calculated"
    FILE_UPLOAD = "file_upload"
    DISPLAY_ONLY = "display_only"
    UNKNOWN = "unknown"


class DatePrecision(StrEnum):
    """The precision a date field actually collects."""

    FULL = "full"
    YEAR_MONTH = "year_month"
    YEAR = "year"
    UNKNOWN = "unknown"


class NormalisedDatatype(BaseModel):
    """The canonical reading of one occurrence's type, with the source retained."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    datatype: CanonicalDatatype
    interaction: ResponseInteraction
    date_precision: DatePrecision | None = None
    native_field_type: str | None = Field(
        default=None, description="The platform's own type, verbatim."
    )
    native_datatype: str | None = Field(
        default=None, description="The platform's stored-type column, verbatim."
    )
    native_validation: str | None = None
    recognised: bool = Field(
        default=True,
        description="False where the native type is not in the mapping and nothing was assumed.",
    )


#: REDCap field type -> (stored type, interaction). The stored type for a choice field is
#: ``CODED``: what is stored is a code, and whether that code is numeric is incidental.
_REDCAP_FIELD_TYPES: dict[str, tuple[CanonicalDatatype, ResponseInteraction]] = {
    "text": (CanonicalDatatype.STRING, ResponseInteraction.FREE_TEXT),
    "notes": (CanonicalDatatype.TEXT, ResponseInteraction.LONG_TEXT),
    "radio": (CanonicalDatatype.CODED, ResponseInteraction.SINGLE_SELECT),
    "dropdown": (CanonicalDatatype.CODED, ResponseInteraction.SINGLE_SELECT),
    "checkbox": (CanonicalDatatype.CODED, ResponseInteraction.MULTI_SELECT),
    "yesno": (CanonicalDatatype.BOOLEAN, ResponseInteraction.SINGLE_SELECT),
    "truefalse": (CanonicalDatatype.BOOLEAN, ResponseInteraction.SINGLE_SELECT),
    "calc": (CanonicalDatatype.DECIMAL, ResponseInteraction.CALCULATED),
    "file": (CanonicalDatatype.FILE, ResponseInteraction.FILE_UPLOAD),
    "descriptive": (CanonicalDatatype.UNKNOWN, ResponseInteraction.DISPLAY_ONLY),
    "slider": (CanonicalDatatype.INTEGER, ResponseInteraction.SINGLE_SELECT),
    "sql": (CanonicalDatatype.CODED, ResponseInteraction.SINGLE_SELECT),
}

#: REDCap text-validation type -> (stored type, date precision). Validation refines the
#: stored type for free-text fields; it never changes the interaction.
_REDCAP_VALIDATION: dict[str, tuple[CanonicalDatatype, DatePrecision | None]] = {
    "integer": (CanonicalDatatype.INTEGER, None),
    "number": (CanonicalDatatype.DECIMAL, None),
    "number_1dp": (CanonicalDatatype.DECIMAL, None),
    "number_2dp": (CanonicalDatatype.DECIMAL, None),
    "number_3dp": (CanonicalDatatype.DECIMAL, None),
    "number_4dp": (CanonicalDatatype.DECIMAL, None),
    "date_dmy": (CanonicalDatatype.DATE, DatePrecision.FULL),
    "date_mdy": (CanonicalDatatype.DATE, DatePrecision.FULL),
    "date_ymd": (CanonicalDatatype.DATE, DatePrecision.FULL),
    "datetime_dmy": (CanonicalDatatype.DATETIME, DatePrecision.FULL),
    "datetime_mdy": (CanonicalDatatype.DATETIME, DatePrecision.FULL),
    "datetime_ymd": (CanonicalDatatype.DATETIME, DatePrecision.FULL),
    "datetime_seconds_dmy": (CanonicalDatatype.DATETIME, DatePrecision.FULL),
    "time": (CanonicalDatatype.TIME, None),
    "email": (CanonicalDatatype.STRING, None),
    "phone": (CanonicalDatatype.STRING, None),
    "zipcode": (CanonicalDatatype.STRING, None),
}

#: OpenClinica DATA_TYPE -> stored type.
_OPENCLINICA_DATA_TYPES: dict[str, tuple[CanonicalDatatype, DatePrecision | None]] = {
    "ST": (CanonicalDatatype.STRING, None),
    "INT": (CanonicalDatatype.INTEGER, None),
    "REAL": (CanonicalDatatype.DECIMAL, None),
    "DATE": (CanonicalDatatype.DATE, DatePrecision.FULL),
    "PDATE": (CanonicalDatatype.DATE, DatePrecision.UNKNOWN),
    "FILE": (CanonicalDatatype.FILE, None),
}

#: OpenClinica RESPONSE_TYPE -> interaction.
_OPENCLINICA_RESPONSE_TYPES: dict[str, ResponseInteraction] = {
    "text": ResponseInteraction.FREE_TEXT,
    "textarea": ResponseInteraction.LONG_TEXT,
    "radio": ResponseInteraction.SINGLE_SELECT,
    "single-select": ResponseInteraction.SINGLE_SELECT,
    "checkbox": ResponseInteraction.MULTI_SELECT,
    "multi-select": ResponseInteraction.MULTI_SELECT,
    "calculation": ResponseInteraction.CALCULATED,
    "group-calculation": ResponseInteraction.CALCULATED,
    "file": ResponseInteraction.FILE_UPLOAD,
    "instant-calculation": ResponseInteraction.CALCULATED,
}


def normalise_datatype(
    *,
    platform: SourcePlatform,
    native_field_type: str | None,
    native_datatype: str | None = None,
    validation_type: str | None = None,
) -> NormalisedDatatype:
    """Map a source's native typing onto the canonical representation."""
    if platform is SourcePlatform.REDCAP:
        return _normalise_redcap(native_field_type, validation_type)
    return _normalise_openclinica(native_field_type, native_datatype)


def _normalise_redcap(field_type: str | None, validation_type: str | None) -> NormalisedDatatype:
    key = (field_type or "").strip().casefold()
    mapped = _REDCAP_FIELD_TYPES.get(key)
    recognised = mapped is not None
    datatype, interaction = mapped or (CanonicalDatatype.UNKNOWN, ResponseInteraction.UNKNOWN)

    precision: DatePrecision | None = None
    validation_key = (validation_type or "").strip().casefold()
    if validation_key and datatype in {
        CanonicalDatatype.STRING,
        CanonicalDatatype.TEXT,
        CanonicalDatatype.UNKNOWN,
    }:
        refined = _REDCAP_VALIDATION.get(validation_key)
        if refined is not None:
            datatype, precision = refined
        else:
            recognised = False

    return NormalisedDatatype(
        datatype=datatype,
        interaction=interaction,
        date_precision=precision,
        native_field_type=field_type,
        native_validation=validation_type,
        recognised=recognised,
    )


def _normalise_openclinica(response_type: str | None, data_type: str | None) -> NormalisedDatatype:
    response_key = (response_type or "").strip().casefold()
    data_key = (data_type or "").strip().upper()

    interaction = _OPENCLINICA_RESPONSE_TYPES.get(response_key, ResponseInteraction.UNKNOWN)
    mapped = _OPENCLINICA_DATA_TYPES.get(data_key)
    datatype, precision = mapped or (CanonicalDatatype.UNKNOWN, None)

    # An INT storing a selected option code is coded data, not a number. Reading it as an
    # integer would invite numeric comparison of codes.
    if interaction in {ResponseInteraction.SINGLE_SELECT, ResponseInteraction.MULTI_SELECT}:
        datatype = CanonicalDatatype.CODED

    return NormalisedDatatype(
        datatype=datatype,
        interaction=interaction,
        date_precision=precision,
        native_field_type=response_type,
        native_datatype=data_type,
        recognised=mapped is not None and interaction is not ResponseInteraction.UNKNOWN,
    )
