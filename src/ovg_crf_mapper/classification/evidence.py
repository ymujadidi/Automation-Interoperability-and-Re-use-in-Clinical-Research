"""Classification evidence derived from the workbook, not authored from memory.

A rule classifier needs to know which words suggest which role, domain, or intent. Writing
that lexicon by hand would be inventing scientific semantics — exactly what the standing
rules forbid.

So the lexicon is **derived from the reference model itself**. Every reference item carries a
role, a domain, an intent, a canonical name, a preferred label, and often a match pattern.
Those associations are authored by the OVG framework, so using them as classification
evidence is reading the workbook rather than supplying an opinion about it.

Two consequences follow, and both are load-bearing:

* An axis value can only ever be one the workbook lists, because the evidence is indexed by
  the values the workbook attaches to its own items.
* ``match_pattern`` is marked ``evidence_only`` throughout 1.7-RC1. Using it as retrieval
  *and* classification evidence risks leaking into any evaluation that also uses it, so it
  can be disabled independently (DL-026).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from ovg_crf_mapper.contracts.enums import ClassificationAxis
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = ["AxisEvidence", "EvidenceIndex", "build_evidence_index"]

#: Words too common to discriminate between axis values.
_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "of",
        "and",
        "or",
        "in",
        "at",
        "to",
        "for",
        "is",
        "was",
        "be",
        "on",
        "by",
        "with",
        "from",
        "this",
        "that",
        "any",
        "please",
        "select",
        "enter",
        "date",
        "time",
        "number",
        "value",
        "other",
        "specify",
        "if",
        "yes",
        "no",
        "participant",
        "subject",
        "study",
        "site",
        "visit",
        "form",
        "crf",
        "data",
    }
)

_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {
        token
        for token in _TOKEN.findall(text.casefold())
        if len(token) > 2 and token not in _STOPWORDS
    }


@dataclass(frozen=True)
class AxisEvidence:
    """Evidence linking observable text to one axis value."""

    axis: ClassificationAxis
    value: str
    #: Tokens drawn from the canonical names and preferred labels of items carrying this
    #: value. A token's weight is how distinctive it is across the axis.
    token_weights: dict[str, float] = field(default_factory=dict)
    #: Compiled match patterns from items carrying this value. Optional evidence.
    patterns: tuple[re.Pattern[str], ...] = ()
    #: Modules whose items carry this value, for structural corroboration.
    modules: frozenset[str] = frozenset()
    supporting_item_count: int = 0


@dataclass(frozen=True)
class EvidenceIndex:
    """Classification evidence for all three axes."""

    by_axis: dict[ClassificationAxis, tuple[AxisEvidence, ...]]
    reference_model_version: str
    reference_model_checksum: str
    #: True where match patterns were included. Recorded so an evaluation can show that a
    #: run did or did not use corpus-derived patterns.
    patterns_included: bool

    def for_axis(self, axis: ClassificationAxis) -> tuple[AxisEvidence, ...]:
        return self.by_axis.get(axis, ())

    def values_for(self, axis: ClassificationAxis) -> frozenset[str]:
        return frozenset(evidence.value for evidence in self.for_axis(axis))


def _axis_value(item: object, axis: ClassificationAxis) -> str:
    return str(getattr(item, axis.value))


def build_evidence_index(
    model: LoadedReferenceModel, *, include_match_patterns: bool = True
) -> EvidenceIndex:
    """Derive classification evidence from the loaded reference model.

    ``include_match_patterns`` exists so an evaluation can measure performance without
    corpus-derived patterns, which the plan requires for leakage control (DL-026).
    """
    by_axis: dict[ClassificationAxis, tuple[AxisEvidence, ...]] = {}

    for axis in ClassificationAxis:
        tokens_by_value: dict[str, list[str]] = defaultdict(list)
        patterns_by_value: dict[str, list[re.Pattern[str]]] = defaultdict(list)
        modules_by_value: dict[str, set[str]] = defaultdict(set)
        counts: dict[str, int] = defaultdict(int)

        for item in model.items:
            value = _axis_value(item, axis)
            counts[value] += 1
            modules_by_value[value].add(item.module)
            tokens_by_value[value].extend(
                _tokens(item.canonical_name) | _tokens(item.preferred_label)
            )
            if include_match_patterns and item.match_pattern:
                try:
                    patterns_by_value[value].append(re.compile(item.match_pattern, re.IGNORECASE))
                except re.error:
                    # A pattern the workbook authored but Python cannot compile is reported
                    # by omission rather than by a silent partial match.
                    continue

        # A token's weight is its inverse spread across axis values: a token appearing under
        # one value discriminates; one appearing everywhere does not.
        spread: dict[str, int] = defaultdict(int)
        for tokens in tokens_by_value.values():
            for token in set(tokens):
                spread[token] += 1

        entries = []
        for value, tokens in tokens_by_value.items():
            weights: dict[str, float] = {}
            for token in set(tokens):
                weights[token] = 1.0 / spread[token]
            entries.append(
                AxisEvidence(
                    axis=axis,
                    value=value,
                    token_weights=weights,
                    patterns=tuple(patterns_by_value.get(value, ())),
                    modules=frozenset(modules_by_value[value]),
                    supporting_item_count=counts[value],
                )
            )
        by_axis[axis] = tuple(entries)

    return EvidenceIndex(
        by_axis=by_axis,
        reference_model_version=model.binding.framework_version,
        reference_model_checksum=model.binding.workbook_checksum,
        patterns_included=include_match_patterns,
    )
