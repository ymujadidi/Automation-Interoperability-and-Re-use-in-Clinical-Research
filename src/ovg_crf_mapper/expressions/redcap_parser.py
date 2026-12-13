"""Parse REDCap branching logic and calculations.

REDCap branching logic looks like::

    [confirm_id] <> "" and [confirm_id] = [participant_id] and [visit_date] <> ""

and a calculation like::

    round([weight_kg]/(([height_cm]/100)*([height_cm]/100)),1)

Both are parsed into the shared tree. Functions REDCap defines but this parser does not
interpret — ``round``, ``datediff``, ``if`` — become :class:`OpaqueCall` nodes with their
arguments parsed, so a later stage sees exactly what was called without the parser
pretending to understand it.
"""

from __future__ import annotations

import re

from ovg_crf_mapper.contracts.enums import ExpressionParseStatus, SourcePlatform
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
    NullTest,
    OpaqueCall,
    Unparsed,
    is_complete,
)
from ovg_crf_mapper.expressions.parser_base import (
    ExpressionKind,
    ParsedExpression,
    ParseFinding,
    Token,
    TokenKind,
    literal_from_text,
    tokenise,
)

__all__ = ["parse_redcap_expression"]

_FIELD = re.compile(r"\[([A-Za-z0-9_]+)(?:\[([A-Za-z0-9_]+)\])?(?:\(([^)]*)\))?\]")

_COMPARISONS: dict[str, ComparisonOp] = {
    "=": ComparisonOp.EQ,
    "==": ComparisonOp.EQ,
    "<>": ComparisonOp.NE,
    "!=": ComparisonOp.NE,
    ">": ComparisonOp.GT,
    ">=": ComparisonOp.GE,
    "<": ComparisonOp.LT,
    "<=": ComparisonOp.LE,
}

_ARITHMETIC: dict[str, ArithmeticOp] = {
    "+": ArithmeticOp.ADD,
    "-": ArithmeticOp.SUB,
    "*": ArithmeticOp.MUL,
    "/": ArithmeticOp.DIV,
}

#: REDCap's own keywords. Anything else followed by "(" is an uninterpreted function.
_LOGICAL_KEYWORDS = {"and", "or", "not"}


class _Parser:
    """Recursive-descent parser over the shared token stream."""

    def __init__(self, tokens: tuple[Token, ...], original: str) -> None:
        self.tokens = tokens
        self.original = original
        self.position = 0
        self.findings: list[ParseFinding] = []

    # -- token helpers -----------------------------------------------------------------

    def peek(self) -> Token | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def take(self) -> Token | None:
        token = self.peek()
        if token is not None:
            self.position += 1
        return token

    def at_keyword(self, *words: str) -> bool:
        token = self.peek()
        return (
            token is not None and token.kind is TokenKind.IDENT and token.text.casefold() in words
        )

    def at_operator(self, *symbols: str) -> bool:
        token = self.peek()
        return token is not None and token.kind is TokenKind.OPERATOR and token.text in symbols

    # -- grammar -----------------------------------------------------------------------

    def parse(self) -> ExpressionNode:
        node = self.parse_or()
        if remaining := self.tokens[self.position :]:
            fragment = " ".join(token.text for token in remaining)
            self.findings.append(
                ParseFinding(
                    code="trailing_tokens",
                    message="tokens remain after a complete expression was parsed",
                    fragment=fragment,
                )
            )
            return Logical(
                op=LogicalOp.AND,
                operands=(node, Unparsed(raw=fragment, reason="trailing tokens")),
            )
        return node

    def parse_or(self) -> ExpressionNode:
        operands = [self.parse_and()]
        while self.at_keyword("or"):
            self.take()
            operands.append(self.parse_and())
        return (
            operands[0]
            if len(operands) == 1
            else Logical(op=LogicalOp.OR, operands=tuple(operands))
        )

    def parse_and(self) -> ExpressionNode:
        operands = [self.parse_not()]
        while self.at_keyword("and"):
            self.take()
            operands.append(self.parse_not())
        return (
            operands[0]
            if len(operands) == 1
            else Logical(op=LogicalOp.AND, operands=tuple(operands))
        )

    def parse_not(self) -> ExpressionNode:
        if self.at_keyword("not"):
            self.take()
            return Logical(op=LogicalOp.NOT, operands=(self.parse_not(),))
        return self.parse_comparison()

    def parse_comparison(self) -> ExpressionNode:
        left = self.parse_additive()
        token = self.peek()
        if token is not None and token.kind is TokenKind.OPERATOR and token.text in _COMPARISONS:
            self.take()
            right = self.parse_additive()
            operator = _COMPARISONS[token.text]

            # `x <> ""` and `x = ""` are REDCap's emptiness tests. Recording them as null
            # tests keeps "is this answered" distinct from "does this equal a value", which
            # a later comparison would otherwise have to rediscover.
            if (
                isinstance(right, LiteralValue)
                and right.kind == "string"
                and right.value == ""
                and operator in {ComparisonOp.EQ, ComparisonOp.NE}
            ):
                return NullTest(
                    value=left,
                    negated=operator is ComparisonOp.NE,
                    source_form=f'{operator.value} ""',
                )
            return Comparison(op=operator, left=left, right=right)
        return left

    def parse_additive(self) -> ExpressionNode:
        node = self.parse_multiplicative()
        while self.at_operator("+", "-"):
            token = self.take()
            assert token is not None
            node = Arithmetic(
                op=_ARITHMETIC[token.text], left=node, right=self.parse_multiplicative()
            )
        return node

    def parse_multiplicative(self) -> ExpressionNode:
        node = self.parse_primary()
        while self.at_operator("*", "/"):
            token = self.take()
            assert token is not None
            node = Arithmetic(op=_ARITHMETIC[token.text], left=node, right=self.parse_primary())
        return node

    def parse_primary(self) -> ExpressionNode:
        token = self.take()
        if token is None:
            self.findings.append(
                ParseFinding(code="unexpected_end", message="the expression ends unexpectedly")
            )
            return Unparsed(raw="", reason="unexpected end of expression")

        if token.kind is TokenKind.FIELD:
            match = _FIELD.match(token.text)
            if match is None:  # pragma: no cover - tokeniser guarantees the shape
                return Unparsed(raw=token.text, reason="malformed field reference")
            return FieldRef(
                name=match.group(1),
                qualifier=match.group(2),
                choice_code=match.group(3),
            )

        if token.kind in {TokenKind.NUMBER, TokenKind.STRING}:
            return literal_from_text(token.text)

        if token.kind is TokenKind.LPAREN:
            node = self.parse_or()
            closing = self.peek()
            if closing is not None and closing.kind is TokenKind.RPAREN:
                self.take()
            else:
                self.findings.append(
                    ParseFinding(
                        code="unbalanced_parenthesis",
                        message="an opening parenthesis is never closed",
                        fragment=self.original,
                    )
                )
            return node

        if token.kind is TokenKind.IDENT:
            name = token.text
            following = self.peek()
            if following is not None and following.kind is TokenKind.LPAREN:
                return self.parse_call(name)
            if name.casefold() in _LOGICAL_KEYWORDS:
                return Unparsed(raw=name, reason=f"misplaced keyword {name!r}")
            # A bare identifier in REDCap logic is unusual; keep it as a literal rather
            # than guessing it is a field reference.
            return literal_from_text(name)

        return Unparsed(raw=token.text, reason=f"unexpected token {token.text!r}")

    def parse_call(self, name: str) -> ExpressionNode:
        """Parse a function call, keeping it uninterpreted.

        The arguments are parsed so the referenced fields remain visible, but the call's
        meaning is not modelled. Stage 4 does not know what ``datediff`` does, and guessing
        would be worse than saying so.
        """
        start = self.position
        self.take()  # consume "("
        arguments: list[ExpressionNode] = []
        depth = 1
        if self.peek() is not None and self.peek().kind is TokenKind.RPAREN:  # type: ignore[union-attr]
            self.take()
            depth = 0
        else:
            while depth > 0:
                arguments.append(self.parse_or())
                token = self.take()
                if token is None:
                    self.findings.append(
                        ParseFinding(
                            code="unbalanced_parenthesis",
                            message=f"call to {name!r} is never closed",
                            fragment=self.original,
                        )
                    )
                    break
                if token.kind is TokenKind.RPAREN:
                    depth = 0
                elif token.kind is not TokenKind.COMMA:
                    arguments.append(
                        Unparsed(raw=token.text, reason=f"unexpected token in call to {name!r}")
                    )

        raw = " ".join(t.text for t in self.tokens[start - 1 : self.position])
        self.findings.append(
            ParseFinding(
                code="uninterpreted_function",
                message=(
                    f"function {name!r} is retained as an opaque call; its semantics are not "
                    "modelled by this parser"
                ),
                fragment=raw,
            )
        )
        return OpaqueCall(name=name, arguments=tuple(arguments), raw=raw)


def parse_redcap_expression(
    expression: str | None, *, kind: ExpressionKind
) -> ParsedExpression | None:
    """Parse one REDCap expression into the shared tree.

    Returns ``None`` for an absent expression — absence is not a parse failure and must not
    be recorded as one.
    """
    if expression is None or not expression.strip():
        return None

    original = expression.strip()
    tokens, token_findings = tokenise(original)
    if not tokens:
        return ParsedExpression.failed(
            original=original,
            platform=SourcePlatform.REDCAP,
            kind=kind,
            reason="the expression contains no recognisable tokens",
        )

    parser = _Parser(tokens, original)
    try:
        tree = parser.parse()
    except RecursionError:  # pragma: no cover - guards pathological nesting
        return ParsedExpression.failed(
            original=original,
            platform=SourcePlatform.REDCAP,
            kind=kind,
            reason="the expression nests too deeply to parse",
        )

    findings = (*token_findings, *parser.findings)
    complete = is_complete(tree) and not any(
        finding.code in {"trailing_tokens", "unbalanced_parenthesis", "unrecognised_character"}
        for finding in findings
    )
    status = ExpressionParseStatus.PARSED if complete else ExpressionParseStatus.PARTIAL

    return ParsedExpression(
        original_expression=original,
        source_platform=SourcePlatform.REDCAP,
        expression_kind=kind,
        parsed_ast=tree,
        parse_status=status,
        parse_findings=findings,
    )
