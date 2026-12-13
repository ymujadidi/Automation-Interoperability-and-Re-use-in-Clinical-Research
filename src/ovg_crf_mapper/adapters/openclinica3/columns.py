"""The declared OpenClinica 3 CRF template column profile.

As with REDCap, ``Source_Profile_Mapping`` is the authority for which native column carries
which canonical attribute, but its cells are prose. This module declares the mapping
explicitly so the workbook's resolution can be corroborated rather than trusted blind, and
every divergence reported. See design decision DL-019.

Column names are matched after stripping any trailing ``*``, so a template that marks
required columns resolves identically to one that does not.
"""

from __future__ import annotations

__all__ = ["DECLARED_COLUMNS", "REQUIRED_ITEM_COLUMNS"]

#: Canonical attribute -> the OpenClinica ``Items`` column(s) that carry it.
DECLARED_COLUMNS: dict[str, tuple[str, ...]] = {
    "source_component_id": ("ITEM_NAME",),
    "source_section": ("SECTION_LABEL",),
    "source_group": ("GROUP_LABEL",),
    "source_text": ("LEFT_ITEM_TEXT",),
    "source_description": ("DESCRIPTION_LABEL",),
    "source_instruction": ("RIGHT_ITEM_TEXT",),
    "source_native_field_type": ("RESPONSE_TYPE", "DATA_TYPE"),
    "source_response_type": ("RESPONSE_TYPE",),
    "source_datatype": ("DATA_TYPE",),
    "source_response_domain": ("RESPONSE_OPTIONS_TEXT",),
    "source_platform_codes": ("RESPONSE_VALUES_OR_CALCULATIONS",),
    "source_unit": ("UNITS",),
    "source_validation": ("VALIDATION", "VALIDATION_ERROR_MESSAGE", "WIDTH_DECIMAL"),
    "source_applicability": ("SIMPLE_CONDITIONAL_DISPLAY",),
    "source_requiredness": ("REQUIRED",),
    "source_derivation": ("RESPONSE_VALUES_OR_CALCULATIONS",),
    "source_display_status": ("ITEM_DISPLAY_STATUS",),
    "source_profile_ref": ("ITEM_NAME",),
    # Attributes carried by other sheets rather than by an Items column:
    #   source_form, source_form_version   — the CRF sheet
    #   source_group_layout, repeat_context — the Groups sheet
    #   source_platform                    — a constant, supplied by the adapter
}

#: Columns without which the sheet is not an OpenClinica Items sheet.
REQUIRED_ITEM_COLUMNS: tuple[str, ...] = ("ITEM_NAME", "RESPONSE_TYPE", "DATA_TYPE")
