from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from concurrent.futures import ThreadPoolExecutor

from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.retrieval import (
    DEFAULT_EMBEDDING_MODEL,
    EmbeddingCache,
    field_embedding_text,
    get_embedding_model,
    regex_candidates,
    retrieve_candidates,
    semantic_candidates,
    warm_embedding_cache,
)
from ovg_crf_mapper.standard import OVGStandard, load_standard

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"


@pytest.fixture
def pyrexia_field() -> SourceField:
    return SourceField(
        variable="c5_am_pyrexia",
        form="diary",
        field_type="radio",
        label="Pyrexia > 37.5C ?",
        choices="1, Yes | 0, No",
    )


@pytest.fixture
def cache_dir(tmp_path: Path) -> Path:
    return tmp_path / "embeddings"


def test_field_embedding_text(pyrexia_field: SourceField) -> None:
    text = field_embedding_text(pyrexia_field)
    assert "Pyrexia" in text
    assert "[SEP]" in text
    assert "1, Yes" in text


def test_regex_hits_fever_item(
    standard: OVGStandard, pyrexia_field: SourceField
) -> None:
    hits = regex_candidates(pyrexia_field, standard)
    ids = {h.standard_id for h in hits}
    assert "OVG-RCT-005" in ids
    fever = standard.items["OVG-RCT-005"]
    assert fever.canonical_name == "fever_occurrence"


def test_semantic_top_match_for_fever_label(
    standard: OVGStandard, cache_dir: Path
) -> None:
    """Dense retrieval on text aligned with the standard item definition."""
    field = SourceField(
        variable="fever_flag",
        form="diary",
        field_type="radio",
        label="Whether fever occurred / threshold met in the period",
        choices="1, Yes | 0, No",
    )
    hits = semantic_candidates(
        field,
        standard,
        model_name=DEFAULT_EMBEDDING_MODEL,
        cache_dir=cache_dir,
        top_k=3,
    )
    assert hits[0].standard_id == "OVG-RCT-005"
    assert hits[0].canonical_name == "fever_occurrence"


def test_retrieve_candidates_union(
    standard: OVGStandard, pyrexia_field: SourceField, cache_dir: Path
) -> None:
    candidates = retrieve_candidates(
        pyrexia_field,
        standard,
        top_k=6,
        embedding_model=DEFAULT_EMBEDDING_MODEL,
        cache_dir=cache_dir,
    )
    assert len(candidates) <= 6
    assert any(c.standard_id == "OVG-RCT-005" for c in candidates)


def test_embedding_cache_persisted(
    standard: OVGStandard, pyrexia_field: SourceField, cache_dir: Path
) -> None:
    semantic_candidates(
        pyrexia_field,
        standard,
        model_name=DEFAULT_EMBEDDING_MODEL,
        cache_dir=cache_dir,
        top_k=3,
    )
    meta_files = list(cache_dir.rglob("meta.json"))
    assert meta_files, "expected embedding cache meta.json on disk"
    emb_files = list(cache_dir.rglob("item_embeddings.npy"))
    assert emb_files
    assert emb_files[0].stat().st_size > 0

    cache = EmbeddingCache(cache_dir, DEFAULT_EMBEDDING_MODEL, standard.standard_version)
    ids1, matrix1 = cache.load_or_build(
        standard, __import__("sentence_transformers").SentenceTransformer(DEFAULT_EMBEDDING_MODEL)
    )
    assert len(ids1) == 115
    assert matrix1.shape[0] == 115
    assert matrix1.shape[1] > 0


def test_concurrent_retrieval_shares_embedding_model(
    standard: OVGStandard, cache_dir: Path
) -> None:
    warm_embedding_cache(
        standard,
        model_name=DEFAULT_EMBEDDING_MODEL,
        cache_dir=cache_dir,
    )
    fields = [
        SourceField(
            variable=f"fever_{idx}",
            form="diary",
            field_type="radio",
            label="Pyrexia > 37.5C ?",
            choices="1, Yes | 0, No",
        )
        for idx in range(8)
    ]

    def run_one(field: SourceField) -> list[str]:
        hits = retrieve_candidates(
            field,
            standard,
            top_k=3,
            embedding_model=DEFAULT_EMBEDDING_MODEL,
            cache_dir=cache_dir,
        )
        return [item.standard_id for item in hits]

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run_one, fields))

    assert len(results) == 8
    assert all(results)
    assert get_embedding_model(DEFAULT_EMBEDDING_MODEL) is get_embedding_model(
        DEFAULT_EMBEDDING_MODEL
    )
