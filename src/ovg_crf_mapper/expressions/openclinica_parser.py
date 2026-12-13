"""Parse OpenClinica conditional display and external rule expressions.

Two very different inputs.

**Inline conditional display** is ``CONTROL_ITEM,VALUE,MESSAGE`` and can express exactly one
equality against a native option code. Stage 3 already split it; this module turns those
parts into the shared tree. The message is never parsed as logic.

**External rule expressions** come from Rule XML and use OpenClinica's own syntax::

    SE_DIAG.F_DIAG.IG_OBS.I_PYREXIA eq "1"

Operators are words (``eq``, ``ne``, ``gt``, ``gte``, ``lt``, ``lte``) and targets are dotted
OIDs whose final ``I_`` segment names the item.
"""

from __future__ import annotations

import re

from ovg_crf_mapper.contracts.enums import ExpressionParseStatus, SourcePlatform
from ovg_crf_mapper.expressions.ast import (
    Comparison,
    ComparisonOp,
    ExpressionNode,
    FieldRef,
    LiteralValue,
    Logical,
    LogicalOp,
    Unparsed,
    is_complete,
)
from ovg_crf_mapper.expressions.parser_base import (
    ExpressionKind,
    ParsedExpression,
    ParseFinding,
    literal_from_text,
)

__all__ = ["parse_inline_condition", "parse_openclinica_rule_expression"]

#: OpenClinica writes comparison operators as words.
_WORD_OPERATORS: dict[str, ComparisonOp] = {
    "eq": ComparisonOp.EQ,
    "ne": ComparisonOp.NE,
    "gt": ComparisonOp.GT,
    "gte": ComparisonOp.GE,
    "ge": ComparisonOp.GE,
    "lt": ComparisonOp.LT,
    "lte": ComparisonOp.LE,
    "le": ComparisonOp.LE,
}

#: A dotted target whose final segment names an item.
_OID_TARGET = re.compile(r"^[A-Za-z0-9_.]*\bI_([A-Za-z0-9_]+)$")

_TERM = re.compile(r'"[^"]*"|\'[^\']*\'|[A-Za-z0-9_.]+')


def _operand(text: str) -> ExpressionNode:
    """Turn one term into a field reference or a literal.

    A dotted OID naming an item becomes a field reference. Anything else stays a literal,
    because inventing a field reference from an unrecognised token would fabricate a
    dependency the source does not state.
    """
    match = _OID_TARGET.match(text)
    if match:
        return FieldRef(name=match.group(1), qualifier=text)
    return literal_from_text(text)


def parse_inline_condition(
    *, control_item: str | None, control_value: str | None, raw: str
) -> ParsedExpression:
    """Build the tree for one ``SIMPLE_CONDITIONAL_DISPLAY`` cell.

    The value is a native option code, so it is kept as a string literal even when it looks
    numeric. Matching it against a label later would fail; matching it against a number would
    map codes by numeric coincidence.
    """
    if not control_item or control_value is None:
        return ParsedExpression.failed(
            original=raw,
            platform=SourcePlatform.OPENCLINICA3,
            kind=ExpressionKind.CONDITIONAL_DISPLAY,
            reason=(
                "the cell does not supply both a control item and a control value, so no "
                "condition can be represented"
            ),
            code="incomplete_conditional_display",
        )

    tree = Comparison(
        op=ComparisonOp.EQ,
        left=FieldRef(name=control_item),
        right=LiteralValue(raw=control_value, value=control_value, kind="string"),
    )
    return ParsedExpression(
        original_expression=raw,
        source_platform=SourcePlatform.OPENCLINICA3,
        expression_kind=ExpressionKind.CONDITIONAL_DISPLAY,
        parsed_ast=tree,
        parse_status=ExpressionParseStatus.PARSED,
        parse_findings=(
            ParseFinding(
                code="single_equality_only",
                message=(
                    "inline conditional display can express only one equality against a "
                    "native option code; any further applicability lives in external rules"
                ),
                fragment=raw,
            ),
        ),
    )


def parse_openclinica_rule_expression(
    expression: str | None, *, kind: ExpressionKind = ExpressionKind.EXTERNAL_RULE
) -> ParsedExpression | None:
    """Parse an OpenClinica rule expression.

    Handles word operators and ``and``/``or`` conjunctions. Anything else is retained as an
    unparsed fragment with its raw text, rather than approximated.
    """
    if expression is None or not expression.strip():
        return None

    original = expression.strip()
    findings: list[ParseFinding] = []

    # Parentheses change association, and mis-associating a rule would change which items a
    # condition applies to. Retain rather than guess.
    if "(" in original or ")" in original:
        return ParsedExpression(
            original_expression=original,
            source_platform=SourcePlatform.OPENCLINICA3,
            expression_kind=kind,
            parsed_ast=Unparsed(
                raw=original, reason="parenthesised rule expressions are not yet parsed"
            ),
            parse_status=ExpressionParseStatus.PARTIAL,
            parse_findings=(
                ParseFinding(
                    code="unsupported_grouping",
                    message=(
                        "the expression uses parentheses, which this parser does not yet "
                        "associate; the raw expression is retained"
                    ),
                    fragment=original,
                ),
            ),
        )

    parts = re.split(r"\s+(and|or)\s+", original, flags=re.IGNORECASE)
    operands: list[ExpressionNode] = []
    operators: list[str] = []
    for index, part in enumerate(parts):
        if index % 2 == 1:
            operators.append(part.casefold())
            continue
        operands.append(_parse_comparison(part, findings))

    tree: ExpressionNode
    if not operators:
        tree = operands[0]
    elif len(set(operators)) > 1:
        findings.append(
            ParseFinding(
                code="mixed_conjunctions",
                message=(
                    "the expression mixes 'and' and 'or' without parentheses, so operator "
                    "precedence is ambiguous; the raw expression is retained"
                ),
                fragment=original,
            )
        )
        tree = Unparsed(raw=original, reason="ambiguous mixed conjunctions")
    else:
        operator = LogicalOp.AND if operators[0] == "and" else LogicalOp.OR
        tree = Logical(op=operator, operands=tuple(operands))

    complete = is_complete(tree)
    return ParsedExpression(
        original_expression=original,
        source_platform=SourcePlatform.OPENCLINICA3,
        expression_kind=kind,
        parsed_ast=tree,
        parse_status=(ExpressionParseStatus.PARSED if complete else ExpressionParseStatus.PARTIAL),
        parse_findings=tuple(findings),
    )


def _parse_comparison(text: str, findings: list[ParseFinding]) -> ExpressionNode:
    terms = _TERM.findall(text.strip())
    if len(terms) != 3:
        findings.append(
            ParseFinding(
                code="unrecognised_comparison",
                message="expected 'left <operator> right'",
                fragment=text.strip(),
            )
        )
        return Unparsed(raw=text.strip(), reason="not a recognised comparison")

    left, operator, right = terms
    op = _WORD_OPERATORS.get(operator.casefold())
    if op is None:
        findings.append(
            ParseFinding(
                code="unknown_operator",
                message=f"operator {operator!r} is not recognised",
                fragment=text.strip(),
            )
        )
        return Unparsed(raw=text.strip(), reason=f"unknown operator {operator!r}")

    return Comparison(op=op, left=_operand(left), right=_operand(right))
