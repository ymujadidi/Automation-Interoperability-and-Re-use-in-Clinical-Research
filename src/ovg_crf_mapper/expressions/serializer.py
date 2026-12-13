"""Canonical serialisation of an expression tree, for audit and comparison.

Produces a stable, readable text form. Two trees with the same structure serialise
identically regardless of how the source wrote them, which is what makes a stored expression
comparable across platforms without re-parsing.

The serialised form is never fed back to a platform. It is an audit representation.
"""

from __future__ import annotations

from ovg_crf_mapper.expressions.ast import (
    Arithmetic,
    ArithmeticOp,
    Comparison,
    ComparisonOp,
    ExpressionNode,
    FieldRef,
    LiteralValue,
    Logical,
    LogicalOp,
    Membership,
    NullTest,
    OpaqueCall,
    Unparsed,
)
from ovg_crf_mapper.provenance.hashing import hash_text

__all__ = ["expression_digest", "serialise"]

_COMPARISON_SYMBOLS: dict[ComparisonOp, str] = {
    ComparisonOp.EQ: "=",
    ComparisonOp.NE: "<>",
    ComparisonOp.GT: ">",
    ComparisonOp.GE: ">=",
    ComparisonOp.LT: "<",
    ComparisonOp.LE: "<=",
}

_ARITHMETIC_SYMBOLS: dict[ArithmeticOp, str] = {
    ArithmeticOp.ADD: "+",
    ArithmeticOp.SUB: "-",
    ArithmeticOp.MUL: "*",
    ArithmeticOp.DIV: "/",
}


def serialise(node: ExpressionNode) -> str:
    """Render a tree in canonical form.

    Parentheses are always explicit around composite operands, so the text carries the
    tree's association rather than relying on a reader knowing precedence.
    """
    if isinstance(node, LiteralValue):
        if node.kind == "string":
            escaped = str(node.value).replace("'", "\\'")
            return f"'{escaped}'"
        if node.kind == "null":
            return "null"
        if node.kind == "boolean":
            return "true" if node.value else "false"
        number = float(node.value) if node.value is not None else 0.0
        return str(int(number)) if number.is_integer() else str(number)

    if isinstance(node, FieldRef):
        text = f"[{node.name}"
        if node.qualifier:
            text += f"@{node.qualifier}"
        if node.choice_code:
            text += f"({node.choice_code})"
        return text + "]"

    if isinstance(node, Comparison):
        return f"({serialise(node.left)} {_COMPARISON_SYMBOLS[node.op]} {serialise(node.right)})"

    if isinstance(node, Logical):
        if node.op is LogicalOp.NOT:
            return f"(not {serialise(node.operands[0])})"
        joiner = f" {node.op.value} "
        return "(" + joiner.join(serialise(operand) for operand in node.operands) + ")"

    if isinstance(node, Membership):
        options = ", ".join(serialise(option) for option in node.options)
        keyword = "not in" if node.negated else "in"
        return f"({serialise(node.value)} {keyword} [{options}])"

    if isinstance(node, NullTest):
        keyword = "is not null" if node.negated else "is null"
        return f"({serialise(node.value)} {keyword})"

    if isinstance(node, Arithmetic):
        return f"({serialise(node.left)} {_ARITHMETIC_SYMBOLS[node.op]} {serialise(node.right)})"

    if isinstance(node, OpaqueCall):
        arguments = ", ".join(serialise(argument) for argument in node.arguments)
        return f"{node.name}?({arguments})"

    if isinstance(node, Unparsed):
        # Unparsed fragments are marked so a serialised expression can never be mistaken for
        # a complete representation of its source.
        return f"<unparsed:{node.raw}>"

    raise TypeError(f"unknown expression node: {type(node).__name__}")  # pragma: no cover


def expression_digest(node: ExpressionNode) -> str:
    """Stable digest of a tree's canonical form, for comparison and audit."""
    return hash_text(serialise(node))
