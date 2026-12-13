"""D5 — temporal frame, as a structure rather than a string.

Two sentences that mean the same window are written a dozen ways. Comparing them as text
answers a question about English; comparing them as a structure answers the question D5 asks.
So both sides are parsed into the same shape:

    temporal_kind · anchor_event · lower_bound · upper_bound · unit · aggregation

**The reference side is governed.** ``Standard_Items.temporal_frame`` takes one of five values
the workbook defines — ``instant``, ``window``, ``relative_to_event``, ``maximum_over_period``,
``not_applicable`` — and ``temporal_reference`` names the anchor. Neither is inferred; both are
read.

**The source side is wording**, and only wording that says something temporal:

===============================  =============================================================
Expression                       Structure
===============================  =============================================================
"currently", "at present"        ``current``, no anchor
"ever", "in your lifetime"       ``ever``, unbounded
"at screening", "at baseline"    ``instant`` anchored on the named visit
"prior to enrolment"             ``before`` anchored on the named event
"in the last 7 days"             ``window``, lower −7 days, upper 0, anchored on *now*
"within 30 days after dosing"    ``window``, lower 0, upper +30 days, anchored on the event
"date of first dose"             ``event_date`` anchored on the named event
"worst over the past 7 days"     ``maximum_over_period``, −7 days
===============================  =============================================================

**An anchor that cannot be named leaves the frame unknown.** "Within 7 days" with nothing to
be within 7 days *of* is not a temporal frame; it is half of one. The same goes for a window
whose unit is not stated. Returning `unknown` there is the whole point of parsing into a
structure — a text comparator would have matched "7 days" against "7 days" and called it same.

**Temporal differences stay in D5.** D1's guard rule (DL-064) hands them here rather than
reporting them as concept differences, and nothing in this module reads or writes a concept
state. The traffic is one-way by construction: this module never sees D1's result.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.semantic_comparison.states import Conclusion

__all__ = [
    "D5_COMPARATOR_VERSION",
    "Aggregation",
    "TemporalExpression",
    "TemporalKind",
    "TemporalSourceView",
    "TemporalUnit",
    "compare_temporal",
    "parse_reference_temporal",
    "parse_source_temporal",
]

#: Bumped when the parse or the comparison changes. Part of the scientific policy.
D5_COMPARATOR_VERSION = "d5-temporal-frame-1.2.0"


class TemporalKind(StrEnum):
    """What shape of time the expression describes.

    The first five mirror the workbook's own ``temporal_frame`` values so the reference side
    needs no translation. ``CURRENT``, ``EVER``, ``BEFORE``, ``AFTER`` and ``EVENT_DATE`` are
    source-side shapes the workbook has no separate name for; each maps onto a workbook frame
    when the two are compared.
    """

    INSTANT = "instant"
    WINDOW = "window"
    RELATIVE_TO_EVENT = "relative_to_event"
    MAXIMUM_OVER_PERIOD = "maximum_over_period"
    NOT_APPLICABLE = "not_applicable"
    CURRENT = "current"
    EVER = "ever"
    BEFORE = "before"
    AFTER = "after"
    EVENT_DATE = "event_date"
    UNKNOWN = "unknown"


class TemporalUnit(StrEnum):
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"
    UNKNOWN = "unknown"


class Aggregation(StrEnum):
    """Whether the value describes a point or a summary over the period."""

    POINT = "point"
    MAXIMUM = "maximum"
    ANY = "any"
    UNKNOWN = "unknown"


#: Days per unit, for comparing two windows expressed in different units. Months and years are
#: nominal: a 30-day month is wrong for calendar arithmetic but right for asking whether "3
#: months" is wider than "30 days", which is the only question asked of it here.
_DAYS: dict[TemporalUnit, float] = {
    TemporalUnit.HOUR: 1 / 24,
    TemporalUnit.DAY: 1.0,
    TemporalUnit.WEEK: 7.0,
    TemporalUnit.MONTH: 30.0,
    TemporalUnit.YEAR: 365.0,
}


@dataclass(frozen=True)
class TemporalExpression:
    """One side's temporal frame, structured."""

    temporal_kind: TemporalKind = TemporalKind.UNKNOWN
    #: The event the frame is measured from, normalised for comparison. None where the frame
    #: needs no anchor (``ever``, ``current``) or where none could be established.
    anchor_event: str | None = None
    #: Offsets from the anchor, in ``unit``. Negative is before, positive is after.
    lower_bound: float | None = None
    upper_bound: float | None = None
    unit: TemporalUnit = TemporalUnit.UNKNOWN
    aggregation: Aggregation = Aggregation.UNKNOWN
    #: What was actually read, for the evidence pointer.
    quote: str | None = None
    #: Why nothing could be established. Empty where the frame parsed.
    unresolved_reason: tuple[str, ...] = ()

    @property
    def resolved(self) -> bool:
        return self.temporal_kind is not TemporalKind.UNKNOWN

    @property
    def needs_anchor(self) -> bool:
        """Whether this shape is meaningless without a named event to measure from."""
        return self.temporal_kind in {
            TemporalKind.RELATIVE_TO_EVENT,
            TemporalKind.BEFORE,
            TemporalKind.AFTER,
            TemporalKind.EVENT_DATE,
        }

    def span_days(self) -> tuple[float, float] | None:
        """The window in days, where both bounds and a unit are known."""
        if self.unit is TemporalUnit.UNKNOWN:
            return None
        if self.lower_bound is None or self.upper_bound is None:
            return None
        factor = _DAYS[self.unit]
        return self.lower_bound * factor, self.upper_bound * factor


@dataclass(frozen=True)
class TemporalSourceView:
    """What D5 may look at on the source side.

    Wording, plus the section heading and repeat context — a CRF states a field's timing in the
    visit structure far more often than in the field itself, and a section reading "Day 7
    follow-up" is temporal evidence that the field's own label does not carry.

    Deliberately **not** here: datatype, value domain, unit, applicability, classification. A
    date datatype is D4's evidence; that a field stores a date does not say what period it
    describes.
    """

    occurrence_id: str
    question_text: str | None = None
    instruction: str | None = None
    description: str | None = None
    section: str | None = None
    repeat_context: str | None = None

    @property
    def text(self) -> str:
        return " ".join(
            part for part in (self.question_text, self.description, self.instruction) if part
        )


_NORMALISE = re.compile(r"[^a-z0-9 ]+")


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", _NORMALISE.sub(" ", (text or "").casefold())).strip()


_UNIT_WORDS: dict[str, TemporalUnit] = {
    "hour": TemporalUnit.HOUR,
    "hours": TemporalUnit.HOUR,
    "day": TemporalUnit.DAY,
    "days": TemporalUnit.DAY,
    "week": TemporalUnit.WEEK,
    "weeks": TemporalUnit.WEEK,
    "month": TemporalUnit.MONTH,
    "months": TemporalUnit.MONTH,
    "year": TemporalUnit.YEAR,
    "years": TemporalUnit.YEAR,
}

#: Named study events a CRF may anchor a frame on, and the normalised anchor each maps to.
#: Study events, not concepts: the anchor is what the window is measured *from*.
_ANCHOR_WORDS: dict[str, str] = {
    "screening": "screening",
    "baseline": "baseline",
    "enrolment": "enrolment",
    "enrollment": "enrolment",
    "randomisation": "randomisation",
    "randomization": "randomisation",
    "vaccination": "vaccination",
    "dose": "vaccination",
    "dosing": "vaccination",
    "first dose": "vaccination",
    "study vaccine": "vaccination",
    "challenge": "challenge",
    "discharge": "discharge",
    "withdrawal": "withdrawal",
    "visit": "visit",
    "sample collection": "sample_collection",
    "onset": "onset",
    "birth": "birth",
}

_UNBOUNDED = ("ever", "in your lifetime", "at any time in the past", "any time previously")
_CURRENT = ("currently", "at present", "right now", "at the moment", "at this time", "today")
_MAXIMUM = ("worst", "maximum", "highest", "peak", "greatest")
_ANY = ("any", "at least once", "on any day")


@lru_cache(maxsize=4096)
def _anchor_in(text: str) -> str | None:
    """The longest named study event in the text, or None.

    Memoised: the same section heading is parsed once per candidate pair, and the parse is
    pure. An in-process memo is the right size — the work is a regex scan, and a disk cache
    would cost more to consult than to redo.
    """
    hits = [
        anchor
        for word, anchor in _ANCHOR_WORDS.items()
        if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text)
    ]
    if not hits:
        return None
    # Longest matching *word*, so "first dose" beats "dose" and "sample collection" beats
    # nothing else claiming the phrase.
    best = max(
        (
            word
            for word in _ANCHOR_WORDS
            if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text)
        ),
        key=len,
    )
    return _ANCHOR_WORDS[best]


@lru_cache(maxsize=4096)
def _candidate_anchors(text: str) -> tuple[str, ...]:
    """Every distinct study event the text mentions.

    More than one means the frame is not established (DL-073, defect 4). A mention is not an
    anchor: "agrees to abstain before vaccination", assessed at screening, mentions two events
    and is anchored on one of them, and the wording does not say which.
    """
    found = {
        anchor
        for word, anchor in _ANCHOR_WORDS.items()
        if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text)
    }
    return tuple(sorted(found))


def _unambiguous_anchor(text: str, scope: str) -> tuple[str | None, tuple[str, ...]]:
    """The anchor, where the *whole* text names exactly one study event.

    ``scope`` is the fragment the anchoring construction captured; ``text`` is everything.
    Both matter: the scope says which event the construction points at, and the whole text says
    whether any other event is in play. Disagreement between them is ambiguity.
    """
    candidates = _candidate_anchors(text)
    if len(candidates) > 1:
        return None, candidates
    return _anchor_in(scope) or _anchor_in(text), candidates


def _unit_of(word: str) -> TemporalUnit:
    return _UNIT_WORDS.get(word, TemporalUnit.UNKNOWN)


_PAST_WINDOW = re.compile(
    r"(?:in|over|during|within|for) the (?:last|past|previous) (\d+) ([a-z]+)"
)
_PREVIOUS_N = re.compile(r"(?:previous|last|past) (\d+) ([a-z]+)")
_WITHIN_BEFORE = re.compile(r"within (\d+) ([a-z]+) (?:before|prior to|preceding) ")
_WITHIN_AFTER = re.compile(r"within (\d+) ([a-z]+) (?:after|following|post) ")
_BEFORE = re.compile(r"(?:prior to|before|preceding) ([a-z ]{3,40})")
_AFTER = re.compile(r"(?:after|following|since) ([a-z ]{3,40})")
_AT_EVENT = re.compile(r"\bat ([a-z ]{3,30})")
_DATE_OF = re.compile(r"\bdate (?:and time )?of ([a-z ]{3,40})")


def parse_source_temporal(view: TemporalSourceView) -> TemporalExpression:
    """Structure the source's temporal frame from wording, or say why it cannot be.

    Patterns are tried most specific first. An expression that names a period but no anchor,
    or an anchor this module does not recognise as a study event, resolves to ``unknown``
    rather than to a half-built frame — a frame missing its anchor compares equal to any other
    frame missing its anchor, which is worse than admitting ignorance.
    """
    text = _clean(view.text)
    context = _clean(" ".join(part for part in (view.section, view.repeat_context) if part))
    both = f"{text} {context}".strip()
    if not both:
        return TemporalExpression(
            unresolved_reason=(
                "the source carries no text from which a temporal frame could be read",
            )
        )

    aggregation = Aggregation.MAXIMUM if any(w in text for w in _MAXIMUM) else Aggregation.UNKNOWN

    # -- "worst over the past 7 days" / "in the last 7 days" -----------------------------
    for pattern in (_PAST_WINDOW, _PREVIOUS_N):
        found = pattern.search(text)
        if found:
            unit = _unit_of(found.group(2))
            if unit is TemporalUnit.UNKNOWN:
                return TemporalExpression(
                    unresolved_reason=(
                        f"the source names a period of {found.group(1)} {found.group(2)!r}, "
                        "which is not a recognised time unit",
                    ),
                    quote=found.group(0),
                )
            kind = (
                TemporalKind.MAXIMUM_OVER_PERIOD
                if aggregation is Aggregation.MAXIMUM
                else TemporalKind.WINDOW
            )
            return TemporalExpression(
                temporal_kind=kind,
                # A "last N days" window is measured from now, which is the moment of
                # completion. Named so it compares against another now-anchored window and
                # not against one anchored on a study event.
                anchor_event="completion",
                lower_bound=-float(found.group(1)),
                upper_bound=0.0,
                unit=unit,
                aggregation=aggregation if aggregation is Aggregation.MAXIMUM else Aggregation.ANY,
                quote=found.group(0),
            )

    # -- "within 7 days before/after <event>" -------------------------------------------
    for pattern, sign in ((_WITHIN_BEFORE, -1.0), (_WITHIN_AFTER, 1.0)):
        found = pattern.search(text)
        if found:
            unit = _unit_of(found.group(2))
            anchor, candidates = _unambiguous_anchor(both, found.group(0))
            if unit is TemporalUnit.UNKNOWN or anchor is None:
                return TemporalExpression(
                    unresolved_reason=(
                        "the source names a bounded period but "
                        + (
                            "the unit is not recognised"
                            if unit is TemporalUnit.UNKNOWN
                            else f"the text mentions {len(candidates)} study events "
                            f"({', '.join(candidates)}) and does not say which the period is "
                            "measured from"
                            if len(candidates) > 1
                            else "no named study event to measure it from"
                        ),
                    ),
                    quote=found.group(0),
                )
            magnitude = float(found.group(1))
            return TemporalExpression(
                temporal_kind=TemporalKind.WINDOW,
                anchor_event=anchor,
                lower_bound=sign * magnitude if sign < 0 else 0.0,
                upper_bound=0.0 if sign < 0 else magnitude,
                unit=unit,
                aggregation=Aggregation.ANY,
                quote=found.group(0),
            )

    # -- "ever" ---------------------------------------------------------------------------
    if any(marker in text for marker in _UNBOUNDED):
        return TemporalExpression(
            temporal_kind=TemporalKind.EVER,
            aggregation=Aggregation.ANY,
            quote=next(marker for marker in _UNBOUNDED if marker in text),
        )

    # -- "currently" -----------------------------------------------------------------------
    if any(marker in text for marker in _CURRENT):
        return TemporalExpression(
            temporal_kind=TemporalKind.CURRENT,
            aggregation=Aggregation.POINT,
            quote=next(marker for marker in _CURRENT if marker in text),
        )

    # -- "date of <event>" -------------------------------------------------------------
    found = _DATE_OF.search(text)
    if found:
        anchor, candidates = _unambiguous_anchor(both, found.group(1))
        if anchor is None:
            return TemporalExpression(
                unresolved_reason=(
                    (
                        f"the source records a date but the text mentions {len(candidates)} "
                        f"study events ({', '.join(candidates)}), so which one it dates is not "
                        "established"
                    )
                    if len(candidates) > 1
                    else (
                        f"the source records the date of {found.group(1).strip()!r}, which is "
                        "not a study event this comparator can name"
                    ),
                ),
                quote=found.group(0),
            )
        return TemporalExpression(
            temporal_kind=TemporalKind.EVENT_DATE,
            anchor_event=anchor,
            aggregation=Aggregation.POINT,
            quote=found.group(0),
        )

    # -- "prior to <event>" / "after <event>" ------------------------------------------
    for pattern, kind in ((_BEFORE, TemporalKind.BEFORE), (_AFTER, TemporalKind.AFTER)):
        found = pattern.search(text)
        if found:
            anchor, candidates = _unambiguous_anchor(both, found.group(1))
            if anchor is None:
                return TemporalExpression(
                    unresolved_reason=(
                        (
                            f"the source frames the value relative to an event, but the text "
                            f"mentions {len(candidates)} study events "
                            f"({', '.join(candidates)}) and does not say which is the frame"
                        )
                        if len(candidates) > 1
                        else (
                            f"the source frames the value relative to "
                            f"{found.group(1).strip()!r}, which is not a study event this "
                            "comparator can name"
                        ),
                    ),
                    quote=found.group(0),
                )
            return TemporalExpression(
                temporal_kind=kind,
                anchor_event=anchor,
                aggregation=Aggregation.ANY,
                quote=found.group(0),
            )

    # -- "at screening" / "at baseline", including from the section heading -------------
    found = _AT_EVENT.search(both)
    if found:
        anchor, candidates = _unambiguous_anchor(both, found.group(1))
        if anchor is None and len(candidates) > 1:
            return TemporalExpression(
                unresolved_reason=(
                    f"the source text mentions {len(candidates)} study events "
                    f"({', '.join(candidates)}); which one frames the field is not established",
                ),
                quote=found.group(0),
            )
        if anchor is not None:
            return TemporalExpression(
                temporal_kind=TemporalKind.INSTANT,
                anchor_event=anchor,
                aggregation=Aggregation.POINT,
                quote=found.group(0),
            )

    return TemporalExpression(
        unresolved_reason=(
            "the source states no temporal expression this comparator recognises; a CRF "
            "field's timing usually lives in the visit structure rather than its metadata",
        )
    )


def parse_reference_temporal(frame: str | None, reference: str | None) -> TemporalExpression:
    """Structure the reference item's declared frame.

    Read, not inferred. ``temporal_frame`` is a governed value and ``temporal_reference`` names
    the anchor in prose; where the prose names no event this module recognises, the anchor is
    left unset and the comparison that needs one will decline.
    """
    declared = (frame or "").strip().casefold()
    if not declared:
        return TemporalExpression(
            unresolved_reason=("the reference item declares no temporal frame",)
        )
    try:
        kind = TemporalKind(declared)
    except ValueError:
        return TemporalExpression(
            unresolved_reason=(
                f"the reference item declares temporal frame {declared!r}, which this "
                "comparator has no structure for",
            ),
            quote=declared,
        )

    cleaned_reference = _clean(reference) if reference else ""
    # A placeholder is not an event. Reading "visit" out of "Named visit/assessment" and
    # comparing it against a source anchored on screening would compare a specific event with
    # a slot (DL-072, defect 2).
    placeholder = any(marker.strip() in cleaned_reference for marker in _PLACEHOLDER_ANCHORS)
    anchor = None if placeholder else (_anchor_in(cleaned_reference) or None)
    aggregation = (
        Aggregation.MAXIMUM
        if kind is TemporalKind.MAXIMUM_OVER_PERIOD
        else Aggregation.POINT
        if kind is TemporalKind.INSTANT
        else Aggregation.ANY
    )
    return TemporalExpression(
        temporal_kind=kind,
        anchor_event=anchor,
        aggregation=aggregation,
        quote=f"{declared} / {reference}" if reference else declared,
        unresolved_reason=(
            (
                f"the reference temporal reference {reference!r} is a placeholder rather than "
                "a named study event, so the anchor cannot be compared",
            )
            if placeholder
            else ()
        ),
    )


#: Source shapes that realise a reference frame, so the comparison reasons about one
#: vocabulary.
#:
#: The workbook's own usage settles what separates ``instant`` from ``relative_to_event``, and
#: it is not two shapes of time: of its 18 ``instant`` items **none** carries a
#: ``temporal_reference``, and of its 74 ``relative_to_event`` items **all 74** do. The
#: distinction is *anchored or not* (DL-072, defect 1).
#:
#: This parser produces a source ``instant`` only from an ``at <event>`` match, so a source
#: ``instant`` is always anchored and realises ``relative_to_event``. It is ``current``,
#: which carries no anchor, that realises ``instant``. A field recording the **date of** a
#: named event is likewise a time located by reference to that event.
_SOURCE_TO_REFERENCE_KIND: dict[TemporalKind, TemporalKind] = {
    TemporalKind.CURRENT: TemporalKind.INSTANT,
    TemporalKind.INSTANT: TemporalKind.RELATIVE_TO_EVENT,
    TemporalKind.EVENT_DATE: TemporalKind.RELATIVE_TO_EVENT,
    TemporalKind.BEFORE: TemporalKind.RELATIVE_TO_EVENT,
    TemporalKind.AFTER: TemporalKind.RELATIVE_TO_EVENT,
    TemporalKind.WINDOW: TemporalKind.WINDOW,
    TemporalKind.MAXIMUM_OVER_PERIOD: TemporalKind.MAXIMUM_OVER_PERIOD,
    TemporalKind.EVER: TemporalKind.WINDOW,
}

#: Words the workbook uses to say "whichever one this is" rather than to name an event.
#: "Named visit/assessment" and "Age at a stated reference date" are placeholders; a specific
#: source anchor compared against one establishes nothing (DL-072, defect 2).
_PLACEHOLDER_ANCHORS: tuple[str, ...] = ("named ", "a stated ", "scheduled ")


def compare_temporal(
    source: TemporalExpression, reference: TemporalExpression
) -> tuple[Conclusion, str, str | None]:
    """Compare two structured frames. Returns the conclusion, a reason and a rule id."""
    if reference.temporal_kind is TemporalKind.NOT_APPLICABLE:
        return (
            Conclusion.NOT_APPLICABLE,
            "the reference item declares its temporal frame not applicable",
            "D5-C01",
        )
    if not source.resolved or not reference.resolved:
        return (Conclusion.UNKNOWN, "one side has no structured temporal frame", None)

    if reference.needs_anchor and reference.anchor_event is None:
        return (
            Conclusion.UNKNOWN,
            f"the reference frame is {reference.temporal_kind.value!r}, which is measured from "
            "an event, and its temporal reference names none this comparator recognises",
            "D5-C02",
        )

    # `ever` is unbounded: anything the reference bounds is narrower, and vice versa.
    if source.temporal_kind is TemporalKind.EVER:
        if reference.temporal_kind in {TemporalKind.WINDOW, TemporalKind.MAXIMUM_OVER_PERIOD}:
            return (
                Conclusion.DIFFERENT,
                "the source asks about any time ever while the reference item states a bounded "
                "period, so the source admits observations the reference frame excludes",
                "D5-C03",
            )
        return (
            Conclusion.UNKNOWN,
            "an unbounded source frame against a point reference frame",
            "D5-C04",
        )

    mapped = _SOURCE_TO_REFERENCE_KIND.get(source.temporal_kind, TemporalKind.UNKNOWN)
    if mapped is not reference.temporal_kind:
        return (
            Conclusion.DIFFERENT,
            f"the source frame is {source.temporal_kind.value!r} and the reference frame is "
            f"{reference.temporal_kind.value!r}: different shapes of time",
            "D5-C05",
        )

    if source.anchor_event is not None and reference.anchor_event is not None:
        if source.anchor_event != reference.anchor_event:
            return (
                Conclusion.DIFFERENT,
                f"both sides state a period but measure it from different events: source "
                f"{source.anchor_event!r}, reference {reference.anchor_event!r}",
                "D5-C06",
            )
    elif reference.needs_anchor or source.needs_anchor:
        return (
            Conclusion.UNKNOWN,
            "the frames share a shape but only one side names the event it is measured from",
            "D5-C07",
        )

    source_span = source.span_days()
    reference_span = reference.span_days()
    if source_span is not None and reference_span is not None:
        if source_span == reference_span:
            return (
                Conclusion.SAME,
                "the frames span the same period from the same event",
                "D5-C08",
            )
        if source_span[0] >= reference_span[0] and source_span[1] <= reference_span[1]:
            return (
                Conclusion.SOURCE_NARROWER,
                f"the source period {source_span} lies inside the reference period "
                f"{reference_span}, in days from the same event",
                "D5-C09",
            )
        return (
            Conclusion.DIFFERENT,
            f"the source period {source_span} is not contained in the reference period "
            f"{reference_span}",
            "D5-C10",
        )

    if reference_span is None and source_span is not None:
        return (
            Conclusion.UNKNOWN,
            "the source states a bounded period and the reference item states its frame "
            "without bounds, so containment cannot be decided",
            "D5-C11",
        )

    return (
        Conclusion.SAME,
        f"both sides state a {reference.temporal_kind.value!r} frame"
        + (f" anchored on {reference.anchor_event!r}" if reference.anchor_event else ""),
        "D5-C12",
    )


def temporal_evidence(
    source: TemporalExpression, reference: TemporalExpression, occurrence_id: str, standard_id: str
) -> tuple[EvidencePointer, ...]:
    """Both sides' quotes, for the audit trail."""
    pointers = []
    if source.quote:
        pointers.append(
            EvidencePointer(
                side="source",
                attribute="source_text_original",
                quote=source.quote[:160],
                locator=occurrence_id,
            )
        )
    if reference.quote:
        pointers.append(
            EvidencePointer(
                side="reference",
                attribute="temporal_frame",
                quote=reference.quote[:160],
                locator=standard_id,
            )
        )
    return tuple(pointers)
