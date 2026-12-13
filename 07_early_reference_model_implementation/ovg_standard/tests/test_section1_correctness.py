from __future__ import annotations

import csv
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from ovg_crf_mapper.config import Settings, create_provider
from ovg_crf_mapper.export_run import (
    ExportIntegrityError,
    FULL_DETAIL_COLUMNS,
    assert_coverage,
    assert_export_integrity,
    build_suggestion_rows,
    write_suggestions_csv,
)
from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.redcap import parse_redcap_csv
from ovg_crf_mapper.standard import load_standard
from ovg_crf_mapper.store import Store
from ovg_crf_mapper.payload_utils import enforce_schema_link_status
from ovg_crf_mapper.suggester import run_dictionary, suggest_field
from ovg_crf_mapper.text_utils import strip_html
from ovg_crf_mapper.validate import load_suggester_schema

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"
SAMPLE_10 = Path(__file__).resolve().parent / "fixtures" / "sample_10_fields.csv"
STUDY_DICT = REPO_ROOT / "data/inputs/study_data_dictionary.csv"


def test_strip_html_removes_rich_text_wrapper() -> None:
    raw = '<div class="rich-text-field-label">Body temperature</div>'
    assert strip_html(raw) == "Body temperature"


def test_enforce_schema_link_status_never_mutates_suggested() -> None:
    payload = {"link_status": "suggested", "recommended_action": "accept"}
    assert enforce_schema_link_status(payload) is payload


def test_enforce_schema_link_status_coerces_operational_status() -> None:
    payload = {"link_status": "needs_review", "recommended_action": "review"}
    fixed = enforce_schema_link_status(payload)
    assert fixed["link_status"] == "suggested"
    assert fixed["recommended_action"] == "review"


def test_coverage_assertion_fails_loudly() -> None:
    with pytest.raises(ExportIntegrityError, match="input_field_count=10"):
        assert_coverage(10, 9)


def test_export_one_row_per_field_no_duplicates(
    standard, tmp_path: Path
) -> None:
    fields = parse_redcap_csv(SAMPLE_10)
    settings = Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
    )
    provider = create_provider(settings)
    result = run_dictionary(
        fields,
        settings=settings,
        provider=provider,
        standard=standard,
        run_dir=tmp_path / "runs",
    )
    run_path = Path(result["run_dir"])
    assert (run_path / "export.csv").exists()

    with (run_path / "export.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == len(fields)
    keys = [(r["variable"], r["form"]) for r in rows]
    assert len(keys) == len(set(keys))

    for row in rows:
        assert row["link_status"] == "suggested"
        assert row["operational_link_status"] in {"suggested", "needs_review"}
        assert row["recommended_action"] in {"accept", "review", "reject"}
        assert row["human_decision"] == ""


def test_export_full_schema_columns_present(tmp_path: Path, standard) -> None:
    fields = [
        SourceField(
            variable="hdr",
            form="demo",
            field_type="descriptive",
            label="Please read carefully",
        )
    ]
    settings = Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
    )
    provider = create_provider(settings)
    result = run_dictionary(
        fields,
        settings=settings,
        provider=provider,
        standard=standard,
        run_dir=tmp_path / "runs",
    )
    run_path = Path(result["run_dir"])
    store = Store(run_path / "run.db")
    export_rows = build_suggestion_rows(store, result["run_id"])
    store.close()
    assert_export_integrity(export_rows)

    out = tmp_path / "detail.csv"
    write_suggestions_csv(out, export_rows)
    with out.open(encoding="utf-8") as fh:
        header = fh.readline().strip().split(",")
    assert header == FULL_DETAIL_COLUMNS

    row = export_rows[0]
    payload_keys = {
        "source_field",
        "candidate_standard_items",
        "suggested_link_type",
        "link_status",
        "classification",
        "rationale",
        "value_set_mapping",
        "conversion",
        "missing_information",
        "confidence",
        "recommended_action",
        "disambiguation_checks",
    }
    for key in payload_keys:
        assert row.get(key) is not None or key in {
            "missing_information",
            "candidate_standard_items",
        }


def test_non_data_fields_skipped_without_llm(
    standard, tmp_path: Path
) -> None:
    schema = load_suggester_schema(STANDARD_DIR)
    settings = Settings(
        provider="mock",
        standard_dir=STANDARD_DIR,
        embedding_cache_dir=tmp_path / "emb",
        llm_cache_dir=tmp_path / "llm",
    )
    provider = create_provider(settings)
    field = SourceField(
        variable="banner",
        form="demo",
        field_type="descriptive",
        label="High temperature recorded",
    )
    with patch.object(provider, "suggest") as mock_suggest:
        outcome = suggest_field(
            field,
            provider,
            standard,
            schema,
            settings=settings,
            system_prompt="sys",
            prompt_hash_value="abc",
            cache_dir=settings.llm_cache_dir,
        )
    mock_suggest.assert_not_called()
    assert outcome["provenance"]["skipped_llm"] is True
    assert outcome["suggestion"]["link_status"] == "suggested"
    assert outcome["suggestion"]["recommended_action"] == "reject"
    assert outcome["link_status"] == "suggested"


def test_study_dictionary_field_count_matches_input() -> None:
    fields = parse_redcap_csv(STUDY_DICT)
    assert len(fields) == 633


def test_reexport_existing_run_one_row_per_field() -> None:
    run_dir = REPO_ROOT / "data/runs/20260604T132911.267225Z"
    db_path = run_dir / "run.db"
    if not db_path.exists():
        pytest.skip("Earlier run DB not available")

    audit = json.loads((run_dir / "audit.json").read_text(encoding="utf-8"))
    run_id = audit["run_id"]
    store = Store(db_path)
    rows = build_suggestion_rows(store, run_id)
    store.close()

    assert len(rows) == 633
    assert_export_integrity(rows)
    keys = [(r["variable"], r["form"]) for r in rows]
    assert len(keys) == len(set(keys))

    for row in rows:
        assert row["link_status"] == "suggested"
        assert row["operational_link_status"] in {"suggested", "needs_review"}
