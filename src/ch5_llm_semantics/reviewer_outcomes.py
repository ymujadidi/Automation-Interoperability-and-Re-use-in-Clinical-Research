"""Derive correspondence from each existing reviewer stream separately.

Never mixes dimension states across reviewers. Never invents gold labels or adjudication.
D7 is retained for provenance and excluded from derivation.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ch5_llm_semantics.errors import InstrumentOutputError
from ch5_llm_semantics.predicates import apply_predicates
from ch5_llm_semantics.schemas import (
    AssessmentResponse,
    D4qWrapper,
    DimensionOutput,
    ExecutionStatus,
    ReferenceRecord,
    ReferenceStatus,
    ReviewerStream,
)
from ovg_crf_mapper.contracts.validation import InvalidVocabularyValueError
from ovg_crf_mapper.provenance.hashing import hash_file
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "NON_ASSIGNMENT_BASES",
    "derive_joint_outcomes",
    "derive_reviewer_record",
    "derive_reviewer_streams",
    "is_governed_assignment",
    "write_reviewer_outcomes",
]

NON_ASSIGNMENT_BASES = frozenset(
    {"vocabulary_gap", "insufficient_evidence", "ambiguous_between"}
)
_DIMENSIONS = ("D1", "D2", "D3", "D4", "D4q", "D5", "D6")


def is_governed_assignment(value: str | None, decision_basis: str | None) -> bool:
    """Literal unknown and non-assignment bases are not governed class labels."""
    if value is None or not str(value).strip():
        return False
    if str(value).strip().casefold() == "unknown":
        return False
    basis = (decision_basis or "").strip().casefold()
    return basis not in NON_ASSIGNMENT_BASES


def _dimension_state(record: Mapping[str, Any], name: str) -> str | None:
    block = record.get("dimensions") or {}
    if isinstance(block, Mapping) and name in block:
        cell = block[name]
        if isinstance(cell, Mapping):
            raw = cell.get("state")
            return None if raw is None else str(raw)
        return None if cell is None else str(cell)
    alias = f"{name}_State" if name != "D4q" else "D4q_State"
    if record.get(alias) is not None:
        return str(record[alias])
    if record.get(name) is not None and name in _DIMENSIONS:
        value = record[name]
        if isinstance(value, Mapping):
            raw = value.get("state")
            return None if raw is None else str(raw)
        return str(value)
    return None


def _target_id(record: Mapping[str, Any]) -> str:
    for key in ("target_standard_id", "reference_item_id", "Reference_Item_ID"):
        value = record.get(key)
        if value:
            return str(value)
    raise ValueError("reviewer pair record is missing target_standard_id / reference_item_id")


def _analysis_id(record: Mapping[str, Any]) -> str:
    for key in ("analysis_id", "pair_id", "Pair_Case_ID"):
        value = record.get(key)
        if value:
            return str(value)
    raise ValueError("reviewer pair record is missing analysis_id")


def _stream(record: Mapping[str, Any]) -> ReviewerStream:
    raw = record.get("reviewer_stream") or record.get("reviewer")
    if raw in {ReviewerStream.A.value, ReviewerStream.B.value}:
        return ReviewerStream(raw)
    raise ValueError("reviewer_stream must be A or B; streams must not be mixed or invented")


def reviewer_states_to_response(record: Mapping[str, Any]) -> tuple[AssessmentResponse, str | None, bool]:
    """Build a deriver-ready response. Non-invoked D4q has a null wrapper state."""
    d4 = _dimension_state(record, "D4") or "unknown"
    raw_d4q = _dimension_state(record, "D4q")
    invoked = record.get("d4q_invoked")
    if invoked is None:
        invoked = d4 == "incompatible"
    invoked = bool(invoked)
    items: list[DimensionOutput] = []
    for name in _DIMENSIONS:
        if name == "D4q":
            items.append(
                DimensionOutput(
                    dimension="D4q",
                    invocation=D4qWrapper.INVOKED if invoked else D4qWrapper.NOT_INVOKED,
                    state=raw_d4q if invoked else None,
                )
            )
            continue
        items.append(DimensionOutput(dimension=name, state=_dimension_state(record, name) or "unknown"))
    return AssessmentResponse(dimensions=tuple(items)), raw_d4q, invoked


def derive_reviewer_record(
    record: Mapping[str, Any],
    *,
    model: LoadedReferenceModel,
    d4q_trigger_state: str,
    freeze_hash: str,
    evidence_scope: str = "full",
) -> ReferenceRecord:
    if record.get("new_ai_semantic_label"):
        raise ValueError("AI-created labels cannot enter the human reference")
    if record.get("new_human_adjudication"):
        raise ValueError(
            "A new adjudication assertion requires a documented pre-inference amendment"
        )
    if record.get("derived_outcome") not in {None, ""}:
        raise ValueError(
            "prepared reviewer records must leave derived_outcome null for the repository deriver"
        )
    analysis_id = _analysis_id(record)
    stream = _stream(record)
    target = _target_id(record)
    response, raw_d4q, invoked = reviewer_states_to_response(record)
    try:
        outcome = apply_predicates(
            response,
            model=model,
            occurrence_id=analysis_id,
            target_standard_id=target,
            d4q_trigger_state=d4q_trigger_state,
            visible_fact_ids=(),
        )
    except (InvalidVocabularyValueError, ValueError, InstrumentOutputError) as error:
        from ch5_llm_semantics.predicates import PredicateOutcome

        outcome = PredicateOutcome(
            status=ExecutionStatus.PREDICATE_FAILURE,
            error=str(error),
        )
    relation = None
    decision = "abstain"
    status = ReferenceStatus.OK
    if outcome.status is not ExecutionStatus.VALID or outcome.derivation is None:
        status = ReferenceStatus.MISSING_DERIVATION
    else:
        relation = outcome.derivation.correspondence.relation
        decision = outcome.derivation.correspondence.decision_outcome.value
    dimensions = {name: _dimension_state(record, name) for name in ("D1", "D2", "D3", "D4", "D5", "D6")}
    return ReferenceRecord(
        pair_id=analysis_id,
        analysis_id=analysis_id,
        evidence_scope=evidence_scope,
        dimensions=dimensions,
        d4q_invocation=D4qWrapper.INVOKED.value if invoked else D4qWrapper.NOT_INVOKED.value,
        d4q_state=raw_d4q if invoked else None,
        raw_d4q_state=raw_d4q,
        derived_outcome=relation,
        decision_outcome=decision,
        reviewer_stream=stream,
        reference_status=status,
        d7_state=_dimension_state(record, "D7"),
        target_standard_id=target,
        freeze_hash=freeze_hash,
        reviewer_provenance={
            "reviewer_stream": stream.value,
            "deriver_status": outcome.status.value,
            "deriver_error": outcome.error,
            "predicate": outcome.as_dict(),
        },
    )


def derive_reviewer_streams(
    records: Sequence[Mapping[str, Any]],
    *,
    model: LoadedReferenceModel,
    d4q_trigger_state: str = "incompatible",
    freeze_hash: str,
    selected_ids: Sequence[str] | None = None,
) -> dict[str, list[ReferenceRecord]]:
    selected = set(selected_ids) if selected_ids is not None else None
    by_stream: dict[str, list[ReferenceRecord]] = {"A": [], "B": []}
    seen: dict[tuple[str, str], ReferenceRecord] = {}
    for record in records:
        analysis_id = _analysis_id(record)
        if selected is not None and analysis_id not in selected:
            continue
        derived = derive_reviewer_record(
            record,
            model=model,
            d4q_trigger_state=d4q_trigger_state,
            freeze_hash=freeze_hash,
        )
        key = (analysis_id, derived.reviewer_stream.value if derived.reviewer_stream else "")
        if key in seen:
            raise ValueError(f"duplicate reviewer record for {key}")
        seen[key] = derived
        by_stream[key[1]].append(derived)
    if selected is not None:
        for analysis_id in selected:
            if (analysis_id, "A") not in seen or (analysis_id, "B") not in seen:
                raise ValueError(f"both reviewer streams are required for {analysis_id}")
    return by_stream


def derive_joint_outcomes(
    stream_a: Sequence[ReferenceRecord],
    stream_b: Sequence[ReferenceRecord],
) -> tuple[list[ReferenceRecord], list[dict[str, Any]]]:
    """Joint reference exists only where independently derived outcomes agree."""
    by_a = {item.pair_id: item for item in stream_a}
    by_b = {item.pair_id: item for item in stream_b}
    joint: list[ReferenceRecord] = []
    disagreements: list[dict[str, Any]] = []
    for pair_id in sorted(set(by_a) | set(by_b)):
        left = by_a.get(pair_id)
        right = by_b.get(pair_id)
        if left is None or right is None:
            disagreements.append(
                {
                    "pair_id": pair_id,
                    "reference_status": ReferenceStatus.MISSING_DERIVATION.value,
                    "reason": "one reviewer stream is missing",
                }
            )
            continue
        if (
            left.derived_outcome == right.derived_outcome
            and left.derived_outcome is not None
            and left.reference_status is ReferenceStatus.OK
            and right.reference_status is ReferenceStatus.OK
        ):
            joint.append(
                left.model_copy(
                    update={
                        "reviewer_stream": ReviewerStream.JOINT,
                        "reference_status": ReferenceStatus.OK,
                        "reviewer_provenance": {
                            "membership": "independent_outcome_agreement",
                            "reviewer_a_outcome": left.derived_outcome,
                            "reviewer_b_outcome": right.derived_outcome,
                        },
                    }
                )
            )
            continue
        disagreements.append(
            {
                "pair_id": pair_id,
                "reference_status": ReferenceStatus.REFERENCE_DISAGREEMENT.value,
                "reviewer_a_outcome": left.derived_outcome,
                "reviewer_b_outcome": right.derived_outcome,
                "reviewer_a_decision": left.decision_outcome,
                "reviewer_b_decision": right.decision_outcome,
                "note": "disagreement is a reference-status condition, not semantic unknown or abstain",
            }
        )
    return joint, disagreements


def write_reviewer_outcomes(
    out_dir: Path,
    *,
    streams: Mapping[str, Sequence[ReferenceRecord]],
    joint: Sequence[ReferenceRecord],
    disagreements: Sequence[Mapping[str, Any]],
    selected_n: int,
    prepared_n: int,
) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "A": out_dir / "reviewer_A_outcomes.jsonl",
        "B": out_dir / "reviewer_B_outcomes.jsonl",
        "joint": out_dir / "reviewer_joint_outcomes.jsonl",
        "disagreements": out_dir / "reviewer_disagreements.jsonl",
        "manifest": out_dir / "derivation_manifest.json",
    }
    for stream in ("A", "B"):
        _write_jsonl(paths[stream], streams[stream])
    _write_jsonl(paths["joint"], joint)
    with paths["disagreements"].open("w", encoding="utf-8") as handle:
        for row in disagreements:
            handle.write(json.dumps(dict(row), sort_keys=True) + "\n")
    paths["manifest"].write_text(
        json.dumps(
            {
                "selected_n": selected_n,
                "prepared_n": prepared_n,
                "reviewer_a": len(streams.get("A", ())),
                "reviewer_b": len(streams.get("B", ())),
                "joint_outcome_agreement_n": len(joint),
                "reference_disagreement_n": len(disagreements),
                "note": "A and B remain separate primary references. Joint is secondary.",
                "a_sha256": hash_file(paths["A"]),
                "b_sha256": hash_file(paths["B"]),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return paths


def _write_jsonl(path: Path, records: Sequence[ReferenceRecord]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(record.model_dump_json() + "\n")
