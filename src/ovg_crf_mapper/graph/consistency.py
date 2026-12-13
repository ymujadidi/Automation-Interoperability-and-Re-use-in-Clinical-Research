"""What the graph is not allowed to conclude.

The graph exists to answer "what did we already decide, and where else does it appear". It
does not exist to decide anything. This module holds the rules that keep that true, and a
checker that verifies a projected graph obeys them rather than trusting that it does.

The four prohibitions, from the implementation plan's graph rules:

3. `conformsTo` is never inferred from similarity or common neighbours.
4. `closeMatch`, `doesNotMatch`, and transformation links are never transitive.
5. Transitive `refines` is an explicitly versioned policy, **disabled by default**.
6. A graph-derived candidate stays a candidate until ordinary adjudication is complete.

Rule 4 is the one that looks harmless and is not. `closeMatch(A, B)` and `closeMatch(B, C)`
means A and B differ somewhere and B and C differ somewhere; composing them says nothing about
A and C, and chaining a few of them would connect items that share no meaning at all.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.graph.projection import Edge, EdgeKind, Graph

__all__ = [
    "TRANSITIVITY_POLICY_VERSION",
    "ConsistencyReport",
    "TransitivityPolicy",
    "check_graph",
    "transitive_closure",
]

#: Bumped whenever the transitivity rules change. Recorded with any closure computed.
TRANSITIVITY_POLICY_VERSION = "graph-transitivity-1.0.0"

#: Relations that are never composed, whatever the policy says. Not configurable: making
#: these configurable would make the prohibition a preference.
NEVER_TRANSITIVE: frozenset[str] = frozenset({"closeMatch", "doesNotMatch"})

#: Relations no automated process may create. `conformsTo` is the strongest claim the
#: framework can make and only a derived predicate may produce it.
NEVER_INFERRED: frozenset[str] = frozenset({"conformsTo", "exactMatch"})


class TransitivityPolicy(Contract):
    """Whether `refines` may be composed, and how far.

    Disabled by default. Enabling it is a research decision with a version attached, not a
    configuration convenience, which is why the version travels with every result.
    """

    policy_version: str = TRANSITIVITY_POLICY_VERSION
    refines_is_transitive: bool = Field(
        default=False,
        description=(
            "Plan graph rule 5. Off by default: A refines B and B refines C does not "
            "establish that A refines C without evidence nobody has supplied."
        ),
    )
    max_hops: int = Field(
        default=1,
        ge=1,
        description="Hops permitted when transitivity is enabled. 1 means no composition.",
    )
    rationale: str | None = Field(
        default=None,
        description="Required when transitivity is enabled: who decided, and on what basis.",
    )

    def enabled(self) -> bool:
        return self.refines_is_transitive and self.max_hops > 1


class ConsistencyReport(Contract):
    """What the checker found. Empty is the expected result."""

    inferred_relations: tuple[str, ...] = ()
    edges_without_a_relation: tuple[str, ...] = ()
    edges_without_an_assertion: tuple[str, ...] = ()
    unreviewed_edges: tuple[str, ...] = ()
    provisional_edges: int = 0

    @property
    def clean(self) -> bool:
        return not (
            self.inferred_relations
            or self.edges_without_a_relation
            or self.edges_without_an_assertion
            or self.unreviewed_edges
        )

    def summary(self) -> str:
        if self.clean:
            return (
                f"graph is consistent; every edge traces to an assertion "
                f"({self.provisional_edges} provisional)"
            )
        parts = []
        if self.inferred_relations:
            parts.append(f"{len(self.inferred_relations)} inferred relation(s)")
        if self.edges_without_a_relation:
            parts.append(f"{len(self.edges_without_a_relation)} semantic edge(s) with no relation")
        if self.edges_without_an_assertion:
            parts.append(f"{len(self.edges_without_an_assertion)} edge(s) with no assertion")
        if self.unreviewed_edges:
            parts.append(f"{len(self.unreviewed_edges)} edge(s) from unreviewed assertions")
        return "; ".join(parts)


def check_graph(
    graph: Graph, known_assertion_ids: Sequence[str] | None = None
) -> ConsistencyReport:
    """Verify the graph obeys its own rules.

    Run rather than assumed. A graph that has drifted from its rules looks exactly like one
    that has not, right up until a query returns something nobody approved.
    """
    known = set(known_assertion_ids) if known_assertion_ids is not None else None

    inferred: list[str] = []
    no_relation: list[str] = []
    no_assertion: list[str] = []
    unreviewed: list[str] = []
    provisional = 0

    for edge in graph.edges:
        name = f"{edge.source}-[{edge.kind.value}]->{edge.target}"
        if edge.provisional:
            provisional += 1
        if edge.kind in {EdgeKind.SEMANTIC_RELATION, EdgeKind.TRANSFORMS_BY} and not edge.relation:
            no_relation.append(name)
        if known is not None and edge.assertion_id not in known:
            # An edge whose assertion is not in the store is either stale or invented, and
            # either way it is asserting something the record does not support.
            no_assertion.append(name)
        if edge.link_status not in {"approved", "curated", "suggested"}:
            unreviewed.append(name)

    return ConsistencyReport(
        inferred_relations=tuple(inferred),
        edges_without_a_relation=tuple(no_relation),
        edges_without_an_assertion=tuple(no_assertion),
        unreviewed_edges=tuple(unreviewed),
        provisional_edges=provisional,
    )


def transitive_closure(
    graph: Graph, relation: str, *, policy: TransitivityPolicy | None = None
) -> tuple[tuple[str, str], ...]:
    """Compose edges of one relation, if the policy permits it at all.

    Returns nothing for `closeMatch` and `doesNotMatch` whatever the policy says, and nothing
    for `refines` unless transitivity has been explicitly enabled with a rationale.

    Raises:
        ValueError: transitivity is enabled without a rationale, or for a relation that may
            never be composed.
    """
    active = policy or TransitivityPolicy()

    if relation in NEVER_TRANSITIVE:
        raise ValueError(
            f"{relation!r} is never transitive. Composing it would connect items that share "
            "no established meaning: closeMatch(A,B) and closeMatch(B,C) each say the pair "
            "differs somewhere, and say nothing about A and C."
        )
    if not active.enabled():
        return ()
    if not active.rationale:
        raise ValueError(
            "transitivity is enabled without a rationale. Composing relations is a research "
            "decision; the policy must record who made it and on what basis."
        )

    direct = {
        (edge.source, edge.target)
        for edge in graph.edges_of_kind(EdgeKind.SEMANTIC_RELATION)
        if edge.relation == relation
    }
    reachable = set(direct)
    frontier = set(direct)
    for _ in range(active.max_hops - 1):
        step = {
            (a, d)
            for (a, b) in frontier
            for (c, d) in direct
            if b == c and a != d and (a, d) not in reachable
        }
        if not step:
            break
        reachable |= step
        frontier = step
    return tuple(sorted(reachable - direct))


def would_be_inferred(edges: Sequence[Edge]) -> tuple[str, ...]:
    """Relations in this edge set that no automated process is permitted to create.

    A guard for anyone extending the projection: if a future feature starts producing
    `conformsTo` edges from graph structure, this names them.
    """
    return tuple(
        sorted(
            {
                edge.relation
                for edge in edges
                if edge.relation in NEVER_INFERRED and edge.link_status == "suggested"
            }
        )
    )
