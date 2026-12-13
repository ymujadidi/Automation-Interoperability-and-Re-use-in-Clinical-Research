from __future__ import annotations

import copy
import re
from typing import Any

from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.text_utils import strip_html

_INSTRUCTION_LABEL_CHARS = 160

_COLD_CHAIN = re.compile(
    r"cold.?chain|storage|excursion|in transit|fridge|freezer|"
    r"room temperature|ambient",
    re.IGNORECASE,
)
_ELIGIBILITY = re.compile(
    r"contraindicat|eligib|inclusion|exclusion",
    re.IGNORECASE,
)
_THRESHOLD = re.compile(
    r"\d|threshold|>\s*\d|degree|deg\b|°|celsius|\bC\b",
    re.IGNORECASE,
)
_SUBJECTIVE = re.compile(
    r"feverish|feels\s+(?:warm|hot)",
    re.IGNORECASE,
)
_MEASURED_TEMP = re.compile(
    r"pyrexia|temperature|temp\b|°|degrees?|\d+\s*°?\s*C\b",
    re.IGNORECASE,
)
_FAMILY = re.compile(
    r"sibling|father|mother|parent|partner|household|next of kin|contact",
    re.IGNORECASE,
)
def _label_text(field: SourceField) -> str:
    return field.label or strip_html(field.label_raw or "")


def is_instruction_text(field: SourceField) -> bool:
    if field.field_type.strip().lower() == "descriptive":
        return True
    return len(_label_text(field)) > _INSTRUCTION_LABEL_CHARS


def is_cold_chain_not_body_temperature(field: SourceField) -> bool:
    return bool(_COLD_CHAIN.search(field.label))


def is_eligibility_text_not_measurement(field: SourceField) -> bool:
    text = field.label
    return bool(_ELIGIBILITY.search(text) and _THRESHOLD.search(text))


def is_subjective_not_measured(field: SourceField) -> bool:
    text = field.label
    return bool(_SUBJECTIVE.search(text) and not _MEASURED_TEMP.search(text))


def is_family_member_not_participant(field: SourceField) -> bool:
    return bool(_FAMILY.search(field.label))


def run_disambiguation_guards(field: SourceField) -> dict[str, bool]:
    """Rule-based disambiguation flags for a source field."""
    return {
        "is_instruction_text": is_instruction_text(field),
        "is_cold_chain_not_body_temperature": is_cold_chain_not_body_temperature(
            field
        ),
        "is_eligibility_text_not_measurement": is_eligibility_text_not_measurement(
            field
        ),
        "is_subjective_not_measured": is_subjective_not_measured(field),
        "is_family_member_not_participant": is_family_member_not_participant(field),
    }


def reconcile_disambiguation_checks(
    suggestion: dict[str, Any],
    field: SourceField,
) -> dict[str, Any]:
    """Lower confidence and require review when model flags disagree with rule guards."""
    expected = run_disambiguation_guards(field)
    actual = suggestion.get("disambiguation_checks") or {}
    if expected == actual:
        return suggestion

    out = copy.deepcopy(suggestion)
    out["confidence"] = "low"
    out["recommended_action"] = "review"
    return out
