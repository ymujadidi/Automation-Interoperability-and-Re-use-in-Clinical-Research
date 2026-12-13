from __future__ import annotations

import html
import re

_HTML_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")


def strip_html(text: str) -> str:
    """Reduce REDCap rich-text labels to plain text for retrieval, prompts, and reports."""
    if not text:
        return ""
    unescaped = html.unescape(text)
    plain = _HTML_TAG.sub(" ", unescaped)
    return _WHITESPACE.sub(" ", plain).strip()
