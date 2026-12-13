"""Shared parser machinery and the parse result contract.

Every parse returns a :class:`ParsedExpression` carrying the original text, the platform,
the parser version, the tree, a status, and any findings. Nothing is discarded: an
expression that cannot be fully represented is returned as ``PARTIAL`` or ``PARSE_FAILED``
with the raw text intact.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.enums import ExpressionParseStatus, SourcePlatform
from ovg_crf_mapper.expressions.ast import (
    ExpressionNode,
    LiteralValue,
    Unparsed,
    field_references,
    is_complete,
)

__all__ = [
    "PARSER_VERSION",
    "ExpressionKind",
    "ParseFinding",
    "ParsedExpression",
    "Token",
    "TokenKind",
    "literal_from_text",
    "tokenise",
]

#: Version of the parsing behaviour, recorded on every result. Distinct from the package
#: version so a change in how expressions are read is visible in an audit record.
PARSER_VERSION = "expr-1.0.0"


class ExpressionKind(StrEnum):
    """What the source says this expression is *for*.

    Not what it means. A platform's visibility rule is recorded as a visibility rule; whether
    it also constitutes a semantic applicability constraint is a separate question that
    Chapter 3 governs (DL-023).
    """

    BRANCHING_LOGIC = "branching_logic"
    CONDITIONAL_DISPLAY = "conditional_display"
    EXTERNAL_RULE = "external_rule"
    CALCULATION = "calculation"


class ParseFinding(BaseModel):
    """One observation about a parse."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    fragment: str | None = Field(
        default=None, description="The source fragment the finding concerns, verbatim."
    )


class ParsedExpression(BaseModel):
    """The result of parsing one source expression."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    original_expression: str = Field(min_length=1)
    source_platform: SourcePlatform
    expression_kind: ExpressionKind
    parser_version: str = PARSER_VERSION
    parsed_ast: ExpressionNode | None = None
    parse_status: ExpressionParseStatus
    parse_findings: tuple[ParseFinding, ...] = ()

    @property
    def is_usable(self) -> bool:
        """Whether the tree fully represents the source expression."""
        return (
            self.parse_status is ExpressionParseStatus.PARSED
            and self.parsed_ast is not None
            and is_complete(self.parsed_ast)
        )

    @property
    def referenced_fields(self) -> tuple[str, ...]:
        return field_references(self.parsed_ast) if self.parsed_ast else ()

    @classmethod
    def failed(
        cls,
        *,
        original: str,
        platform: SourcePlatform,
        kind: ExpressionKind,
        reason: str,
        code: str = "parse_failed",
    ) -> ParsedExpression:
        """A parse that produced nothing usable, with the raw text retained."""
        return cls(
            original_expression=original,
            source_platform=platform,
            expression_kind=kind,
            parsed_ast=Unparsed(raw=original, reason=reason),
            parse_status=ExpressionParseStatus.PARSE_FAILED,
            parse_findings=(ParseFinding(code=code, message=reason, fragment=original),),
        )


# --------------------------------------------------------------------------------------
# Tokeniser
# --------------------------------------------------------------------------------------


class TokenKind(StrEnum):
    FIELD = "field"
    NUMBER = "number"
    STRING = "string"
    IDENT = "ident"
    OPERATOR = "operator"
    LPAREN = "lparen"
    RPAREN = "rparen"
    COMMA = "comma"


class Token(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: TokenKind
    text: str
    position: int


#: Operators, longest first so ``<=`` is not read as ``<`` followed by ``=``.
_OPERATORS: tuple[str, ...] = ("<>", "!=", "<=", ">=", "==", "=", "<", ">", "+", "-", "*", "/")

_FIELD = re.compile(r"\[([A-Za-z0-9_]+)(?:\[([A-Za-z0-9_]+)\])?(?:\(([^)]*)\))?\]")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_WHITESPACE = re.compile(r"\s+")


def tokenise(text: str) -> tuple[tuple[Token, ...], tuple[ParseFinding, ...]]:
    """Split an expression into tokens.

    Unrecognised characters produce a finding and are skipped, so the caller can decide
    whether the remainder is still worth parsing. Nothing is silently dropped.
    """
    tokens: list[Token] = []
    findings: list[ParseFinding] = []
    position = 0
    length = len(text)

    while position < length:
        if match := _WHITESPACE.match(text, position):
            position = match.end()
            continue

        char = text[position]

        if char == "[" and (match := _FIELD.match(text, position)):
            tokens.append(Token(kind=TokenKind.FIELD, text=match.group(0), position=position))
            position = match.end()
            continue

        if char in "\"'":
            end = text.find(char, position + 1)
            if end == -1:
                findings.append(
                    ParseFinding(
                        code="unterminated_string",
                        message="a quoted literal is never closed",
                        fragment=text[position:],
                    )
                )
                break
            tokens.append(
                Token(kind=TokenKind.STRING, text=text[position : end + 1], position=position)
            )
            position = end + 1
            continue

        if char == "(":
            tokens.append(Token(kind=TokenKind.LPAREN, text=char, position=position))
            position += 1
            continue
        if char == ")":
            tokens.append(Token(kind=TokenKind.RPAREN, text=char, position=position))
            position += 1
            continue
        if char == ",":
            tokens.append(Token(kind=TokenKind.COMMA, text=char, position=position))
            position += 1
            continue

        operator = next((op for op in _OPERATORS if text.startswith(op, position)), None)
        # A minus directly before a digit is a sign, not an operator, unless the previous
        # token could end an operand.
        if operator == "-" and _NUMBER.match(text, position):
            previous = tokens[-1].kind if tokens else None
            if previous not in {
                TokenKind.NUMBER,
                TokenKind.FIELD,
                TokenKind.STRING,
                TokenKind.RPAREN,
            }:
                operator = None
        if operator is not None:
            tokens.append(Token(kind=TokenKind.OPERATOR, text=operator, position=position))
            position += len(operator)
            continue

        if match := _NUMBER.match(text, position):
            tokens.append(Token(kind=TokenKind.NUMBER, text=match.group(0), position=position))
            position = match.end()
            continue

        if match := _IDENT.match(text, position):
            tokens.append(Token(kind=TokenKind.IDENT, text=match.group(0), position=position))
            position = match.end()
            continue

        findings.append(
            ParseFinding(
                code="unrecognised_character",
                message=f"character {char!r} at position {position} is not recognised",
                fragment=char,
            )
        )
        position += 1

    return tuple(tokens), tuple(findings)


def literal_from_text(text: str) -> LiteralValue:
    """Interpret a literal token, keeping the raw text.

    A quoted numeric such as ``'01'`` stays a string: quoting is how a source distinguishes a
    code from a number, and collapsing the two would map codes by numeric coincidence.
    """
    raw = text
    if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
        return LiteralValue(raw=raw, value=text[1:-1], kind="string")
    lowered = text.casefold()
    if lowered in {"true", "false"}:
        return LiteralValue(raw=raw, value=lowered == "true", kind="boolean")
    if lowered in {"null", "none"}:
        return LiteralValue(raw=raw, value=None, kind="null")
    try:
        return LiteralValue(raw=raw, value=float(text), kind="number")
    except ValueError:
        return LiteralValue(raw=raw, value=text, kind="string")


def findings_for(nodes: Sequence[ExpressionNode]) -> tuple[ParseFinding, ...]:
    """Findings describing every unparsed fragment in a set of trees."""
    return tuple(
        ParseFinding(code="unparsed_fragment", message=node.reason, fragment=node.raw)
        for tree in nodes
        for node in _unparsed(tree)
    )


def _unparsed(node: ExpressionNode) -> list[Unparsed]:
    from ovg_crf_mapper.expressions.ast import walk

    return [candidate for candidate in walk(node) if isinstance(candidate, Unparsed)]
