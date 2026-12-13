"""Per-axis evidence views over the two Stage B2 factors.

Each axis has its own view object whose fields are an **allowlist**: an axis cannot consult
evidence the view does not carry. That is what makes independence a property of the types
rather than of discipline.

Independence does **not** mean an attribute may serve only one axis. Stage B made
`field_name` exclusive to role, which was a mistake: a component identifier such as
`sc_dob` or `ae_serious` is evidence about the concept and about the purpose as much as about
the position. Stage B2 makes it available to all three, and enforces independence where it
actually lives — separate outputs, vocabularies, evidence records, calibration and metrics.

Both factors narrow every view identically, so the 15 ablation arms are a property of the
construction and cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass

from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext
from ovg_crf_mapper.experiments.context_first_v1.scopes import (
    ContextScope,
    StructureScope,
    context_at_least,
    structure_at_least,
)

__all__ = [
    "VIEW_VERSION",
    "NeighbourEvidence",
    "ProceduralRoleView",
    "SemanticIntentView",
    "StandardsDomainView",
    "procedural_role_view",
    "semantic_intent_view",
    "standards_domain_view",
]

VIEW_VERSION = "context-first-v1-views-2.0.0"


@dataclass(frozen=True)
class NeighbourEvidence:
    """An adjacent question, kept as its own object.

    Identifier and wording travel together and are never merged into the source question's
    text: a classifier reading one string cannot afterwards say which words were the field's
    own, and neither can a reviewer.
    """

    component_id: str
    label: str | None


@dataclass(frozen=True)
class ProceduralRoleView:
    """Where and how the occurrence is used in the study process.

    Precedence, strongest first: explicit event or visit; explicit clinical/operational scope;
    form; section; nearest heading; field name; label.

    The form is a **strong prior, not an absolute rule**. Stage B applied it absolutely and
    labelled every occurrence on a screening form `screening`; the development reference marks
    9 of that form's 154 targets as `study_administration`. Explicit operational scope
    overrides the prior, and contradictory evidence sends the axis to review.
    """

    occurrence_id: str
    event_or_visit: str | None
    clinical_scope_route: str | None
    form_name: str | None
    section_path: tuple[str, ...]
    nearest_preceding_heading: str | None
    field_name: str | None
    label: str | None
    context_scope: ContextScope
    structure_scope: StructureScope


@dataclass(frozen=True)
class StandardsDomainView:
    """What is recorded: the collected concept and the shape of its answer.

    Domain rests principally on the concept and the response domain. The form is supporting
    context and is never sufficient on its own.
    """

    occurrence_id: str
    field_name: str | None
    label: str | None
    parent_label: str | None
    section_path: tuple[str, ...]
    nearest_preceding_heading: str | None
    form_name: str | None
    # -- structural factor ---------------------------------------------------------------
    field_type: str | None
    datatype: str | None
    choices: tuple[tuple[str, str], ...]
    unit: str | None
    validation_limits: tuple[tuple[str, str], ...]
    calculation_expression: str | None
    derived_from: tuple[str, ...]
    context_scope: ContextScope
    structure_scope: StructureScope

    @property
    def response_labels(self) -> tuple[str, ...]:
        return tuple(label for _, label in self.choices if label)


@dataclass(frozen=True)
class SemanticIntentView:
    """Why it is recorded: the purpose the form and section declare, and the wording."""

    occurrence_id: str
    field_name: str | None
    form_name: str | None
    section_path: tuple[str, ...]
    nearest_preceding_heading: str | None
    preceding_descriptive_text: tuple[str, ...]
    parent_label: str | None
    label: str | None
    field_note: str | None
    previous_question: NeighbourEvidence | None
    next_question: NeighbourEvidence | None
    context_scope: ContextScope
    structure_scope: StructureScope


def _parent_label(context: OccurrenceContext, scope: ContextScope) -> str | None:
    """The resolved parent's wording, kept separate from the child's.

    Available only at `full_local_context`: inheriting a parent is context, and an arm keeping
    it while calling itself narrower would not measure what it claims. Offered for any field
    with a resolved parent, not only generic-labelled ones — a specific label can still be
    conditioned on its parent, and deciding in advance which fields "need" one would build the
    experiment's conclusion into its inputs.
    """
    if scope is not ContextScope.FULL_LOCAL_CONTEXT:
        return None
    for parent in context.parent_fields:
        if parent.occurrence_id and parent.label:
            return parent.label
    return None


def _neighbour(question: object, scope: ContextScope) -> NeighbourEvidence | None:
    if scope is not ContextScope.FULL_LOCAL_CONTEXT or question is None:
        return None
    return NeighbourEvidence(
        component_id=getattr(question, "component_id", ""),
        label=getattr(question, "label", None),
    )


def procedural_role_view(
    context: OccurrenceContext,
    context_scope: ContextScope,
    structure_scope: StructureScope,
) -> ProceduralRoleView:
    return ProceduralRoleView(
        occurrence_id=context.occurrence_id,
        event_or_visit=(
            context.event_or_visit if context_scope is ContextScope.FULL_LOCAL_CONTEXT else None
        ),
        # Operational scope is a *structural* fact about the occurrence, so it enters with the
        # full structured occurrence rather than with the surrounding context.
        clinical_scope_route=(
            context.clinical_scope_route
            if structure_at_least(structure_scope, StructureScope.FULL_STRUCTURED_OCCURRENCE)
            else None
        ),
        form_name=(
            context.form_name
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM)
            else None
        ),
        section_path=(
            context.section_path
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM_AND_SECTION)
            else ()
        ),
        nearest_preceding_heading=(
            context.nearest_preceding_heading
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM_AND_SECTION)
            else None
        ),
        field_name=(
            context.field_name
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FIELD_NAME)
            else None
        ),
        label=context.cleaned_field_label,
        context_scope=context_scope,
        structure_scope=structure_scope,
    )


def standards_domain_view(
    context: OccurrenceContext,
    context_scope: ContextScope,
    structure_scope: StructureScope,
) -> StandardsDomainView:
    intrinsic = structure_at_least(structure_scope, StructureScope.INTRINSIC_STRUCTURE)
    full = structure_at_least(structure_scope, StructureScope.FULL_STRUCTURED_OCCURRENCE)
    return StandardsDomainView(
        occurrence_id=context.occurrence_id,
        field_name=(
            context.field_name
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FIELD_NAME)
            else None
        ),
        label=context.cleaned_field_label,
        parent_label=_parent_label(context, context_scope),
        section_path=(
            context.section_path
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM_AND_SECTION)
            else ()
        ),
        nearest_preceding_heading=(
            context.nearest_preceding_heading
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM_AND_SECTION)
            else None
        ),
        form_name=(
            context.form_name
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM)
            else None
        ),
        field_type=context.field_type if intrinsic else None,
        datatype=context.datatype if intrinsic else None,
        choices=context.choices if intrinsic else (),
        unit=context.unit if intrinsic else None,
        validation_limits=context.validation_limits if intrinsic else (),
        calculation_expression=context.calculation_expression if full else None,
        derived_from=context.derived_from if full else (),
        context_scope=context_scope,
        structure_scope=structure_scope,
    )


def semantic_intent_view(
    context: OccurrenceContext,
    context_scope: ContextScope,
    structure_scope: StructureScope,
) -> SemanticIntentView:
    local = context_scope is ContextScope.FULL_LOCAL_CONTEXT
    return SemanticIntentView(
        occurrence_id=context.occurrence_id,
        field_name=(
            context.field_name
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FIELD_NAME)
            else None
        ),
        form_name=(
            context.form_name
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM)
            else None
        ),
        section_path=(
            context.section_path
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM_AND_SECTION)
            else ()
        ),
        nearest_preceding_heading=(
            context.nearest_preceding_heading
            if context_at_least(context_scope, ContextScope.LABEL_PLUS_FORM_AND_SECTION)
            else None
        ),
        preceding_descriptive_text=(context.preceding_descriptive_text if local else ()),
        parent_label=_parent_label(context, context_scope),
        label=context.cleaned_field_label,
        field_note=context.field_note if local else None,
        previous_question=_neighbour(context.previous_question, context_scope),
        next_question=_neighbour(context.next_question, context_scope),
        context_scope=context_scope,
        structure_scope=structure_scope,
    )
