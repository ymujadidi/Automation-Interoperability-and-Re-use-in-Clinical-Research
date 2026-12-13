"""The deterministic rule classifier.

Scores every permitted axis value against an occurrence's observable text and structure,
using evidence derived from the reference model. Produces a full trace: which tokens matched,
which patterns fired, what each contributed.

The score is a **routing signal**, not a probability. design rule 11 forbids
describing it as a probability of correctness unless calibration has been demonstrated, and
no calibration data exists (DL-027). It decides whether to escalate, nothing more.

The three axes are scored independently and never combined into a joint label.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ovg_crf_mapper.classification.evidence import AxisEvidence, EvidenceIndex
from ovg_crf_mapper.contracts.enums import ClassificationAxis
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence

__all__ = ["RULE_ENGINE_VERSION", "RuleScore", "RuleTrace", "score_axis"]

RULE_ENGINE_VERSION = "rule-classifier-1.0.0"

_TOKEN = re.compile(r"[a-z0-9]+")

#: How much each observable field contributes. Question text is weighted above section and
#: form context because a section can hold heterogeneous items; these are engineering
#: weights for routing, not scientific claims (DL-027).
_FIELD_WEIGHTS: dict[str, float] = {
    "text": 1.0,
    "description": 0.6,
    "component_id": 0.5,
    "section": 0.3,
    "form": 0.15,
    "instruction": 0.2,
}

#: A pattern match is stronger evidence than a token match, but is corpus-derived and can be
#: disabled for leakage control.
_PATTERN_WEIGHT = 1.5


@dataclass(frozen=True)
class RuleTrace:
    """What produced one value's score."""

    value: str
    raw_score: float
    matched_tokens: tuple[str, ...] = ()
    matched_patterns: tuple[str, ...] = ()
    matched_fields: tuple[str, ...] = ()
    supporting_item_count: int = 0


@dataclass(frozen=True)
class RuleScore:
    """The rule classifier's output for one axis."""

    axis: ClassificationAxis
    best_value: str | None
    confidence: float
    margin: float
    traces: tuple[RuleTrace, ...]
    engine_version: str = RULE_ENGINE_VERSION
    patterns_used: bool = True

    @property
    def has_evidence(self) -> bool:
        return self.best_value is not None and self.confidence > 0.0


def _observable_fields(occurrence: SourceOccurrence) -> dict[str, str]:
    """Text a classifier may look at.

    Structural context is included because the plan's Stage 6A names form and section
    context as rule inputs. Nothing here reads a reference item.
    """
    return {
        "text": occurrence.source_text_normalised or "",
        "description": occurrence.source_description or "",
        "component_id": (occurrence.source_component_id or "").replace("_", " "),
        "section": occurrence.source_section or "",
        "form": occurrence.source_form or "",
        "instruction": occurrence.source_instruction or "",
    }


def _score_value(
    evidence: AxisEvidence, fields: dict[str, str], *, use_patterns: bool
) -> RuleTrace:
    matched_tokens: set[str] = set()
    matched_patterns: list[str] = []
    matched_fields: set[str] = set()
    total = 0.0

    for field_name, text in fields.items():
        if not text:
            continue
        weight = _FIELD_WEIGHTS.get(field_name, 0.1)
        tokens = set(_TOKEN.findall(text.casefold()))
        for token in tokens & set(evidence.token_weights):
            total += evidence.token_weights[token] * weight
            matched_tokens.add(token)
            matched_fields.add(field_name)

        if use_patterns:
            for pattern in evidence.patterns:
                if pattern.search(text):
                    total += _PATTERN_WEIGHT * weight
                    matched_patterns.append(pattern.pattern)
                    matched_fields.add(field_name)

    return RuleTrace(
        value=evidence.value,
        raw_score=total,
        matched_tokens=tuple(sorted(matched_tokens)),
        matched_patterns=tuple(dict.fromkeys(matched_patterns)),
        matched_fields=tuple(sorted(matched_fields)),
        supporting_item_count=evidence.supporting_item_count,
    )


def score_axis(
    occurrence: SourceOccurrence,
    axis: ClassificationAxis,
    index: EvidenceIndex,
    *,
    use_patterns: bool | None = None,
) -> RuleScore:
    """Score every permitted value for one axis.

    ``confidence`` is the winner's share of the total score across all values — a
    normalisation that makes scores comparable across occurrences, and nothing more.
    ``margin`` is the gap to the runner-up, which is what actually distinguishes a clear
    result from a coin toss.
    """
    patterns = index.patterns_included if use_patterns is None else use_patterns
    fields = _observable_fields(occurrence)

    traces = tuple(
        _score_value(evidence, fields, use_patterns=patterns) for evidence in index.for_axis(axis)
    )
    scored = sorted(traces, key=lambda t: (-t.raw_score, t.value))
    total = sum(trace.raw_score for trace in scored)

    if not scored or total <= 0.0:
        return RuleScore(
            axis=axis,
            best_value=None,
            confidence=0.0,
            margin=0.0,
            traces=tuple(t for t in scored if t.raw_score > 0.0),
            patterns_used=patterns,
        )

    best = scored[0]
    runner_up = scored[1].raw_score if len(scored) > 1 else 0.0
    confidence = best.raw_score / total
    margin = (best.raw_score - runner_up) / best.raw_score if best.raw_score else 0.0

    return RuleScore(
        axis=axis,
        best_value=best.value,
        confidence=confidence,
        margin=margin,
        # Only contributing values are retained; a trace of 24 zero-scoring domains is noise.
        traces=tuple(t for t in scored if t.raw_score > 0.0)[:10],
        patterns_used=patterns,
    )
