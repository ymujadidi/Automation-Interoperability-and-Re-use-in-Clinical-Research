from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from ovg_crf_mapper.guards import (
    is_cold_chain_not_body_temperature,
    is_instruction_text,
    reconcile_disambiguation_checks,
    run_disambiguation_guards,
)
from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.standard import OVGStandard, load_standard
from ovg_crf_mapper.validate import load_suggester_schema, validate_suggestion

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"
EXAMPLES_PATH = STANDARD_DIR / "ovg_suggester_examples.json"


@pytest.fixture(scope="module")
def schema() -> dict:
    return load_suggester_schema(STANDARD_DIR)


@pytest.fixture(scope="module")
def examples() -> dict:
    with EXAMPLES_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def test_examples_validate_true(
    standard: OVGStandard, schema: dict, examples: dict
) -> None:
    for name, payload in examples.items():
        ok, errors = validate_suggestion(payload, schema, standard)
        assert ok, f"{name}: {errors}"


def test_corrupted_bad_enum_fails(schema: dict, standard: OVGStandard, examples: dict) -> None:
    bad = copy.deepcopy(examples["pyrexia_conformsTo"])
    bad["classification"]["role"] = "not_a_real_role"
    ok, errors = validate_suggestion(bad, schema, standard)
    assert not ok
    joined = " ".join(errors).lower()
    assert "role" in joined or "enum" in joined


def test_corrupted_missing_key_fails(schema: dict, standard: OVGStandard, examples: dict) -> None:
    bad = copy.deepcopy(examples["pyrexia_conformsTo"])
    del bad["link_status"]
    ok, errors = validate_suggestion(bad, schema, standard)
    assert not ok
    assert any("link_status" in e for e in errors)


def test_corrupted_tr_with_no_safe_conversion_fails(
    schema: dict, standard: OVGStandard, examples: dict
) -> None:
    bad = copy.deepcopy(examples["pyrexia_conformsTo"])
    bad["conversion"]["no_safe_conversion"] = True
    ok, errors = validate_suggestion(bad, schema, standard)
    assert not ok
    joined = " ".join(errors)
    assert "no_safe_conversion" in joined.lower() or "false" in joined.lower()


def test_unknown_standard_id_fails(schema: dict, standard: OVGStandard, examples: dict) -> None:
    bad = copy.deepcopy(examples["pyrexia_conformsTo"])
    bad["candidate_standard_items"][0]["standard_id"] = "OVG-XXX-999"
    ok, errors = validate_suggestion(bad, schema, standard)
    assert not ok
    assert any("OVG-XXX-999" in e for e in errors)


def test_cold_chain_guard_matches_example(examples: dict) -> None:
    src = examples["coldchain_doesNotMatch"]["source_field"]
    field = SourceField(
        variable=src["variable"],
        form=src["form"],
        field_type="radio",
        label=src["label"],
        choices=src.get("choices"),
        branching_logic=src.get("branching_logic"),
        validation=src.get("validation"),
    )
    flags = run_disambiguation_guards(field)
    assert flags["is_cold_chain_not_body_temperature"] is True
    assert flags["is_instruction_text"] is False


def test_descriptive_is_instruction_text() -> None:
    field = SourceField(
        variable="hdr",
        form="demo",
        field_type="descriptive",
        label="Short header",
    )
    assert is_instruction_text(field)


def test_reconcile_lowers_confidence_on_mismatch(examples: dict) -> None:
    suggestion = copy.deepcopy(examples["coldchain_doesNotMatch"])
    suggestion["disambiguation_checks"]["is_cold_chain_not_body_temperature"] = False
    src = suggestion["source_field"]
    field = SourceField(
        variable=src["variable"],
        form=src["form"],
        field_type="radio",
        label=src["label"],
    )
    out = reconcile_disambiguation_checks(suggestion, field)
    assert out["confidence"] == "low"
    assert out["recommended_action"] == "review"


def test_reconcile_unchanged_when_agrees(examples: dict) -> None:
    suggestion = copy.deepcopy(examples["coldchain_doesNotMatch"])
    src = suggestion["source_field"]
    field = SourceField(
        variable=src["variable"],
        form=src["form"],
        field_type="radio",
        label=src["label"],
    )
    out = reconcile_disambiguation_checks(suggestion, field)
    assert out["confidence"] == suggestion["confidence"]
    assert out["recommended_action"] == suggestion["recommended_action"]
