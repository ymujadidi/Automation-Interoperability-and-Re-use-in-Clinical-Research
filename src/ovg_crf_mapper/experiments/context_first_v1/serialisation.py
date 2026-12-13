"""Tagged serialisation of an axis view, for a model input.

A provider must never see evidence excluded from the selected arm. That is guaranteed here by
construction: the serialiser reads **the view**, never the `OccurrenceContext`, and the view
has already had the two scope factors applied to it. A field absent from the view cannot appear
in the string, because the serialiser has no way to reach it.

Tags are explicit so a model input can be read back and checked against the arm it claims to
belong to, and so a truncation is visible rather than silent.
"""

from __future__ import annotations

from ovg_crf_mapper.experiments.context_first_v1.views import (
    ProceduralRoleView,
    SemanticIntentView,
    StandardsDomainView,
)

__all__ = ["SERIALISER_VERSION", "TAGS", "serialise_view", "tags_present"]

SERIALISER_VERSION = "context-first-v1-serialiser-1.0.0"

TAGS = (
    "[LABEL]",
    "[FIELD_NAME]",
    "[FORM]",
    "[SECTION]",
    "[HEADING]",
    "[PARENT]",
    "[NOTE]",
    "[DESCRIPTIVE]",
    "[PREV_Q]",
    "[NEXT_Q]",
    "[EVENT]",
    "[SCOPE_ROUTE]",
    "[FIELD_TYPE]",
    "[DATATYPE]",
    "[CHOICES]",
    "[UNIT]",
    "[VALIDATION]",
    "[BRANCHING]",
    "[DERIVATION]",
)

_MAX_TAG_CHARS = 240


def _part(tag: str, value: str | None) -> str | None:
    text = " ".join((value or "").split())
    if not text:
        return None
    if len(text) > _MAX_TAG_CHARS:
        text = text[:_MAX_TAG_CHARS] + " …"
    return f"{tag} {text}"


def serialise_view(view: ProceduralRoleView | StandardsDomainView | SemanticIntentView) -> str:
    """One line per present evidence item, in the axis's own precedence order."""
    parts: list[str | None] = []

    if isinstance(view, ProceduralRoleView):
        parts = [
            _part("[EVENT]", view.event_or_visit),
            _part("[SCOPE_ROUTE]", view.clinical_scope_route),
            _part("[FORM]", view.form_name),
            _part("[SECTION]", " > ".join(view.section_path)),
            _part("[HEADING]", view.nearest_preceding_heading),
            _part("[FIELD_NAME]", view.field_name),
            _part("[LABEL]", view.label),
        ]
    elif isinstance(view, StandardsDomainView):
        parts = [
            _part("[LABEL]", view.label),
            _part("[FIELD_NAME]", view.field_name),
            _part("[PARENT]", view.parent_label),
            _part("[FORM]", view.form_name),
            _part("[SECTION]", " > ".join(view.section_path)),
            _part("[HEADING]", view.nearest_preceding_heading),
            _part("[FIELD_TYPE]", view.field_type),
            _part("[DATATYPE]", view.datatype),
            _part(
                "[CHOICES]",
                "; ".join(f"{code}={label}" for code, label in view.choices) or None,
            ),
            _part("[UNIT]", view.unit),
            _part(
                "[VALIDATION]",
                "; ".join(f"{name}={value}" for name, value in view.validation_limits) or None,
            ),
            _part("[DERIVATION]", view.calculation_expression),
        ]
    else:
        parts = [
            _part("[LABEL]", view.label),
            _part("[FIELD_NAME]", view.field_name),
            _part("[FORM]", view.form_name),
            _part("[SECTION]", " > ".join(view.section_path)),
            _part("[HEADING]", view.nearest_preceding_heading),
            _part("[DESCRIPTIVE]", " ".join(view.preceding_descriptive_text) or None),
            _part("[PARENT]", view.parent_label),
            _part("[NOTE]", view.field_note),
            _part(
                "[PREV_Q]",
                None
                if view.previous_question is None
                else f"{view.previous_question.component_id}: {view.previous_question.label or ''}",
            ),
            _part(
                "[NEXT_Q]",
                None
                if view.next_question is None
                else f"{view.next_question.component_id}: {view.next_question.label or ''}",
            ),
        ]

    return "\n".join(part for part in parts if part)


def tags_present(serialised: str) -> frozenset[str]:
    """Which tags a serialised input carries. Used to check an arm exposed only its evidence."""
    return frozenset(tag for tag in TAGS if f"{tag} " in serialised)
