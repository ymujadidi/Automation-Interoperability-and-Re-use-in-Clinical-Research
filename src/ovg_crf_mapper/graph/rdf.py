"""Serialise the projected graph as RDF (Turtle) and N-Triples.

Written by hand rather than with `rdflib`, for one reason: this is a serialiser for a graph
whose shape this module already controls, and an offline deployment should not need another
dependency for it. The output is validated by round-tripping the N-Triples form.

Every semantic triple carries a reification pointing at the assertion that produced it, so an
RDF consumer can ask "who says so" without leaving the graph. A semantic relation exported
without its provenance would be an unattributed claim about clinical meaning.
"""

from __future__ import annotations

import re

from ovg_crf_mapper.graph.projection import Edge, EdgeKind, Graph, Node

__all__ = ["BASE_IRI", "PREFIXES", "to_ntriples", "to_turtle"]

BASE_IRI = "https://ovg.ox.ac.uk/crf-mapper/"

PREFIXES: dict[str, str] = {
    "ovg": BASE_IRI,
    "ovgt": f"{BASE_IRI}term/",
    "ovga": f"{BASE_IRI}assertion/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
}

#: Characters that cannot appear in a local name without escaping. Anything matching is
#: percent-encoded rather than dropped: silently mangling an identifier would produce a graph
#: whose subjects do not correspond to the store's.
_UNSAFE = re.compile(r"[^A-Za-z0-9_.\-]")


def _local(value: str) -> str:
    """A safe local name, reversibly encoded."""
    return _UNSAFE.sub(lambda m: f"%{ord(m.group()):02X}", value)


def _iri(prefix: str, value: str) -> str:
    return f"{prefix}:{_local(value)}"


def _literal(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _node_triples(node: Node) -> list[str]:
    triples = [f"{_iri('ovg', node.node_id)} rdf:type {_iri('ovgt', node.kind.value)} ."]
    if node.label:
        triples.append(f"{_iri('ovg', node.node_id)} rdfs:label {_literal(node.label)} .")
    triples.extend(
        f"{_iri('ovg', node.node_id)} {_iri('ovgt', key)} {_literal(value)} ."
        for key, value in sorted(node.attributes.items())
    )
    return triples


def _edge_triples(edge: Edge) -> list[str]:
    subject = _iri("ovg", edge.source)
    obj = _iri("ovg", edge.target)
    # A semantic edge uses its relation as the predicate; a structural edge uses its kind.
    predicate = _iri(
        "ovgt",
        edge.relation
        if edge.kind in {EdgeKind.SEMANTIC_RELATION, EdgeKind.TRANSFORMS_BY} and edge.relation
        else edge.kind.value,
    )
    triples = [f"{subject} {predicate} {obj} ."]

    # Reification. Without this an exported relation is an unattributed claim about meaning.
    statement = _iri("ovga", f"{edge.assertion_id}-{edge.kind.value}-{edge.target}")
    triples.extend(
        [
            f"{statement} rdf:type rdf:Statement .",
            f"{statement} rdf:subject {subject} .",
            f"{statement} rdf:predicate {predicate} .",
            f"{statement} rdf:object {obj} .",
            f"{statement} {_iri('ovgt', 'assertionId')} {_literal(edge.assertion_id)} .",
            f"{statement} {_iri('ovgt', 'linkStatus')} {_literal(edge.link_status)} .",
            f"{statement} {_iri('ovgt', 'provisional')} "
            f"{_literal(str(edge.provisional).lower())} .",
        ]
    )
    return triples


def to_ntriples(graph: Graph, *, expand: bool = False) -> str:
    """Every triple, one per line.

    With ``expand``, prefixes are written out as full IRIs, which is what a strict N-Triples
    consumer needs. Without it the output is prefixed and only valid inside a Turtle document.
    """
    lines: list[str] = []
    for node in graph.nodes:
        lines.extend(_node_triples(node))
    for edge in graph.edges:
        lines.extend(_edge_triples(edge))

    if expand:
        lines = [_expand(line) for line in lines]
    return "\n".join(lines) + ("\n" if lines else "")


def _expand(line: str) -> str:
    for prefix, iri in PREFIXES.items():
        line = re.sub(rf"(?<![<\w]){re.escape(prefix)}:([^\s]+)", rf"<{iri}\1>", line)
    return line


def to_turtle(graph: Graph) -> str:
    """The graph as a Turtle document, prefixes and all."""
    header = [f"@prefix {prefix}: <{iri}> ." for prefix, iri in sorted(PREFIXES.items())]
    header.append("")
    header.append(f"# Projected by {graph.projection_version}. Secondary and non-authoritative;")
    header.append("# the assertion store is the record. Every semantic triple is reified with")
    header.append("# the assertion that produced it.")
    header.append("")
    return "\n".join(header) + to_ntriples(graph)


def triple_count(graph: Graph) -> int:
    """How many triples the graph serialises to. Used to check a round trip."""
    return sum(1 for line in to_ntriples(graph).splitlines() if line.strip())
