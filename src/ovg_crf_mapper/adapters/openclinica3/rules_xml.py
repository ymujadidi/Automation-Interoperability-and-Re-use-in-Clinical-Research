"""Parse optional OpenClinica Rule and RuleAssignment XML.

External rule files are **optional**. Their absence never fails a CRF import, and — this is
the load-bearing part — a failure to parse a supplied file is never converted into evidence
that no rule exists.

The parser is deliberately tolerant of namespace and layout variation across OpenClinica
versions: it matches on local element names rather than exact paths, because a rules export
that nests things slightly differently is still a rules export.

Security: entity resolution and network access are disabled. These files come from study
systems, but an XML parser that resolves external entities on a file it was handed is a
liability regardless of provenance.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "RuleAssignment",
    "RuleDefinition",
    "RuleFileParseResult",
    "parse_rules_file",
]

#: An OpenClinica target expression ends with the item, e.g.
#: ``SE_VISIT.F_DIAG.IG_UNGROUPED.I_PYREXIA_TEMP``. The item OID prefix is ``I_``.
_ITEM_SEGMENT = re.compile(r"(?:^|\.)I_([A-Za-z0-9_]+)\s*$")


class RuleDefinition(BaseModel):
    """One ``RuleDef``: an expression with an identity."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    oid: str = Field(min_length=1)
    name: str | None = None
    description: str | None = None
    expression: str | None = Field(
        default=None, description="Rule expression, verbatim. Stage 4 parses it."
    )


class RuleAssignment(BaseModel):
    """One ``RuleAssignment``: which rules apply to which target."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    target: str = Field(min_length=1, description="Target expression, verbatim.")
    rule_oids: tuple[str, ...] = ()
    actions: tuple[str, ...] = Field(
        default=(), description="Action element names, e.g. DiscrepancyNoteAction, ShowAction."
    )
    run_on_status: str | None = None

    @property
    def target_item_name(self) -> str | None:
        """The item this assignment targets, where the target names one.

        Returns ``None`` rather than guessing when the target is a group or section, so a
        group-level rule is never silently attributed to an arbitrary item.
        """
        match = _ITEM_SEGMENT.search(self.target)
        return match.group(1) if match else None


class RuleFileParseResult(BaseModel):
    """What one rule file yielded."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str = Field(min_length=1)
    parsed: bool
    definitions: tuple[RuleDefinition, ...] = ()
    assignments: tuple[RuleAssignment, ...] = ()
    error: str | None = Field(
        default=None, description="Parse failure detail. Present only when parsed is False."
    )
    synthetic: bool = Field(
        default=False,
        description=(
            "True for a constructed test fixture. Synthetic files exercise deterministic "
            "paths and must never be used as empirical evidence."
        ),
    )

    @property
    def targeted_items(self) -> frozenset[str]:
        return frozenset(
            name
            for assignment in self.assignments
            if (name := assignment.target_item_name) is not None
        )


def _local_name(tag: object) -> str:
    text = str(tag)
    return text.rsplit("}", 1)[-1] if "}" in text else text


def _text_or_none(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_rules_file(path: Path) -> RuleFileParseResult:
    """Parse one Rule/RuleAssignment XML file.

    Never raises for malformed XML. A parse failure is returned as ``parsed=False`` with the
    reason, so the caller can report it as a distinct finding and continue importing the CRF.
    """
    from lxml import etree

    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        tree = etree.parse(str(path), parser)
    except etree.XMLSyntaxError as error:
        return RuleFileParseResult(path=path.name, parsed=False, error=str(error))
    except OSError as error:
        return RuleFileParseResult(path=path.name, parsed=False, error=f"unreadable: {error}")

    root = tree.getroot()
    definitions: list[RuleDefinition] = []
    assignments: list[RuleAssignment] = []

    for element in root.iter():
        name = _local_name(element.tag)

        if name == "RuleDef":
            oid = _text_or_none(element.get("OID"))
            if oid is None:
                continue
            expression = _text_or_none(element.get("Expression"))
            for child in element:
                if _local_name(child.tag) == "Expression":
                    expression = _text_or_none(child.text) or expression
            definitions.append(
                RuleDefinition(
                    oid=oid,
                    name=_text_or_none(element.get("Name")),
                    description=_text_or_none(element.get("Description")),
                    expression=expression,
                )
            )

        elif name == "RuleAssignment":
            target: str | None = None
            rule_oids: list[str] = []
            actions: list[str] = []
            run_on_status: str | None = None
            for child in element.iter():
                child_name = _local_name(child.tag)
                if child_name == "Target" and target is None:
                    target = _text_or_none(child.text)
                elif child_name == "RuleRef":
                    oid = _text_or_none(child.get("OID"))
                    if oid and oid not in rule_oids:
                        rule_oids.append(oid)
                    for action in child:
                        action_name = _local_name(action.tag)
                        if action_name.endswith("Action") and action_name not in actions:
                            actions.append(action_name)
                elif child_name == "RunOnStatus" and run_on_status is None:
                    run_on_status = _text_or_none(child.get("Status")) or _text_or_none(child.text)
            if target:
                assignments.append(
                    RuleAssignment(
                        target=target,
                        rule_oids=tuple(rule_oids),
                        actions=tuple(actions),
                        run_on_status=run_on_status,
                    )
                )

    if not definitions and not assignments:
        return RuleFileParseResult(
            path=path.name,
            parsed=False,
            error=(
                "the file is well-formed XML but contains no RuleDef or RuleAssignment "
                "elements; it does not appear to be an OpenClinica rules export."
            ),
        )

    return RuleFileParseResult(
        path=path.name,
        parsed=True,
        definitions=tuple(definitions),
        assignments=tuple(assignments),
    )


def parse_rule_files(paths: Sequence[Path]) -> tuple[RuleFileParseResult, ...]:
    """Parse zero, one, or many rule files. Order is preserved."""
    return tuple(parse_rules_file(path) for path in paths)
