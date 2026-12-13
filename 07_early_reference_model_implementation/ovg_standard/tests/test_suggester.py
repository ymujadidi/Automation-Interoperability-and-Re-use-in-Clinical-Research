from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from ovg_crf_mapper.config import Settings, create_provider
from ovg_crf_mapper.llm.base import LLMError
from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.suggester import (
    build_user_payload,
    effective_system_prompt,
    run_dictionary,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"


def test_candidate_payload_is_trimmed(standard) -> None:
    field = SourceField(
        variable="had_fever",
        form="diary",
        field_type="radio",
        label="Pyrexia > 37.5C ?",
        choices="1, Yes | 0, No",
    )
    candidates = [standard.items["OVG-RCT-005"]]
    payload = build_user_payload(field, candidates, standard)
    assert len(payload["candidate_items"]) == 1
    block = payload["candidate_items"][0]
    assert set(block.keys()) == {
        "id",
        "preferred_label",
        "definition",
        "value_set",
        "match_pattern",
    }
    assert block["id"] == "OVG-RCT-005"


def test_effective_system_prompt_appends_no_think_for_local_qwen3() -> None:
    from unittest.mock import MagicMock

    settings = Settings(provider="local", disable_thinking=True)
    provider = MagicMock()
    provider.name = "local"
    provider.model_id = "qwen3:8b"
    prompt = effective_system_prompt("You are a mapper.", settings=settings, provider=provider)
    assert prompt.endswith("/no_think")


def test_effective_system_prompt_skips_when_disabled() -> None:
    from unittest.mock import MagicMock

    settings = Settings(provider="local", disable_thinking=False)
    provider = MagicMock()
    provider.name = "local"
    provider.model_id = "qwen3:8b"
    prompt = effective_system_prompt("You are a mapper.", settings=settings, provider=provider)
    assert prompt == "You are a mapper."


def test_run_dictionary_concurrency_preserves_order(
    standard, tmp_path: Path
) -> None:
    fields = [
        SourceField(
            variable=f"field_{idx}",
            form="demo",
            field_type="descriptive",
            label=f"Instruction text {idx}",
        )
        for idx in range(5)
    ]
    settings = Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
        concurrency=3,
    )
    provider = create_provider(settings)
    with patch("ovg_crf_mapper.suggester.retrieve_candidates", return_value=[]):
        result = run_dictionary(
            fields,
            settings=settings,
            provider=provider,
            standard=standard,
            run_dir=tmp_path / "runs",
        )

    expected_order = [f"field_{idx}" for idx in range(5)]
    assert [r["variable"] for r in result["results"]] == expected_order
    assert len(result["results"]) == 5


def test_suggest_field_records_llm_failure(
    standard, tmp_path: Path
) -> None:
    from ovg_crf_mapper.config import create_provider
    from ovg_crf_mapper.suggester import suggest_field
    from ovg_crf_mapper.validate import load_suggester_schema

    settings = Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
    )
    provider = create_provider(settings)
    schema = load_suggester_schema(STANDARD_DIR)
    field = SourceField(
        variable="had_fever",
        form="diary",
        field_type="radio",
        label="Pyrexia > 37.5C ?",
        choices="1, Yes | 0, No",
    )
    with patch.object(provider, "suggest", side_effect=LLMError("Request timed out.")):
        outcome = suggest_field(
            field,
            provider,
            standard,
            schema,
            settings=settings,
            system_prompt="sys",
            prompt_hash_value="abc",
            cache_dir=settings.llm_cache_dir,
            candidates=[standard.items["OVG-RCT-005"]],
        )

    assert outcome["link_status"] == "needs_review"
    assert outcome["provenance"]["llm_error"] == "Request timed out."
