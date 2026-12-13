"""A platform-independent expression tree.

The tree carries **syntax**, not semantics. A parsed node says "this source text compares
field A to the literal 1"; it does not say what that comparison means for applicability. The
separation is deliberate — see :mod:`ovg_crf_mapper.expressions.semantics` and DL-023.

Unsupported constructs are represented explicitly as :class:`OpaqueCall` or
:class:`Unparsed` rather than being dropped, approximated, or rewritten. A tree that cannot
represent part of an expression must say so.
"""

from __future__ import annotations

from collections.abc import Iterator
from enum import StrEnum
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "Arithmetic",
    "ArithmeticOp",
    "Comparison",
    "ComparisonOp",
    "ExpressionNode",
    "FieldRef",
    "LiteralValue",
    "Logical",
    "LogicalOp",
    "Membership",
    "NullTest",
    "OpaqueCall",
    "Unparsed",
]


class _Node(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ComparisonOp(StrEnum):
    """Binary comparison operators."""

    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GE = "ge"
    LT = "lt"
    LE = "le"


class LogicalOp(StrEnum):
    AND = "and"
    OR = "or"
    NOT = "not"


class ArithmeticOp(StrEnum):
    ADD = "add"
    SUB = "sub"
    MUL = "mul"
    DIV = "div"


class LiteralValue(_Node):
    """A constant.

    ``raw`` is always the source text. ``value`` is the interpreted form, and ``kind``
    records how it was interpreted, so a numeric-looking code such as ``01`` can be
    distinguished from the number one.
    """

    node: Literal["literal"] = "literal"
    raw: str
    value: str | float | bool | None = None
    kind: Literal["string", "number", "boolean", "null"] = "string"


class FieldRef(_Node):
    """A reference to another component in the same source."""

    node: Literal["field"] = "field"
    name: str = Field(min_length=1)
    #: Set where the platform addresses a specific choice, e.g. REDCap ``[x(2)]``.
    choice_code: str | None = None
    #: Set where the platform addresses another event or instance.
    qualifier: str | None = None


class Comparison(_Node):
    node: Literal["comparison"] = "comparison"
    op: ComparisonOp
    left: ExpressionNode
    right: ExpressionNode


class Logical(_Node):
    node: Literal["logical"] = "logical"
    op: LogicalOp
    operands: tuple[ExpressionNode, ...]


class Membership(_Node):
    """Set membership, e.g. ``field in (1, 2, 3)``."""

    node: Literal["membership"] = "membership"
    value: ExpressionNode
    options: tuple[ExpressionNode, ...]
    negated: bool = False


class NullTest(_Node):
    """A null or emptiness test.

    Platforms differ on whether "empty" and "null" are the same thing, so the source form is
    retained rather than collapsed to one canonical notion of absence.
    """

    node: Literal["null_test"] = "null_test"
    value: ExpressionNode
    negated: bool = False
    source_form: str | None = Field(
        default=None, description="How the test was written, e.g. \"<> ''\" or 'isblank(x)'."
    )


class Arithmetic(_Node):
    node: Literal["arithmetic"] = "arithmetic"
    op: ArithmeticOp
    left: ExpressionNode
    right: ExpressionNode


class OpaqueCall(_Node):
    """A function the parser recognises syntactically but does not interpret.

    Retained as a typed node with its arguments parsed where possible, so a later stage can
    see what was called without the parser having to pretend it understood it.
    """

    node: Literal["opaque_call"] = "opaque_call"
    name: str = Field(min_length=1)
    arguments: tuple[ExpressionNode, ...] = ()
    raw: str


class Unparsed(_Node):
    """A fragment the parser could not represent.

    Its presence anywhere in a tree means the tree is a partial representation, and the
    expression must not be treated as fully understood.
    """

    node: Literal["unparsed"] = "unparsed"
    raw: str
    reason: str


ExpressionNode = Annotated[
    Union[  # noqa: UP007 - Pydantic discriminated unions require typing.Union
        LiteralValue,
        FieldRef,
        Comparison,
        Logical,
        Membership,
        NullTest,
        Arithmetic,
        OpaqueCall,
        Unparsed,
    ],
    Field(discriminator="node"),
]

for _model in (Comparison, Logical, Membership, NullTest, Arithmetic, OpaqueCall):
    _model.model_rebuild()


def walk(node: ExpressionNode) -> Iterator[ExpressionNode]:
    """Yield every node in the tree, depth first."""
    yield node
    for attribute in ("left", "right", "value"):
        child = getattr(node, attribute, None)
        if isinstance(child, BaseModel):
            yield from walk(child)  # type: ignore[arg-type]
    for attribute in ("operands", "options", "arguments"):
        for child in getattr(node, attribute, ()) or ():
            yield from walk(child)


def field_references(node: ExpressionNode) -> tuple[str, ...]:
    """Every field named anywhere in the tree, in first-seen order."""
    seen: list[str] = []
    for candidate in walk(node):
        if isinstance(candidate, FieldRef) and candidate.name not in seen:
            seen.append(candidate.name)
    return tuple(seen)


def is_complete(node: ExpressionNode) -> bool:
    """Whether the tree represents the whole expression.

    False if any :class:`Unparsed` fragment remains. An :class:`OpaqueCall` does not make a
    tree incomplete: the call is represented faithfully, it is only its meaning that is
    unknown.
    """
    return not any(isinstance(candidate, Unparsed) for candidate in walk(node))
