"""Project approved assertions into a graph.

The graph is **secondary and non-authoritative**. It is a derived view of the assertion store,
rebuilt from it, and deleting it loses nothing: every node and edge here carries the id of the
assertion it came from, and the assertion store is the record.

Two rules are enforced in the projection itself rather than downstream:

* Only **approved, curated, or explicitly suggested** knowledge is projected. A `needs_review`
  assertion has no place in a graph that retrieval may consult, because the moment it is in
  the graph it can influence a later decision without anyone having agreed to it. Suggested
  links are projected but carry `provisional=True` and are never silently upgraded.
* A relation edge is created **only from a derived correspondence relation**. There is no code
  path from a similarity score to an edge. Retrieval candidacy projects as `candidateFor`,
  which is a different edge and means only "this was considered".
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.governance import GovernedAssertion

__all__ = [
    "PROJECTION_VERSION",
    "Edge",
    "EdgeKind",
    "Graph",
    "Node",
    "NodeKind",
    "project",
]

#: Bumped when node or edge shapes change.
PROJECTION_VERSION = "graph-projection-1.0.0"

#: Statuses whose assertions may enter the graph, and whether they are provisional there.
#: `needs_review` and `rejected` are deliberately absent.
_PROJECTABLE: dict[str, bool] = {
    "approved": False,
    "curated": False,
    "suggested": True,
}


class NodeKind(StrEnum):
    """Node types. Pipeline-owned; these are graph structure, not workbook vocabulary."""

    STUDY = "Study"
    FORM = "Form"
    SECTION = "Section"
    SOURCE_OCCURRENCE = "SourceOccurrence"
    REFERENCE_ITEM = "ReferenceItem"
    VALUE_SET = "ValueSet"
    TRANSFORMATION_RULE = "TransformationRule"
    CLASSIFICATION_VALUE = "ClassificationValue"
    MODEL_VERSION = "ModelVersion"
    REVIEW_DECISION = "ReviewDecision"


class EdgeKind(StrEnum):
    """Edge types.

    The structural edges are pipeline-owned. The semantic edges — `conformsTo`, `refines`,
    `closeMatch`, `doesNotMatch`, `normalisesTo`, `canDerive` — take their *names* from the
    workbook's relation and transformation vocabularies, and an edge of one of those kinds is
    only ever created by copying a relation the deriver produced. The projection never decides
    which of them applies.
    """

    OCCURS_IN = "occursIn"
    CLASSIFIED_AS_ROLE = "classifiedAsRole"
    CLASSIFIED_AS_DOMAIN = "classifiedAsDomain"
    CLASSIFIED_AS_INTENT = "classifiedAsIntent"
    CANDIDATE_FOR = "candidateFor"
    SEMANTIC_RELATION = "semanticRelation"
    TRANSFORMS_BY = "transformsBy"
    VERSION_OF = "versionOf"
    SUPPORTED_BY_EVIDENCE = "supportedByEvidence"
    REVIEWED_BY = "reviewedBy"


class Node(Contract):
    """One graph node."""

    node_id: str = Field(min_length=1)
    kind: NodeKind
    label: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)


class Edge(Contract):
    """One graph edge, always traceable to the assertion that produced it."""

    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    kind: EdgeKind
    #: For a semantic or transformation edge, the workbook relation or outcome it carries.
    relation: str | None = None
    assertion_id: str = Field(
        min_length=1, description="Which assertion produced this edge. Never empty."
    )
    provisional: bool = Field(
        default=False,
        description="True for edges from suggested assertions. Never silently upgraded.",
    )
    link_status: str = Field(min_length=1)

    @model_validator(mode="after")
    def _a_semantic_edge_names_its_relation(self) -> Edge:
        """An edge that claims a semantic relation must say which one.

        Without this a `semanticRelation` edge with no relation would read as an unqualified
        assertion of correspondence — the exact claim this pipeline is built not to make.
        """
        if self.kind in {EdgeKind.SEMANTIC_RELATION, EdgeKind.TRANSFORMS_BY} and not self.relation:
            raise ValueError(
                f"a {self.kind.value} edge must name the relation or outcome it carries; "
                "an unqualified semantic edge asserts correspondence without stating any."
            )
        return self


class Graph(Contract):
    """A projected graph. Rebuildable from the assertion store at any time."""

    projection_version: str = PROJECTION_VERSION
    nodes: tuple[Node, ...] = ()
    edges: tuple[Edge, ...] = ()
    #: Assertions the projection deliberately left out, with the status that excluded them.
    excluded: dict[str, int] = Field(default_factory=dict)

    def node(self, node_id: str) -> Node | None:
        return next((n for n in self.nodes if n.node_id == node_id), None)

    def edges_from(self, node_id: str, kind: EdgeKind | None = None) -> tuple[Edge, ...]:
        return tuple(
            edge
            for edge in self.edges
            if edge.source == node_id and (kind is None or edge.kind is kind)
        )

    def edges_of_kind(self, kind: EdgeKind) -> tuple[Edge, ...]:
        return tuple(edge for edge in self.edges if edge.kind is kind)

    def summary(self) -> str:
        kinds: dict[str, int] = {}
        for edge in self.edges:
            kinds[edge.kind.value] = kinds.get(edge.kind.value, 0) + 1
        excluded = sum(self.excluded.values())
        return (
            f"{len(self.nodes)} nodes, {len(self.edges)} edges "
            f"({', '.join(f'{k}={v}' for k, v in sorted(kinds.items())) or 'none'}); "
            f"{excluded} assertion(s) not projected"
        )


def _occurrence_node(assertion: GovernedAssertion) -> Node:
    return Node(
        node_id=assertion.source_occurrence_id,
        kind=NodeKind.SOURCE_OCCURRENCE,
        label=assertion.source_occurrence_id,
        attributes={
            "componentKind": assertion.component_typing.component_kind.value,
            "typingDecision": assertion.component_typing.decision.value,
        },
    )


def project(assertions: Sequence[GovernedAssertion]) -> Graph:
    """Build the graph from assertions whose status permits projection.

    Deterministic: nodes and edges come out in a stable order, so the same store projects to
    the same graph and a diff between two projections means something.
    """
    nodes: dict[str, Node] = {}
    edges: list[Edge] = []
    excluded: dict[str, int] = {}

    for assertion in sorted(assertions, key=lambda a: a.assertion_id):
        if assertion.link_status not in _PROJECTABLE:
            excluded[assertion.link_status] = excluded.get(assertion.link_status, 0) + 1
            continue
        provisional = _PROJECTABLE[assertion.link_status]

        occurrence = _occurrence_node(assertion)
        nodes.setdefault(occurrence.node_id, occurrence)

        _project_classification(assertion, nodes, edges, provisional)
        _project_target(assertion, nodes, edges, provisional)
        _project_relation(assertion, edges, provisional)
        _project_transformation(assertion, nodes, edges, provisional)
        _project_review(assertion, nodes, edges, provisional)

    return Graph(
        nodes=tuple(nodes[key] for key in sorted(nodes)),
        edges=tuple(edges),
        excluded=dict(sorted(excluded.items())),
    )


def _project_classification(
    assertion: GovernedAssertion,
    nodes: dict[str, Node],
    edges: list[Edge],
    provisional: bool,
) -> None:
    """Role, domain, and intent as their own nodes, so they can be queried across forms."""
    classification = assertion.classification
    if classification is None:
        return
    for axis, kind in (
        (classification.role, EdgeKind.CLASSIFIED_AS_ROLE),
        (classification.domain, EdgeKind.CLASSIFIED_AS_DOMAIN),
        (classification.intent, EdgeKind.CLASSIFIED_AS_INTENT),
    ):
        if axis.label is None:
            # An abstention projects as nothing. Projecting "unclassified" as a node would
            # let a later query treat two abstentions as a shared property.
            continue
        node_id = f"{axis.axis.value}:{axis.label}"
        nodes.setdefault(
            node_id,
            Node(node_id=node_id, kind=NodeKind.CLASSIFICATION_VALUE, label=axis.label),
        )
        edges.append(
            Edge(
                source=assertion.source_occurrence_id,
                target=node_id,
                kind=kind,
                assertion_id=assertion.assertion_id,
                provisional=provisional,
                link_status=assertion.link_status,
            )
        )


def _project_target(
    assertion: GovernedAssertion,
    nodes: dict[str, Node],
    edges: list[Edge],
    provisional: bool,
) -> None:
    """The reference item, and the fact that it was considered."""
    if assertion.target_standard_id is None:
        return
    nodes.setdefault(
        assertion.target_standard_id,
        Node(
            node_id=assertion.target_standard_id,
            kind=NodeKind.REFERENCE_ITEM,
            label=assertion.target_standard_id,
        ),
    )
    edges.append(
        Edge(
            source=assertion.source_occurrence_id,
            target=assertion.target_standard_id,
            kind=EdgeKind.CANDIDATE_FOR,
            assertion_id=assertion.assertion_id,
            provisional=provisional,
            link_status=assertion.link_status,
        )
    )


def _project_relation(assertion: GovernedAssertion, edges: list[Edge], provisional: bool) -> None:
    """A semantic edge, only where the deriver produced a relation.

    An abstention or a framework gap produces no edge at all. The absence of an edge is the
    correct representation of "no relation was established"; an edge labelled `unknown` would
    be a claim.
    """
    correspondence = assertion.correspondence
    if correspondence is None or not correspondence.relation or not assertion.target_standard_id:
        return
    edges.append(
        Edge(
            source=assertion.source_occurrence_id,
            target=assertion.target_standard_id,
            kind=EdgeKind.SEMANTIC_RELATION,
            relation=correspondence.relation,
            assertion_id=assertion.assertion_id,
            provisional=provisional,
            link_status=assertion.link_status,
        )
    )


def _project_transformation(
    assertion: GovernedAssertion,
    nodes: dict[str, Node],
    edges: list[Edge],
    provisional: bool,
) -> None:
    """A transformation edge, only where a named rule was selected.

    DL-033: a reference item naming several rules selects none, and that projects as no edge
    rather than as an edge to an arbitrary rule.
    """
    transformation = assertion.transformation
    if (
        transformation is None
        or not transformation.candidate_rule_id
        or not assertion.target_standard_id
    ):
        return
    nodes.setdefault(
        transformation.candidate_rule_id,
        Node(
            node_id=transformation.candidate_rule_id,
            kind=NodeKind.TRANSFORMATION_RULE,
            label=transformation.candidate_rule_id,
            attributes={"outcome": transformation.final_transformation_outcome},
        ),
    )
    edges.append(
        Edge(
            source=assertion.source_occurrence_id,
            target=transformation.candidate_rule_id,
            kind=EdgeKind.TRANSFORMS_BY,
            relation=transformation.final_transformation_outcome,
            assertion_id=assertion.assertion_id,
            provisional=provisional,
            link_status=assertion.link_status,
        )
    )


def _project_review(
    assertion: GovernedAssertion,
    nodes: dict[str, Node],
    edges: list[Edge],
    provisional: bool,
) -> None:
    """Who reviewed it, so a query can filter by adjudicator."""
    if assertion.reviewed_by is None:
        return
    node_id = f"reviewer:{assertion.reviewed_by.identifier}"
    nodes.setdefault(
        node_id,
        Node(
            node_id=node_id,
            kind=NodeKind.REVIEW_DECISION,
            label=assertion.reviewed_by.identifier,
            attributes={"actorKind": assertion.reviewed_by.kind.value},
        ),
    )
    edges.append(
        Edge(
            source=assertion.assertion_id,
            target=node_id,
            kind=EdgeKind.REVIEWED_BY,
            assertion_id=assertion.assertion_id,
            provisional=provisional,
            link_status=assertion.link_status,
        )
    )
