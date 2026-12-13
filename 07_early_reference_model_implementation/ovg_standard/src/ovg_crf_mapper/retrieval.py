from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from ovg_crf_mapper.models import SourceField, StandardItem
from ovg_crf_mapper.text_utils import strip_html
from ovg_crf_mapper.standard import OVGStandard

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

DEFAULT_EMBEDDING_MODEL = "all-MiniLM-L6-v2"
DEFAULT_CACHE_DIR = Path("data/cache/embeddings")
FIELD_SEP = " [SEP] "

_ITEM_IDS_FILE = "item_ids.json"
_EMBEDDINGS_FILE = "item_embeddings.npy"
_META_FILE = "meta.json"

logger = logging.getLogger(__name__)

_model_cache: dict[str, SentenceTransformer] = {}
_model_lock = threading.Lock()
_embedding_lock = threading.Lock()

def _plain_label(label: str) -> str:
    return strip_html(label)


def field_embedding_text(field: SourceField) -> str:
    parts = [_plain_label(field.label)]
    if field.choices:
        parts.append(field.choices.strip())
    return FIELD_SEP.join(parts)


def item_embedding_text(item: StandardItem) -> str:
    return FIELD_SEP.join([item.preferred_label, item.definition])


def regex_candidates(field: SourceField, standard: OVGStandard) -> list[StandardItem]:
    """Items whose match_pattern matches the field label or variable."""
    label = _plain_label(field.label)
    variable = field.variable
    hits: list[StandardItem] = []
    for item in standard.items.values():
        try:
            pattern = re.compile(item.match_pattern, re.IGNORECASE)
        except re.error:
            continue
        if pattern.search(label) or pattern.search(variable):
            hits.append(item)
    return hits


def _cosine_top_k(
    query: np.ndarray, matrix: np.ndarray, k: int
) -> list[int]:
    """Return indices of top-k vectors by cosine similarity to query."""
    query_norm = np.linalg.norm(query)
    if query_norm == 0:
        return []
    row_norms = np.linalg.norm(matrix, axis=1)
    denom = row_norms * query_norm
    denom = np.where(denom == 0, 1e-12, denom)
    scores = matrix @ query / denom
    k = min(k, len(scores))
    if k == 0:
        return []
    return np.argsort(scores)[::-1][:k].tolist()


class EmbeddingCache:
    """Disk cache for standard-item embeddings keyed by model + standard version."""

    def __init__(
        self,
        cache_dir: Path,
        model_name: str,
        standard_version: str,
    ) -> None:
        slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", model_name)
        self._dir = cache_dir / slug / standard_version
        self._dir.mkdir(parents=True, exist_ok=True)
        self.model_name = model_name
        self.standard_version = standard_version

    @property
    def cache_dir(self) -> Path:
        return self._dir

    def load_or_build(
        self,
        standard: OVGStandard,
        model: SentenceTransformer,
    ) -> tuple[list[str], np.ndarray]:
        ids_path = self._dir / _ITEM_IDS_FILE
        emb_path = self._dir / _EMBEDDINGS_FILE
        meta_path = self._dir / _META_FILE
        item_ids = sorted(standard.items.keys())

        if ids_path.exists() and emb_path.exists() and meta_path.exists():
            with meta_path.open(encoding="utf-8") as fh:
                meta = json.load(fh)
            if meta.get("item_count") == len(item_ids):
                stored_ids = json.loads(ids_path.read_text(encoding="utf-8"))
                if stored_ids == item_ids:
                    logger.debug(
                        "Embedding cache hit (%s, %d items)",
                        self.model_name,
                        len(item_ids),
                    )
                    return stored_ids, np.load(emb_path)

        logger.info(
            "Building embedding cache (%s, %d items) — first run may take a minute",
            self.model_name,
            len(item_ids),
        )

        texts = [item_embedding_text(standard.items[sid]) for sid in item_ids]
        embeddings = model.encode(texts, convert_to_numpy=True, show_progress_bar=False)
        embeddings = np.asarray(embeddings, dtype=np.float32)

        ids_path.write_text(json.dumps(item_ids), encoding="utf-8")
        np.save(emb_path, embeddings)
        meta_path.write_text(
            json.dumps(
                {
                    "model_name": self.model_name,
                    "standard_version": self.standard_version,
                    "item_count": len(item_ids),
                }
            ),
            encoding="utf-8",
        )
        return item_ids, embeddings


def get_embedding_model(model_name: str) -> SentenceTransformer:
    """Return a process-wide cached SentenceTransformer (thread-safe load)."""
    with _model_lock:
        cached = _model_cache.get(model_name)
        if cached is not None:
            return cached
        from sentence_transformers import SentenceTransformer

        logger.info("Loading embedding model %s", model_name)
        model = SentenceTransformer(model_name)
        _model_cache[model_name] = model
        return model


def warm_embedding_cache(
    standard: OVGStandard,
    *,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> None:
    """Load the embedding model once and ensure standard vectors are cached."""
    model = get_embedding_model(model_name)
    cache = EmbeddingCache(cache_dir, model_name, standard.standard_version)
    with _embedding_lock:
        cache.load_or_build(standard, model)


def _load_embedding_model(model_name: str) -> SentenceTransformer:
    return get_embedding_model(model_name)


def semantic_candidates(
    field: SourceField,
    standard: OVGStandard,
    *,
    model_name: str,
    cache_dir: Path,
    top_k: int,
) -> list[StandardItem]:
    model = get_embedding_model(model_name)
    cache = EmbeddingCache(cache_dir, model_name, standard.standard_version)
    with _embedding_lock:
        item_ids, matrix = cache.load_or_build(standard, model)
        query = model.encode(
            [field_embedding_text(field)],
            convert_to_numpy=True,
            show_progress_bar=False,
        )[0]
    query = np.asarray(query, dtype=np.float32)
    indices = _cosine_top_k(query, matrix, top_k)
    return [standard.items[item_ids[i]] for i in indices]

def retrieve_candidates(
    field: SourceField,
    standard: OVGStandard,
    *,
    top_k: int = 6,
    embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> list[StandardItem]:
    """Union regex and semantic hits, deduplicated, capped at top_k."""
    regex_hits = regex_candidates(field, standard)
    model_name = embedding_model or DEFAULT_EMBEDDING_MODEL
    semantic_hits = semantic_candidates(
        field,
        standard,
        model_name=model_name,
        cache_dir=cache_dir,
        top_k=top_k,
    )
    logger.debug(
        "Retrieval for %s: %d regex, %d semantic (before merge)",
        field.variable,
        len(regex_hits),
        len(semantic_hits),
    )

    seen: set[str] = set()
    merged: list[StandardItem] = []
    for item in regex_hits + semantic_hits:
        if item.standard_id in seen:
            continue
        seen.add(item.standard_id)
        merged.append(item)
        if len(merged) >= top_k:
            break
    return merged
