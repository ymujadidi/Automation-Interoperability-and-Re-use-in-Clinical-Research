"""Deterministic component-typing rules.

Each rule is a named, versioned object with an identifier that appears in the output, so a
typing decision can be traced to the rule that produced it and that rule can be argued with.

The rules implement what the accepted implementation plan states explicitly (Stage 5, rules
1–7). Where the plan does not settle a boundary, the rule returns ``needs_review`` rather
than choosing — Chapter 5 governs component eligibility and is unavailable (DL-002, DL-025).

Stage 3's descriptive-row observations are **inputs** to these rules, never decisions in
themselves. A lavender background is evidence; it is not a section heading.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.contracts.enums import ComponentKind, TypingDecision
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.normalisation.datatypes import ResponseInteraction
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence

__all__ = [
    "RULES",
    "RULESET_VERSION",
    "EligibilityRule",
    "RuleContext",
    "RuleOutcome",
]

#: Version of this rule set, recorded on every assessment.
RULESET_VERSION = "eligibility-rules-1.0.0"


@dataclass(frozen=True)
class RuleContext:
    """Everything a rule may look at."""

    occurrence: SourceOccurrence
    normalised: NormalisedOccurrence

    @property
    def profile(self) -> dict[str, object]:
        return self.occurrence.platform_profile or {}

    @property
    def descriptive_evidence(self) -> dict[str, object] | None:
        evidence = self.profile.get("descriptive_evidence")
        return evidence if isinstance(evidence, dict) else None

    @property
    def has_response_domain(self) -> bool:
        domain = self.normalised.response_domain
        return domain is not None and domain.cardinality > 0

    @property
    def interaction(self) -> ResponseInteraction:
        return self.normalised.datatype.interaction

    @property
    def label(self) -> str:
        return self.occurrence.source_text_normalised or ""

    @property
    def action_tags(self) -> tuple[str, ...]:
        tags = self.profile.get("action_tags")
        return tuple(str(t) for t in tags) if isinstance(tags, list) else ()


@dataclass(frozen=True)
class RuleOutcome:
    """What one rule concluded, or that it had nothing to say."""

    rule_id: str
    component_kind: ComponentKind
    decision: TypingDecision
    reason_codes: tuple[str, ...]
    evidence: tuple[EvidencePointer, ...] = ()
    #: The *decision* is unsettled. Such an outcome may never be linkable.
    decision_requires_specification: bool = False
    #: The *kind* is unsettled while the decision is not. Eligibility can be settled by
    #: whether a component stores a value; what kind of value it stores is a separate,
    #: semantic question that Chapter 5 governs.
    kind_requires_specification: bool = False


@dataclass(frozen=True)
class EligibilityRule:
    """One named typing rule.

    Rules are tried in order and the first to fire wins, so ordering is part of the
    specification and is asserted by tests.
    """

    rule_id: str
    description: str
    evaluate: Callable[[RuleContext], RuleOutcome | None]


def _evidence(attribute: str, quote: str | None = None) -> tuple[EvidencePointer, ...]:
    return (EvidencePointer(side="source", attribute=attribute, quote=quote),)


# --------------------------------------------------------------------------------------
# Rules, in evaluation order
# --------------------------------------------------------------------------------------


def _display_only_is_not_a_component(context: RuleContext) -> RuleOutcome | None:
    """Plan rule 1: a row that collects no value is not a linkable component.

    The decisive evidence is that the platform's own interaction is display-only, not what
    the row looks like. Presentation markup then distinguishes *which* kind of display row
    it is, which is a finer question that does not affect eligibility.
    """
    if context.interaction is not ResponseInteraction.DISPLAY_ONLY:
        return None

    evidence = context.descriptive_evidence or {}
    heading_level = evidence.get("heading_level")
    backgrounds = evidence.get("background_colours") or []

    if heading_level is not None:
        kind = ComponentKind.SECTION_HEADING
        reason = "display_only_with_heading_markup"
    elif backgrounds or evidence.get("contains_table") or evidence.get("contains_list"):
        kind = ComponentKind.INSTRUCTION
        reason = "display_only_with_instructional_markup"
    else:
        kind = ComponentKind.PRESENTATION_ONLY
        reason = "display_only_no_response_domain"

    return RuleOutcome(
        rule_id="ELIG-001",
        component_kind=kind,
        decision=TypingDecision.NOT_APPLICABLE,
        reason_codes=(reason, "records_no_value"),
        evidence=_evidence("source_native_field_type", context.occurrence.source_native_field_type),
    )


def _calculated_values_stay_linkable(context: RuleContext) -> RuleOutcome | None:
    """Plan rule 4 and design rule 8: a calculated value is eligible.

    Its derivation provenance is recorded separately and does not make it ineligible.
    """
    if context.interaction is not ResponseInteraction.CALCULATED:
        return None
    return RuleOutcome(
        rule_id="ELIG-002",
        component_kind=ComponentKind.DERIVED_VALUE,
        decision=TypingDecision.LINKABLE,
        reason_codes=("calculated_value", "records_a_value"),
        evidence=_evidence("source_derivation_raw", context.occurrence.source_derivation_raw),
    )


def _file_fields_default_to_not_applicable(context: RuleContext) -> RuleOutcome | None:
    """Plan rule 3: a file field is ``notApplicable`` by default.

    "Unless the attachment itself represents the substantive response required by the
    repository scope" — which is a scope question this code cannot answer, so the outcome is
    marked as requiring specification rather than presented as settled.
    """
    if context.interaction is not ResponseInteraction.FILE_UPLOAD:
        return None
    return RuleOutcome(
        rule_id="ELIG-003",
        component_kind=ComponentKind.FILE_OR_ATTACHMENT,
        decision=TypingDecision.NEEDS_REVIEW,
        reason_codes=("file_attachment", "scope_dependent"),
        evidence=_evidence("source_native_field_type", context.occurrence.source_native_field_type),
        decision_requires_specification=True,
    )


def _hidden_control_without_a_domain(context: RuleContext) -> RuleOutcome | None:
    """Plan rule 2: a control that only shows, hides, or navigates is not a component.

    Requires *both* a hidden display state and no response domain. A hidden field that still
    collects a value is hidden data, not a control, and administrative data stays eligible
    (plan rule 5).
    """
    hidden = any("HIDDEN" in tag.upper() for tag in context.action_tags) or (
        (context.occurrence.source_display_status or "").upper() == "HIDE"
    )
    if not hidden or context.has_response_domain:
        return None
    if context.interaction in {
        ResponseInteraction.FREE_TEXT,
        ResponseInteraction.LONG_TEXT,
        ResponseInteraction.CALCULATED,
    }:
        # A hidden free-text or calculated field still stores a value.
        return None

    return RuleOutcome(
        rule_id="ELIG-004",
        component_kind=ComponentKind.INTERFACE_CONTROL,
        decision=TypingDecision.NEEDS_REVIEW,
        reason_codes=("hidden_without_response_domain",),
        evidence=_evidence("source_display_status", context.occurrence.source_display_status),
        decision_requires_specification=True,
    )


def _a_recognised_field_that_records_a_value(context: RuleContext) -> RuleOutcome | None:
    """Plan rule 6: a recognised type and a label are **not** sufficient on their own.

    So this rule requires positive evidence that a value is stored: a response domain, or a
    value-bearing interaction with a recognised datatype.

    The **decision** is settled by that evidence — a component that stores a value may enter
    retrieval (plan rule 5 keeps administrative value fields eligible). The **kind** is not:
    whether the value is clinical or administrative is a semantic judgement Chapter 5
    governs, so the kind is left ``unknown`` and flagged rather than guessed (DL-025).
    """
    value_bearing = {
        ResponseInteraction.FREE_TEXT,
        ResponseInteraction.LONG_TEXT,
        ResponseInteraction.SINGLE_SELECT,
        ResponseInteraction.MULTI_SELECT,
    }
    if context.interaction not in value_bearing:
        return None
    if not context.normalised.datatype.recognised and not context.has_response_domain:
        return None
    if not context.label:
        return None

    return RuleOutcome(
        rule_id="ELIG-005",
        component_kind=ComponentKind.UNKNOWN,
        decision=TypingDecision.LINKABLE,
        reason_codes=(
            "records_a_value",
            "has_response_domain" if context.has_response_domain else "recognised_datatype",
            "kind_not_determined",
        ),
        evidence=_evidence("source_text_normalised", context.label[:120]),
        kind_requires_specification=True,
    )


def _unresolved(context: RuleContext) -> RuleOutcome | None:
    """Plan rule 7: a boundary case becomes ``needs_review`` rather than being forced."""
    return RuleOutcome(
        rule_id="ELIG-999",
        component_kind=ComponentKind.UNKNOWN,
        decision=TypingDecision.NEEDS_REVIEW,
        reason_codes=("no_rule_resolved",),
        evidence=_evidence("source_native_field_type", context.occurrence.source_native_field_type),
        decision_requires_specification=True,
    )


#: Rules in evaluation order. The first to return an outcome wins.
RULES: Sequence[EligibilityRule] = (
    EligibilityRule(
        "ELIG-001",
        "A display-only row records no value and is not a linkable component.",
        _display_only_is_not_a_component,
    ),
    EligibilityRule(
        "ELIG-002",
        "A calculated value is eligible and is typed as a derived value.",
        _calculated_values_stay_linkable,
    ),
    EligibilityRule(
        "ELIG-003",
        "A file attachment needs review: whether it is the substantive response is a "
        "scope question.",
        _file_fields_default_to_not_applicable,
    ),
    EligibilityRule(
        "ELIG-004",
        "A hidden control with no response domain needs review as a possible interface control.",
        _hidden_control_without_a_domain,
    ),
    EligibilityRule(
        "ELIG-005",
        "A component with positive evidence that it stores a value is linkable.",
        _a_recognised_field_that_records_a_value,
    ),
    EligibilityRule(
        "ELIG-999",
        "Nothing resolved this component; it needs review.",
        _unresolved,
    ),
)
