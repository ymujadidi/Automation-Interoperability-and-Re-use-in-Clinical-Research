"""Normalise a response domain without mapping codes by coincidence.

Two rules govern everything here.

**Codes and labels stay separate.** A code is a platform token; a label is what the
participant reads. ``Source_Profile_Mapping`` requires mapping by meaning or label and never
by numeric coincidence, so nothing in this module pairs two domains by their code values.

**Boolean recognition is conservative.** A two-option domain labelled Yes and No is
recognised as a yes/no pattern. A two-option domain labelled Present and Absent is not — it
may well be one, but saying so is a semantic claim about the source's meaning, and that
belongs to adjudication, not normalisation.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.source_occurrence import ValueDomain

__all__ = [
    "DomainPattern",
    "NormalisedDomain",
    "NormalisedOption",
    "normalise_response_domain",
]


class DomainPattern(StrEnum):
    """A structural pattern recognised in a response domain.

    A pattern is an observation about the labels, not a claim that two domains carrying the
    same pattern mean the same thing.
    """

    YES_NO = "yes_no"
    YES_NO_UNKNOWN = "yes_no_unknown"
    ENUMERATED = "enumerated"
    OPEN = "open"
    UNKNOWN = "unknown"


class NormalisedOption(BaseModel):
    """One permitted response, in canonical form."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str | None = None
    label: str | None = None
    label_normalised: str | None = Field(
        default=None, description="Case- and whitespace-normalised label, for comparison."
    )
    order: int | None = None


class NormalisedDomain(BaseModel):
    """The canonical reading of one occurrence's response domain."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    options: tuple[NormalisedOption, ...] = ()
    pattern: DomainPattern = DomainPattern.UNKNOWN
    multi_select: bool | None = None
    ordered: bool | None = None
    response_label_ref: str | None = None
    has_duplicate_codes: bool = False
    has_duplicate_labels: bool = False

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(o.code for o in self.options if o.code is not None)

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(o.label_normalised for o in self.options if o.label_normalised)

    @property
    def cardinality(self) -> int:
        return len(self.options)


#: Label sets recognised as a yes/no pattern. Matched on normalised labels only.
_YES = frozenset({"yes", "y"})
_NO = frozenset({"no", "n"})
_UNKNOWN_LABELS = frozenset({"unknown", "unk", "not known", "don't know", "dont know"})


def _normalise_label(label: str | None) -> str | None:
    if label is None:
        return None
    collapsed = " ".join(label.split()).casefold()
    return collapsed or None


def _recognise_pattern(options: tuple[NormalisedOption, ...]) -> DomainPattern:
    """Recognise a structural pattern, conservatively.

    Only exact yes/no label matching is recognised. Anything else that enumerates options is
    ``ENUMERATED``, which asserts nothing about meaning.
    """
    if not options:
        return DomainPattern.OPEN

    labels = {o.label_normalised for o in options if o.label_normalised}
    if not labels:
        return DomainPattern.ENUMERATED

    if (
        len(options) == 2
        and any(label in _YES for label in labels)
        and any(label in _NO for label in labels)
    ):
        return DomainPattern.YES_NO

    if len(options) == 3:
        has_yes = any(label in _YES for label in labels)
        has_no = any(label in _NO for label in labels)
        has_unknown = any(label in _UNKNOWN_LABELS for label in labels)
        if has_yes and has_no and has_unknown:
            return DomainPattern.YES_NO_UNKNOWN

    return DomainPattern.ENUMERATED


def normalise_response_domain(domain: ValueDomain | None) -> NormalisedDomain | None:
    """Normalise a source value domain. Returns ``None`` where there is none.

    Duplicate codes and duplicate labels are flagged rather than de-duplicated: a domain
    listing the same code twice is a source inconsistency, and silently collapsing it would
    change the cardinality a later comparison sees.
    """
    if domain is None:
        return None

    options = tuple(
        NormalisedOption(
            code=option.code,
            label=option.label,
            label_normalised=_normalise_label(option.label),
            order=option.order,
        )
        for option in domain.options
    )

    codes = [o.code for o in options if o.code is not None]
    labels = [o.label_normalised for o in options if o.label_normalised]

    return NormalisedDomain(
        options=options,
        pattern=_recognise_pattern(options),
        multi_select=domain.multi_select,
        ordered=domain.ordered,
        response_label_ref=domain.response_label_ref,
        has_duplicate_codes=len(set(codes)) != len(codes),
        has_duplicate_labels=len(set(labels)) != len(labels),
    )
