from __future__ import annotations

import json
from pathlib import Path

from ovg_crf_mapper.audit import prompt_hash
from ovg_crf_mapper.config import Settings, create_provider
from ovg_crf_mapper.llm.mock_provider import MockLLMProvider
from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.redcap import parse_redcap_csv
from ovg_crf_mapper.standard import OVGStandard
from ovg_crf_mapper.suggester import load_system_prompt, suggest_field
from ovg_crf_mapper.validate import load_suggester_schema, validate_suggestion

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
EXAMPLES_PATH = STANDARD_DIR / "ovg_suggester_examples.json"


def _test_settings(tmp_path: Path | None = None) -> Settings:
    return Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        embedding_cache_dir=tmp_path / "emb" if tmp_path else STANDARD_DIR.parent / "data/cache/embeddings",
        llm_cache_dir=tmp_path / "llm" if tmp_path else STANDARD_DIR.parent / "data/cache/llm",
    )


def test_mock_provider_returns_valid_pyrexia() -> None:
    provider = MockLLMProvider(EXAMPLES_PATH)
    with EXAMPLES_PATH.open(encoding="utf-8") as fh:
        examples = json.load(fh)
    payload = {
        "source_field": examples["pyrexia_conformsTo"]["source_field"],
        "candidate_items": [{"standard_id": "OVG-RCT-005"}],
    }
    out = provider.suggest("system", payload, {})
    assert out["suggested_link_type"] == "conformsTo"
    assert out["candidate_standard_items"][0]["standard_id"] == "OVG-RCT-005"


def test_create_provider_from_settings() -> None:
    settings = Settings(provider="mock", standard_dir=STANDARD_DIR)
    provider = create_provider(settings)
    assert provider.name == "mock"


def test_e2e_mock_pipeline_pyrexia(standard: OVGStandard, tmp_path: Path) -> None:
    schema = load_suggester_schema(STANDARD_DIR)
    settings = _test_settings(tmp_path)
    provider = create_provider(settings)
    system = load_system_prompt(STANDARD_DIR)

    field = SourceField(
        variable="c5_am_pyrexia",
        form="diary",
        field_type="radio",
        label="Pyrexia > 37.5degC ?",
        choices="1, Yes | 0, No",
    )
    candidates = [standard.items["OVG-RCT-005"]]
    result = suggest_field(
        field,
        provider,
        standard,
        schema,
        settings=settings,
        candidates=candidates,
        system_prompt=system,
        prompt_hash_value=prompt_hash(system),
        cache_dir=settings.llm_cache_dir,
    )

    assert result["provenance"]["skipped_llm"] is False
    assert result["link_status"] == "suggested"
    ok, errors = validate_suggestion(result["suggestion"], schema, standard)
    assert ok, errors
    assert result["suggestion"]["suggested_link_type"] == "conformsTo"
    assert result["provenance"]["provider"] == "mock"


def test_e2e_mock_pipeline_cold_chain(standard: OVGStandard, tmp_path: Path) -> None:
    schema = load_suggester_schema(STANDARD_DIR)
    settings = _test_settings(tmp_path)
    provider = create_provider(settings)
    system = load_system_prompt(STANDARD_DIR)

    field = SourceField(
        variable="vaccprep_excursion",
        form="d28_vaccine_preparation",
        field_type="radio",
        label="Were there any temperature excursions during transit?",
        choices="Yes | No",
    )
    result = suggest_field(
        field,
        provider,
        standard,
        schema,
        settings=settings,
        candidates=[standard.items["OVG-RCT-002"]],
        system_prompt=system,
        prompt_hash_value=prompt_hash(system),
        cache_dir=settings.llm_cache_dir,
    )

    assert result["link_status"] == "suggested"
    assert result["suggestion"]["disambiguation_checks"][
        "is_cold_chain_not_body_temperature"
    ]
    assert result["suggestion"]["recommended_action"] == "reject"


def test_e2e_descriptive_skips_llm(standard: OVGStandard, tmp_path: Path) -> None:
    schema = load_suggester_schema(STANDARD_DIR)
    settings = _test_settings(tmp_path)
    provider = create_provider(settings)
    system = load_system_prompt(STANDARD_DIR)

    fields = parse_redcap_csv(FIXTURES / "minimal_redcap.csv")
    header = next(f for f in fields if f.variable == "icf_header")

    result = suggest_field(
        header,
        provider,
        standard,
        schema,
        settings=settings,
        candidates=[],
        system_prompt=system,
        prompt_hash_value=prompt_hash(system),
        cache_dir=settings.llm_cache_dir,
    )

    assert result["provenance"]["skipped_llm"] is True
    assert result["link_status"] == "suggested"
    assert result["suggestion"]["recommended_action"] == "reject"
    ok, _ = validate_suggestion(result["suggestion"], schema, standard)
    assert ok
