from __future__ import annotations

import json
import re
from typing import Any

from ovg_crf_mapper.models import SourceField

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{3,4}")
NHS_RE = re.compile(r"\b\d{3}\s?\d{3}\s?\d{4}\b")


class PIIGuardError(Exception):
    """Outgoing text failed the PII guard before an external API call."""


def scan_text_for_pii(text: str) -> list[str]:
    """Return human-readable reasons if PII-like patterns are detected."""
    reasons: list[str] = []
    if EMAIL_RE.search(text):
        reasons.append("email pattern")
    if NHS_RE.search(text):
        reasons.append("NHS-number pattern")
    if PHONE_RE.search(text) and len(re.sub(r"\D", "", text)) >= 10:
        reasons.append("phone pattern")
    return reasons


def assert_safe_for_external_api(
    field: SourceField,
    payload: dict[str, Any],
    *,
    enabled: bool = True,
) -> None:
    """Refuse external LLM calls when outgoing dictionary text looks like real PII.

    REDCap's Identifier? flag is preserved on ``SourceField.identifier`` for
    curation context but does not block mapping: we send field definitions
    (labels, variables, choices), not patient values.
    """
    if not enabled:
        return
    blob = json.dumps(payload, ensure_ascii=False)
    reasons = scan_text_for_pii(blob)
    if reasons:
        raise PIIGuardError(
            f"PII guard refused outgoing text for {field.variable!r}: "
            + ", ".join(reasons)
        )
