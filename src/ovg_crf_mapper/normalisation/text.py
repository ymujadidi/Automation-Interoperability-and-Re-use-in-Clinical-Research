"""Text normalisation.

Re-exports the shared implementation used by the Stage 3 adapters, so there is one
definition of "normalised text" in the codebase rather than two that could drift.

Normalisation removes markup, decodes entities, and collapses whitespace. It does not touch
punctuation, units, or case: those carry medical meaning, and stripping them would change
what the source says.
"""

from __future__ import annotations

from ovg_crf_mapper.adapters.redcap.choices import normalise_text, strip_html

__all__ = ["normalise_text", "strip_html"]
