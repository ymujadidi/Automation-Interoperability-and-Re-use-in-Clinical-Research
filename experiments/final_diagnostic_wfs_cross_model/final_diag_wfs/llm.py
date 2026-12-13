"""Local Ollama calls for the frozen diagnostic. One case per request."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from typing import Any

from final_diag_wfs import KEEP_ALIVE, NUM_CTX, NUM_PREDICT, REQUIRED_DIGEST, REQUIRED_MODEL, TEMPERATURE


def http_get(url: str, timeout: float = 30) -> dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def http_post(url: str, body: dict[str, Any], timeout: float = 300) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_for_api() -> None:
    for _ in range(40):
        try:
            http_get("http://127.0.0.1:11434/api/tags", timeout=2)
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError("Ollama API at 127.0.0.1:11434 is not responsive")


def record_digest() -> dict[str, Any]:
    payload = http_get("http://127.0.0.1:11434/api/tags")
    matches = [
        item
        for item in (payload.get("models") or [])
        if str(item.get("name") or item.get("model") or "") == REQUIRED_MODEL
    ]
    if not matches:
        raise RuntimeError(f"{REQUIRED_MODEL} is not installed; no substitution")
    digest = str(matches[0].get("digest") or "")
    if digest != REQUIRED_DIGEST:
        raise RuntimeError(
            f"loaded digest {digest!r} differs from required {REQUIRED_DIGEST}; hard fail"
        )
    return {
        "name": matches[0].get("name"),
        "digest": digest,
        "size": matches[0].get("size"),
        "details": matches[0].get("details") or {},
        "recorded_at": datetime.now(UTC).isoformat(),
    }


def load_model_and_check_gpu() -> dict[str, Any]:
    http_post(
        "http://127.0.0.1:11434/api/generate",
        {
            "model": REQUIRED_MODEL,
            "prompt": "ok",
            "stream": False,
            "think": False,
            "keep_alive": KEEP_ALIVE,
            "options": {
                "num_ctx": NUM_CTX,
                "num_predict": 4,
                "temperature": 0,
                "num_gpu": 99,
            },
        },
        timeout=180,
    )
    ps = http_get("http://127.0.0.1:11434/api/ps")
    models = ps.get("models") or []
    loaded = next((item for item in models if item.get("name") == REQUIRED_MODEL), None)
    if loaded is None:
        raise RuntimeError("qwen3.5:4b did not appear in ollama ps after load")
    size = float(loaded.get("size") or 0)
    vram = float(loaded.get("size_vram") or 0)
    offload = 0.0 if size <= 0 else max(0.0, 1.0 - (vram / size))
    report = {
        "name": loaded.get("name"),
        "size": size,
        "size_vram": vram,
        "context_length": loaded.get("context_length"),
        "cpu_offload_fraction": round(offload, 3),
        "fully_on_gpu": offload < 0.15,
        "processor": loaded.get("processor"),
        "details": loaded.get("details") or {},
    }
    if offload >= 0.15:
        raise RuntimeError("CPU offload detected before inference: " + json.dumps(report))
    return report


def chat(messages: list[dict[str, str]], schema: dict[str, Any]) -> dict[str, Any]:
    body = {
        "model": REQUIRED_MODEL,
        "messages": messages,
        "stream": False,
        "think": False,
        "keep_alive": KEEP_ALIVE,
        "format": schema,
        "options": {
            "temperature": TEMPERATURE,
            "num_ctx": NUM_CTX,
            "num_predict": NUM_PREDICT,
            "top_k": 1,
            "top_p": 1.0,
            "num_gpu": 99,
        },
    }
    started = time.perf_counter()
    try:
        shown = http_post("http://127.0.0.1:11434/api/chat", body, timeout=300)
        error = None
    except urllib.error.URLError as exc:
        shown = {}
        error = str(exc)
    elapsed = time.perf_counter() - started
    message = shown.get("message") if isinstance(shown, dict) else None
    raw = str((message or {}).get("content") or "")
    done_reason = shown.get("done_reason") if isinstance(shown, dict) else None
    truncated = done_reason == "length"
    parsed = None
    schema_valid = False
    if raw and error is None and not truncated:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                schema_valid = _schema_keys_valid(parsed, schema)
        except json.JSONDecodeError as exc:
            error = f"malformed JSON: {exc}"
    elif truncated:
        error = error or "output truncated (done_reason=length)"
    elif raw == "" and error is None:
        error = "incomplete JSON: empty response"
    return {
        "elapsed_s": round(elapsed, 3),
        "raw": raw,
        "parsed": parsed,
        "schema_valid": schema_valid,
        "truncated": truncated,
        "done_reason": done_reason,
        "eval_count": shown.get("eval_count") if isinstance(shown, dict) else None,
        "prompt_eval_count": shown.get("prompt_eval_count") if isinstance(shown, dict) else None,
        "prompt_eval_count_truncated": (
            shown.get("prompt_eval_count") == NUM_CTX if isinstance(shown, dict) else False
        ),
        "error": error,
    }


def _schema_keys_valid(parsed: dict[str, Any], schema: dict[str, Any]) -> bool:
    required = list(schema.get("required") or [])
    if any(key not in parsed for key in required):
        return False
    if schema.get("additionalProperties") is False:
        allowed = set((schema.get("properties") or {}).keys())
        if any(key not in allowed for key in parsed):
            return False
    for key, spec in (schema.get("properties") or {}).items():
        if key not in parsed:
            continue
        value = parsed[key]
        if spec.get("type") == "string" and not isinstance(value, str):
            return False
        allowed = spec.get("enum")
        if allowed is not None and value not in allowed:
            return False
    return True


def retryable(call: dict[str, Any]) -> bool:
    if call.get("truncated"):
        return True
    error = str(call.get("error") or "")
    if not error:
        return False
    if call.get("parsed") and call.get("schema_valid"):
        return False
    return True


def one_retry(call: dict[str, Any], retry_fn: Any) -> dict[str, Any]:
    if not retryable(call):
        call["retry_status"] = "not_retried"
        return call
    time.sleep(1)
    retried = retry_fn()
    retried["retry_status"] = "retried_once"
    retried["first_error"] = call.get("error")
    retried["first_truncated"] = call.get("truncated")
    return retried
