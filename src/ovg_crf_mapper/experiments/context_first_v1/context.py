"""Stage A: the bounded, auditable context of one CRF field (DL-087).

A CRF field is not a label. *"Reason"* under *"Was the sample collected as scheduled?"* on a
laboratory form at day 0 is a different proposition from *"Reason"* under *"Was the participant
withdrawn?"*, and nothing in the two words distinguishes them. This module assembles what the
source actually represents around each field, so a later stage can be asked which parts of it
help.

Two properties are load-bearing:

**Bounded.** A whole form is never included. One preceding heading, a fixed number of preceding
descriptive rows, one previous and one next *substantive* question, and the parents the field's
own branching expression names.

**Auditable.** Every context carries a :class:`ContextProvenance` naming the exact component
identifiers that were read, the rule that admitted each, and anything the bounds cut off. A
context that cannot be replayed is not evidence.

Nothing here infers a dependency. A branching expression naming a field this package has not
got is listed as unresolved, exactly as DL-086 does for ``derivedFrom``.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.enums import ComponentKind, SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.eligibility.engine import EligibilityResult
from ovg_crf_mapper.expressions.serializer import serialise
from ovg_crf_mapper.normalisation.service import NormalisationResult, NormalisedOccurrence
from ovg_crf_mapper.scope.clinical_routing import route_occurrence
from ovg_crf_mapper.scope.clinical_routing import view_for as scope_view_for

__all__ = [
    "CONTEXT_BUILDER_VERSION",
    "ContextBounds",
    "ContextProvenance",
    "ContextSource",
    "NeighbourQuestion",
    "OccurrenceContext",
    "ParentField",
    "build_contexts",
    "clean_label",
]

#: Bumped when the bounds, the neighbour rule or the field set below change.
CONTEXT_BUILDER_VERSION = "context-first-v1-context-2.0.0"


class ContextSource(StrEnum):
    """Why one piece of context was admitted. Recorded per item, never inferred later."""

    OWN_ROW = "own_row"
    FORM = "form"
    SECTION_PATH = "section_path"
    NEAREST_HEADING = "nearest_preceding_heading"
    PRECEDING_DESCRIPTIVE = "preceding_descriptive_text"
    PREVIOUS_QUESTION = "previous_substantive_question"
    NEXT_QUESTION = "next_substantive_question"
    BRANCHING_PARENT = "branching_expression_parent"
    DERIVATION_SOURCE = "derivation_expression_source"
    EVENT = "event_or_visit"
    REPEAT_GROUP = "repeat_or_matrix_group"


class ContextBounds(Contract):
    """How far the window may reach. Declared, not implicit.

    The defaults are deliberately small. The experiment's question is which context helps, and
    a window wide enough to contain the answer by accident cannot answer it.
    """

    preceding_descriptive_rows: int = Field(
        default=3,
        ge=0,
        le=10,
        description="Descriptive rows before the field that may be read, most recent first.",
    )
    neighbour_questions: int = Field(
        default=1,
        ge=0,
        le=3,
        description="Substantive questions taken on each side.",
    )
    parent_fields: int = Field(
        default=4,
        ge=0,
        le=16,
        description="Fields from the branching expression that may be resolved as parents.",
    )
    descriptive_text_chars: int = Field(
        default=400,
        ge=0,
        description="Per-item truncation of retained descriptive text.",
    )


class ContextProvenance(Contract):
    """Exactly what was read, under which rule, and what the bounds excluded."""

    read_component_ids: tuple[str, ...] = Field(
        default=(), description="Every other component whose content entered this context."
    )
    admitted_by: tuple[tuple[str, str], ...] = Field(
        default=(),
        description="(component_id, ContextSource) per admitted item, in admission order.",
    )
    truncated: tuple[str, ...] = Field(
        default=(),
        description="What the bounds cut off, named so a wider window can be justified.",
    )
    unresolved_references: tuple[str, ...] = Field(
        default=(),
        description="Names an expression mentions that match no component. Never guessed at.",
    )
    bounds: ContextBounds = Field(default_factory=ContextBounds)
    builder_version: str = CONTEXT_BUILDER_VERSION


class NeighbourQuestion(Contract):
    """A substantive question adjacent to this field."""

    component_id: str = Field(min_length=1)
    occurrence_id: str = Field(min_length=1)
    label: str | None = None
    component_kind: ComponentKind
    typing_decision: TypingDecision


class ParentField(Contract):
    """A field this one depends on, named by its own branching or calculation expression.

    The parent's wording is kept **beside** the child's, never merged into it: a reviewer must
    be able to see that *"Reason"* was read in the light of its parent rather than rewritten.
    """

    component_id: str = Field(min_length=1)
    occurrence_id: str | None = Field(
        default=None, description="None where the name resolved to no occurrence."
    )
    label: str | None = None
    relation: ContextSource


class OccurrenceContext(Contract):
    """Everything `context_first_v1` is permitted to know about one field."""

    occurrence_id: str = Field(min_length=1)
    platform: SourcePlatform

    # -- identity and wording ------------------------------------------------------------
    field_name: str = Field(min_length=1)
    field_label: str | None = None
    cleaned_field_label: str | None = Field(
        default=None, description="Markup stripped, whitespace collapsed. The original is kept."
    )
    field_note: str | None = None

    # -- structural position -------------------------------------------------------------
    form_name: str = Field(min_length=1)
    section_path: tuple[str, ...] = Field(
        default=(), description="Form to innermost section or item group, outermost first."
    )
    section_source: str | None = Field(
        default=None,
        description="How the section was established, e.g. a native header or a heading row.",
    )
    nearest_preceding_heading: str | None = None
    preceding_descriptive_text: tuple[str, ...] = ()
    previous_question: NeighbourQuestion | None = None
    next_question: NeighbourQuestion | None = None

    # -- representation ------------------------------------------------------------------
    field_type: str | None = None
    datatype: str | None = None
    choices: tuple[tuple[str, str], ...] = Field(
        default=(), description="(code, label) pairs of the response domain, in source order."
    )
    unit: str | None = None
    validation_limits: tuple[tuple[str, str], ...] = Field(
        default=(), description="(name, value) validation constraints, as represented."
    )

    # -- dependency ----------------------------------------------------------------------
    branching_expression: str | None = None
    branching_expression_normalised: str | None = None
    parent_fields: tuple[ParentField, ...] = ()
    calculation_expression: str | None = None
    calculation_expression_normalised: str | None = None
    derived_from: tuple[str, ...] = Field(
        default=(), description="Component ids this field is calculated from."
    )

    # -- study structure -----------------------------------------------------------------
    event_or_visit: str | None = None
    repeat_group: str | None = None
    repeat_group_layout: str | None = None
    subject_scope: str | None = None

    # -- typing, reused rather than re-decided -------------------------------------------
    component_kind: ComponentKind = ComponentKind.UNKNOWN
    typing_decision: TypingDecision = TypingDecision.NEEDS_REVIEW
    clinical_scope_route: str | None = Field(
        default=None,
        description=(
            "The production scope router's pre-retrieval decision (DL-083): whether the "
            "clinical catalogue is the right place to look for this field. Read, not "
            "re-derived. It is the explicit operational-scope evidence the role axis "
            "needs to override an over-broad form prior."
        ),
    )

    provenance: ContextProvenance = Field(default_factory=ContextProvenance)

    @property
    def is_substantive(self) -> bool:
        """Whether this row collects or derives a value.

        Read from the **eligibility stage's decision**, not re-derived. On real corpora
        `component_kind` is frequently `unknown` for an ordinary question -- the typing stage
        declines to name the kind while still admitting the row -- so `TypingDecision` is the
        fact that actually separates a question from a banner. Keying off the kind would have
        silently treated most of a form as non-substantive.
        """
        return self.typing_decision is TypingDecision.LINKABLE

    @property
    def is_generic_label(self) -> bool:
        """Whether the label carries no proposition without its parent.

        The set is generic wording, not a variable-naming convention: `Reason`, `Please
        specify`, `Date`, `Other`. A field like this is precisely the one that needs its
        parent, and the one a label-only classifier gets wrong.
        """
        cleaned = (self.cleaned_field_label or "").casefold().strip(" ?:.*")
        return cleaned in _GENERIC_LABELS


_GENERIC_LABELS = frozenset(
    {
        "reason",
        "reason if yes",
        "reason if no",
        "please specify",
        "if other please specify",
        "if yes please specify",
        "specify",
        "other",
        "other specify",
        "date",
        "time",
        "comment",
        "comments",
        "notes",
        "details",
        "value",
        "result",
        "name",
        "status",
    }
)


def clean_label(text: str | None) -> str | None:
    """Strip markup and collapse whitespace, keeping the words.

    Authored CRF labels routinely arrive as rich text. The original is retained on the context
    beside this: the cleaned form is for comparison, never a replacement (design rule 9).
    """
    if not text:
        return None
    import re

    without_tags = re.sub(r"<[^>]+>", " ", text)
    collapsed = re.sub(r"\s+", " ", without_tags).strip()
    return collapsed or None


def _section_path(occurrence: SourceOccurrence) -> tuple[str, ...]:
    """Form to innermost section, outermost first, with empty levels dropped."""
    levels = [occurrence.source_form, occurrence.source_section, occurrence.source_group]
    return tuple(level.strip() for level in levels if level and level.strip())


def _validation_limits(occurrence: SourceOccurrence) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(name), str(value))
        for name, value in sorted((occurrence.source_validation or {}).items())
        if value not in (None, "")
    )


def _choices(normalised: NormalisedOccurrence | None) -> tuple[tuple[str, str], ...]:
    domain = normalised.response_domain if normalised else None
    if domain is None:
        return ()
    return tuple((option.code or "", option.label or "") for option in domain.options)


def build_contexts(
    imported: CanonicalImportResult,
    normalised: NormalisationResult,
    eligibility: EligibilityResult | None = None,
    *,
    bounds: ContextBounds | None = None,
) -> tuple[OccurrenceContext, ...]:
    """Build one bounded context per occurrence in the package.

    Neighbours and headings are taken within the same **form**, in source order. Crossing a
    form boundary would put a field's context in a document it does not appear in.
    """
    active = bounds or ContextBounds()
    normalised_by_id = {item.occurrence_id: item for item in normalised.occurrences}
    typing_by_id = (
        {
            a.occurrence_id: (a.typing.component_kind, a.typing.decision)
            for a in eligibility.assessments
        }
        if eligibility
        else {}
    )
    by_component = _component_index(imported.occurrences)

    contexts: list[OccurrenceContext] = []
    for form, rows in _by_form(imported.occurrences).items():
        for index, occurrence in enumerate(rows):
            contexts.append(
                _build_one(
                    occurrence,
                    form=form,
                    rows=rows,
                    index=index,
                    normalised=normalised_by_id.get(occurrence.occurrence_id),
                    typing_by_id=typing_by_id,
                    by_component=by_component,
                    subject_scope=_subject_scope(imported),
                    bounds=active,
                )
            )
    return tuple(contexts)


def _by_form(
    occurrences: Sequence[SourceOccurrence],
) -> dict[str, list[SourceOccurrence]]:
    """Occurrences grouped by form and ordered as the source presents them."""
    grouped: dict[str, list[SourceOccurrence]] = {}
    for occurrence in occurrences:
        grouped.setdefault(occurrence.source_form, []).append(occurrence)
    for rows in grouped.values():
        rows.sort(key=lambda o: o.source_order if o.source_order is not None else 0)
    return grouped


def _component_index(
    occurrences: Sequence[SourceOccurrence],
) -> dict[str, SourceOccurrence]:
    """By platform identifier, case-folded, first occurrence wins (as in DL-086)."""
    index: dict[str, SourceOccurrence] = {}
    for occurrence in occurrences:
        index.setdefault(occurrence.source_component_id.casefold(), occurrence)
    return index


def _subject_scope(imported: CanonicalImportResult) -> str | None:
    scope = getattr(imported, "subject_scope", None)
    return str(scope) if scope is not None else None


#: Platform field types that display content rather than collecting a value. Consulted only
#: where no eligibility result was supplied; with one, the typing stage is authoritative.
_DESCRIPTIVE_FIELD_TYPES = frozenset({"descriptive"})

_Typing = tuple[ComponentKind, TypingDecision]


def _typing_of(occurrence: SourceOccurrence, typing_by_id: dict[str, _Typing]) -> _Typing:
    """The typing stage's decision where available.

    Without eligibility the experiment falls back to the platform's own field type rather than
    making a second, competing typing decision. The fallback is deliberately crude: it exists
    so the builder runs at all, not so it can substitute for the stage.
    """
    if occurrence.occurrence_id in typing_by_id:
        return typing_by_id[occurrence.occurrence_id]
    native = (occurrence.source_native_field_type or "").strip().casefold()
    if native in _DESCRIPTIVE_FIELD_TYPES:
        return ComponentKind.PRESENTATION_ONLY, TypingDecision.NOT_APPLICABLE
    if native == "calc":
        return ComponentKind.DERIVED_VALUE, TypingDecision.LINKABLE
    return ComponentKind.UNKNOWN, TypingDecision.LINKABLE


def _build_one(
    occurrence: SourceOccurrence,
    *,
    form: str,
    rows: list[SourceOccurrence],
    index: int,
    normalised: NormalisedOccurrence | None,
    typing_by_id: dict[str, _Typing],
    by_component: dict[str, SourceOccurrence],
    subject_scope: str | None,
    bounds: ContextBounds,
) -> OccurrenceContext:
    admitted: list[tuple[str, str]] = [
        (occurrence.source_component_id, ContextSource.OWN_ROW.value)
    ]
    read: list[str] = []
    truncated: list[str] = []
    unresolved: list[str] = []

    def admit(other: SourceOccurrence, source: ContextSource) -> None:
        admitted.append((other.source_component_id, source.value))
        if other.source_component_id not in read:
            read.append(other.source_component_id)

    # -- headings and descriptive text, looking backwards only ---------------------------
    heading: str | None = None
    descriptive: list[str] = []
    seen_descriptive = 0
    section_label = occurrence.source_section
    for earlier in reversed(rows[:index]):
        _, earlier_decision = _typing_of(earlier, typing_by_id)
        # A row the typing stage refused as a component is display content. `needs_review` is
        # neither: it is a row nobody has settled, and putting an unadjudicated question into
        # another field's evidence would be worse than leaving it out.
        if earlier_decision is not TypingDecision.NOT_APPLICABLE:
            continue
        seen_descriptive += 1
        if seen_descriptive > bounds.preceding_descriptive_rows:
            truncated.append(
                f"{seen_descriptive - bounds.preceding_descriptive_rows} further descriptive "
                f"row(s) before {occurrence.source_component_id} were not read"
            )
            break
        text = clean_label(earlier.source_text_original)
        if not text:
            continue
        if len(text) > bounds.descriptive_text_chars:
            text = text[: bounds.descriptive_text_chars]
            truncated.append(f"descriptive text of {earlier.source_component_id} was truncated")
        # The heading is the display row the adapter's own section reconstruction used to
        # establish this field's section. Deciding again from the wording would be a second,
        # competing heading decision over evidence the import has already read.
        if heading is None and section_label and text == section_label.strip():
            heading = text
            admit(earlier, ContextSource.NEAREST_HEADING)
        else:
            descriptive.append(text)
            admit(earlier, ContextSource.PRECEDING_DESCRIPTIVE)

    # -- neighbours: the nearest substantive question on each side ------------------------
    previous = _neighbour(rows[:index][::-1], typing_by_id, bounds.neighbour_questions)
    following = _neighbour(rows[index + 1 :], typing_by_id, bounds.neighbour_questions)
    for neighbour, source in (
        (previous, ContextSource.PREVIOUS_QUESTION),
        (following, ContextSource.NEXT_QUESTION),
    ):
        if neighbour is not None:
            admit(neighbour, source)

    # -- parents named by this field's own expressions ------------------------------------
    parents: list[ParentField] = []
    branching_normalised: str | None = None
    if normalised is not None and normalised.applicability is not None:
        parsed = normalised.applicability.expression
        if parsed is not None:
            if parsed.parsed_ast is not None:
                branching_normalised = serialise(parsed.parsed_ast)
            names = parsed.referenced_fields[: bounds.parent_fields]
            if len(parsed.referenced_fields) > bounds.parent_fields:
                truncated.append(
                    f"{len(parsed.referenced_fields) - bounds.parent_fields} further branching "
                    "parent(s) were not resolved"
                )
            for name in names:
                match = by_component.get(name.casefold())
                if match is None:
                    unresolved.append(name)
                    parents.append(
                        ParentField(component_id=name, relation=ContextSource.BRANCHING_PARENT)
                    )
                    continue
                parents.append(
                    ParentField(
                        component_id=match.source_component_id,
                        occurrence_id=match.occurrence_id,
                        label=clean_label(match.source_text_original),
                        relation=ContextSource.BRANCHING_PARENT,
                    )
                )
                admit(match, ContextSource.BRANCHING_PARENT)

    derived_from: list[str] = []
    calculation_normalised: str | None = None
    if normalised is not None and normalised.derivation is not None:
        parsed = normalised.derivation
        if parsed.parsed_ast is not None:
            calculation_normalised = serialise(parsed.parsed_ast)
        for name in parsed.referenced_fields:
            match = by_component.get(name.casefold())
            if match is None or match.occurrence_id == occurrence.occurrence_id:
                if name not in unresolved:
                    unresolved.append(name)
                continue
            if match.source_component_id not in derived_from:
                derived_from.append(match.source_component_id)
                admit(match, ContextSource.DERIVATION_SOURCE)

    profile = occurrence.platform_profile or {}
    label = occurrence.source_text_original
    own_kind, own_decision = _typing_of(occurrence, typing_by_id)

    return OccurrenceContext(
        occurrence_id=occurrence.occurrence_id,
        platform=occurrence.source_platform,
        field_name=occurrence.source_component_id,
        field_label=label,
        cleaned_field_label=clean_label(occurrence.source_text_normalised or label),
        field_note=occurrence.source_instruction or occurrence.source_description,
        form_name=form,
        section_path=_section_path(occurrence),
        section_source=(str(profile["section_source"]) if profile.get("section_source") else None),
        nearest_preceding_heading=heading,
        preceding_descriptive_text=tuple(descriptive),
        previous_question=_as_neighbour(previous, typing_by_id),
        next_question=_as_neighbour(following, typing_by_id),
        field_type=occurrence.source_native_field_type,
        datatype=(
            normalised.datatype.datatype.value
            if normalised is not None
            else occurrence.source_datatype
        ),
        choices=_choices(normalised),
        unit=(
            (normalised.unit.canonical or normalised.unit.original)
            if normalised is not None and normalised.unit is not None
            else occurrence.source_unit_normalised or occurrence.source_unit_original
        ),
        validation_limits=_validation_limits(occurrence),
        branching_expression=occurrence.source_applicability_raw,
        branching_expression_normalised=branching_normalised,
        parent_fields=tuple(parents),
        calculation_expression=occurrence.source_derivation_raw,
        calculation_expression_normalised=calculation_normalised,
        derived_from=tuple(derived_from),
        event_or_visit=occurrence.source_form_version,
        repeat_group=occurrence.source_group,
        repeat_group_layout=occurrence.source_group_layout,
        subject_scope=subject_scope,
        component_kind=own_kind,
        typing_decision=own_decision,
        clinical_scope_route=route_occurrence(scope_view_for(occurrence)).route.value,
        provenance=ContextProvenance(
            read_component_ids=tuple(read),
            admitted_by=tuple(admitted),
            truncated=tuple(truncated),
            unresolved_references=tuple(unresolved),
            bounds=bounds,
        ),
    )


def _neighbour(
    candidates: Sequence[SourceOccurrence],
    typing_by_id: dict[str, _Typing],
    limit: int,
) -> SourceOccurrence | None:
    """The nearest substantive question, skipping headings and controls."""
    if limit <= 0:
        return None
    for candidate in candidates:
        if _typing_of(candidate, typing_by_id)[1] is TypingDecision.LINKABLE:
            return candidate
    return None


def _as_neighbour(
    occurrence: SourceOccurrence | None, typing_by_id: dict[str, _Typing]
) -> NeighbourQuestion | None:
    if occurrence is None:
        return None
    kind, decision = _typing_of(occurrence, typing_by_id)
    return NeighbourQuestion(
        component_id=occurrence.source_component_id,
        occurrence_id=occurrence.occurrence_id,
        label=clean_label(occurrence.source_text_original),
        component_kind=kind,
        typing_decision=decision,
    )
