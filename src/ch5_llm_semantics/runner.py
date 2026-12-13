"""Resumable runner. Inference never reads human references, strata, or other arms."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ch5_llm_semantics.config import ExperimentConfig, ProviderKind
from ch5_llm_semantics.errors import AuthorisationError, BudgetError
from ch5_llm_semantics.freeze import Approval, require_live_authorisation
from ch5_llm_semantics.ledger import RunLedger
from ch5_llm_semantics.predicates import apply_predicates
from ch5_llm_semantics.providers import SemanticProvider
from ch5_llm_semantics.schedule import ScheduledUnit
from ch5_llm_semantics.schemas import (
    AssessmentRequest,
    ExecutionStatus,
    InferenceBundle,
    TransportStatus,
)
from ovg_crf_mapper.provenance.hashing import hash_text

__all__ = ["MAX_TRANSIENT_RETRIES", "execute_schedule"]

MAX_TRANSIENT_RETRIES = 2
_TRANSIENT = {
    TransportStatus.RATE_LIMIT,
    TransportStatus.SERVER_ERROR,
    TransportStatus.TIMEOUT,
}


def execute_schedule(
    *,
    config: ExperimentConfig,
    run_id: str,
    units: Sequence[ScheduledUnit],
    requests: Mapping[str, AssessmentRequest],
    bundles: Mapping[str, InferenceBundle],
    ledger: RunLedger,
    provider: SemanticProvider,
    execute: bool,
    approval: Approval | None,
    model: Any | None,
    live: bool,
) -> dict[str, int]:
    """Run or resume scheduled units. Never retries semantic uncertainty."""
    if live:
        if approval is None:
            raise AuthorisationError("live execution requires an authorisation file")
        require_live_authorisation(
            config=config,
            approval=approval,
            execute=execute,
            provider=provider.kind.value,
        )
    elif provider.kind is not ProviderKind.MOCK:
        raise AuthorisationError("non-mock providers require live authorisation")

    hosted_used = 0
    limit = config.budget.hosted_request_limit
    for unit in units:
        if ledger.completed(unit):
            continue
        if live and provider.kind is ProviderKind.OPENAI:
            remaining_attempts = 1 + MAX_TRANSIENT_RETRIES
            if limit is not None and hosted_used + remaining_attempts > limit:
                raise BudgetError("stopping before the approved hosted request limit could be exceeded")
        request = requests[unit.unit_id]
        attempt = 0
        while True:
            attempt += 1
            result = provider.assess(request)
            transient = result.transport_status in _TRANSIENT
            retryable = transient and attempt <= 1 + MAX_TRANSIENT_RETRIES
            if retryable:
                ledger.record_attempt(
                    unit,
                    status="retry_scheduled",
                    attempt=attempt,
                    response_hash=result.response_hash,
                    usage=result.usage,
                    error=result.error,
                    started_at=result.started_at,
                    ended_at=result.ended_at,
                    payload=_payload(run_id, unit, request, result, None),
                )
                continue
            predicate = None
            status = "failed_terminal"
            if result.parsed is not None and result.transport_status is TransportStatus.OK:
                bundle = bundles[unit.pair_id]
                predicate = apply_predicates(
                    result.parsed,
                    model=model,
                    occurrence_id=unit.pair_id,
                    target_standard_id=str(bundle.candidate.get("standard_id") or "unknown"),
                    d4q_trigger_state=config.d4q_trigger_state,
                    visible_fact_ids=request.visible_fact_ids,
                )
                status = (
                    "completed"
                    if predicate.status
                    in {ExecutionStatus.VALID, ExecutionStatus.PREDICATE_UNAVAILABLE}
                    or predicate.status is ExecutionStatus.VALID
                    else "completed_invalid"
                )
                if predicate.status is ExecutionStatus.VALID:
                    status = "completed"
                else:
                    status = "completed_invalid"
            ledger.record_attempt(
                unit,
                status=status,
                attempt=attempt,
                response_hash=result.response_hash,
                usage=result.usage,
                error=result.error or (predicate.error if predicate else None),
                started_at=result.started_at,
                ended_at=result.ended_at,
                payload=_payload(run_id, unit, request, result, predicate),
            )
            if live and provider.kind is ProviderKind.OPENAI:
                hosted_used += attempt
            break
    return ledger.counts(run_id)


def _payload(
    run_id: str,
    unit: ScheduledUnit,
    request: AssessmentRequest,
    result: Any,
    predicate: Any,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "unit_id": unit.unit_id,
        "pair_id": unit.pair_id,
        "condition": unit.condition,
        "model_revision": unit.model_revision,
        "repetition": unit.repetition,
        "input_hash": unit.input_hash,
        "request_hash": request.request_hash,
        "transport_status": result.transport_status.value,
        "response_hash": result.response_hash,
        "parsed": result.parsed.model_dump(mode="json") if result.parsed else None,
        "predicate": predicate.as_dict() if predicate else None,
        "usage": result.usage,
        "raw_text_hash": hash_text(result.raw_text) if result.raw_text else None,
    }


def write_run_only_bundle(path: Path, bundles: Sequence[InferenceBundle]) -> None:
    """A mountable inference directory with no annotation files."""
    path.mkdir(parents=True, exist_ok=True)
    payload = [bundle.model_dump(mode="json") for bundle in bundles]
    (path / "inference_bundles.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
