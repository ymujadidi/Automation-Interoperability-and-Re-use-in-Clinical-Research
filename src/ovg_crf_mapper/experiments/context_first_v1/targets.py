"""The classification target population, and the counts that describe it.

The principal experiment classifies exactly the occurrences where
``TypingDecision.LINKABLE`` holds. Everything else — headings, instructions, presentation
controls — remains **available as context** and is **not a target**.

`ComponentKind` is deliberately not the denominator. On real corpora the typing stage
frequently admits an ordinary value-bearing question while declining to name its kind, so
`ComponentKind.UNKNOWN` and `TypingDecision.LINKABLE` co-occur constantly. Using the kind
would drop most of a form from the denominator and quietly change what every rate means.

The same fixed population is used in every ablation arm, so an arm that abstains more is
scored on the same cases rather than on fewer.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.enums import ComponentKind, TypingDecision
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext

__all__ = [
    "TARGETS_VERSION",
    "PopulationReport",
    "classification_targets",
    "describe_population",
]

TARGETS_VERSION = "context-first-v1-targets-1.0.0"


class PopulationReport(Contract):
    """What the corpus contains and what fraction of it is a classification target."""

    imported_components: int = Field(ge=0)
    linkable_targets: int = Field(ge=0)
    context_only_components: int = Field(
        ge=0, description="`notApplicable`: headings, instructions, presentation controls."
    )
    eligibility_review_components: int = Field(
        ge=0, description="`needs_review`: rows nobody has settled. Not targets, not context."
    )

    forms: int = Field(ge=0)
    form_names: tuple[str, ...] = ()
    sections: int = Field(ge=0)
    section_names: tuple[str, ...] = ()

    #: Populated where every target shares one form. A single-form corpus cannot estimate the
    #: contribution of *variation* in form name, and saying so is part of the report.
    single_form: bool = False
    form_effect_estimable: bool = True
    form_effect_note: str | None = None

    component_kinds: tuple[tuple[str, int], ...] = ()
    targets_with_unknown_kind: int = Field(
        default=0,
        ge=0,
        description="Linkable targets the typing stage admitted without naming a kind.",
    )
    targets_version: str = TARGETS_VERSION

    @property
    def accounted_for(self) -> int:
        return (
            self.linkable_targets
            + self.context_only_components
            + self.eligibility_review_components
        )


def classification_targets(
    contexts: Sequence[OccurrenceContext],
) -> tuple[OccurrenceContext, ...]:
    """The fixed target population: linkable occurrences, in source order."""
    return tuple(
        context for context in contexts if context.typing_decision is TypingDecision.LINKABLE
    )


def describe_population(contexts: Sequence[OccurrenceContext]) -> PopulationReport:
    """Count the corpus, and state plainly what it cannot estimate."""
    targets = classification_targets(contexts)
    context_only = [c for c in contexts if c.typing_decision is TypingDecision.NOT_APPLICABLE]
    review = [c for c in contexts if c.typing_decision is TypingDecision.NEEDS_REVIEW]

    target_forms = sorted({c.form_name for c in targets})
    sections = sorted({c.section_path[-1] for c in contexts if len(c.section_path) > 1})
    kinds: dict[str, int] = {}
    for context in contexts:
        kinds[context.component_kind.value] = kinds.get(context.component_kind.value, 0) + 1

    single_form = len(target_forms) == 1
    note = None
    if single_form:
        note = (
            f"every classification target is on one form ({target_forms[0]!r}), so the "
            "contribution of variation in form name is not independently estimable on this "
            "corpus. Assignment of that form's role to all targets is a property of the "
            "corpus, not evidence of role-classification accuracy. Use this corpus for "
            "within-form, between-section analysis."
        )

    return PopulationReport(
        imported_components=len(contexts),
        linkable_targets=len(targets),
        context_only_components=len(context_only),
        eligibility_review_components=len(review),
        forms=len(target_forms),
        form_names=tuple(target_forms),
        sections=len(sections),
        section_names=tuple(sections),
        single_form=single_form,
        form_effect_estimable=not single_form,
        form_effect_note=note,
        component_kinds=tuple(sorted(kinds.items())),
        targets_with_unknown_kind=sum(
            1 for c in targets if c.component_kind is ComponentKind.UNKNOWN
        ),
    )
