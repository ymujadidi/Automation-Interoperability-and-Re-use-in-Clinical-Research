"""Searchable documents built from the reference items.

Field boundaries are kept. Plan Stage 7A warns against flattening everything into one
uninterpretable string, because a label match and a definition match are different evidence
and a retrieval trace has to be able to say which happened.

The corpus is 140 items, so every source is scored against every item. No vector index is
introduced before it is needed.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field

from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import StandardItem

__all__ = ["DOCUMENT_FIELDS", "ReferenceDocument", "build_documents"]

#: The fields a lexical signal may search, with their weights. Label and canonical name
#: outweigh definition because a definition is prose about the concept rather than a name
#: for it; these are retrieval weights, not scientific claims.
DOCUMENT_FIELDS: dict[str, float] = {
    "preferred_label": 1.0,
    "canonical_name": 1.0,
    "definition": 0.6,
    "indicative_examples": 0.3,
    "value_constraints": 0.2,
    "applicability": 0.2,
}

_TOKEN = re.compile(r"[a-z0-9]+")


def tokenise(text: str | None) -> list[str]:
    """Lowercase alphanumeric tokens. No stemming: it would conflate clinical terms."""
    return _TOKEN.findall(text.casefold()) if text else []


@dataclass(frozen=True)
class ReferenceDocument:
    """One reference item as a searchable record, with its fields kept apart."""

    standard_id: str
    item: StandardItem
    fields: dict[str, str] = field(default_factory=dict)
    field_tokens: dict[str, list[str]] = field(default_factory=dict)
    patterns: tuple[re.Pattern[str], ...] = ()
    #: Canonical name and preferred label, normalised for exact matching.
    exact_names: frozenset[str] = frozenset()

    @property
    def all_tokens(self) -> list[str]:
        return [token for tokens in self.field_tokens.values() for token in tokens]


def _normalise_name(text: str | None) -> str | None:
    if not text:
        return None
    collapsed = re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()
    return collapsed or None


def build_documents(
    model: LoadedReferenceModel, *, include_match_patterns: bool = True
) -> tuple[ReferenceDocument, ...]:
    """Build a searchable document for every reference item.

    ``include_match_patterns`` supports the leakage-control mode plan Stage 7 requires: a
    pattern is authoring evidence, and an evaluation must be able to run without it.
    """
    documents = []
    for item in model.items:
        fields = {
            "preferred_label": item.preferred_label,
            "canonical_name": item.canonical_name.replace("_", " "),
            "definition": item.definition,
            "indicative_examples": item.example_source_fields_indicative or "",
            "value_constraints": item.value_constraints or "",
            "applicability": item.applicability or "",
        }
        patterns: list[re.Pattern[str]] = []
        if include_match_patterns and item.match_pattern:
            # A pattern the workbook authored but Python cannot compile contributes nothing
            # rather than matching partially.
            with contextlib.suppress(re.error):
                patterns.append(re.compile(item.match_pattern, re.IGNORECASE))

        names = {
            name
            for name in (
                _normalise_name(item.canonical_name),
                _normalise_name(item.preferred_label),
            )
            if name
        }

        documents.append(
            ReferenceDocument(
                standard_id=item.standard_id,
                item=item,
                fields=fields,
                field_tokens={name: tokenise(text) for name, text in fields.items()},
                patterns=tuple(patterns),
                exact_names=frozenset(names),
            )
        )
    return tuple(documents)
