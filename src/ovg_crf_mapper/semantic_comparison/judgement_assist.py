"""Building the right question for a dimension, and refusing to ask an improper one.

This module decides **whether** assistance may be asked and **what** it would be asked. It
does not decide when: that is one call site in
:func:`~comparators.compare_dimension`, downstream of the deterministic answer and unreachable
when the rules decided. Splitting the two keeps the no-override guarantee in one place and
keeps this module free of the comparison context, which is what would otherwise make the
import circular.

Every branch returning ``None`` here is a case where asking would mean asking a model to
*supply* evidence rather than to *interpret* it. That distinction is the stage's central
constraint, so each refusal states which side of it the case falls on.
"""

from __future__ import annotations

from ovg_crf_mapper.contracts.enums import ApplicabilityEvidenceStatus, DimensionId
from ovg_crf_mapper.reference_model.models import StandardItem
from ovg_crf_mapper.semantic_comparison.d1_evidence import ConceptSourceView, build_concept_evidence
from ovg_crf_mapper.semantic_comparison.d3_observation import ObservationSourceView
from ovg_crf_mapper.semantic_comparison.d5_temporal import TemporalSourceView
from ovg_crf_mapper.semantic_comparison.judgement import ASSISTED_DIMENSIONS, JudgementRequest
from ovg_crf_mapper.semantic_comparison.judgement_prompts import (
    build_d1_request,
    build_d3_request,
    build_d5_request,
    build_d6_request,
    d5_assistance_eligible,
    d6_assistance_eligible,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion, DimensionStatePolicy

__all__ = ["build_request_for", "conclusion_for_assisted_state"]


def build_request_for(
    dimension: DimensionId,
    *,
    item: StandardItem,
    permitted: frozenset[str],
    scientific_policy_hash: str,
    occurrence_id: str,
    concept_view: ConceptSourceView | None = None,
    observation_view: ObservationSourceView | None = None,
    temporal_view: TemporalSourceView | None = None,
    applicability_expression: str | None = None,
    applicability_evidence_status: ApplicabilityEvidenceStatus = (
        ApplicabilityEvidenceStatus.NOT_AVAILABLE
    ),
) -> tuple[JudgementRequest | None, str]:
    """The request for this dimension, or None with the reason it may not be asked."""
    if dimension not in ASSISTED_DIMENSIONS:
        return None, f"{dimension.value} is not a dimension model assistance may be asked about"

    if dimension is DimensionId.D1:
        if concept_view is None:
            return None, "no concept view was supplied, so there is no concept text to interpret"
        if not concept_view.has_text:
            return None, (
                "the source carries no concept-bearing text; assistance interprets represented "
                "evidence and never supplies it"
            )
        return (
            build_d1_request(
                build_concept_evidence(concept_view, item),
                permitted=permitted,
                item=item,
                scientific_policy_hash=scientific_policy_hash,
            ),
            "",
        )

    if dimension is DimensionId.D3:
        if observation_view is None:
            return None, "no observation view was supplied for this occurrence"
        if not observation_view.text.strip():
            return None, (
                "the source carries no wording describing how the value is produced, and the "
                "method of observation cannot be invented"
            )
        if not (item.observation_mode or "").strip():
            return None, "the reference item declares no observation mode to compare against"
        return (
            build_d3_request(
                observation_view,
                permitted=permitted,
                item=item,
                scientific_policy_hash=scientific_policy_hash,
            ),
            "",
        )

    if dimension is DimensionId.D5:
        eligible, why = d5_assistance_eligible(temporal_view, item)
        if not eligible or temporal_view is None:
            return None, why or "no temporal view was supplied"
        return (
            build_d5_request(
                temporal_view,
                permitted=permitted,
                item=item,
                scientific_policy_hash=scientific_policy_hash,
            ),
            "",
        )

    eligible, why = d6_assistance_eligible(
        source_expression=applicability_expression,
        evidence_status=applicability_evidence_status,
        item=item,
    )
    if not eligible:
        return None, why
    return (
        build_d6_request(
            occurrence_id=occurrence_id,
            source_expression=applicability_expression,
            evidence_status=applicability_evidence_status,
            permitted=permitted,
            item=item,
            scientific_policy_hash=scientific_policy_hash,
        ),
        "",
    )


def conclusion_for_assisted_state(
    dimension: DimensionId, state: str, policy: DimensionStatePolicy | None
) -> Conclusion:
    """Map an admitted workbook state back to a pipeline conclusion.

    Through the versioned policy, never by a hand-written table: the mapping from conclusion to
    workbook state is policy (DL-013), and its inverse has to be the same policy or the two
    drift. A state the policy does not recognise becomes `unknown` — a value nobody can map has
    established nothing.
    """
    return (policy or DimensionStatePolicy()).conclusion_for(dimension, state)
