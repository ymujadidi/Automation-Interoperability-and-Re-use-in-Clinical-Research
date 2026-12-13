"""The declared REDCap data-dictionary column profile.

``Source_Profile_Mapping`` is authority for *which native column carries which canonical
attribute*, but its cells are prose. Matching them against real columns resolves many
attributes correctly and a few confidently wrong — ``"yesno/radio/dropdown/text/calc etc"``
matches ``Text Validation Min`` on the token ``text``.

So the workbook mapping is **corroborated, not trusted blind**. This module declares the
column profile explicitly; `resolve_profile_mapping` compares the workbook's resolution
against it and records agreement, disagreement, or silence for every attribute. Divergences
are reported as findings rather than settled invisibly. See design decision DL-019.

Column names are the standard REDCap data-dictionary export headers. They are matched
case-insensitively and tolerantly, so an export whose headers differ in punctuation still
resolves.
"""

from __future__ import annotations

__all__ = [
    "ACTION_TAG_PATTERN",
    "CALC_FIELD_TYPES",
    "CHOICE_FIELD_TYPES",
    "DECLARED_COLUMNS",
    "DESCRIPTIVE_FIELD_TYPE",
    "REQUIRED_COLUMNS",
]

import re

#: Canonical attribute -> the REDCap column(s) that carry it.
#: Attributes REDCap has no column for are absent rather than mapped to something close.
DECLARED_COLUMNS: dict[str, tuple[str, ...]] = {
    "source_form": ("Form Name",),
    "source_section": ("Section Header",),
    "source_component_id": ("Variable / Field Name",),
    "source_text": ("Field Label",),
    "source_description": ("Field Note",),
    "source_instruction": ("Field Note",),
    "source_native_field_type": ("Field Type",),
    "source_response_type": ("Field Type",),
    "source_datatype": ("Field Type", "Text Validation Type OR Show Slider Number"),
    "source_response_domain": ("Choices, Calculations, OR Slider Labels",),
    "source_platform_codes": ("Choices, Calculations, OR Slider Labels",),
    "source_validation": (
        "Text Validation Type OR Show Slider Number",
        "Text Validation Min",
        "Text Validation Max",
    ),
    "source_applicability": ("Branching Logic (Show field only if...)",),
    "source_requiredness": ("Required Field?",),
    "source_derivation": ("Choices, Calculations, OR Slider Labels",),
    "source_group": ("Matrix Group Name",),
    "source_group_layout": ("Matrix Group Name", "Matrix Ranking?"),
    "source_repeat_context": ("Matrix Group Name",),
    "source_profile_ref": ("Form Name", "Variable / Field Name"),
    # Deliberately unmapped, because REDCap's data dictionary has no such column:
    #   source_platform          — a constant, supplied by the adapter
    #   source_form_version      — not exported in a data dictionary
    #   source_unit              — units are embedded in labels or notes, never a column
    #   source_display_status    — no visibility column; @HIDDEN is an action tag
}

#: Columns without which the file is not a REDCap data dictionary.
REQUIRED_COLUMNS: tuple[str, ...] = (
    "Variable / Field Name",
    "Form Name",
    "Field Type",
    "Field Label",
)

#: Field types whose "choices" cell holds a calculation rather than a value domain.
CALC_FIELD_TYPES: frozenset[str] = frozenset({"calc"})

#: Field types whose "choices" cell holds an enumerated value domain.
CHOICE_FIELD_TYPES: frozenset[str] = frozenset({"radio", "dropdown", "checkbox"})

#: The field type that records no value and carries display content only.
DESCRIPTIVE_FIELD_TYPE = "descriptive"

#: REDCap action tags, e.g. ``@HIDDEN``, ``@NOMISSING``, ``@DEFAULT='x'``.
ACTION_TAG_PATTERN = re.compile(r"@[A-Z][A-Z0-9_-]*(?:\s*=\s*(?:'[^']*'|\"[^\"]*\"|\S+))?")
