"""Provenance for a normalisation run.

Records which versions produced a normalised result, so a stored occurrence can be traced to
the exact normaliser, parser and policy that shaped it.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.expressions.parser_base import PARSER_VERSION
from ovg_crf_mapper.expressions.semantics import APPLICABILITY_POLICY_VERSION

__all__ = ["NormalisationProvenance"]


class NormalisationProvenance(BaseModel):
    """Versions in force for one normalisation run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    normaliser_version: str
    parser_version: str = PARSER_VERSION
    applicability_policy_version: str = APPLICABILITY_POLICY_VERSION
    reference_model_version: str | None = None
    reference_model_checksum: str | None = None
    specification_confirmed: bool = Field(
        default=False,
        description=(
            "Whether an accepted scientific specification governs the semantic readings in "
            "this run. False while Chapter 3 is unavailable."
        ),
    )
