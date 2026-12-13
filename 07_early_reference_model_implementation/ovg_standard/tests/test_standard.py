from pathlib import Path

import pytest

from ovg_crf_mapper.models import StandardItem
from ovg_crf_mapper.standard import OVGStandard, load_standard

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"


def test_load_standard_counts(standard: OVGStandard) -> None:
    assert standard.standard_version == "1.1"
    assert len(standard.items) == 115
    assert len(standard.value_set_ids) == 23
    assert len(standard.transform_rule_ids) == 14
    assert len(standard.role_vocab) == 12
    assert len(standard.intent_vocab) == 13
    assert len(standard.domain_vocab) == 24
    assert len(standard.linktype_vocab) == 9


def test_every_item_references_resolve(standard: OVGStandard) -> None:
    for item in standard.items.values():
        assert item.value_set in standard.value_set_ids, item.standard_id
        assert item.role in standard.role_vocab, item.standard_id
        assert item.domain in standard.domain_vocab, item.standard_id
        assert item.intent in standard.intent_vocab, item.standard_id
        if item.domain_secondary is not None:
            assert item.domain_secondary in standard.domain_vocab, item.standard_id
        assert item.item_status in standard.itemstatus_vocab, item.standard_id


def test_known_item_fields(standard: OVGStandard) -> None:
    fever = standard.items["OVG-RCT-005"]
    assert fever.canonical_name == "fever_occurrence"
    assert fever.role == "reactogenicity_follow_up"
    assert fever.domain == "CE"
    assert fever.value_set == "OVG-VS-YESNO"
    assert "pyrexia" in fever.match_pattern
    assert fever.domain_secondary == "VS"


def test_item_to_prompt_json(standard: OVGStandard) -> None:
    item = standard.items["OVG-DMG-001"]
    block = standard.item_to_prompt_json(item)
    assert block["standard_id"] == "OVG-DMG-001"
    assert block["canonical_name"] == "participant_study_identifier"
    assert "definition" in block
    assert block["role"] == "study_administration"


def test_candidate_item_to_prompt_json(standard: OVGStandard) -> None:
    item = standard.items["OVG-DMG-001"]
    block = standard.candidate_item_to_prompt_json(item)
    assert block == {
        "id": "OVG-DMG-001",
        "preferred_label": item.preferred_label,
        "definition": item.definition,
        "value_set": item.value_set,
        "match_pattern": item.match_pattern,
    }


def test_load_from_path() -> None:
    loaded = load_standard(STANDARD_DIR)
    assert isinstance(loaded, OVGStandard)
    assert all(isinstance(i, StandardItem) for i in loaded.items.values())


def test_transform_rule_ids(standard: OVGStandard) -> None:
    assert "TR-001" in standard.transform_rule_ids
    assert "TR-014" in standard.transform_rule_ids


def test_value_set_ids(standard: OVGStandard) -> None:
    assert "OVG-VS-YESNO" in standard.value_set_ids
    assert "OVG-VS-FREETEXT" in standard.value_set_ids
