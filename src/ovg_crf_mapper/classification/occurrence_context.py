"""Structural use context, which outranks wording for procedural role.

Two approved readings live here.

**DL-051 — procedural role is occurrence-contextual, not lexical.** `role` is defined as where
and how the occurrence is used in the study process, so the study process is the evidence.
The precedence is:

    explicit occurrence/event context  >  explicit section role  >  explicit form role
                                                                 >  item wording

Wording is the fallback, not the primary signal, wherever structural context exists. A
screening-form occurrence does not become `vaccination` because its text contains "vaccine".
Conflicting lexical evidence is **preserved as a finding**, never silently discarded — a
curator seeing "structural context says screening, wording says vaccination" is being told
something worth knowing.

**DL-053 — historical vaccination versus current administration.** A field recording a *prior*
vaccination is history, not administration in this study, whatever the words "vaccine", "dose"
and "date" suggest. The cue set is semantic and deliberately **not** tied to any variable
naming convention: rules keyed to `sc_cha_*` would work on exactly one form and silently fail
on the next.

The signal here *suppresses* a current-administration reading; it never asserts a replacement.
Blocking a wrong answer is supported by the evidence. Choosing the right one from the same
evidence is not, so where suppression leaves nothing confident the case goes to review.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence

__all__ = [
    "CONTEXT_POLICY_VERSION",
    "ContextEvidenceLevel",
    "HistoricalVaccinationSignal",
    "RoleContext",
    "historical_vaccination_signal",
    "resolve_role_from_context",
]

#: Bumped when the precedence or the cue sets change. Travels with every classification.
CONTEXT_POLICY_VERSION = "occurrence-context-DL051-DL053-1"


class ContextEvidenceLevel(StrEnum):
    """Which level of DL-051's precedence supplied the role. Pipeline-owned."""

    OCCURRENCE_EVENT = "occurrence_event_context"
    SECTION = "explicit_section_role"
    FORM = "explicit_form_role"
    WORDING = "item_wording"
    NONE = "no_context"


def _normalise(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).strip()


class RoleContext(Contract):
    """The role the occurrence's structural context supports, and at which level."""

    role: str | None = None
    level: ContextEvidenceLevel = ContextEvidenceLevel.NONE
    policy_version: str = CONTEXT_POLICY_VERSION
    evidence: tuple[str, ...] = ()
    #: Roles the wording pointed at instead. Preserved as a finding (DL-051), never applied.
    conflicting_lexical_roles: tuple[str, ...] = ()

    @property
    def resolved(self) -> bool:
        return self.role is not None


def _match_role(text: str | None, permitted: frozenset[str]) -> str | None:
    """A permitted role named by this text.

    Matched on whole normalised tokens, so a section called "Screening" resolves `screening`
    while a sentence merely mentioning screening in passing does not.
    """
    normalised = _normalise(text)
    if not normalised:
        return None
    tokens = set(normalised.split())
    for value in sorted(permitted):
        words = _normalise(value).split()
        if words and set(words) <= tokens:
            return value
    return None


def resolve_role_from_context(
    occurrence: SourceOccurrence,
    permitted_roles: frozenset[str],
    *,
    lexical_candidate: str | None = None,
) -> RoleContext:
    """Resolve `role` from structural context, in DL-051's precedence order.

    ``lexical_candidate`` is what the wording-based classifier proposed. It is used only to
    record a conflict; it never overrides a structural answer.
    """
    levels: tuple[tuple[ContextEvidenceLevel, str | None, str], ...] = (
        (
            ContextEvidenceLevel.OCCURRENCE_EVENT,
            occurrence.source_repeat_context,
            "repeat/event context",
        ),
        (ContextEvidenceLevel.SECTION, occurrence.source_section, "section"),
        (ContextEvidenceLevel.FORM, occurrence.source_form, "form"),
    )

    for level, text, label in levels:
        matched = _match_role(text, permitted_roles)
        if matched is None:
            continue
        conflicts = (
            (lexical_candidate,) if lexical_candidate and lexical_candidate != matched else ()
        )
        evidence = [f"{label} {text!r} names the role {matched!r}"]
        if conflicts:
            evidence.append(
                f"item wording pointed at {conflicts[0]!r}; structural context takes "
                "precedence (DL-051) and the lexical reading is retained as a finding"
            )
        return RoleContext(
            role=matched,
            level=level,
            evidence=tuple(evidence),
            conflicting_lexical_roles=conflicts,
        )

    return RoleContext(
        role=None,
        level=ContextEvidenceLevel.NONE,
        evidence=("no occurrence, section or form context names a permitted role",),
    )


#: Cues that the field records a *prior* vaccination rather than one given in this study.
#: Semantic, not naming-convention based (DL-053).
_HISTORY_CUES: tuple[str, ...] = (
    r"\bprior\b",
    r"\bprevious(ly)?\b",
    r"\bhistor(y|ical)\b",
    r"\blast dose received\b",
    r"\bpreviously vaccinated\b",
    r"\bpreviously received\b",
    r"\bever received\b",
    r"\bpast\b",
    r"\balready received\b",
    r"\bhas received\b",
)

#: Contexts in which a vaccination field is being recorded *about* the participant's past.
_HISTORY_CONTEXTS: tuple[str, ...] = (
    r"\bscreening\b",
    r"\bhistor(y|ical)\b",
    r"\beligibilit(y|ies)\b",
    r"\bmedical background\b",
    r"\bbaseline\b",
)

#: Words that on their own say nothing about *when* the vaccination happened. DL-053 names
#: these explicitly: they must not, by themselves, produce a current-administration reading.
_AMBIGUOUS_ALONE: tuple[str, ...] = (r"\bvaccine\b", r"\bvaccinat\w*\b", r"\bdose\b", r"\bdate\b")


class HistoricalVaccinationSignal(Contract):
    """Whether this occurrence records a prior vaccination rather than a current one."""

    is_historical: bool = False
    policy_version: str = CONTEXT_POLICY_VERSION
    #: The semantic cues that fired, verbatim.
    cues: tuple[str, ...] = ()
    #: The context that supports reading it as history.
    context_evidence: tuple[str, ...] = ()
    #: True where only the ambiguous words fired and nothing settles when it happened.
    ambiguous: bool = Field(
        default=False,
        description="Vaccination wording with no temporal cue and no history context. Review.",
    )


def historical_vaccination_signal(occurrence: SourceOccurrence) -> HistoricalVaccinationSignal:
    """Decide whether this field is about a prior vaccination.

    Requires a temporal cue **and** a history context, or an unambiguous phrase such as "last
    dose received". Vaccination wording alone is reported as ambiguous rather than resolved
    either way, which is what sends it to review.
    """
    text = " ".join(
        part
        for part in (
            occurrence.source_text_normalised or occurrence.source_text_original,
            occurrence.source_description,
            occurrence.source_instruction,
        )
        if part
    )
    context_text = " ".join(
        part for part in (occurrence.source_section, occurrence.source_form) if part
    )

    cues = [m.group(0) for p in _HISTORY_CUES if (m := re.search(p, text, re.IGNORECASE))]
    contexts = [
        m.group(0)
        for p in _HISTORY_CONTEXTS
        if (m := re.search(p, f"{text} {context_text}", re.IGNORECASE))
    ]
    vaccination_words = [
        m.group(0) for p in _AMBIGUOUS_ALONE if (m := re.search(p, text, re.IGNORECASE))
    ]

    if not vaccination_words:
        return HistoricalVaccinationSignal(is_historical=False)

    if cues and contexts:
        return HistoricalVaccinationSignal(
            is_historical=True,
            cues=tuple(sorted(set(cues))),
            context_evidence=tuple(sorted(set(contexts))),
        )

    return HistoricalVaccinationSignal(
        is_historical=False,
        cues=tuple(sorted(set(cues))),
        context_evidence=tuple(sorted(set(contexts))),
        ambiguous=True,
    )
