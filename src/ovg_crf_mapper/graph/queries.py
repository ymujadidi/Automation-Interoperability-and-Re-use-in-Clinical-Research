"""Multi-hop queries over the projected graph.

Everything a query returns is **prior decisions, or candidates**. Nothing returned by this
module is a semantic conclusion.

:func:`similar_by_prior_links` is the one worth reading carefully. It finds source components
that were previously linked to the same reference item, which is a genuinely useful retrieval
signal: if someone has already approved `Body temperature` → `OVG-VS-003`, a new form's
`Temperature (C)` is worth looking at against `OVG-VS-003`. But it returns
:class:`GraphCandidate`, not a relation, and every candidate carries
``requires_full_adjudication=True``. Two components linked to the same reference item are not
thereby linked to each other, and this module has no code path that would say they are.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.graph.projection import EdgeKind, Graph

__all__ = [
    "GraphCandidate",
    "components_by_classification",
    "prior_links_for_reference_item",
    "reference_items_for_component",
    "similar_by_prior_links",
    "transformation_rules_in_use",
]


class GraphCandidate(Contract):
    """A reference item worth considering, and why the graph suggested it.

    Never a relation. The `requires_full_adjudication` flag is not advisory: Stage 9 and
    Stage 10 run on a graph-derived candidate exactly as they do on a retrieved one.
    """

    standard_id: str = Field(min_length=1)
    #: The approved links that put this item forward. Provenance, not a score.
    supporting_assertion_ids: tuple[str, ...] = ()
    supporting_occurrence_ids: tuple[str, ...] = ()
    #: The relations already established between those occurrences and this item.
    established_relations: tuple[str, ...] = ()
    provisional_support: bool = Field(
        default=False,
        description="True when any supporting link came from a suggested, unapproved assertion.",
    )
    requires_full_adjudication: bool = Field(
        default=True,
        frozen=True,
        description=(
            "Plan graph rule 6. A graph-derived candidate is a candidate. Prior approval of "
            "a different component against this item establishes nothing about this one."
        ),
    )

    def why(self) -> str:
        relations = ", ".join(self.established_relations) or "no relation established"
        return (
            f"{self.standard_id}: previously linked from "
            f"{len(self.supporting_occurrence_ids)} component(s) ({relations})"
            + (" [provisional support]" if self.provisional_support else "")
        )


def reference_items_for_component(graph: Graph, occurrence_id: str) -> tuple[str, ...]:
    """Reference items this component was considered against."""
    return tuple(
        sorted({edge.target for edge in graph.edges_from(occurrence_id, EdgeKind.CANDIDATE_FOR)})
    )


def prior_links_for_reference_item(graph: Graph, standard_id: str) -> tuple[tuple[str, str], ...]:
    """(occurrence, relation) pairs where a relation was actually derived for this item."""
    return tuple(
        sorted(
            (edge.source, edge.relation or "")
            for edge in graph.edges_of_kind(EdgeKind.SEMANTIC_RELATION)
            if edge.target == standard_id
        )
    )


def similar_by_prior_links(
    graph: Graph,
    occurrence_id: str,
    *,
    include_provisional: bool = False,
) -> tuple[GraphCandidate, ...]:
    """Reference items reached from components that share this component's classification.

    Two hops: from the component to its classification values, from those to other components
    carrying them, and from those to reference items they were linked to. Useful for
    retrieval; not evidence of anything.

    ``include_provisional`` is off by default, so a suggested link does not put a candidate
    forward unless someone asks for it — and when it does, the candidate says so.
    """
    axes = {
        EdgeKind.CLASSIFIED_AS_ROLE,
        EdgeKind.CLASSIFIED_AS_DOMAIN,
        EdgeKind.CLASSIFIED_AS_INTENT,
    }
    own_values = {edge.target for edge in graph.edges_from(occurrence_id) if edge.kind in axes}
    if not own_values:
        return ()

    peers = {
        edge.source
        for edge in graph.edges
        if edge.kind in axes and edge.target in own_values and edge.source != occurrence_id
    }
    if not peers:
        return ()

    by_item: dict[str, dict[str, set[str]]] = {}
    provisional: set[str] = set()
    for edge in graph.edges_of_kind(EdgeKind.SEMANTIC_RELATION):
        if edge.source not in peers:
            continue
        if edge.provisional and not include_provisional:
            continue
        entry = by_item.setdefault(
            edge.target, {"assertions": set(), "occurrences": set(), "relations": set()}
        )
        entry["assertions"].add(edge.assertion_id)
        entry["occurrences"].add(edge.source)
        if edge.relation:
            entry["relations"].add(edge.relation)
        if edge.provisional:
            provisional.add(edge.target)

    return tuple(
        GraphCandidate(
            standard_id=standard_id,
            supporting_assertion_ids=tuple(sorted(entry["assertions"])),
            supporting_occurrence_ids=tuple(sorted(entry["occurrences"])),
            established_relations=tuple(sorted(entry["relations"])),
            provisional_support=standard_id in provisional,
        )
        for standard_id, entry in sorted(by_item.items())
    )


def components_by_classification(graph: Graph, axis_value: str) -> tuple[str, ...]:
    """Components carrying one classification value, e.g. ``domain:VS``."""
    return tuple(
        sorted(
            {
                edge.source
                for edge in graph.edges
                if edge.target == axis_value
                and edge.kind
                in {
                    EdgeKind.CLASSIFIED_AS_ROLE,
                    EdgeKind.CLASSIFIED_AS_DOMAIN,
                    EdgeKind.CLASSIFIED_AS_INTENT,
                }
            }
        )
    )


def transformation_rules_in_use(graph: Graph) -> dict[str, int]:
    """How often each named transformation rule appears, for reference-model review."""
    counts: dict[str, int] = {}
    for edge in graph.edges_of_kind(EdgeKind.TRANSFORMS_BY):
        counts[edge.target] = counts.get(edge.target, 0) + 1
    return dict(sorted(counts.items()))


def candidates_as_retrieval_hints(
    candidates: Sequence[GraphCandidate],
) -> tuple[str, ...]:
    """The bare standard ids, for handing to retrieval as extra candidates.

    Deliberately drops the provenance: what retrieval needs is which items to consider, and
    passing the supporting relations alongside would invite a downstream reader to treat them
    as applying to the new component.
    """
    return tuple(candidate.standard_id for candidate in candidates)
