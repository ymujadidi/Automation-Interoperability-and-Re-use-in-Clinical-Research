"""The two independent experimental factors (Stage B2).

Stage B's single `ContextScope` was not a clean factor. Its `label_only` arm still exposed
datatype, choices, unit and validation limits, because those live on the field's own row and
the scope only narrowed *surrounding* context. An arm called `label_only` that can see a
codelist is not a wording-only condition, and any conclusion drawn from it about "the label
alone" was unsound.

Stage B2 separates the two things that were conflated:

* **`ContextScope`** — how much of the field's *surroundings* is visible.
* **`StructureScope`** — how much of the field's *own structural metadata* is visible.

The genuine wording-only condition is the corner of the factorial:

    ContextScope.LABEL_ONLY  ×  StructureScope.NO_STRUCTURE

Both are monotone ladders, so `_at_least` is well defined and an arm can never expose evidence
a narrower arm on the same axis also exposed.
"""

from __future__ import annotations

from enum import StrEnum
from itertools import product

__all__ = [
    "LLM_BENCHMARK_ARMS",
    "SCOPE_VERSION",
    "WORDING_ONLY",
    "ArmId",
    "ContextScope",
    "StructureScope",
    "context_at_least",
    "factorial_arms",
    "structure_at_least",
]

SCOPE_VERSION = "context-first-v1-scopes-2.0.0"


class ContextScope(StrEnum):
    """How much of the field's surroundings is visible. Monotone."""

    LABEL_ONLY = "label_only"
    LABEL_PLUS_FIELD_NAME = "label_plus_field_name"
    LABEL_PLUS_FORM = "label_plus_form"
    LABEL_PLUS_FORM_AND_SECTION = "label_plus_form_and_section"
    #: Renamed from Stage B's `full_context`: it is the widest *local* window, not everything
    #: the source represents. The name mattered because the old one implied completeness.
    FULL_LOCAL_CONTEXT = "full_local_context"


class StructureScope(StrEnum):
    """How much of the field's own structural metadata is visible. Monotone."""

    NO_STRUCTURE = "no_structure"
    INTRINSIC_STRUCTURE = "intrinsic_structure"
    FULL_STRUCTURED_OCCURRENCE = "full_structured_occurrence"


_CONTEXT_ORDER = (
    ContextScope.LABEL_ONLY,
    ContextScope.LABEL_PLUS_FIELD_NAME,
    ContextScope.LABEL_PLUS_FORM,
    ContextScope.LABEL_PLUS_FORM_AND_SECTION,
    ContextScope.FULL_LOCAL_CONTEXT,
)

_STRUCTURE_ORDER = (
    StructureScope.NO_STRUCTURE,
    StructureScope.INTRINSIC_STRUCTURE,
    StructureScope.FULL_STRUCTURED_OCCURRENCE,
)


def context_at_least(scope: ContextScope, minimum: ContextScope) -> bool:
    return _CONTEXT_ORDER.index(scope) >= _CONTEXT_ORDER.index(minimum)


def structure_at_least(scope: StructureScope, minimum: StructureScope) -> bool:
    return _STRUCTURE_ORDER.index(scope) >= _STRUCTURE_ORDER.index(minimum)


ArmId = tuple[ContextScope, StructureScope]

#: The genuine wording-only condition, named so it cannot be confused with `LABEL_ONLY` alone.
WORDING_ONLY: ArmId = (ContextScope.LABEL_ONLY, StructureScope.NO_STRUCTURE)


def factorial_arms() -> tuple[ArmId, ...]:
    """All 15 combinations, in ladder order. Rules and the classifier run over all of them."""
    return tuple(product(_CONTEXT_ORDER, _STRUCTURE_ORDER))


#: The pre-specified subset for any local-LLM benchmark. Three arms, not fifteen: a generative
#: model costs seconds per call, and 15 arms x 3 axes x 1384 targets is a multi-hour sweep that
#: would buy coverage numbers on development data and nothing else.
LLM_BENCHMARK_ARMS: tuple[ArmId, ...] = (
    WORDING_ONLY,
    (ContextScope.LABEL_PLUS_FORM_AND_SECTION, StructureScope.INTRINSIC_STRUCTURE),
    (ContextScope.FULL_LOCAL_CONTEXT, StructureScope.FULL_STRUCTURED_OCCURRENCE),
)


def arm_name(arm: ArmId) -> str:
    return f"{arm[0].value}+{arm[1].value}"
