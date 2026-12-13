from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from ovg_crf_mapper.config import Settings, create_provider
from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.performance import needs_two_pass
from ovg_crf_mapper.redcap import parse_redcap_csv
from ovg_crf_mapper.suggester import (
    _legacy_llm_cache_key,
    build_user_payload,
    field_fingerprint,
    llm_cache_key,
    run_dictionary,
    write_llm_cache,
    read_llm_cache,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"
SAMPLE_10 = Path(__file__).resolve().parent / "fixtures" / "sample_10_fields.csv"
STUDY_DICT = REPO_ROOT / "data/inputs/study_data_dictionary.csv"


def test_field_fingerprint_changes_with_choices(standard) -> None:
    base = SourceField(
        variable="dose",
        form="demo",
        field_type="text",
        label="Dose",
    )
    with_choices = base.model_copy(update={"choices": "1 mg | 2 mg"})
    assert field_fingerprint(base) != field_fingerprint(with_choices)


def test_legacy_cache_key_migrates_on_read(tmp_path: Path) -> None:
    field = SourceField(
        variable="had_fever",
        form="diary",
        field_type="radio",
        label="Pyrexia > 37.5C ?",
        choices="1, Yes | 0, No",
    )
    ids = ["OVG-RCT-005"]
    legacy = _legacy_llm_cache_key(field, ids, "qwen3:8b", "phash")
    payload = {"link_status": "suggested"}
    write_llm_cache(tmp_path, legacy, payload)
    new_key = llm_cache_key(field, ids, "qwen3:8b", "phash")
    assert read_llm_cache(tmp_path, new_key) is None
    assert read_llm_cache(tmp_path, legacy) == payload


def test_llm_cache_key_uses_fingerprint_not_label_only() -> None:
    field_a = SourceField(
        variable="x",
        form="f",
        field_type="text",
        label="Same label",
        choices="a",
    )
    field_b = SourceField(
        variable="x",
        form="f",
        field_type="text",
        label="Same label",
        choices="b",
    )
    ids = ["OVG-RCT-005"]
    key_a = llm_cache_key(field_a, ids, "qwen3:8b", "prompthash")
    key_b = llm_cache_key(field_b, ids, "qwen3:8b", "prompthash")
    assert key_a != key_b


def test_candidate_payload_is_compact(standard) -> None:
    field = SourceField(
        variable="had_fever",
        form="diary",
        field_type="radio",
        label="Pyrexia > 37.5C ?",
        choices="1, Yes | 0, No",
    )
    candidates = [standard.items["OVG-RCT-005"]]
    payload = build_user_payload(field, candidates, standard)
    for block in payload["candidate_items"]:
        assert set(block.keys()) == {
            "id",
            "preferred_label",
            "definition",
            "value_set",
            "match_pattern",
        }


def test_needs_two_pass_flags() -> None:
    assert needs_two_pass({"link_status": "needs_review", "suggestion": {}})
    assert needs_two_pass(
        {"link_status": "suggested", "suggestion": {"confidence": "low"}}
    )
    assert not needs_two_pass(
        {"link_status": "suggested", "suggestion": {"confidence": "high"}}
    )


def test_run_dictionary_writes_performance_block(
    standard, tmp_path: Path
) -> None:
    fields = parse_redcap_csv(SAMPLE_10)
    settings = Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
        concurrency=2,
    )
    provider = create_provider(settings)
    result = run_dictionary(
        fields,
        settings=settings,
        provider=provider,
        standard=standard,
        run_dir=tmp_path / "runs",
    )
    summary = json.loads(
        (Path(result["run_dir"]) / "summary.json").read_text(encoding="utf-8")
    )
    perf = summary["performance"]
    assert perf["field_count"] == len(fields)
    assert perf["concurrency"] == 2
    assert perf["elapsed_seconds"] >= 0
    assert perf["skipped_llm"] >= 1
    assert "llm_calls" in perf
    assert "cache_hits" in perf


def test_two_pass_reruns_only_qualifying_fields(
    standard, tmp_path: Path
) -> None:
    fields = [
        SourceField(
            variable="good",
            form="demo",
            field_type="radio",
            label="Pyrexia > 37.5C ?",
            choices="1, Yes | 0, No",
        ),
        SourceField(
            variable="bad",
            form="demo",
            field_type="radio",
            label="Broken field",
            choices="1, Yes | 0, No",
        ),
    ]
    settings = Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
        two_pass=True,
        concurrency=1,
    )
    provider = create_provider(settings)

    import ovg_crf_mapper.suggester as suggester_mod

    real_suggest = suggester_mod.suggest_field

    def fake_suggest(field, prov, std, schema, **kwargs):
        if field.variable == "bad":
            return {
                "suggestion": {
                    "source_field": {
                        "label": field.label,
                        "variable": field.variable,
                        "form": field.form,
                    },
                    "candidate_standard_items": [],
                    "suggested_link_type": "doesNotMatch",
                    "link_status": "suggested",
                    "classification": {
                        "role": "study_administration",
                        "domain": "DM",
                        "domain_secondary": None,
                        "intent": "administrative",
                    },
                    "rationale": "low confidence",
                    "value_set_mapping": {
                        "value_set_id": None,
                        "not_derivable": True,
                    },
                    "conversion": {
                        "transform_rule_id": None,
                        "formula": None,
                        "conditions": None,
                        "no_safe_conversion": True,
                    },
                    "missing_information": [],
                    "confidence": "low",
                    "recommended_action": "review",
                    "disambiguation_checks": {},
                },
                "link_status": "suggested",
                "errors": [],
                "provenance": {"provider": "mock", "model_id": "mock-v1"},
            }
        return real_suggest(field, prov, std, schema, **kwargs)

    with patch.object(suggester_mod, "suggest_field", fake_suggest):
        result = run_dictionary(
            fields,
            settings=settings,
            provider=provider,
            standard=standard,
            run_dir=tmp_path / "runs",
        )

    assert result["performance"]["two_pass_reruns"] == 1
    bad = next(r for r in result["results"] if r["variable"] == "bad")
    assert bad["provenance"].get("two_pass") is True


def test_study_dictionary_non_data_prefilter_count() -> None:
    fields = parse_redcap_csv(STUDY_DICT)
    non_data = sum(
        1
        for f in fields
        if f.field_type.strip().lower() in {"descriptive", "file", "sql"}
    )
    assert non_data == 184
    assert sum(1 for f in fields if f.field_type.lower() == "descriptive") == 184
