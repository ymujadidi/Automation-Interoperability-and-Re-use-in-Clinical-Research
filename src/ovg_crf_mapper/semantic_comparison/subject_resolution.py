"""Resolve the subject of a source occurrence from usage context, under strict conditions.

A CRF does not record whose observation a field is. The reference model does — 126 of 140
items state `participant`, the rest `study`, `product`, `sample`, `site` or `staff`.

The approved reading (DL-054) permits *one* inference and fences it carefully:

    If the source form is **explicitly** a single-participant CRF, and no source field,
    section, profile or instruction indicates another subject, resolve the source subject to
    `participant` with evidence source `usage_context`.

Three fences, all of which matter:

* **Explicit only.** The single-participant property is a declaration on the source package,
  like `external_rules_expected`. It is never inferred from the file looking like a CRF. An
  undeclared package resolves nothing.
* **Explicit source evidence wins.** A field that names a specimen, a fetus, a parent, a
  product, a site, staff or another person is about that entity, whatever the form is. Those
  do not fall back to `participant`; they resolve to `unknown`, because knowing it is *not*
  the participant is not the same as knowing what it is.
* **Ambiguity stays unknown.** This resolves a subject or it declines. It never guesses.
"""

from __future__ import annotations

import re
from enum import StrEnum

from ovg_crf_mapper.contracts.base import Contract

__all__ = [
    "OTHER_ENTITY_MARKERS",
    "SUBJECT_POLICY_VERSION",
    "SubjectResolution",
    "SubjectScope",
    "resolve_source_subject",
]

#: Bumped when the markers or the rule change. Travels with every resolution.
SUBJECT_POLICY_VERSION = "subject-usage-context-DL054-1"

#: The reference model's own word for a participant-level observation.
PARTICIPANT = "participant"


class SubjectScope(StrEnum):
    """What the source owner declares about whose data the form records. Pipeline-owned."""

    #: Every value-bearing field is about one enrolled participant, unless it says otherwise.
    SINGLE_PARTICIPANT = "single_participant"
    #: The form records something else, or several entities. No inference is made.
    OTHER = "other"
    #: Nothing was declared. The honest default; resolves nothing.
    UNKNOWN = "unknown"


#: Words that indicate the occurrence concerns an identifiable entity other than the
#: participant. DL-054 names specimen, fetus, parent, product, site, staff and another
#: person; the patterns below cover those and their ordinary synonyms in CRF wording.
#:
#: A hit does **not** resolve the subject to that entity — it only blocks the participant
#: default. Deciding what the subject *is* would need evidence the CRF does not carry.
OTHER_ENTITY_MARKERS: dict[str, tuple[str, ...]] = {
    "specimen": (
        r"\bspecimen\b",
        r"\bsample\b",
        r"\baliquot\b",
        r"\bvial\b",
        r"\bswab\b",
        r"\bisolate\b",
    ),
    "fetus": (r"\bfetus\b", r"\bfoetus\b", r"\bfoetal\b", r"\bfetal\b", r"\bneonat\w*\b"),
    "parent": (
        r"\bparent\b",
        r"\bmother\b",
        r"\bfather\b",
        r"\bguardian\b",
        r"\bcaregiver\b",
    ),
    "product": (
        r"\bbatch\b",
        r"\blot number\b",
        r"\bmanufactur\w*\b",
        r"\bexpiry\b",
        r"\bvial number\b",
    ),
    "site": (r"\bsite\b", r"\bcentre\b", r"\bcenter\b", r"\binstitution\b"),
    "staff": (
        r"\binvestigator\b",
        r"\bassessor\b",
        r"\bnurse\b",
        r"\bclinician\b",
        r"\bstaff\b",
        r"\bdelegat\w*\b",
    ),
    "another_person": (r"\bcontact\b", r"\bpartner\b", r"\bhousehold\b", r"\bnext of kin\b"),
}

_COMPILED: dict[str, tuple[re.Pattern[str], ...]] = {
    entity: tuple(re.compile(p, re.IGNORECASE) for p in patterns)
    for entity, patterns in OTHER_ENTITY_MARKERS.items()
}


class SubjectResolution(Contract):
    """What the source subject was resolved to, and on what basis."""

    #: `participant`, or None where nothing could be resolved.
    subject: str | None = None
    policy_version: str = SUBJECT_POLICY_VERSION
    #: Entities the source text pointed at, where any. Blocks the participant default.
    other_entities_detected: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()

    @property
    def resolved(self) -> bool:
        return self.subject is not None


def _scan(text: str) -> tuple[list[str], list[str]]:
    """Which other-entity markers fire on this text, and what matched."""
    entities: list[str] = []
    hits: list[str] = []
    for entity, patterns in _COMPILED.items():
        for pattern in patterns:
            match = pattern.search(text)
            if match:
                hits.append(f"{entity}:{match.group(0)}")
                if entity not in entities:
                    entities.append(entity)
                break
    return entities, hits


def resolve_source_subject(
    *,
    scope: SubjectScope,
    source_text: str | None = None,
    section: str | None = None,
    instruction: str | None = None,
    profile_values: tuple[str, ...] = (),
) -> SubjectResolution:
    """Resolve the subject of one occurrence, or decline.

    Every text the source offers is scanned, not just the question wording: DL-054 names
    field, section, profile and instruction, because a section heading like "Sample
    collection" makes its fields about the specimen regardless of how each is worded.
    """
    if scope is not SubjectScope.SINGLE_PARTICIPANT:
        return SubjectResolution(
            subject=None,
            evidence=(
                f"the source package declares subject scope {scope.value!r}; the participant "
                "reading requires an explicit single-participant declaration",
            ),
        )

    haystack = "  ".join(
        part for part in (source_text, section, instruction, *profile_values) if part
    )
    entities, hits = _scan(haystack)

    if entities:
        return SubjectResolution(
            subject=None,
            other_entities_detected=tuple(entities),
            evidence=(
                "explicit source evidence overrides the form-level context: this occurrence "
                f"names {', '.join(entities)}",
                *sorted(hits),
                "the subject is therefore not defaulted to participant, and what it is "
                "instead cannot be established from the metadata",
            ),
        )

    return SubjectResolution(
        subject=PARTICIPANT,
        evidence=(
            "the source package declares a single-participant CRF",
            "no field, section, instruction or profile value names another entity",
        ),
    )
