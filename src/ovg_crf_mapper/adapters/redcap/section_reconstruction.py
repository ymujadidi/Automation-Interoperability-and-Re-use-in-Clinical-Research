"""Reconstruct section context, and gather evidence about descriptive rows.

Two facts about the supplied fixture drive this module. ``Section Header`` is empty on all
198 rows, so section context exists only as ``descriptive`` rows. And those rows are not
homogeneous: some are headings, some are warnings, some are instructional tables.

**Nothing here decides eligibility.** Stage 5 owns that. This module collects the evidence
Stage 5 needs — presentation markup, structural position, whether the row carries a response
domain — and records it without drawing a conclusion.

The presentation cues are study-specific authoring conventions, not governed semantics. They
are recorded as observations, each with what was observed, so a later rule can weigh them
against field type and label text rather than trusting them alone.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from ovg_crf_mapper.adapters.redcap.choices import normalise_text, strip_html

__all__ = [
    "DescriptiveEvidence",
    "SectionContext",
    "collect_descriptive_evidence",
    "reconstruct_sections",
]

_HEADING_TAG = re.compile(r"<\s*h([1-6])\b", flags=re.I)
_TABLE_TAG = re.compile(r"<\s*table\b", flags=re.I)
_LIST_TAG = re.compile(r"<\s*(ul|ol)\b", flags=re.I)
_IMAGE_TAG = re.compile(r"<\s*img\b", flags=re.I)
_LINK_TAG = re.compile(r"<\s*a\s[^>]*href", flags=re.I)

#: Inline colour declarations, e.g. ``background-color: lavender`` or ``background: tomato``.
_BACKGROUND = re.compile(r"background(?:-color)?\s*:\s*([#\w(),.\s%-]+?)\s*[;\"']", flags=re.I)


@dataclass(frozen=True)
class DescriptiveEvidence:
    """What was observed about a row that displays content rather than collecting a value.

    Every field is an observation. None of them is a decision.
    """

    heading_level: int | None = None
    background_colours: tuple[str, ...] = ()
    contains_table: bool = False
    contains_list: bool = False
    contains_image: bool = False
    contains_link: bool = False
    has_markup: bool = False
    plain_text_length: int = 0
    is_first_in_form: bool = False
    followed_by_collecting_rows: int = 0

    def as_profile(self) -> dict[str, object]:
        """Serialisable form for the platform profile."""
        return {
            "heading_level": self.heading_level,
            "background_colours": list(self.background_colours),
            "contains_table": self.contains_table,
            "contains_list": self.contains_list,
            "contains_image": self.contains_image,
            "contains_link": self.contains_link,
            "has_markup": self.has_markup,
            "plain_text_length": self.plain_text_length,
            "is_first_in_form": self.is_first_in_form,
            "followed_by_collecting_rows": self.followed_by_collecting_rows,
        }


def collect_descriptive_evidence(
    label: str | None,
    *,
    is_first_in_form: bool = False,
    followed_by_collecting_rows: int = 0,
) -> DescriptiveEvidence:
    """Observe a descriptive row's presentation without interpreting it."""
    text = label or ""
    heading = _HEADING_TAG.search(text)
    plain = normalise_text(text) or ""
    return DescriptiveEvidence(
        heading_level=int(heading.group(1)) if heading else None,
        background_colours=tuple(
            colour.strip() for colour in _BACKGROUND.findall(text) if colour.strip()
        ),
        contains_table=bool(_TABLE_TAG.search(text)),
        contains_list=bool(_LIST_TAG.search(text)),
        contains_image=bool(_IMAGE_TAG.search(text)),
        contains_link=bool(_LINK_TAG.search(text)),
        has_markup="<" in text,
        plain_text_length=len(plain),
        is_first_in_form=is_first_in_form,
        followed_by_collecting_rows=followed_by_collecting_rows,
    )


@dataclass
class SectionContext:
    """The section a row belongs to, and where that section came from."""

    section_id: str | None = None
    section_label: str | None = None
    source: str = "none"
    evidence_component_id: str | None = None
    ordinal: int = 0


@dataclass
class _Builder:
    sections: list[SectionContext] = field(default_factory=list)
    current: SectionContext = field(default_factory=SectionContext)


def reconstruct_sections(
    rows: Sequence[Mapping[str, str | None]],
    *,
    section_header_column: str | None,
    field_type_column: str,
    label_column: str,
    component_id_column: str,
    descriptive_field_type: str = "descriptive",
) -> tuple[list[SectionContext], bool]:
    """Assign a section context to every row.

    Two mechanisms, in priority order:

    1. A non-empty ``Section Header`` cell opens a section. This is REDCap's own mechanism
       and is preferred wherever it is used.
    2. Otherwise a descriptive row carrying a heading opens one, because in this corpus that
       is how sections are actually authored.

    An empty ``Section Header`` column is never read as "this form has no sections". The
    second mechanism is what the supplied fixture needs, and the returned flag says which was
    used so the choice is visible downstream.

    Returns one context per row, and whether any native section header was present.
    """
    contexts: list[SectionContext] = []
    current = SectionContext()
    ordinal = 0
    native_headers_present = False

    for row in rows:
        header = row.get(section_header_column) if section_header_column else None
        field_type = (row.get(field_type_column) or "").strip()
        label = row.get(label_column)
        component_id = row.get(component_id_column)

        if header:
            native_headers_present = True
            ordinal += 1
            current = SectionContext(
                section_id=f"S{ordinal:03d}",
                section_label=normalise_text(header),
                source="section_header_column",
                evidence_component_id=component_id,
                ordinal=ordinal,
            )
        elif field_type == descriptive_field_type and label and _HEADING_TAG.search(label):
            ordinal += 1
            current = SectionContext(
                section_id=f"S{ordinal:03d}",
                section_label=normalise_text(strip_html(label)),
                source="descriptive_heading_row",
                evidence_component_id=component_id,
                ordinal=ordinal,
            )

        contexts.append(current)

    return contexts, native_headers_present
