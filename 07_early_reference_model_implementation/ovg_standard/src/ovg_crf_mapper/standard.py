from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ovg_crf_mapper.models import StandardItem

STANDARD_FILENAME = "ovg_vaccine_crf_abstract_standard_v1_1.jsonld"

SCHEME_ROLE = "ovg:scheme/role"
SCHEME_INTENT = "ovg:scheme/intent"
SCHEME_DOMAIN = "ovg:scheme/domain"
SCHEME_LINKTYPE = "ovg:scheme/linktype"
SCHEME_ITEMSTATUS = "ovg:scheme/itemstatus"
SCHEME_LINKSTATUS = "ovg:scheme/linkstatus"


def _node_types(node: dict[str, Any]) -> set[str]:
    raw = node.get("@type")
    if raw is None:
        return set()
    if isinstance(raw, list):
        return set(raw)
    return {raw}


def _resolve_ref(iri: str | None, notation_by_id: dict[str, str]) -> str | None:
    if iri is None:
        return None
    if iri in notation_by_id:
        return notation_by_id[iri]
    if "/" in iri:
        return iri.rsplit("/", 1)[-1]
    return iri


class OVGStandard:
    """Loaded OVG Vaccine CRF Abstract Standard (JSON-LD graph)."""

    def __init__(
        self,
        *,
        standard_version: str,
        items: dict[str, StandardItem],
        value_set_ids: set[str],
        transform_rule_ids: set[str],
        role_vocab: set[str],
        intent_vocab: set[str],
        domain_vocab: set[str],
        linktype_vocab: set[str],
        itemstatus_vocab: set[str],
        linkstatus_vocab: set[str],
        value_sets: dict[str, dict[str, Any]],
        transform_rules: dict[str, dict[str, Any]],
    ) -> None:
        self.standard_version = standard_version
        self.items = items
        self.value_set_ids = value_set_ids
        self.transform_rule_ids = transform_rule_ids
        self.role_vocab = role_vocab
        self.intent_vocab = intent_vocab
        self.domain_vocab = domain_vocab
        self.linktype_vocab = linktype_vocab
        self.itemstatus_vocab = itemstatus_vocab
        self.linkstatus_vocab = linkstatus_vocab
        self.value_sets: dict[str, dict[str, Any]] = value_sets
        self.transform_rules: dict[str, dict[str, Any]] = transform_rules

    def value_set_to_prompt_json(self, value_set_id: str) -> dict[str, Any] | None:
        return self.value_sets.get(value_set_id)

    def transform_rule_to_prompt_json(self, rule_id: str) -> dict[str, Any] | None:
        return self.transform_rules.get(rule_id)

    def candidate_item_to_prompt_json(self, item: StandardItem) -> dict[str, Any]:
        """Minimal candidate block for the LLM suggester user payload."""
        return {
            "id": item.standard_id,
            "preferred_label": item.preferred_label,
            "definition": item.definition,
            "value_set": item.value_set,
            "match_pattern": item.match_pattern,
        }

    def item_to_prompt_json(self, item: StandardItem) -> dict[str, Any]:
        """Compact JSON block for the LLM suggester user payload."""
        payload: dict[str, Any] = {
            "standard_id": item.standard_id,
            "canonical_name": item.canonical_name,
            "preferred_label": item.preferred_label,
            "definition": item.definition,
            "module": item.module,
            "role": item.role,
            "domain": item.domain,
            "intent": item.intent,
            "value_set": item.value_set,
            "datatype": item.datatype,
            "match_pattern": item.match_pattern,
            "item_status": item.item_status,
            "evidence_basis": item.evidence_basis,
        }
        if item.domain_secondary is not None:
            payload["domain_secondary"] = item.domain_secondary
        if item.unit is not None:
            payload["unit"] = item.unit
        if item.constraints is not None:
            payload["constraints"] = item.constraints
        if item.transformation_guidance is not None:
            payload["transformation_guidance"] = item.transformation_guidance
        return payload

    def get_item(self, standard_id: str) -> StandardItem | None:
        return self.items.get(standard_id)


def load_standard(standard_dir: str | Path) -> OVGStandard:
    """Load and index the JSON-LD standard from ``standard_dir``."""
    path = Path(standard_dir) / STANDARD_FILENAME
    with path.open(encoding="utf-8") as fh:
        doc = json.load(fh)

    standard_version = doc.get("dcterms:hasVersion", "")
    graph: list[dict[str, Any]] = doc.get("@graph", [])

    notation_by_id: dict[str, str] = {}
    for node in graph:
        node_id = node.get("@id")
        notation = node.get("notation")
        if node_id and notation:
            notation_by_id[node_id] = notation

    role_vocab: set[str] = set()
    intent_vocab: set[str] = set()
    domain_vocab: set[str] = set()
    linktype_vocab: set[str] = set()
    itemstatus_vocab: set[str] = set()
    linkstatus_vocab: set[str] = set()

    for node in graph:
        if node.get("@type") != "skos:Concept":
            continue
        scheme = node.get("inScheme")
        notation = node.get("notation")
        if not notation or not scheme:
            continue
        if scheme == SCHEME_ROLE:
            role_vocab.add(notation)
        elif scheme == SCHEME_INTENT:
            intent_vocab.add(notation)
        elif scheme == SCHEME_DOMAIN:
            domain_vocab.add(notation)
        elif scheme == SCHEME_LINKTYPE:
            linktype_vocab.add(notation)
        elif scheme == SCHEME_ITEMSTATUS:
            itemstatus_vocab.add(notation)
        elif scheme == SCHEME_LINKSTATUS:
            linkstatus_vocab.add(notation)

    value_set_ids: set[str] = set()
    transform_rule_ids: set[str] = set()
    value_sets: dict[str, dict[str, Any]] = {}
    transform_rules: dict[str, dict[str, Any]] = {}
    items: dict[str, StandardItem] = {}

    for node in graph:
        types = _node_types(node)
        notation = node.get("notation")
        if "ovg:ValueSet" in types and notation:
            value_set_ids.add(notation)
            value_sets[notation] = _value_set_prompt(node)
        if "ovg:TransformationRule" in types and notation:
            transform_rule_ids.add(notation)
            transform_rules[notation] = _transform_rule_prompt(node)

    for node in graph:
        if "ovg:StandardItem" not in _node_types(node):
            continue
        standard_id = node["notation"]
        items[standard_id] = StandardItem(
            standard_id=standard_id,
            canonical_name=node["ovg:canonicalName"],
            preferred_label=node["prefLabel"],
            definition=node["definition"],
            module=_resolve_ref(node.get("module"), notation_by_id) or "",
            role=_resolve_ref(node.get("role"), notation_by_id) or "",
            domain=_resolve_ref(node.get("domain"), notation_by_id) or "",
            domain_secondary=_resolve_ref(
                node.get("domainSecondary"), notation_by_id
            ),
            intent=_resolve_ref(node.get("intent"), notation_by_id) or "",
            value_set=_resolve_ref(node.get("valueSet"), notation_by_id) or "",
            datatype=node["datatype"],
            unit=node.get("unit"),
            constraints=node.get("constraints"),
            transformation_guidance=node.get("transformationGuidance"),
            match_pattern=node["matchPattern"],
            item_status=_resolve_ref(node.get("itemStatus"), notation_by_id) or "",
            evidence_basis=node["evidenceBasis"],
        )

    return OVGStandard(
        standard_version=standard_version,
        items=items,
        value_set_ids=value_set_ids,
        transform_rule_ids=transform_rule_ids,
        role_vocab=role_vocab,
        intent_vocab=intent_vocab,
        domain_vocab=domain_vocab,
        linktype_vocab=linktype_vocab,
        itemstatus_vocab=itemstatus_vocab,
        linkstatus_vocab=linkstatus_vocab,
        value_sets=value_sets,
        transform_rules=transform_rules,
    )


def _value_set_prompt(node: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "value_set_id": node["notation"],
        "title": node.get("dcterms:title"),
        "use": node.get("ovg:use"),
        "mapping_notes": node.get("ovg:mappingNotes"),
        "enumerated": node.get("ovg:enumerated"),
    }
    if node.get("ovg:datatypeHint"):
        payload["datatype_hint"] = node["ovg:datatypeHint"]
    return payload


def _transform_rule_prompt(node: dict[str, Any]) -> dict[str, Any]:
    return {
        "transform_rule_id": node["notation"],
        "source": node.get("source"),
        "target": node.get("target"),
        "rule": node.get("rule"),
        "applicability": node.get("applicability"),
        "risk": node.get("risk"),
    }
