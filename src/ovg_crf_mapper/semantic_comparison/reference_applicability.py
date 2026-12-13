"""Interpret the reference model's applicability prose, conservatively and versioned.

Every one of the 140 workbook items states its applicability as a sentence. DL-049 approves
reading *some* of those sentences, and is explicit that the licence is narrow.

Three classes:

``generic_scope``
    The sentence asserts only that the item applies where its own proposition is collected.
    "Where date of birth is collected." It imposes no additional participant-level restriction
    beyond the reference proposition itself.

``explicit_condition``
    The sentence carries a meaningful temporal, event, procedural or population restriction.
    "For each protocol-defined period in which injection-site pain is solicited." DL-049 says
    these must be *structurally* interpreted where supported, or remain unknown. Nothing here
    supports structural interpretation of a natural-language condition, so they remain unknown.

``unresolved``
    Anything the classifier cannot place confidently. Also unknown.

The markers below are derived from DL-049's own four categories — temporal, event, procedural,
population — and were written before the classifier was run against anything. **They were not
adjusted to improve agreement with the development gold**, which DL-049 forbids and which
would in any case be fitting a rule to the data it is meant to be judged on. Where the
classifier resolves less than an adjudicator would, that is the intended direction of error.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract

__all__ = [
    "REFERENCE_APPLICABILITY_POLICY_VERSION",
    "ReferenceApplicability",
    "ReferenceApplicabilityClass",
    "interpret_reference_applicability",
]

#: Bumped whenever the markers or the classes change. Travels with every interpretation, so a
#: stored D6 assessment stays traceable to the reading that produced it.
REFERENCE_APPLICABILITY_POLICY_VERSION = "reference-applicability-DL049-1"


class ReferenceApplicabilityClass(StrEnum):
    """How a reference item's applicability sentence is read. Pipeline-owned."""

    GENERIC_SCOPE = "generic_scope"
    EXPLICIT_CONDITION = "explicit_condition"
    UNRESOLVED = "unresolved"


#: Restriction markers, grouped by DL-049's categories. A hit puts the sentence in
#: `explicit_condition`, whatever else it looks like: over-classifying as explicit costs an
#: `unknown`, while under-classifying would assert a comparison the evidence does not support.
_RESTRICTION_MARKERS: dict[str, tuple[str, ...]] = {
    "temporal": (
        r"\bprotocol[- ]defined\b",
        r"\bprotocol[- ]specified\b",
        r"\bscheduled\b",
        r"\bperiod\b",
        r"\bvisit\b",
        r"\bprior\b",
        r"\bprevious(ly)?\b",
        r"\bafter\b",
        r"\bbefore\b",
        r"\bduring\b",
        r"\bat each\b",
        r"\bfollow[- ]up\b",
        r"\bbaseline\b",
    ),
    "event": (
        r"\bhas occurred\b",
        r"\bhas been\b",
        r"\boccurs\b",
        r"\bif\b",
        r"\brecorded (protocol )?deviation\b",
        r"\bwithdrawal\b",
        r"\bdiscontinuation\b",
        r"\breported\b",
        r"\bconfirmed\b",
    ),
    "procedural": (
        r"\bsolicited\b",
        r"\bnamed\b",
        r"\bseparately from\b",
        r"\brequiring\b",
        r"\brequired for\b",
        r"\bunscheduled\b",
    ),
    "population": (
        r"\bchildbearing\b",
        r"\bfemale\b",
        r"\bmale\b",
        r"\bpregnan\w*\b",
        r"\bparticipants? who\b",
        r"\bonly\b",
        r"\bcohort\b",
    ),
}

#: An enabling frame: the sentence says the item applies wherever its proposition is captured.
#: Anchored at the start, because a restriction that follows is caught by the markers above.
_ENABLING_FRAME = re.compile(
    r"^\s*(where|when|for (a|an|each|the)|at a|one)\b",
    re.IGNORECASE,
)

#: Verbs that mean "this proposition is being captured" rather than "this event happened".
_CAPTURE_VERB = re.compile(
    r"\b(collected|recorded|measured|derived|calculated|assessed|assigned|exposes|"
    r"captured|documented|available)\b",
    re.IGNORECASE,
)


class ReferenceApplicability(Contract):
    """One reference item's applicability, as read.

    The original sentence is preserved beside the reading. DL-049 requires it: a stored D6
    assessment must remain checkable against what the workbook actually said, not only
    against what the classifier made of it.
    """

    #: The workbook sentence, verbatim.
    original_reference_applicability: str | None = None
    interpretation_class: ReferenceApplicabilityClass
    interpretation_policy_version: str = REFERENCE_APPLICABILITY_POLICY_VERSION
    #: Why this class: which markers fired, or which frame matched.
    evidence: tuple[str, ...] = ()
    #: The restriction categories detected, for reporting which kinds of condition dominate.
    restriction_categories: tuple[str, ...] = Field(default=())

    @property
    def is_generic_scope(self) -> bool:
        return self.interpretation_class is ReferenceApplicabilityClass.GENERIC_SCOPE


def interpret_reference_applicability(text: str | None) -> ReferenceApplicability:
    """Classify one applicability sentence.

    An absent sentence is ``unresolved``, never ``generic_scope``: silence about a condition
    is not a statement that there is none.
    """
    raw = (text or "").strip()
    if not raw:
        return ReferenceApplicability(
            original_reference_applicability=None,
            interpretation_class=ReferenceApplicabilityClass.UNRESOLVED,
            evidence=("the reference item states no applicability",),
        )

    hits: list[str] = []
    categories: list[str] = []
    for category, patterns in _RESTRICTION_MARKERS.items():
        for pattern in patterns:
            match = re.search(pattern, raw, re.IGNORECASE)
            if match:
                hits.append(f"{category}:{match.group(0).strip()}")
                if category not in categories:
                    categories.append(category)

    if hits:
        return ReferenceApplicability(
            original_reference_applicability=raw,
            interpretation_class=ReferenceApplicabilityClass.EXPLICIT_CONDITION,
            evidence=tuple(sorted(hits)),
            restriction_categories=tuple(categories),
        )

    frame = _ENABLING_FRAME.match(raw)
    verb = _CAPTURE_VERB.search(raw)
    if frame and verb:
        return ReferenceApplicability(
            original_reference_applicability=raw,
            interpretation_class=ReferenceApplicabilityClass.GENERIC_SCOPE,
            evidence=(
                f"enabling frame: {frame.group(0).strip()!r}",
                f"capture verb: {verb.group(0)!r}",
                "no temporal, event, procedural or population restriction detected",
            ),
        )

    return ReferenceApplicability(
        original_reference_applicability=raw,
        interpretation_class=ReferenceApplicabilityClass.UNRESOLVED,
        evidence=(
            "no restriction marker fired, but the sentence does not match an enabling "
            "frame with a capture verb either",
        ),
    )
