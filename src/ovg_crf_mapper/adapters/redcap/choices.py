"""Parse the REDCap ``Choices, Calculations, OR Slider Labels`` cell.

One column carries three unrelated things depending on field type: an enumerated value
domain, a calculation formula, or slider labels. The field type decides which, so nothing
here guesses from the content.

Codes and labels are kept separate. ``Source_Profile_Mapping`` requires mapping by meaning
or label and never by numeric coincidence, so a code and its label must never be merged
into one display string.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence

from ovg_crf_mapper.contracts.source_occurrence import ResponseOption, ValueDomain

__all__ = ["normalise_text", "parse_choices", "strip_html"]

#: Choices are separated by "|", and each is "code, label". Only the first comma splits, so
#: a label containing a comma survives intact.
_CHOICE_SEPARATOR = "|"

_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")


def strip_html(text: str) -> str:
    """Remove markup and decode entities, leaving readable text.

    Block-level tags become spaces rather than vanishing, so ``<p>a</p><p>b</p>`` reads as
    ``a b`` and not ``ab``.
    """
    spaced = re.sub(r"<\s*(br|/p|/div|/h[1-6]|/li|/tr|/td|/th)\s*/?>", " ", text, flags=re.I)
    return html.unescape(_TAG.sub(" ", spaced))


def normalise_text(text: str | None) -> str | None:
    """Search and comparison form of displayed text.

    Markup is removed and whitespace collapsed. Nothing else: punctuation and units carry
    medical meaning and are left alone.

    The original is always retained separately. This is an additional field, never a
    replacement.
    """
    if text is None:
        return None
    normalised = _WHITESPACE.sub(" ", strip_html(text)).strip()
    return normalised or None


def parse_choices(cell: str | None) -> tuple[ValueDomain | None, tuple[str, ...]]:
    """Parse an enumerated choice list into a value domain and its native codes.

    Returns ``(None, ())`` for an empty cell. A choice with no comma is retained as a label
    with no code rather than being dropped or having a code invented for it.
    """
    if not cell or not cell.strip():
        return None, ()

    options: list[ResponseOption] = []
    codes: list[str] = []
    for order, raw in enumerate(cell.split(_CHOICE_SEPARATOR), start=1):
        entry = raw.strip()
        if not entry:
            continue
        code: str | None
        if "," in entry:
            code, label = entry.split(",", 1)
            code = code.strip() or None
            label_text = normalise_text(label)
        else:
            code = None
            label_text = normalise_text(entry)
        if code is None and label_text is None:
            continue
        options.append(ResponseOption(code=code, label=label_text, order=order))
        if code is not None:
            codes.append(code)

    if not options:
        return None, ()
    return ValueDomain(options=tuple(options), ordered=True), tuple(codes)


def multi_select_domain(domain: ValueDomain | None, *, field_type: str) -> ValueDomain | None:
    """Mark a checkbox domain as multi-select.

    REDCap checkboxes permit several selections; radios and dropdowns do not. Recording it
    here keeps a later value-domain comparison from treating the two as equivalent.
    """
    if domain is None:
        return None
    return domain.model_copy(update={"multi_select": field_type == "checkbox"})


def collect_validation(
    *, validation_type: str | None, minimum: str | None, maximum: str | None
) -> dict[str, str]:
    """Gather REDCap's validation columns, omitting the ones that are empty."""
    entries: Sequence[tuple[str, str | None]] = (
        ("validation_type", validation_type),
        ("minimum", minimum),
        ("maximum", maximum),
    )
    return {key: value for key, value in entries if value}
