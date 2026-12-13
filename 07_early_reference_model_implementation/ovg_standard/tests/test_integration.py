from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovg_crf_mapper.audit import prompt_hash
from ovg_crf_mapper.config import Settings, create_provider
from ovg_crf_mapper.curate import record_curation
from ovg_crf_mapper.evaluate import evaluate_and_write
from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.pii import PIIGuardError
from ovg_crf_mapper.redcap import parse_redcap_csv
from ovg_crf_mapper.standard import load_standard
from ovg_crf_mapper.store import Store
from ovg_crf_mapper.suggester import load_system_prompt, run_dictionary, suggest_field
from ovg_crf_mapper.validate import load_suggester_schema, validate_suggestion

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"
SAMPLE_10 = Path(__file__).resolve().parent / "fixtures" / "sample_10_fields.csv"


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        model_id="mock-v1",
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
        pii_guard=True,
    )


def test_m6_ten_field_dictionary(standard, test_settings: Settings, tmp_path: Path) -> None:
    fields = parse_redcap_csv(SAMPLE_10)
    assert len(fields) == 10
    provider = create_provider(test_settings)
    schema = load_suggester_schema(STANDARD_DIR)
    system = load_system_prompt(STANDARD_DIR)
    phash = prompt_hash(system)

    for field in fields:
        outcome = suggest_field(
            field,
            provider,
            standard,
            schema,
            settings=test_settings,
            system_prompt=system,
            prompt_hash_value=phash,
            cache_dir=test_settings.llm_cache_dir,
        )
        assert outcome["link_status"] == "suggested", (
            f"{field.variable}: {outcome.get('errors')}"
        )
        ok, errs = validate_suggestion(outcome["suggestion"], schema, standard)
        assert ok, errs
        assert "provenance" in outcome
        assert outcome["provenance"]["provider"] == "mock"


def test_m7_run_persist_and_llm_cache(
    standard, test_settings: Settings, tmp_path: Path
) -> None:
    fields = parse_redcap_csv(SAMPLE_10)
    provider = create_provider(test_settings)
    runs_dir = tmp_path / "runs"

    first = run_dictionary(
        fields,
        settings=test_settings,
        provider=provider,
        standard=standard,
        run_dir=runs_dir,
    )
    run_path = Path(first["run_dir"])
    assert (run_path / "audit.json").exists()
    assert (run_path / "run.db").exists()
    audit = json.loads((run_path / "audit.json").read_text(encoding="utf-8"))
    assert audit["standard_version"] == "1.1"
    assert audit["provider"] == "mock"

    store = Store(run_path / "run.db")
    rows = store.list_suggestions(first["run_id"])
    assert len(rows) == 10
    store.close()

    second = run_dictionary(
        fields,
        settings=test_settings,
        provider=provider,
        standard=standard,
        run_dir=runs_dir,
    )
    llm_fields = [
        r
        for r in second["results"]
        if r["variable"] in {"had_fever", "vaccprep_excursion", "icf_stage"}
    ]
    assert llm_fields
    assert all(r["provenance"].get("cache_hit") for r in llm_fields)


def test_m8_pii_guard_refuses_email_field(
    standard, test_settings: Settings, tmp_path: Path
) -> None:
    schema = load_suggester_schema(STANDARD_DIR)
    provider = create_provider(test_settings)
    system = load_system_prompt(STANDARD_DIR)
    field = SourceField(
        variable="contact_email",
        form="demo",
        field_type="text",
        label="Contact email",
        choices="user@hospital.nhs.uk",
    )
    with pytest.raises(PIIGuardError):
        suggest_field(
            field,
            provider,
            standard,
            schema,
            settings=test_settings,
            system_prompt=system,
            prompt_hash_value=prompt_hash(system),
            cache_dir=test_settings.llm_cache_dir,
            candidates=[],
        )


def test_m8_pii_guard_allows_identifier_dictionary_field(
    standard, test_settings: Settings, tmp_path: Path
) -> None:
    """Identifier? marks future PHI collection; dictionary export is metadata only."""
    schema = load_suggester_schema(STANDARD_DIR)
    provider = create_provider(test_settings)
    system = load_system_prompt(STANDARD_DIR)
    field = SourceField(
        variable="dmh_sex",
        form="informed_consent_demographics",
        field_type="radio",
        label="Sex at birth",
        choices="Male | Female | Other",
        identifier=True,
    )
    outcome = suggest_field(
        field,
        provider,
        standard,
        schema,
        settings=test_settings,
        system_prompt=system,
        prompt_hash_value=prompt_hash(system),
        cache_dir=test_settings.llm_cache_dir,
        candidates=[standard.items["OVG-DMG-004"]],
    )
    assert outcome["provenance"]["skipped_llm"] is False
    assert "pii_skipped" not in outcome["provenance"]
    ok, errs = validate_suggestion(outcome["suggestion"], schema, standard)
    assert ok, errs


@pytest.mark.skipif(
    not __import__("os").environ.get("OPENAI_API_KEY"),
    reason="OPENAI_API_KEY not set",
)
def test_m8_openai_provider_live_smoke(standard, tmp_path: Path) -> None:
    settings = Settings(
        provider="openai",
        standard_dir=STANDARD_DIR,
        base_url="https://api.openai.com/v1",
        api_key=__import__("os").environ["OPENAI_API_KEY"],
        model_id="gpt-4o-mini",
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
        pii_guard=True,
        providers={
            "openai": {
                "base_url": "https://api.openai.com/v1",
                "api_key_env": "OPENAI_API_KEY",
                "model_id": "gpt-4o-mini",
            }
        },
    )
    provider = create_provider(settings)
    schema = load_suggester_schema(STANDARD_DIR)
    system = load_system_prompt(STANDARD_DIR)
    field = SourceField(
        variable="had_fever",
        form="diary",
        field_type="radio",
        label="Pyrexia > 37.5C ?",
        choices="1, Yes | 0, No",
    )
    outcome = suggest_field(
        field,
        provider,
        standard,
        schema,
        settings=settings,
        system_prompt=system,
        prompt_hash_value=prompt_hash(system),
        cache_dir=settings.llm_cache_dir,
        candidates=[standard.items["OVG-RCT-005"]],
    )
    ok, errs = validate_suggestion(outcome["suggestion"], schema, standard)
    assert ok, errs


def test_m9_evaluate_after_curation(
    standard, test_settings: Settings, tmp_path: Path
) -> None:
    fields = parse_redcap_csv(SAMPLE_10)
    provider = create_provider(test_settings)
    result = run_dictionary(
        fields,
        settings=test_settings,
        provider=provider,
        standard=standard,
        run_dir=tmp_path / "runs",
    )
    run_path = Path(result["run_dir"])
    store = Store(run_path / "run.db")
    rows = store.list_suggestions(result["run_id"])

    for row in rows[:5]:
        record_curation(
            store,
            row["id"],
            decision="curated",
            curator="test",
        )
    for row in rows[5:8]:
        record_curation(
            store,
            row["id"],
            decision="rejected",
            curator="test",
        )
    store.close()

    metrics = evaluate_and_write(run_path)
    assert (run_path / "metrics.json").exists()
    assert (run_path / "evaluation_report.md").exists()
    assert metrics["gold_count"] == 8
    assert "precision" in metrics["link"]
    assert "kappa_action" in metrics
