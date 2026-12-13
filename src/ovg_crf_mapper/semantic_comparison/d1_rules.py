"""Layer 1: deterministic concept rules.

Each rule is a scientifically defensible *generic* pattern. None of them names a variable, a
form, a study or a reference item, and none was derived from the development gold — the
families implemented here are the ones the stage specification enumerates, and the mapping
from family to workbook state is argued below rather than fitted.

**How a family maps to a state.** The workbook defines D1's states itself
(``Dimensions.verdict_meaning``)::

    same             = same phenomenon
    source_narrower  = source is a strict subcase
    overlapping      = related/conflated but neither contains the other
    different        = different phenomenon

The discriminator between ``overlapping`` and ``different`` is **entailment**, and it is the
one judgement call in this module worth stating plainly:

* Severity entails occurrence. A derived grade is computed *from* a measurement. A recorded
  reason for a state entails the state. In each case the two propositions are about the same
  phenomenon and one depends on the other, so neither contains the other and they overlap.
* A date and a count of the same event class entail nothing about each other. Neither is
  derivable from the other, and no transformation connects them. They are different
  phenomena, and `different` is sufficient for `doesNotMatch` — which is the right outcome,
  because mapping a date field onto a count item is a mapping error, not a near miss.

**What these rules must not do.** A difference that belongs to another dimension must not
reappear here (see :mod:`d1_evidence`). The rule that does the most work for correctness is
therefore ``D1-R11``, which reads a source term differing from the reference term *only* by a
subject, observation-mode, temporal or applicability marker as **the same concept**, and names
the dimension that owns the difference. Without it, "Fever in the last 7 days" against "Fever
occurrence" would be scored as a concept difference and again as a D5 difference, and the
correspondence predicates would see two problems where there is one.

**Where a family cannot be decided safely, no rule fires.** Several rules below are
deliberately conservative and will fire rarely on real data. A rule that abstains costs
coverage and falls through to `unknown`, which is safe. A rule that guesses produces a
confident wrong concept judgement, which is not.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.semantic_comparison.d1_evidence import (
    ConceptEvidence,
    normalise_concept_text,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion

__all__ = [
    "D1_RULES_VERSION",
    "RULES",
    "ConceptRule",
    "RuleFinding",
    "apply_rules",
    "declined_as_value_domain_residual",
]

#: Bumped whenever a rule is added, removed, or its reading changes. Part of the D1
#: comparator version, and so part of every cached decision's key.
D1_RULES_VERSION = "d1-deterministic-rules-1.1.0"


# --------------------------------------------------------------------------------------
# Marker vocabularies
# --------------------------------------------------------------------------------------

#: Phrases whose presence marks a difference **another dimension compares**. Grouped by
#: owner so a finding can say which dimension the difference belongs to.
#:
#: D7 is deliberately absent. The words that signal usage context — screening, safety,
#: eligibility — are the same words that name concepts ("Date of screening" is a concept,
#: not a usage marker), and a wrong strip would erase the concept rather than a modifier.
_DIMENSION_MARKERS: dict[str, tuple[str, ...]] = {
    # Bare subject nouns, not only possessive phrases. "Is the participant of childbearing
    # potential?" names a subject and does not narrow a concept; a list holding only "of the
    # participant" misses it, and D1 then reports a subject difference as a concept one.
    "D2": (
        "participant",
        "participants",
        "subject",
        "subjects",
        "patient",
        "patients",
        "participant s",
        "subject s",
    ),
    "D3": (
        "self reported",
        "self report",
        "parent reported",
        "caregiver reported",
        "investigator assessed",
        "investigator reported",
        "clinician assessed",
        "clinician reported",
        "physician assessed",
        "as measured",
        "measured by",
        "assessed by",
        "reported by",
        "observed by",
    ),
    "D5": (
        "in the last",
        "in the past",
        "over the last",
        "over the past",
        "within the last",
        "within the past",
        "during the last",
        "during the past",
        "since the last",
        "prior to",
        "at baseline",
        "at each visit",
        "at this visit",
        "at the visit",
        "post dose",
        "pre dose",
        "today",
        "yesterday",
        "at present",
        "right now",
    ),
    "D6": (
        "if applicable",
        "where applicable",
        "if yes",
        "if no",
        "only if",
        "if any",
        "if known",
    ),
}

#: Trailing unit parentheticals — "(mmHg)", "(kg)", "(degrees C)". A unit difference is D4's
#: to compare; it is stripped before two concept terms are held against each other.
_UNIT_PARENTHETICAL = re.compile(
    r"\b(?:in\s+)?\(?\b("
    r"mmhg|kg|kgs|g|mg|mcg|ug|lb|lbs|cm|m|mm|inches|in|degc|degf|celsius|fahrenheit|"
    r"c|f|bpm|percent|per cent|years|year|months|month|weeks|week|days|day|hours|hour|"
    r"minutes|minute|seconds|second|ml|l|iu|units|unit"
    r")\b\)?\s*$"
)

_OCCURRENCE_MARKERS: tuple[str, ...] = (
    "occurrence",
    "occurred",
    "occur",
    "presence",
    "present",
    "experienced",
    "experience",
    "reported",
    "any",
    "whether",
    "was there",
    "were there",
    "did you have",
    "have you had",
    "do you have",
    "yes or no",
)

_SEVERITY_MARKERS: tuple[str, ...] = (
    "severity",
    "severe",
    "how severe",
    "worst severity",
    "maximum severity",
    "intensity",
    "grade",
    "grading",
    "toxicity grade",
)

#: Nouns denoting a quantity that was measured, as opposed to a fact that was observed.
_QUANTITY_MARKERS: tuple[str, ...] = (
    "value",
    "values",
    "result",
    "results",
    "measurement",
    "measurements",
    "reading",
    "level",
    "levels",
    "concentration",
    "titre",
    "titer",
    "count per",
    "amount",
    "how much",
    "how high",
    "magnitude",
)

#: Nouns the workbook itself uses for a derived quantity, and which appear on the label or
#: definition of an item whose ``item_kind`` is ``derived_reference``.
_DERIVED_MARKERS: tuple[str, ...] = (
    "grade",
    "score",
    "index",
    "change from baseline",
    "derived",
    "total",
    "summary",
)

_DATE_MARKERS: tuple[str, ...] = (
    "date of",
    "date",
    "datetime",
    "date time",
    "when did",
    "when was",
    "time of",
    "day of",
    "start date",
    "end date",
    "onset date",
)

_COUNT_MARKERS: tuple[str, ...] = (
    "number of",
    "how many",
    "count of",
    "count",
    "total number",
    "frequency of",
    "times",
    "episodes",
)

_REASON_MARKERS: tuple[str, ...] = (
    "reason for",
    "reason",
    "why",
    "cause of",
    "primary reason",
    "specify reason",
)

_STATE_MARKERS: tuple[str, ...] = (
    "status",
    "state",
    "outcome",
    "disposition",
    "was",
    "did",
    "completed",
    "discontinued",
    "withdrawn",
    "stopped",
    "terminated",
    "ongoing",
)

#: Free-text supplement to a proposition, rather than the proposition.
_SUPPLEMENT_MARKERS: tuple[str, ...] = (
    "comment",
    "comments",
    "please explain",
    "explanation",
    "additional details",
    "additional detail",
    "additional information",
    "further details",
    "further information",
    "remarks",
    "notes",
    "note",
    "please describe",
    "describe",
    "narrative",
    "free text",
)

#: "Other, specify" is a **value-domain residual**, not a concept supplement. It is declined
#: rather than classified, because reporting it here would duplicate a D4 difference.
_VALUE_RESIDUAL_MARKERS: tuple[str, ...] = (
    "other specify",
    "if other specify",
    "other please specify",
    "please specify other",
    "other state",
    "specify other",
)


# --------------------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RuleFinding:
    """One deterministic rule's verdict, with everything an auditor needs.

    Carries the four things the stage specification requires a deterministic result to
    retain: the rule id, the source evidence, the reference evidence and the comparator
    version. ``owning_dimension`` is set only by the guard rule, where the point of the
    finding is that the difference belongs somewhere else.
    """

    rule_id: str
    family: str
    conclusion: Conclusion
    reason: str
    source_evidence: tuple[EvidencePointer, ...] = ()
    reference_evidence: tuple[EvidencePointer, ...] = ()
    owning_dimension: str | None = None
    rules_version: str = D1_RULES_VERSION

    @property
    def evidence(self) -> tuple[EvidencePointer, ...]:
        return self.source_evidence + self.reference_evidence


@dataclass(frozen=True)
class ConceptRule:
    """A named deterministic rule. Order in :data:`RULES` is its precedence."""

    rule_id: str
    family: str
    description: str
    apply: Callable[[ConceptEvidence], RuleFinding | None]


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


def _contains_phrase(term: str, phrase: str) -> bool:
    """Whole-phrase containment. ``any`` must not match inside ``company``."""
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", term) is not None


def _first_present(term: str, markers: Iterable[str]) -> str | None:
    """The longest marker present in ``term``, so "toxicity grade" beats "grade"."""
    hits = [marker for marker in markers if _contains_phrase(term, marker)]
    return max(hits, key=len) if hits else None


def _strip_units(term: str) -> str:
    previous = None
    current = term
    while previous != current:
        previous = current
        current = _UNIT_PARENTHETICAL.sub("", current).strip()
    return current


def _strip_markers(term: str, markers: Iterable[str]) -> str:
    """Remove every listed phrase and collapse the remainder."""
    out = term
    for marker in sorted(markers, key=len, reverse=True):
        out = re.sub(rf"(?<![a-z0-9]){re.escape(marker)}(?![a-z0-9])", " ", out)
    return re.sub(r"\s+", " ", out).strip()


#: Filler that carries no concept once the markers around it are gone.
_FILLER = frozenset({"of", "the", "a", "an", "for", "to", "in", "on", "at", "is", "are", "s"})


def _base_of(term: str, markers: Iterable[str]) -> str:
    """What a term is *about*, once a family's markers and filler are removed."""
    stripped = _strip_markers(_strip_units(term), markers)
    return " ".join(word for word in stripped.split() if word not in _FILLER)


def _reductions(term: str, markers: Iterable[str]) -> set[str]:
    """The bases a term could reduce to once another dimension's markers are removed."""
    marker_list = tuple(markers)
    candidates = {_base_of(term, marker_list)}
    earliest = None
    for marker in marker_list:
        match = re.search(rf"(?<![a-z0-9]){re.escape(marker)}(?![a-z0-9])", term)
        if match is not None and (earliest is None or match.start() < earliest):
            earliest = match.start()
    if earliest is not None:
        head = " ".join(word for word in term[:earliest].split() if word not in _FILLER)
        if len(head) >= 3:
            candidates.add(head)
    return {candidate for candidate in candidates if candidate}


def _shared_base(left: str, right: str) -> str | None:
    """The base both sides name, where one contains the other and it is substantive.

    A one-character or empty base is not evidence of a shared phenomenon, and a base of a
    single very common word would match almost anything, so a minimum length is required.
    """
    if not left or not right:
        return None
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    if len(shorter) < 3:
        return None
    if _contains_phrase(longer, shorter):
        return shorter
    return None


def _source_pointer(
    evidence: ConceptEvidence, attribute: str, quote: str | None
) -> EvidencePointer:
    return EvidencePointer(
        side="source",
        attribute=attribute,
        quote=(quote or "")[:200] or None,
        locator=evidence.source.component_id,
    )


def _reference_pointer(evidence: ConceptEvidence, attribute: str, quote: str) -> EvidencePointer:
    return EvidencePointer(
        side="reference",
        attribute=attribute,
        quote=quote[:200],
        locator=evidence.standard_id,
    )


def _question_pointer(evidence: ConceptEvidence) -> EvidencePointer:
    return _source_pointer(
        evidence,
        "source_text_original",
        evidence.source.question_text or evidence.source.description,
    )


def declined_as_value_domain_residual(evidence: ConceptEvidence) -> bool:
    """Whether this pair is an "other, specify" residual, which D1 declines to classify.

    Such a field captures values of the *same* phenomenon that fall outside the reference
    value set. That is a value-domain fact and D4 compares it. Reporting it as a concept
    difference would count one difference twice.
    """
    term = evidence.source.primary_term
    return any(_contains_phrase(term, marker) for marker in _VALUE_RESIDUAL_MARKERS)


# --------------------------------------------------------------------------------------
# The rules
# --------------------------------------------------------------------------------------


def _r01_governed_identity(evidence: ConceptEvidence) -> RuleFinding | None:
    """Identical governed concept: the source names the reference item's own term."""
    if not evidence.source.has_text:
        return None
    reference_forms = {
        normalise_concept_text(evidence.preferred_label),
        normalise_concept_text(evidence.canonical_name.replace("_", " ")),
    } - {""}
    for term in evidence.source.terms:
        candidate = _strip_units(term)
        if candidate in reference_forms:
            return RuleFinding(
                rule_id="D1-R01",
                family="governed_identity",
                conclusion=Conclusion.SAME,
                reason=(
                    "the source names the reference item's own governed term "
                    f"({candidate!r}), so both record the same phenomenon"
                ),
                source_evidence=(_question_pointer(evidence),),
                reference_evidence=(
                    _reference_pointer(evidence, "preferred_label", evidence.preferred_label),
                ),
            )
    return None


def _r02_governed_alias(evidence: ConceptEvidence) -> RuleFinding | None:
    """Known alias identity, by way of the workbook's governed external alignment.

    The alias is not a naming convention of this study: it is the variable name of an
    external standard that the reference item **declares** alignment to, in the workbook's
    own ``external_alignment`` column. An item that declares no alignment aliases nothing.
    """
    tokens = evidence.alignment_tokens
    if not tokens:
        return None
    component = re.sub(r"[^a-z0-9]+", "", (evidence.source.component_id or "").casefold())
    if len(component) < 3 or component not in tokens:
        return None
    return RuleFinding(
        rule_id="D1-R02",
        family="governed_alias",
        conclusion=Conclusion.SAME,
        reason=(
            f"the source field identifier {component!r} is a variable name of the external "
            f"standard this reference item declares alignment to "
            f"({evidence.external_alignment!r}), which is governed alias identity"
        ),
        source_evidence=(
            _source_pointer(evidence, "source_component_id", evidence.source.component_id),
        ),
        reference_evidence=(
            _reference_pointer(evidence, "external_alignment", evidence.external_alignment or ""),
        ),
    )


def _r11_difference_owned_by_another_dimension(
    evidence: ConceptEvidence,
) -> RuleFinding | None:
    """Same concept; the difference in wording belongs to another dimension.

    The rule that stops D1 double-counting. Where two terms are equal once subject,
    observation-mode, temporal and applicability markers are removed, the concept is the same
    and the removed marker names the dimension that should report the difference.
    """
    if not evidence.source.has_text:
        return None
    reference_term = _strip_units(evidence.reference_term)
    if not reference_term:
        return None

    every_marker = tuple(marker for markers in _DIMENSION_MARKERS.values() for marker in markers)
    reference_base = _base_of(reference_term, every_marker)
    if len(reference_base) < 3:
        return None

    for term in evidence.source.terms:
        owner = None
        for dimension, markers in _DIMENSION_MARKERS.items():
            if _first_present(term, markers):
                owner = dimension
                break
        if owner is None:
            continue
        # Two reductions, because a marker sits in two different constructions. Removing the
        # marker alone handles one embedded in the phrase ("is the *participant* of
        # childbearing potential"). Truncating at it handles a trailing qualifier, where the
        # marker heads a phrase whose complement belongs to it too ("adverse event term *in
        # the last* 7 days" — the "7 days" is the temporal frame, not part of the concept).
        if reference_base in _reductions(term, every_marker):
            marker = _first_present(term, _DIMENSION_MARKERS[owner]) or ""
            return RuleFinding(
                rule_id="D1-R11",
                family="difference_owned_elsewhere",
                conclusion=Conclusion.SAME,
                reason=(
                    f"the source and reference name the same phenomenon ({reference_base!r}); "
                    f"the wording differs only by {marker!r}, which is evidence {owner} "
                    f"compares, so D1 does not report it"
                ),
                source_evidence=(_question_pointer(evidence),),
                reference_evidence=(
                    _reference_pointer(evidence, "preferred_label", evidence.preferred_label),
                ),
                owning_dimension=owner,
            )
    return None


_SUBTYPE_LIST = re.compile(r"\(([^)]*,[^)]*)\)")


def _r03_abstract_parent_subtype(evidence: ConceptEvidence) -> RuleFinding | None:
    """The reference item is a grouping item and the source names one of its subtypes.

    Governed rather than inferred: ``item_kind`` is the workbook's statement that the item
    groups others, and the subtypes are the ones its own definition enumerates.
    """
    if evidence.item_kind != "abstract_parent" or not evidence.source.has_text:
        return None
    listed = _SUBTYPE_LIST.search(evidence.definition)
    if not listed:
        return None
    subtypes = [normalise_concept_text(part) for part in listed.group(1).split(",") if part.strip()]
    term = evidence.source.primary_term
    for subtype in subtypes:
        if subtype and _contains_phrase(term, subtype):
            return RuleFinding(
                rule_id="D1-R03",
                family="generic_versus_subtype",
                conclusion=Conclusion.SOURCE_NARROWER,
                reason=(
                    f"the reference item is a grouping item and its definition names "
                    f"{subtype!r} among the specific items that refine it; the source records "
                    f"that subtype, which is a strict subcase"
                ),
                source_evidence=(_question_pointer(evidence),),
                reference_evidence=(
                    _reference_pointer(evidence, "definition", evidence.definition),
                ),
            )
    return None


def _r04_restrictive_modifier(evidence: ConceptEvidence) -> RuleFinding | None:
    """Generic concept versus an explicitly narrower subtype, by restrictive modifier.

    Fires where the source term is the reference term with additional qualifying words in
    front of it — "serious adverse event" against "adverse event". Runs **after** the guard
    rule, so a modifier owned by another dimension has already been handled and cannot be
    mistaken for concept narrowing here.
    """
    if not evidence.source.has_text:
        return None
    reference_term = _strip_units(evidence.reference_term)
    if len(reference_term) < 4:
        return None

    every_marker = tuple(marker for markers in _DIMENSION_MARKERS.values() for marker in markers)
    for term in evidence.source.terms:
        candidate = _strip_units(term)
        if candidate == reference_term:
            continue
        # The reference term must be the **head** of the source term — the modifier in front
        # of it. Restrictive pre-modification narrows a concept ("serious adverse event" is a
        # kind of adverse event); a trailing prepositional phrase supplies context and is
        # usually another dimension's ("reason sample not collected *as per sample
        # schedule*", "age *at screening*"). Requiring the head position keeps the rule to
        # the construction that actually narrows.
        if not re.search(rf"(?<![a-z0-9]){re.escape(reference_term)}$", candidate):
            continue
        extra = candidate[: -len(reference_term)].strip()
        extra_words = [word for word in extra.split() if word not in _FILLER]
        if not extra_words:
            continue
        # A modifier another dimension owns is not concept narrowing.
        if _first_present(candidate, every_marker):
            continue
        # A supplement or a residual is a different family; leave them to their own rules.
        if _first_present(candidate, _SUPPLEMENT_MARKERS + _VALUE_RESIDUAL_MARKERS):
            continue
        return RuleFinding(
            rule_id="D1-R04",
            family="generic_versus_subtype",
            conclusion=Conclusion.SOURCE_NARROWER,
            reason=(
                f"the source names the reference concept {reference_term!r} restricted by "
                f"{' '.join(extra_words)!r}, which is a strict subcase of it"
            ),
            source_evidence=(_question_pointer(evidence),),
            reference_evidence=(
                _reference_pointer(evidence, "preferred_label", evidence.preferred_label),
            ),
        )
    return None


def _r10_supplementary_free_text(evidence: ConceptEvidence) -> RuleFinding | None:
    """A free-text supplement about the concept is not the concept.

    "Adverse event — additional comments" records commentary; the reference item records the
    adverse-event term. Different phenomena, sharing a subject matter.

    "Other, specify" is excluded on purpose: that is a value-domain residual and D4 compares
    it. See :func:`declined_as_value_domain_residual`.
    """
    if not evidence.source.has_text or declined_as_value_domain_residual(evidence):
        return None
    term = evidence.source.primary_term
    marker = _first_present(term, _SUPPLEMENT_MARKERS)
    if marker is None:
        return None
    source_base = _base_of(term, _SUPPLEMENT_MARKERS)
    reference_base = _base_of(_strip_units(evidence.reference_term), _SUPPLEMENT_MARKERS)
    shared = _shared_base(source_base, reference_base)
    if shared is None:
        return None
    return RuleFinding(
        rule_id="D1-R10",
        family="proposition_versus_supplement",
        conclusion=Conclusion.DIFFERENT,
        reason=(
            f"the source records a free-text supplement ({marker!r}) concerning {shared!r} "
            "rather than the governed proposition itself; commentary about a phenomenon is a "
            "different phenomenon from the phenomenon"
        ),
        source_evidence=(_question_pointer(evidence),),
        reference_evidence=(
            _reference_pointer(evidence, "preferred_label", evidence.preferred_label),
        ),
    )


def _role_in(
    text: str, left_markers: tuple[str, ...], right_markers: tuple[str, ...]
) -> tuple[str, str] | None:
    """Which of two roles a phrase plays, or None where it plays both or neither.

    Ambiguity is returned as None rather than resolved. A term carrying both markers ("date
    and number of doses") is exactly the case this layer must hand upwards.
    """
    left = _first_present(text, left_markers)
    right = _first_present(text, right_markers)
    if left and not right:
        return "left", left
    if right and not left:
        return "right", right
    return None


def _paired_family(
    evidence: ConceptEvidence,
    *,
    rule_id: str,
    family: str,
    conclusion: Conclusion,
    left_markers: tuple[str, ...],
    right_markers: tuple[str, ...],
    left_name: str,
    right_name: str,
    rationale: str,
) -> RuleFinding | None:
    """One side names ``left``, the other names ``right``, and both name the same base.

    Every distinction family below has this shape, and writing it once keeps the families
    from drifting apart in how strictly they demand a shared base.
    """
    if not evidence.source.has_text:
        return None
    source_term = evidence.source.primary_term
    reference_term = _strip_units(evidence.reference_term)
    reference_text = f"{reference_term} {evidence.definition_normalised}".strip()

    both = left_markers + right_markers
    source_role = _role_in(source_term, left_markers, right_markers)
    # The **label** first, and the definition only where the label is silent. A definition is
    # prose about the concept and routinely contains both markers — "Severity of reported
    # fever" names a severity and mentions reporting — so reading them together would make
    # nearly every reference item ambiguous and every family in this group dead.
    reference_role = _role_in(reference_term, left_markers, right_markers) or _role_in(
        reference_text, left_markers, right_markers
    )
    if source_role is None or reference_role is None:
        return None
    if source_role[0] == reference_role[0]:
        return None

    source_marker, reference_marker = source_role[1], reference_role[1]
    if source_role[0] == "left":
        orientation = f"the source records the {left_name} and the reference the {right_name}"
    else:
        orientation = f"the source records the {right_name} and the reference the {left_name}"

    shared = _shared_base(_base_of(source_term, both), _base_of(reference_term, both))
    if shared is None:
        return None
    return RuleFinding(
        rule_id=rule_id,
        family=family,
        conclusion=conclusion,
        reason=(
            f"both concern {shared!r}: {orientation} "
            f"(source {source_marker!r}, reference {reference_marker!r}). {rationale}"
        ),
        source_evidence=(_question_pointer(evidence),),
        reference_evidence=(
            _reference_pointer(evidence, "preferred_label", evidence.preferred_label),
            _reference_pointer(evidence, "definition", evidence.definition),
        ),
    )


def _r08_date_versus_count(evidence: ConceptEvidence) -> RuleFinding | None:
    """A temporal locator and a cardinality of the same event class are different phenomena."""
    return _paired_family(
        evidence,
        rule_id="D1-R08",
        family="date_versus_count",
        conclusion=Conclusion.DIFFERENT,
        left_markers=_DATE_MARKERS,
        right_markers=_COUNT_MARKERS,
        left_name="date of the event",
        right_name="number of events",
        rationale=(
            "neither is derivable from the other and no transformation connects them, so "
            "unlike the overlapping families these are different phenomena"
        ),
    )


def _r09_state_versus_reason(evidence: ConceptEvidence) -> RuleFinding | None:
    """A state and the reason for that state overlap: the reason entails the state."""
    return _paired_family(
        evidence,
        rule_id="D1-R09",
        family="state_versus_reason",
        conclusion=Conclusion.OVERLAPPING,
        left_markers=_STATE_MARKERS,
        right_markers=_REASON_MARKERS,
        left_name="state itself",
        right_name="reason for that state",
        rationale=(
            "a recorded reason entails the state, so the two are related and neither "
            "contains the other"
        ),
    )


def _r06_occurrence_versus_severity(evidence: ConceptEvidence) -> RuleFinding | None:
    """Occurrence and severity overlap: severity entails occurrence."""
    return _paired_family(
        evidence,
        rule_id="D1-R06",
        family="occurrence_versus_severity",
        conclusion=Conclusion.OVERLAPPING,
        left_markers=_OCCURRENCE_MARKERS,
        right_markers=_SEVERITY_MARKERS,
        left_name="occurrence of the phenomenon",
        right_name="its severity",
        rationale=(
            "severity entails occurrence but adds a proposition occurrence does not carry, "
            "so neither contains the other"
        ),
    )


def _r07_indicator_versus_quantity(evidence: ConceptEvidence) -> RuleFinding | None:
    """An occurrence indicator and a measured quantity of the same phenomenon overlap.

    Triggered by **wording on both sides**, never by datatype. A boolean against a decimal is
    a D4 difference and D4 reports it; what D1 reports here is that one side asks whether a
    phenomenon was present and the other asks how much of it there was.
    """
    return _paired_family(
        evidence,
        rule_id="D1-R07",
        family="indicator_versus_quantity",
        conclusion=Conclusion.OVERLAPPING,
        left_markers=_OCCURRENCE_MARKERS,
        right_markers=_QUANTITY_MARKERS,
        left_name="presence of the phenomenon",
        right_name="measured quantity",
        rationale=(
            "a presence indicator and a magnitude are related propositions and neither "
            "contains the other; the datatype difference is D4's to report, not D1's"
        ),
    )


def _r05_measurement_versus_derived_grade(evidence: ConceptEvidence) -> RuleFinding | None:
    """A measurement and a grade derived from it overlap.

    Governed by ``item_kind``: the workbook states which items are derived, so the rule does
    not have to guess. It requires the base phenomenon to be shared, which makes it
    conservative — it will not fire where the derived item names the phenomenon differently
    from the source ("Fever severity grade" against "Temperature"), and that abstention is
    correct, because deciding those needs concept knowledge this layer does not have.
    """
    if evidence.item_kind != "derived_reference" or not evidence.source.has_text:
        return None
    reference_term = _strip_units(evidence.reference_term)
    # The **label**, not the definition. A definition reading "age at assessment or derived
    # age" describes an alternative provenance for the same concept; it does not make the
    # item a derived quantity. An item whose name is "Vital-sign toxicity grade" is one.
    reference_marker = _first_present(reference_term, _DERIVED_MARKERS)
    if reference_marker is None:
        return None

    source_term = evidence.source.primary_term
    if _first_present(source_term, _DERIVED_MARKERS):
        # Both sides are the derived quantity; this family says nothing about that pair.
        return None

    shared = _shared_base(
        _base_of(source_term, _DERIVED_MARKERS + _SEVERITY_MARKERS),
        _base_of(reference_term, _DERIVED_MARKERS + _SEVERITY_MARKERS),
    )
    if shared is None:
        return None
    return RuleFinding(
        rule_id="D1-R05",
        family="measurement_versus_derived",
        conclusion=Conclusion.OVERLAPPING,
        reason=(
            f"the reference item is a derived reference recording a {reference_marker!r} of "
            f"{shared!r}, while the source records the underlying measurement; a derived "
            "value is computed from the measurement, so the two are related and neither "
            "contains the other"
        ),
        source_evidence=(_question_pointer(evidence),),
        reference_evidence=(
            _reference_pointer(evidence, "item_kind", evidence.item_kind),
            _reference_pointer(evidence, "definition", evidence.definition),
        ),
    )


#: Precedence order. Identity first, then the guard that hands a difference to its owning
#: dimension, then containment, then the families that distinguish two propositions about a
#: shared phenomenon. The order is fixed rather than scored: a scored resolution would be a
#: place for the development gold to leak into the rules.
RULES: tuple[ConceptRule, ...] = (
    ConceptRule(
        "D1-R01",
        "governed_identity",
        "Source names the reference item's governed term.",
        _r01_governed_identity,
    ),
    ConceptRule(
        "D1-R02",
        "governed_alias",
        "Source field is an aligned external standard variable.",
        _r02_governed_alias,
    ),
    ConceptRule(
        "D1-R11",
        "difference_owned_elsewhere",
        "Wording differs only by a marker another dimension compares.",
        _r11_difference_owned_by_another_dimension,
    ),
    ConceptRule(
        "D1-R03",
        "generic_versus_subtype",
        "Reference is a grouping item; source names an enumerated subtype.",
        _r03_abstract_parent_subtype,
    ),
    ConceptRule(
        "D1-R04",
        "generic_versus_subtype",
        "Source is the reference concept plus a restrictive modifier.",
        _r04_restrictive_modifier,
    ),
    ConceptRule(
        "D1-R10",
        "proposition_versus_supplement",
        "Source is a free-text supplement about the concept.",
        _r10_supplementary_free_text,
    ),
    ConceptRule(
        "D1-R08",
        "date_versus_count",
        "Date of an event against a count of it.",
        _r08_date_versus_count,
    ),
    ConceptRule(
        "D1-R09",
        "state_versus_reason",
        "A state against the reason for that state.",
        _r09_state_versus_reason,
    ),
    ConceptRule(
        "D1-R06",
        "occurrence_versus_severity",
        "Occurrence against severity.",
        _r06_occurrence_versus_severity,
    ),
    ConceptRule(
        "D1-R05",
        "measurement_versus_derived",
        "Measurement against a derived grade.",
        _r05_measurement_versus_derived_grade,
    ),
    ConceptRule(
        "D1-R07",
        "indicator_versus_quantity",
        "Occurrence indicator against a quantity.",
        _r07_indicator_versus_quantity,
    ),
)


def apply_rules(evidence: ConceptEvidence) -> tuple[RuleFinding | None, tuple[RuleFinding, ...]]:
    """The winning finding and every other finding that fired.

    Both are returned. A pair where two families fire with different conclusions is a pair
    worth a curator's attention, and discarding the losers would hide that.
    """
    findings = [finding for rule in RULES if (finding := rule.apply(evidence)) is not None]
    if not findings:
        return None, ()
    return findings[0], tuple(findings[1:])
