"""The boundary between a parsed expression and a semantic applicability constraint.

A parsed tree is syntax. Whether a platform's *visibility rule* also constitutes a semantic
*applicability constraint* is a scientific question, and it is now settled.

`OVG_SCIENTIFIC_SPECIFICATION.md` section 2.1: where a platform rule expresses that
question `q` is available only when condition `phi` holds, the canonical semantic constraint
is `NOT phi -> q is empty/not populated`. The original SHOW/HIDE/branching expression stays
in the platform profile.

So gating expressions are read as applicability constraints by default, and the policy names
the specification that authorises it. The policy remains an explicit versioned object rather
than an implicit default, which is what made this a configuration decision with an audit
trail rather than a code edit buried in a parser (DL-048, superseding DL-023).

What the specification settles is the *source* side only. Comparing a source applicability
constraint against a reference item's applicability, which the workbook states as prose,
is a separate question the specification does not answer -- see DL-049 and `compare_d6`.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.expressions.parser_base import ExpressionKind, ParsedExpression

__all__ = [
    "APPLICABILITY_POLICY_VERSION",
    "SPECIFICATION_SOURCE",
    "ApplicabilityInterpretation",
    "ApplicabilityPolicy",
    "SemanticRole",
    "interpret_applicability",
]

#: Version of the interpretation policy, recorded on every interpretation. Bumped when the
#: reading moved from deferred to the specification's section 2.1 reading (DL-048).
APPLICABILITY_POLICY_VERSION = "applicability-policy-spec-2.1-1"

#: The accepted document authorising the non-deferred reading.
SPECIFICATION_SOURCE = "OVG_SCIENTIFIC_SPECIFICATION.md section 2.1"


class SemanticRole(StrEnum):
    """What a parsed expression is taken to mean.

    ``REQUIRES_SPECIFICATION`` remains available for an expression kind whose reading is
    genuinely unsettled. It is no longer the default for gating expressions: the
    specification settles those.
    """

    #: The source states this governs whether the component applies at all.
    APPLICABILITY_CONSTRAINT = "applicability_constraint"
    #: The source states this governs display only.
    UI_VISIBILITY = "ui_visibility"
    #: This computes a value rather than gating one.
    DERIVATION = "derivation"
    #: Syntax parsed; the semantic reading awaits an accepted specification.
    REQUIRES_SPECIFICATION = "requires_specification"


class ApplicabilityPolicy(BaseModel):
    """How platform expression kinds map onto semantic roles.

    Gating expressions read as applicability constraints, per specification section 2.1. The
    policy version and the authorising specification travel with every interpretation it
    produces, so an assertion made under the old deferred reading stays distinguishable from
    one made under this reading.

    A deployment may still set any role back to ``REQUIRES_SPECIFICATION``; doing so is a
    recorded decision like any other.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = APPLICABILITY_POLICY_VERSION
    branching_logic_role: SemanticRole = SemanticRole.APPLICABILITY_CONSTRAINT
    conditional_display_role: SemanticRole = SemanticRole.APPLICABILITY_CONSTRAINT
    #: An OpenClinica RuleAssignment gating an item makes the same claim as inline branching
    #: logic: the item is not populated unless the condition holds. Only a rule that was
    #: actually supplied and parsed reaches here; an unsupplied rule is absent evidence
    #: (specification section 2.4) and never becomes a constraint.
    external_rule_role: SemanticRole = SemanticRole.APPLICABILITY_CONSTRAINT
    calculation_role: SemanticRole = SemanticRole.DERIVATION
    specification_source: str | None = Field(
        default=SPECIFICATION_SOURCE,
        description=(
            "The accepted document authorising the reading. Required for any gating role "
            "other than requires_specification."
        ),
    )

    def role_for(self, kind: ExpressionKind) -> SemanticRole:
        return {
            ExpressionKind.BRANCHING_LOGIC: self.branching_logic_role,
            ExpressionKind.CONDITIONAL_DISPLAY: self.conditional_display_role,
            ExpressionKind.EXTERNAL_RULE: self.external_rule_role,
            ExpressionKind.CALCULATION: self.calculation_role,
        }[kind]

    def defers_every_gating_role(self) -> bool:
        """Whether every gating role is still awaiting a specification.

        False under the current default. Kept because a deployment may deliberately return
        to the deferred reading, and Stage 4 reports which reading produced a run.
        """
        return all(
            role is SemanticRole.REQUIRES_SPECIFICATION
            for role in (
                self.branching_logic_role,
                self.conditional_display_role,
                self.external_rule_role,
            )
        )


class ApplicabilityInterpretation(BaseModel):
    """A parsed expression plus the semantic reading applied to it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    expression: ParsedExpression
    semantic_role: SemanticRole
    policy_version: str
    specification_source: str | None = None
    requires_specification_confirmation: bool = Field(
        description=(
            "True while the reading is unsettled. A consumer must not treat the expression "
            "as a semantic applicability constraint while this holds."
        )
    )

    @property
    def is_applicability_constraint(self) -> bool:
        """Whether this may be used as a semantic applicability constraint.

        True under the specification's section 2.1 reading for a parsed gating expression.
        False for a policy returned to the deferred reading, and false for a policy that
        claims the constraint reading without naming the document authorising it.
        """
        return (
            self.semantic_role is SemanticRole.APPLICABILITY_CONSTRAINT
            and not self.requires_specification_confirmation
        )


def interpret_applicability(
    expression: ParsedExpression, *, policy: ApplicabilityPolicy | None = None
) -> ApplicabilityInterpretation:
    """Apply the configured reading to a parsed expression.

    Does not promote a visibility rule to an applicability constraint unless the policy says
    so *and* names the specification that authorises it.
    """
    active = policy or ApplicabilityPolicy()
    role = active.role_for(expression.expression_kind)

    unsettled = role is SemanticRole.REQUIRES_SPECIFICATION or (
        role is SemanticRole.APPLICABILITY_CONSTRAINT and active.specification_source is None
    )

    return ApplicabilityInterpretation(
        expression=expression,
        semantic_role=role,
        policy_version=active.version,
        specification_source=active.specification_source,
        requires_specification_confirmation=unsettled,
    )
