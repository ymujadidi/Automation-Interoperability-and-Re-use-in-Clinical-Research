"""Routing a source occurrence to, or away from, clinical candidate retrieval.

A CRF export contains fields that record the operation of the data capture system rather
than anything about a participant: *page locked / confirmed clean on*, *was this page
transcribed from a paper record?*, *supply requested by: print name*. Sending those to a
clinical retriever asks "which clinical item is closest to this?" of a field with no
clinical referent -- a question with no right answer at any threshold (DL-083).

The rule is a **conjunction** and never a single word (DL-084). *Date*, *name*, *status*,
*vaccine*, *request*, *review* and *sign* all have ordinary clinical readings, and several
of them name things that must never be excluded. Evidence is drawn from wording only --
form, section, label, description, instruction -- and deliberately not from role, domain or
intent: administrative *intent* is not EDC *operation*, and routing on the pipeline's own
earlier classification would make the decision about the guess rather than about the source.

Nothing in this module names a variable, study, form or row from any particular dataset.
Every marker is generic data-management or clinical vocabulary that would appear in an
unrelated trial's export.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.contracts.enums import ClinicalScopeRoute
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence

__all__ = [
    "AMBIGUOUS_ALONE",
    "CLINICAL_ANCHORS",
    "OPERATIONAL_CONTEXT",
    "SCOPE_ROUTING_VERSION",
    "STRONG_OPERATIONAL",
    "WEAK_OPERATIONAL",
    "ScopeEvidenceView",
    "ScopeRouteDecision",
    "normalise_scope_text",
    "route_occurrence",
    "view_for",
]

#: Bumped whenever a marker or a rule below changes. Joins the `retrieval` policy tier, so a
#: change invalidates retrieval and everything downstream of it and nothing upstream (DL-079).
SCOPE_ROUTING_VERSION = "clinical-scope-routing-1.2.0"


# --------------------------------------------------------------------------------------
# Markers
# --------------------------------------------------------------------------------------

#: Form or section wording placing a field inside a data-management, sign-off, transcription,
#: request/authorisation, unblinding-workflow or operational-audit context. Context alone
#: never routes a field out: it says where the field lives, not what it means.
OPERATIONAL_CONTEXT: tuple[str, ...] = (
    "audit trail",
    "case report form status",
    "crf completion",
    "crf status",
    "data cleaning",
    "data entry",
    "data management",
    "data query",
    "database lock",
    "monitoring visit",
    "query resolution",
    "request and sign off",
    "request and signoff",
    "request form",
    "sign off",
    "signoff",
    "source data verification",
    "unblinding information",
    "unblinding log",
    "unblinding request",
)

#: Multi-word data-management terms of art with no ordinary clinical reading. Sufficient on
#: their own -- and still not single words, which the governing prohibition forbids.
STRONG_OPERATIONAL: tuple[str, ...] = (
    "case report form status",
    "confirmed clean",
    "crf completed by",
    "crf status",
    "data entry complete",
    "data entry completed",
    "database lock",
    "database locked",
    "entered into the database",
    "form locked",
    "print name",
    "record locked",
    "signed off by",
    "source data verified",
    "transcribed from a paper",
    "transcribed from paper",
)

#: Operational only in company. Two of these, or one plus operational context, routes a field
#: out; one alone is not enough and yields `uncertain`.
WEAK_OPERATIONAL: tuple[str, ...] = (
    "approved by",
    "authorised by",
    "authorised on",
    "authorized by",
    "authorized on",
    "case report form",
    "checked by",
    "cleaned",
    "completed by",
    "crf",
    "data clean",
    "database",
    "ecrf",
    "entered by",
    "initials",
    "locked",
    "monitor",
    "query",
    "requested by",
    "requester",
    "requestor",
    "reviewed by",
    "sign off",
    "signed by",
    "signoff",
    "transcribed",
    "transcription",
    "unblinding",
    "verified by",
)

#: Labels that carry no proposition of their own. A field labelled only *Date*, *Name* or
#: *Status* is unresolved, not operational -- whatever form it happens to sit in.
AMBIGUOUS_ALONE: frozenset[str] = frozenset(
    {
        "comment",
        "comments",
        "date",
        "date time",
        "datetime",
        # "initials" is deliberately absent: it is a weak operational marker, and a bare
        # "Initials" already reaches `uncertain` through SCOPE-R06. Listing it in both places
        # would give one word two meanings and make the precedence order load-bearing.
        "name",
        "notes",
        "other",
        "review",
        "signature",
        "status",
        "time",
    }
)

#: Governed clinical propositions. Present in a field's own wording, these **downgrade** any
#: operational route to `uncertain`; they never upgrade one. Phrases rather than bare nouns,
#: so that *supply requested by: print name* routes operational while *vaccine administration
#: date* is protected -- "vaccine" alone is evidence of nothing.
CLINICAL_ANCHORS: tuple[str, ...] = (
    "adverse event",
    "adverse reaction",
    "allergy",
    "assessment date",
    "blood pressure",
    "body temperature",
    "concomitant medication",
    "consent",
    "contraindication",
    "date of birth",
    "date of vaccination",
    "diagnosis",
    "dose administered",
    "eligibility criteri",
    "exclusion criteri",
    "heart rate",
    "inclusion criteri",
    "medical history",
    "medication name",
    "participant id",
    "participant identifier",
    "participant number",
    "pregnan",
    "randomisation",
    "randomization",
    "respiratory rate",
    "sample collect",
    "screening number",
    "serious adverse event",
    "specimen collect",
    "specimen id",
    "subject id",
    "subject identifier",
    "symptom",
    "treatment allocation",
    "vaccination date",
    "vaccine administered",
    "vaccine administration",
    "visit date",
    "vital sign",
)

_PUNCTUATION = re.compile(r"[^a-z0-9]+")


def normalise_scope_text(value: str | None) -> str:
    """Lower-case, strip punctuation and collapse whitespace.

    Form identifiers arrive underscored and labels arrive with slashes and colons; both are
    reduced to the same space-separated token stream so one marker list matches either.
    """
    if not value:
        return ""
    return _PUNCTUATION.sub(" ", value.lower()).strip()


# --------------------------------------------------------------------------------------
# Evidence view
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeEvidenceView:
    """The wording the router is permitted to read.

    An allowlist rather than a redaction, following the Stage 16 and 17 dimension views: a
    field the router cannot see cannot leak into a routing decision by accident. Role, domain
    and intent are absent by construction.
    """

    occurrence_id: str
    form: str
    section: str
    label: str
    description: str
    instruction: str

    @property
    def context_text(self) -> str:
        """Where the field lives."""
        return f"{self.form} {self.section}".strip()

    @property
    def field_text(self) -> str:
        """What the field itself says."""
        return f"{self.label} {self.description} {self.instruction}".strip()


def view_for(occurrence: SourceOccurrence) -> ScopeEvidenceView:
    """Build the routing evidence view for one occurrence.

    The label is read from ``source_text_normalised`` where the import produced one. Authored
    CRF labels routinely arrive as rich text, and stripping punctuation out of markup leaves
    tag and style tokens in the stream where a marker could match one by accident. The
    normalised form is the field's search and comparison text, which is what a rule about
    wording should be reading. The original is the fallback, not the default.
    """
    return ScopeEvidenceView(
        occurrence_id=occurrence.occurrence_id,
        form=normalise_scope_text(occurrence.source_form),
        section=normalise_scope_text(occurrence.source_section),
        label=normalise_scope_text(
            occurrence.source_text_normalised or occurrence.source_text_original
        ),
        description=normalise_scope_text(occurrence.source_description),
        instruction=normalise_scope_text(occurrence.source_instruction),
    )


# --------------------------------------------------------------------------------------
# Decision
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeRouteDecision:
    """One routing decision, its rule and the markers that produced it."""

    occurrence_id: str
    route: ClinicalScopeRoute
    rule_id: str
    rationale: str
    evidence: tuple[EvidencePointer, ...] = field(default_factory=tuple)


def _matches(
    markers: tuple[str, ...], haystack: str, *, whole_word: bool = True
) -> tuple[str, ...]:
    """Markers present in ``haystack``, with any subsumed by a longer match removed.

    Matching is on **word boundaries**, not raw substrings. A plain ``in`` test read
    *"please reschedule appointment and update CRF"* as containing the data-management phrase
    *date crf* and routed a clinical eligibility statement out of scope. An accidental match
    across a word boundary is not evidence of anything, and scope is too consequential a
    decision to make on one.

    ``whole_word=False`` relaxes the trailing boundary so a marker may match a word *start*.
    That is used only for the clinical anchors, where stems such as *pregnan* must catch both
    *pregnancy* and *pregnant*, and where over-matching is protective rather than exclusionary.

    The subsumption pass is what stops *crf status* counting as both the strong marker and the
    weak *crf*, which would let a single phrase masquerade as a conjunction.
    """
    padded = f" {haystack} "
    if whole_word:
        hits = tuple(marker for marker in markers if f" {marker} " in padded)
    else:
        hits = tuple(marker for marker in markers if f" {marker}" in padded)
    return tuple(hit for hit in hits if not any(hit != other and hit in other for other in hits))


def _pointer(attribute: str, quote: str, locator: str) -> EvidencePointer:
    return EvidencePointer(side="source", attribute=attribute, quote=quote, locator=locator)


def route_occurrence(view: ScopeEvidenceView) -> ScopeRouteDecision:
    """Decide whether this occurrence should enter clinical candidate retrieval.

    Rules, in precedence order:

    ``SCOPE-R01``  a strong data-management term of art in the field's own wording.
    ``SCOPE-R02``  two or more distinct weak operational markers in the field's wording.
    ``SCOPE-R03``  one weak operational marker together with operational form or section
                   context.
    ``SCOPE-R04``  a governed clinical anchor alongside operational evidence -- downgraded to
                   `uncertain` rather than routed out, and never the reverse.
    ``SCOPE-R05``  a label that is only an ambiguous token (*Date*, *Name*, *Status*).
    ``SCOPE-R06``  one weak operational marker and nothing else.
    ``SCOPE-R07``  no operational evidence: ordinary clinical candidate search.
    """
    field_text = view.field_text
    context_text = view.context_text

    anchors = _matches(CLINICAL_ANCHORS, field_text, whole_word=False)
    strong = _matches(STRONG_OPERATIONAL, field_text)
    weak = tuple(
        marker
        for marker in _matches(WEAK_OPERATIONAL, field_text)
        if not any(marker in phrase for phrase in strong)
    )
    context = _matches(OPERATIONAL_CONTEXT, context_text)

    evidence: list[EvidencePointer] = []
    evidence.extend(_pointer("source_text", marker, "strong_operational") for marker in strong)
    evidence.extend(_pointer("source_text", marker, "weak_operational") for marker in weak)
    evidence.extend(_pointer("source_context", marker, "operational_context") for marker in context)
    evidence.extend(_pointer("source_text", marker, "clinical_anchor") for marker in anchors)

    operational_rule: str | None = None
    if strong:
        operational_rule = "SCOPE-R01"
    elif len(weak) >= 2:
        operational_rule = "SCOPE-R02"
    elif weak and context:
        operational_rule = "SCOPE-R03"

    if operational_rule is not None and anchors:
        # The field carries a governed clinical proposition as well as operational wording.
        # A sign-off or consent statement whose content is part of the study record stays in
        # retrieval and is flagged; the safeguard is a veto, not a tie-breaker (DL-084).
        return ScopeRouteDecision(
            occurrence_id=view.occurrence_id,
            route=ClinicalScopeRoute.UNCERTAIN,
            rule_id="SCOPE-R04",
            rationale=(
                "operational wording is present, but so is a governed clinical proposition "
                f"({', '.join(anchors)}); scope is not settled and retrieval still runs"
            ),
            evidence=tuple(evidence),
        )

    if operational_rule is not None:
        return ScopeRouteDecision(
            occurrence_id=view.occurrence_id,
            route=ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL,
            rule_id=operational_rule,
            rationale=_operational_rationale(operational_rule, strong, weak, context),
            evidence=tuple(evidence),
        )

    if view.label in AMBIGUOUS_ALONE and not view.description and not view.instruction:
        return ScopeRouteDecision(
            occurrence_id=view.occurrence_id,
            route=ClinicalScopeRoute.UNCERTAIN,
            rule_id="SCOPE-R05",
            rationale=(
                f"the label is only {view.label!r}, which carries no proposition of its own; "
                "scope cannot be decided from it and retrieval still runs"
            ),
            evidence=(_pointer("source_text", view.label, "ambiguous_alone"),),
        )

    if weak:
        return ScopeRouteDecision(
            occurrence_id=view.occurrence_id,
            route=ClinicalScopeRoute.UNCERTAIN,
            rule_id="SCOPE-R06",
            rationale=(
                f"one operational marker ({weak[0]!r}) and no supporting context; a single "
                "marker is not sufficient to leave clinical retrieval"
            ),
            evidence=tuple(evidence),
        )

    return ScopeRouteDecision(
        occurrence_id=view.occurrence_id,
        route=ClinicalScopeRoute.CLINICAL_CANDIDATE_SEARCH,
        rule_id="SCOPE-R07",
        rationale="no operational evidence in the field's wording; ordinary candidate search",
        evidence=tuple(evidence),
    )


def _operational_rationale(
    rule_id: str,
    strong: tuple[str, ...],
    weak: tuple[str, ...],
    context: tuple[str, ...],
) -> str:
    if rule_id == "SCOPE-R01":
        return (
            f"the field's wording contains the data-management term {strong[0]!r}, which has "
            "no ordinary clinical reading"
        )
    if rule_id == "SCOPE-R02":
        listed = ", ".join(repr(marker) for marker in weak)
        return (
            f"the field's wording contains the operational markers {listed}, which together "
            "describe the handling of the record rather than the participant"
        )
    return (
        f"the field's wording contains the operational marker {weak[0]!r} and it sits in an "
        f"operational context ({context[0]!r})"
    )
