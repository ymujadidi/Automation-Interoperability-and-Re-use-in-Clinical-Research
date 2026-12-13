"""Evaluate the workbook's ``logic_expression`` predicates.

The workbook is the primary rule source. Its ``Correspondence_Rules`` sheet carries a
machine-readable expression per outcome, and this module evaluates those expressions rather
than re-encoding the rules in Python — which design rule 13 forbids.

The grammar the workbook actually uses::

    D1="same" AND D2="same" AND D5 IN {"same","not_applicable"}
    D1 IN {"same","source_narrower","overlapping"} AND NOT(D4="incompatible" AND D4q="yes")
    D1="different" OR D2="different" OR (D4="incompatible" AND D4_decisive_mismatch="yes")
    NO_RELATION_RULE_RESOLVES=TRUE AND REQUIRED_UNKNOWN_PRESENT=TRUE

Two kinds of identifier appear. Dimension identifiers resolve against the pair's assessed
states. Flag identifiers — the four synthetic tokens the workbook never defines — resolve
against values the evaluator derives (DL-001).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

__all__ = [
    "Environment",
    "EvaluationTrace",
    "ExpressionSyntaxError",
    "Node",
    "evaluate_expression",
    "identifiers",
    "parse_expression",
]


class ExpressionSyntaxError(ValueError):
    """The workbook's expression could not be parsed.

    A hard failure: an unparseable predicate cannot be evaluated, and guessing at its meaning
    would silently change which relation a pair receives.
    """


class Environment(Protocol):
    """Resolves identifiers appearing in a predicate."""

    def dimension_state(self, name: str) -> str | None:
        """The assessed state for a dimension identifier, or ``None`` if not assessed."""
        ...

    def flag(self, name: str) -> bool | None:
        """The value of a derived flag, or ``None`` if the evaluator does not supply it."""
        ...


class _Kind(StrEnum):
    AND = "and"
    OR = "or"
    NOT = "not"
    EQUALS = "equals"
    IN = "in"
    FLAG = "flag"


@dataclass(frozen=True)
class Node:
    kind: _Kind
    #: For EQUALS/IN/FLAG: the identifier. For AND/OR/NOT: unused.
    identifier: str | None = None
    #: For EQUALS: the single value. For IN: the permitted set.
    values: frozenset[str] = frozenset()
    expected: bool = True
    children: tuple[Node, ...] = ()


@dataclass(frozen=True)
class EvaluationTrace:
    """Which leaf conditions held, and which did not."""

    satisfied: tuple[str, ...] = ()
    unsatisfied: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()


_TOKEN = re.compile(
    r"""
    \s*(?:
        (?P<lparen>\()
      | (?P<rparen>\))
      | (?P<lbrace>\{)
      | (?P<rbrace>\})
      | (?P<comma>,)
      | (?P<eq>=)
      | (?P<string>"[^"]*"|'[^']*')
      | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
    )
    """,
    re.VERBOSE,
)

_KEYWORDS = {"AND", "OR", "NOT", "IN", "TRUE", "FALSE"}


def _tokenise(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            remainder = text[position:].strip()
            if not remainder:
                break
            raise ExpressionSyntaxError(
                f"unrecognised text in predicate at position {position}: {remainder[:40]!r}"
            )
        position = match.end()
        kind = match.lastgroup or ""
        value = match.group(kind)
        if kind == "ident" and value.upper() in _KEYWORDS:
            tokens.append(("keyword", value.upper()))
        elif kind == "string":
            tokens.append(("string", value[1:-1]))
        else:
            tokens.append((kind, value))
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]], source: str) -> None:
        self.tokens = tokens
        self.source = source
        self.position = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def take(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise ExpressionSyntaxError(f"predicate ends unexpectedly: {self.source!r}")
        self.position += 1
        return token

    def expect(self, kind: str, value: str | None = None) -> tuple[str, str]:
        token = self.take()
        if token[0] != kind or (value is not None and token[1] != value):
            raise ExpressionSyntaxError(
                f"expected {value or kind} but found {token[1]!r} in {self.source!r}"
            )
        return token

    def parse(self) -> Node:
        node = self.parse_or()
        if self.peek() is not None:
            raise ExpressionSyntaxError(f"unexpected trailing tokens in predicate: {self.source!r}")
        return node

    def parse_or(self) -> Node:
        operands = [self.parse_and()]
        while (token := self.peek()) and token == ("keyword", "OR"):
            self.take()
            operands.append(self.parse_and())
        return operands[0] if len(operands) == 1 else Node(_Kind.OR, children=tuple(operands))

    def parse_and(self) -> Node:
        operands = [self.parse_unary()]
        while (token := self.peek()) and token == ("keyword", "AND"):
            self.take()
            operands.append(self.parse_unary())
        return operands[0] if len(operands) == 1 else Node(_Kind.AND, children=tuple(operands))

    def parse_unary(self) -> Node:
        token = self.peek()
        if token == ("keyword", "NOT"):
            self.take()
            self.expect("lparen")
            inner = self.parse_or()
            self.expect("rparen")
            return Node(_Kind.NOT, children=(inner,))
        if token is not None and token[0] == "lparen":
            self.take()
            inner = self.parse_or()
            self.expect("rparen")
            return inner
        return self.parse_comparison()

    def parse_comparison(self) -> Node:
        kind, identifier = self.take()
        if kind != "ident":
            raise ExpressionSyntaxError(
                f"expected an identifier but found {identifier!r} in {self.source!r}"
            )

        following = self.peek()
        if following == ("keyword", "IN"):
            self.take()
            self.expect("lbrace")
            values: list[str] = []
            while True:
                token = self.take()
                if token[0] == "string":
                    values.append(token[1])
                elif token[0] == "rbrace":
                    break
                elif token[0] != "comma":
                    raise ExpressionSyntaxError(
                        f"unexpected token {token[1]!r} inside a set in {self.source!r}"
                    )
            return Node(_Kind.IN, identifier=identifier, values=frozenset(values))

        self.expect("eq")
        token = self.take()
        if token[0] == "keyword" and token[1] in {"TRUE", "FALSE"}:
            return Node(_Kind.FLAG, identifier=identifier, expected=token[1] == "TRUE")
        if token[0] != "string":
            raise ExpressionSyntaxError(
                f"expected a quoted value after '=' but found {token[1]!r} in {self.source!r}"
            )
        return Node(_Kind.EQUALS, identifier=identifier, values=frozenset({token[1]}))


def parse_expression(text: str) -> Node:
    """Parse one workbook predicate into an evaluable tree."""
    tokens = _tokenise(text)
    if not tokens:
        raise ExpressionSyntaxError(f"predicate is empty: {text!r}")
    return _Parser(tokens, text).parse()


def evaluate_expression(
    node: Node, environment: Environment
) -> tuple[bool, list[str], list[str], list[str]]:
    """Evaluate a parsed predicate.

    Returns ``(result, satisfied, unsatisfied, unresolved)``. An identifier the environment
    cannot resolve makes its leaf ``False`` and is listed as unresolved, so a caller can tell
    "this condition failed" from "this condition could not be checked".
    """
    satisfied: list[str] = []
    unsatisfied: list[str] = []
    unresolved: list[str] = []

    def walk(current: Node) -> bool:
        if current.kind is _Kind.AND:
            # Every child is evaluated before combining, not short-circuited, so the trace
            # records what each condition did rather than stopping at the first failure.
            results = [walk(child) for child in current.children]
            return all(results)
        if current.kind is _Kind.OR:
            results = [walk(child) for child in current.children]
            return any(results)
        if current.kind is _Kind.NOT:
            return not walk(current.children[0])

        name = current.identifier or ""
        if current.kind is _Kind.FLAG:
            value = environment.flag(name)
            if value is None:
                unresolved.append(name)
                return False
            outcome = value is current.expected
            (satisfied if outcome else unsatisfied).append(
                f"{name}={'TRUE' if current.expected else 'FALSE'}"
            )
            return outcome

        state = environment.dimension_state(name)
        if state is None:
            unresolved.append(name)
            return False
        outcome = state in current.values
        label = (
            f"{name}={next(iter(current.values))!r}"
            if current.kind is _Kind.EQUALS
            else f"{name} IN {sorted(current.values)}"
        )
        (satisfied if outcome else unsatisfied).append(f"{label} [actual {state!r}]")
        return outcome

    result = walk(node)
    return result, satisfied, unsatisfied, unresolved


def identifiers(node: Node) -> frozenset[str]:
    """Every identifier a predicate references."""
    found: set[str] = set()

    def walk(current: Node) -> None:
        if current.identifier:
            found.add(current.identifier)
        for child in current.children:
            walk(child)

    walk(node)
    return frozenset(found)
