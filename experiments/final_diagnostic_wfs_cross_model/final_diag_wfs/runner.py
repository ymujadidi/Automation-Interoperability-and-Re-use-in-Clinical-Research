"""Run the 144 frozen Qwen calls, then mechanical validation and Qwen scoring."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from final_diag_wfs import (
    ARMS,
    CLASSIFICATION_IDS,
    N_TOTAL_CALLS,
    NUM_CTX,
    NUM_PREDICT,
    PROMPT_VERSION,
    PROVIDER,
    REQUIRED_DIGEST,
    REQUIRED_MODEL,
    RUN_ID,
    SEMANTIC_IDS,
    TEMPERATURE,
)
from final_diag_wfs.assemble import (
    classification_system,
    classification_user,
    input_hash,
    load_inference_assets,
    messages,
    prompt_hash,
    semantic_system,
    semantic_user,
)
from final_diag_wfs.gold_guard import assert_no_gold
from final_diag_wfs.hashes import sha256_text, verify_frozen_hashes
from final_diag_wfs.llm import (
    chat,
    load_model_and_check_gpu,
    one_retry,
    record_digest,
    wait_for_api,
)
from final_diag_wfs.paths import (
    ANALYSIS_DIR,
    EXECUTION_MANIFEST,
    EXPERIMENT_DIR,
    QWEN_RAW,
    RUNS_DIR,
)
from final_diag_wfs.score import load_gold, score_qwen, write_tables
from final_diag_wfs.validate import (
    classification_vocab_valid,
    direction_rule_valid,
    mechanical_validation,
    semantic_vocab_valid,
    vocab_sets,
)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _append(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _jobs(assets: dict[str, Any]) -> list[dict[str, Any]]:
    clf_sys = classification_system(assets)
    sem_sys = semantic_system(assets)
    jobs = []
    for case_id in CLASSIFICATION_IDS:
        row = assets["classification_rows"][case_id]
        for arm in ARMS:
            user = classification_user(row, arm)
            jobs.append(
                {
                    "task": "classification",
                    "case_id": case_id,
                    "arm": arm,
                    "system": clf_sys,
                    "user": user,
                    "schema": assets["classification_schema"],
                    "payload": row[arm],
                    "prompt_hash": prompt_hash(clf_sys, user),
                    "input_hash": input_hash(row[arm]),
                    "call_id": f"classification:{case_id}:{arm}",
                }
            )
    for pair_id in SEMANTIC_IDS:
        row = assets["semantic_rows"][pair_id]
        for arm in ARMS:
            user = semantic_user(row, arm)
            jobs.append(
                {
                    "task": "semantic",
                    "case_id": pair_id,
                    "arm": arm,
                    "system": sem_sys,
                    "user": user,
                    "schema": assets["semantic_schema"],
                    "payload": row[arm],
                    "prompt_hash": prompt_hash(sem_sys, user),
                    "input_hash": input_hash(row[arm]),
                    "call_id": f"semantic:{pair_id}:{arm}",
                }
            )
    for job in jobs:
        assert_no_gold(job["system"], where=job["call_id"] + " system")
        assert_no_gold(job["user"], where=job["call_id"] + " user")
        assert_no_gold(messages(job["system"], job["user"]), where=job["call_id"])
    if len(jobs) != N_TOTAL_CALLS:
        raise RuntimeError(f"expected {N_TOTAL_CALLS} jobs, got {len(jobs)}")
    return jobs


def _record(
    job: dict[str, Any],
    call: dict[str, Any],
    *,
    digest: str,
    allowed: dict[str, set[str]],
    prompt_version_hash: str,
) -> dict[str, Any]:
    parsed = call.get("parsed") if isinstance(call.get("parsed"), dict) else None
    if job["task"] == "classification":
        vocab_ok = classification_vocab_valid(parsed, allowed)
    else:
        vocab_ok = semantic_vocab_valid(parsed, allowed) and direction_rule_valid(parsed)
    return {
        "run_id": RUN_ID,
        "provider": PROVIDER,
        "exact_model": REQUIRED_MODEL,
        "digest": digest,
        "task": job["task"],
        "case_id": job["case_id"],
        "arm": job["arm"],
        "call_id": job["call_id"],
        "timestamp": datetime.now(UTC).isoformat(),
        "prompt_version": PROMPT_VERSION,
        "prompt_version_hash": prompt_version_hash,
        "prompt_hash": job["prompt_hash"],
        "input_hash": job["input_hash"],
        "raw_response": call.get("raw") or "",
        "parsed_response": parsed,
        "schema_valid": bool(call.get("schema_valid")),
        "vocab_valid": bool(vocab_ok),
        "direction_rule_valid": (
            direction_rule_valid(parsed) if job["task"] == "semantic" else None
        ),
        "truncation_status": bool(call.get("truncated")),
        "elapsed_seconds": call.get("elapsed_s"),
        "retry_status": call.get("retry_status") or "not_retried",
        "done_reason": call.get("done_reason"),
        "eval_count": call.get("eval_count"),
        "prompt_eval_count": call.get("prompt_eval_count"),
        "error": call.get("error"),
        "first_error": call.get("first_error"),
        "num_ctx": NUM_CTX,
        "num_predict": NUM_PREDICT,
        "temperature": TEMPERATURE,
        "thinking": False,
    }


def run() -> dict[str, Any]:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    hashes = verify_frozen_hashes()
    wait_for_api()
    digest = record_digest()
    gpu = load_model_and_check_gpu()
    assets = load_inference_assets()
    allowed = vocab_sets(assets["vocab"])
    clf_sys = classification_system(assets)
    sem_sys = semantic_system(assets)
    prompt_version_hash = sha256_text(clf_sys + "\n===\n" + sem_sys)
    jobs = _jobs(assets)
    existing = _read_jsonl(QWEN_RAW)
    done = {row.get("call_id") for row in existing}
    if len(existing) >= N_TOTAL_CALLS and all(job["call_id"] in done for job in jobs):
        rows = existing
    else:
        if QWEN_RAW.is_file() and len(existing) == 0:
            pass
        for job in jobs:
            if job["call_id"] in done:
                continue
            packed = messages(job["system"], job["user"])

            def _call(packed=packed, schema=job["schema"]) -> dict[str, Any]:
                return chat(packed, schema)

            result = one_retry(_call(), _call)
            record = _record(
                job,
                result,
                digest=digest["digest"],
                allowed=allowed,
                prompt_version_hash=prompt_version_hash,
            )
            _append(QWEN_RAW, record)
            print(
                f"{record['call_id']} {record['elapsed_seconds']}s "
                f"schema={record['schema_valid']} vocab={record['vocab_valid']} "
                f"trunc={record['truncation_status']} retry={record['retry_status']}",
                flush=True,
            )
        rows = _read_jsonl(QWEN_RAW)
    validation = mechanical_validation(rows)
    validation_path = RUNS_DIR / "qwen_mechanical_validation.json"
    validation_path.write_text(json.dumps(validation, indent=2) + "\n", encoding="utf-8")
    if not validation["complete"]:
        raise RuntimeError("mechanical validation failed: " + json.dumps(validation, indent=2))
    gold = load_gold()
    scored = score_qwen(rows, gold)
    write_tables(scored)
    elapsed = sum(float(row.get("elapsed_seconds") or 0) for row in rows)
    manifest = {
        "run_id": RUN_ID,
        "experiment_dir": str(EXPERIMENT_DIR),
        "status": "qwen_inference_complete",
        "provider": PROVIDER,
        "model": REQUIRED_MODEL,
        "digest": digest,
        "required_digest": REQUIRED_DIGEST,
        "gpu": gpu,
        "temperature": TEMPERATURE,
        "thinking": False,
        "num_ctx": NUM_CTX,
        "num_predict": NUM_PREDICT,
        "flash_attention": "requested_via_OLLAMA_FLASH_ATTENTION_if_server_enabled",
        "kv_cache": "q8_if_already_supported_by_server",
        "frozen_hashes": hashes,
        "n_calls": len(rows),
        "mechanical_validation": validation,
        "elapsed_seconds_sum": round(elapsed, 3),
        "qwen_raw_outputs": str(QWEN_RAW),
        "prompt_version": PROMPT_VERSION,
        "prompt_version_hash": prompt_version_hash,
        "completed_at": datetime.now(UTC).isoformat(),
    }
    EXECUTION_MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    manifest = run()
    validation = manifest["mechanical_validation"]
    print("QWEN_COMPLETE", manifest["n_calls"])
    print("SCHEMA_VALID", validation["schema_valid_n"], "/", validation["n_rows"])
    print("VOCAB_VALID", validation["vocab_valid_n"], "/", validation["n_rows"])
    print("TRUNCATED", validation["truncated_n"])
    print("ELAPSED_S", manifest["elapsed_seconds_sum"])
    print("OUTPUT", manifest["qwen_raw_outputs"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
