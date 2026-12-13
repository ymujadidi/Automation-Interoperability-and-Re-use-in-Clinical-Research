"""Supplementary Chapter 5 LLM semantic-assessment experiment.

Isolated from production: this package imports ``ovg_crf_mapper`` and nothing in
``ovg_crf_mapper`` imports it. It does not overwrite, replace, or relabel Stage D.

Live hosted or local inference is disabled until an explicit freeze and authorisation
file are supplied. Offline tests use synthetic fixtures and the mock provider.
"""

from __future__ import annotations

EXPERIMENT_NAME = "ch5_llm_semantics"
PACKAGE_VERSION = "0.1.1"
NEW_CHALLENGE_ID = "ch5_llm_semantics_new_challenge_v1"
LEGACY_DEVELOPMENT_ID = "ch5_llm_semantics_legacy_development_v1"
LEGACY_REVIEWED_REANALYSIS_ID = "ch5_llm_retrospective_reviewed_v1"

__all__ = [
    "EXPERIMENT_NAME",
    "LEGACY_DEVELOPMENT_ID",
    "LEGACY_REVIEWED_REANALYSIS_ID",
    "NEW_CHALLENGE_ID",
    "PACKAGE_VERSION",
]
