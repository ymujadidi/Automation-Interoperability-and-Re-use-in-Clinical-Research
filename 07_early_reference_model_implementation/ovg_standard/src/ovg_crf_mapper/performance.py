from __future__ import annotations

import json
import logging
from typing import Any

from ovg_crf_mapper.config import Settings
from ovg_crf_mapper.llm.base import LLMProvider
from ovg_crf_mapper.models import SourceField
from ovg_crf_mapper.standard import OVGStandard

logger = logging.getLogger(__name__)

# Rough chars-per-token for English/JSON prompt sizing (conservative).
_CHARS_PER_TOKEN = 4


def needs_two_pass(outcome: dict[str, Any]) -> bool:
    """Second pass targets operational failures and low-confidence suggestions."""
    if outcome.get("link_status") == "needs_review":
        return True
    return outcome.get("suggestion", {}).get("confidence") == "low"


def estimate_user_payload_chars(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def log_prompt_size_guidance(
    *,
    max_user_payload_chars: int,
    system_prompt_chars: int,
    num_ctx: int | None,
) -> None:
    """Log sampled prompt size against configured num_ctx."""
    user_tokens = max(1, max_user_payload_chars // _CHARS_PER_TOKEN)
    system_tokens = max(1, system_prompt_chars // _CHARS_PER_TOKEN)
    total_tokens = user_tokens + system_tokens
    logger.info(
        "Prompt size sample — system ~%d tok, user ~%d tok (total ~%d tok)",
        system_tokens,
        user_tokens,
        total_tokens,
    )
    if num_ctx is None:
        return
    if total_tokens > int(num_ctx * 0.85):
        logger.warning(
            "Sampled prompt (~%d tok) is close to num_ctx=%d; "
            "consider raising num_ctx or lowering top_k_candidates",
            total_tokens,
            num_ctx,
        )
    elif num_ctx > total_tokens * 4:
        logger.debug(
            "num_ctx=%d is larger than sampled prompt (~%d tok); "
            "oversized context can slow local inference",
            num_ctx,
            total_tokens,
        )


def log_ollama_parallel_hint(settings: Settings, provider: LLMProvider) -> None:
    if provider.name != "local" or settings.concurrency <= 1:
        return
    logger.info(
        "Parallel local inference: start Ollama with "
        "OLLAMA_NUM_PARALLEL=%d and OLLAMA_KEEP_ALIVE=30m",
        settings.concurrency,
    )


def build_performance_summary(
    *,
    elapsed_seconds: float,
    field_count: int,
    results: list[dict[str, Any]],
    concurrency: int,
    settings: Settings,
    two_pass_reruns: int = 0,
) -> dict[str, Any]:
    skipped = 0
    cache_hits = 0
    llm_calls = 0
    llm_failures = 0
    for row in results:
        prov = row.get("provenance", {})
        if prov.get("skipped_llm"):
            skipped += 1
            continue
        elif prov.get("cache_hit") and not prov.get("repair_call"):
            cache_hits += 1
        else:
            llm_calls += 1
            if prov.get("llm_error"):
                llm_failures += 1

    return {
        "elapsed_seconds": round(elapsed_seconds, 2),
        "field_count": field_count,
        "skipped_llm": skipped,
        "llm_calls": llm_calls,
        "cache_hits": cache_hits,
        "llm_failures": llm_failures,
        "two_pass_reruns": two_pass_reruns,
        "concurrency": concurrency,
        "disable_thinking": settings.disable_thinking,
        "two_pass_enabled": settings.two_pass,
        "num_ctx": settings.num_ctx,
    }
