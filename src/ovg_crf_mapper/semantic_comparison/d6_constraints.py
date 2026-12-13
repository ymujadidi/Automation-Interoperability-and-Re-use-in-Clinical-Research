"""D6 — applicability, compared as logic rather than as prose.

The source side has a parsed constraint tree (Stage 4). The reference side has a sentence,
which :mod:`reference_applicability` classifies under DL-049. Where **both** sides can be put
into logical form, the comparison is symbolic:

===============================  ==============================  ===================
Logical relation                 Meaning                         D6 state
===============================  ==============================  ===================
``EQUIVALENT``                   the same set of situations      ``same``
``SOURCE_IMPLIES_REFERENCE``     source applies where reference  ``source_narrower``
                                 does, and not always
``MATERIALLY_DIFFERENT``         the source excludes situations  ``different``
                                 the reference includes, or
                                 applies in none at all
``UNRESOLVED``                   one side is not representable   ``unknown``
===============================  ==============================  ===================

**What the reference side can be.** A sentence read as ``generic_scope`` is the constraint
``⊤`` — always applicable. Anything else is an explicit condition this pipeline does not
structurally interpret, and is therefore ``INDETERMINATE``: not "no condition", not "some
condition we can compare", but a sentence we decline to formalise (DL-049).

Because ⊤ is implied by everything, ``MATERIALLY_DIFFERENT`` is reachable in exactly one
shape: a source constraint that is **contradictory**. A gate that can never be satisfied means
the field is never collected, which is not the same scope as one that always applies. That case
is rare and is a source defect worth surfacing rather than scoring as "narrower".

**What the AST adds over the boolean it replaces.** Three things, each a case the previous
comparator got wrong or could not see:

* a tautological gate (``x <> '' or x = ''``) is ``⊤``, not a narrowing condition;
* a tree containing an ``Unparsed`` fragment is **indeterminate**, not a condition — a
  partially understood expression cannot be said to imply anything;
* an ``OpaqueCall`` is likewise indeterminate: the parser recognised the call and did not
  interpret it, and treating "we saw a function" as "we know what it restricts" is the error
  the node type exists to prevent.

**Missing rule material is not evidence of no condition.** An OpenClinica package supplied
without its Rule/RuleAssignment files says nothing about whether conditions exist. That
distinction lives in ``applicability_evidence_status`` and is preserved unchanged: only
``none_encoded_in_supplied_sources`` and ``not_applicable`` mean "we looked and found none".
"""

from __future__ import annotations

from enum import StrEnum

from ovg_crf_mapper.expressions.ast import (
    Comparison,
    ComparisonOp,
    ExpressionNode,
    LiteralValue,
    Logical,
    LogicalOp,
    Membership,
    NullTest,
    OpaqueCall,
    Unparsed,
    walk,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion

__all__ = [
    "D6_CONSTRAINT_VERSION",
    "ConstraintForm",
    "ConstraintRelation",
    "classify_constraint",
    "compare_constraints",
    "relation_to_conclusion",
]

#: Bumped when the classification or the comparison changes. Part of the scientific policy.
D6_CONSTRAINT_VERSION = "d6-constraint-logic-1.0.0"


class ConstraintForm(StrEnum):
    """What a constraint amounts to, once normalised."""

    #: Always satisfied. The field is always applicable.
    TAUTOLOGY = "tautology"
    #: Never satisfied. The field is never applicable — a source defect, not a narrow scope.
    CONTRADICTION = "contradiction"
    #: A real restriction, satisfied in some situations and not others.
    CONDITION = "condition"
    #: Not representable: unparsed fragments, uninterpreted calls, or prose declined.
    INDETERMINATE = "indeterminate"


class ConstraintRelation(StrEnum):
    """How two constraints stand to each other."""

    EQUIVALENT = "equivalent"
    SOURCE_IMPLIES_REFERENCE = "source_implies_reference"
    MATERIALLY_DIFFERENT = "materially_different"
    UNRESOLVED = "unresolved"


def _negation_of(left: ExpressionNode, right: ExpressionNode) -> bool:
    """Whether two nodes are each other's negation, on the shapes worth recognising.

    Deliberately narrow. Recognising more would need a normal form, and a normal form built
    without a decision procedure is a source of confident wrong answers. The shapes here are
    the ones platforms actually emit for "always show this field".
    """
    if isinstance(left, NullTest) and isinstance(right, NullTest):
        return left.negated != right.negated and left.value == right.value
    if isinstance(left, Logical) and left.op is LogicalOp.NOT and len(left.operands) == 1:
        return left.operands[0] == right
    if isinstance(right, Logical) and right.op is LogicalOp.NOT and len(right.operands) == 1:
        return right.operands[0] == left
    if isinstance(left, Comparison) and isinstance(right, Comparison):
        opposites = {
            (ComparisonOp.EQ, ComparisonOp.NE),
            (ComparisonOp.NE, ComparisonOp.EQ),
            (ComparisonOp.GT, ComparisonOp.LE),
            (ComparisonOp.LE, ComparisonOp.GT),
            (ComparisonOp.LT, ComparisonOp.GE),
            (ComparisonOp.GE, ComparisonOp.LT),
        }
        return (
            (left.op, right.op) in opposites
            and left.left == right.left
            and left.right == right.right
        )
    if isinstance(left, Membership) and isinstance(right, Membership):
        return (
            left.negated != right.negated
            and left.value == right.value
            and left.options == right.options
        )
    return False


def _contradictory_comparison(node: Comparison) -> bool:
    """Two literals compared with a fixed answer, e.g. ``'1' = '2'``."""
    if not isinstance(node.left, LiteralValue) or not isinstance(node.right, LiteralValue):
        return False
    if node.op is ComparisonOp.EQ:
        return node.left.raw != node.right.raw
    if node.op is ComparisonOp.NE:
        return node.left.raw == node.right.raw
    return False


def classify_constraint(node: ExpressionNode | None) -> ConstraintForm:
    """What a parsed source constraint amounts to.

    Conservative in one direction on purpose: anything not recognised as a tautology or a
    contradiction, and fully representable, is a ``CONDITION``. Anything not fully
    representable is ``INDETERMINATE``. A wrong ``TAUTOLOGY`` would erase a real restriction;
    a wrong ``CONDITION`` costs only a narrower state than the truth.
    """
    if node is None:
        return ConstraintForm.INDETERMINATE

    # A tree that is not fully understood cannot be reasoned about, however much of it parsed.
    for child in walk(node):
        if isinstance(child, Unparsed | OpaqueCall):
            return ConstraintForm.INDETERMINATE

    if isinstance(node, Logical):
        if node.op is LogicalOp.OR:
            for index, first in enumerate(node.operands):
                for second in node.operands[index + 1 :]:
                    if _negation_of(first, second):
                        return ConstraintForm.TAUTOLOGY
        if node.op is LogicalOp.AND:
            for index, first in enumerate(node.operands):
                for second in node.operands[index + 1 :]:
                    if _negation_of(first, second):
                        return ConstraintForm.CONTRADICTION
            if any(
                classify_constraint(operand) is ConstraintForm.CONTRADICTION
                for operand in node.operands
            ):
                return ConstraintForm.CONTRADICTION
        if node.op is LogicalOp.OR and all(
            classify_constraint(operand) is ConstraintForm.CONTRADICTION
            for operand in node.operands
        ):
            return ConstraintForm.CONTRADICTION

    if isinstance(node, Comparison) and _contradictory_comparison(node):
        return ConstraintForm.CONTRADICTION

    if isinstance(node, LiteralValue):
        if node.kind == "boolean":
            return ConstraintForm.TAUTOLOGY if node.value else ConstraintForm.CONTRADICTION
        return ConstraintForm.INDETERMINATE

    return ConstraintForm.CONDITION


def compare_constraints(
    source: ConstraintForm, reference: ConstraintForm
) -> tuple[ConstraintRelation, str, str | None]:
    """How the source constraint stands to the reference constraint.

    Returns the relation, a reason and a rule id. The reference side is ``TAUTOLOGY`` where
    DL-049 licenses reading its sentence as a generic scope, and ``INDETERMINATE`` otherwise.
    """
    if reference is ConstraintForm.INDETERMINATE:
        return (
            ConstraintRelation.UNRESOLVED,
            "the reference applicability sentence is not licensed to be read as a logical "
            "constraint, so there is nothing to compare against",
            "D6-C01",
        )
    if source is ConstraintForm.INDETERMINATE:
        return (
            ConstraintRelation.UNRESOLVED,
            "the source constraint is not fully represented — an unparsed fragment or an "
            "uninterpreted call — and a partially understood condition implies nothing",
            "D6-C02",
        )

    if reference is ConstraintForm.TAUTOLOGY:
        if source is ConstraintForm.TAUTOLOGY:
            return (
                ConstraintRelation.EQUIVALENT,
                "the reference scope is generic and the source constraint is satisfied in every "
                "situation, so both apply always",
                "D6-C03",
            )
        if source is ConstraintForm.CONTRADICTION:
            return (
                ConstraintRelation.MATERIALLY_DIFFERENT,
                "the reference scope is generic but the source gate can never be satisfied, so "
                "the source field is never collected; that is not a narrower scope, it is a "
                "different one (and probably a source defect)",
                "D6-C04",
            )
        return (
            ConstraintRelation.SOURCE_IMPLIES_REFERENCE,
            "the reference scope is generic and the source adds a restriction, so wherever the "
            "source applies the reference item does too, and not the other way round",
            "D6-C05",
        )

    # A reference side that is a real condition is not reachable today: DL-049 licenses only
    # generic scopes. Kept explicit rather than as a fallthrough, so the day a structural
    # reading of reference conditions arrives, the gap is visible instead of silently wrong.
    return (
        ConstraintRelation.UNRESOLVED,
        f"no accepted rule compares a source {source.value} with a reference {reference.value}",
        None,
    )


def relation_to_conclusion(relation: ConstraintRelation) -> Conclusion:
    """The pipeline conclusion a logical relation records as.

    The workbook state is chosen from the conclusion by the versioned state policy, so this
    function names a conclusion and never a workbook string (DL-011, DL-013).
    """
    return {
        ConstraintRelation.EQUIVALENT: Conclusion.SAME,
        ConstraintRelation.SOURCE_IMPLIES_REFERENCE: Conclusion.SOURCE_NARROWER,
        ConstraintRelation.MATERIALLY_DIFFERENT: Conclusion.DIFFERENT,
        ConstraintRelation.UNRESOLVED: Conclusion.UNKNOWN,
    }[relation]
