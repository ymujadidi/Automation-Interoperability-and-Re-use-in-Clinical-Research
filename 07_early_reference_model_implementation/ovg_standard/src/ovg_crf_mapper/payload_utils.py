from __future__ import annotations

import copy
from typing import Any


def enforce_schema_link_status(payload: dict[str, Any]) -> dict[str, Any]:
    """Payload link_status must stay 'suggested' per JSON Schema; DB row holds needs_review."""
    if payload.get("link_status") == "suggested":
        return payload
    out = copy.deepcopy(payload)
    out["link_status"] = "suggested"
    return out
