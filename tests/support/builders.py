"""Minimal valid contract instances for tests.

Each builder returns the smallest instance that satisfies every invariant, so a test can
change one field and assert that the change alone is what fails.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ovg_crf_mapper.contracts.base import Actor, EvidencePointer
from ovg_crf_mapper.contracts.classification import AxisClassification, ClassificationResult
from ovg_crf_mapper.contracts.component_typing import ComponentTyping
from ovg_crf_mapper.contracts.correspondence import CorrespondenceDecision, PredicateTrace
from ovg_crf_mapper.contracts.coverage import CoverageDecision
from ovg_crf_mapper.contracts.dimensions import DimensionAssessment, DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import (
    ActorKind,
    ApplicabilityEvidenceStatus,
    AssessmentMethod,
    ClassificationAxis,
    ClassificationSource,
    ClassificationStatus,
    ComponentKind,
    CoverageOutcome,
    DecisionOutcome,
    DimensionId,
    EvidenceSource,
    PreconditionState,
    SourcePlatform,
    TypingDecision,
)
from ovg_crf_mapper.contracts.governance import GovernedAssertion
from ovg_crf_mapper.contracts.retrieval import (
    CandidateReference,
    CandidateRetrievalResult,
    RetrievalEvidence,
)
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.transformation import TransformationDecision

NOW = datetime(2026, 8, 20, 12, 0, tzinfo=UTC)
OCCURRENCE_ID = "OCC-redcap-abcdef0123456789abcd"
TARGET_ID = "OVG-DMG-004"


def source_package(**overrides: Any) -> SourcePackage:
    return SourcePackage(
        **{
            "source_platform": SourcePlatform.OPENCLINICA3,
            "study_id": "VAC069",
            "primary_crf_file": Path("openclinica_crf_a.xls"),
            **overrides,
        }
    )


def source_occurrence(**overrides: Any) -> SourceOccurrence:
    return SourceOccurrence(
        **{
            "occurrence_id": OCCURRENCE_ID,
            "source_platform": SourcePlatform.REDCAP,
            "source_form": "screening",
            "source_component_id": "sc_age",
            "source_text_original": "<p>Age at screening</p>",
            "source_text_normalised": "Age at screening",
            "applicability_evidence_status": ApplicabilityEvidenceStatus.NOT_AVAILABLE,
            **overrides,
        }
    )


def component_typing(**overrides: Any) -> ComponentTyping:
    return ComponentTyping(
        **{
            "component_kind": ComponentKind.CLINICAL_COLLECTION,
            "decision": TypingDecision.LINKABLE,
            "reason_codes": ("has_response_domain", "clinical_label"),
            **overrides,
        }
    )


def axis_classification(
    axis: ClassificationAxis, label: str, **overrides: Any
) -> AxisClassification:
    return AxisClassification(
        **{
            "axis": axis,
            "label": label,
            "source": ClassificationSource.RULE,
            "status": ClassificationStatus.ASSIGNED,
            "rule_score": 0.9,
            **overrides,
        }
    )


def classification_result(**overrides: Any) -> ClassificationResult:
    return ClassificationResult(
        **{
            "occurrence_id": OCCURRENCE_ID,
            "role": axis_classification(ClassificationAxis.ROLE, "screening"),
            "domain": axis_classification(ClassificationAxis.DOMAIN, "DM"),
            "intent": axis_classification(ClassificationAxis.INTENT, "demographics"),
            **overrides,
        }
    )


def candidate(**overrides: Any) -> CandidateReference:
    return CandidateReference(
        **{
            "standard_id": TARGET_ID,
            "rank": 1,
            "lexical_score": 0.82,
            "combined_score": 0.82,
            "retrieval_evidence": (RetrievalEvidence(signal="bm25", matched_terms=("age",)),),
            **overrides,
        }
    )


def retrieval_result(**overrides: Any) -> CandidateRetrievalResult:
    return CandidateRetrievalResult(
        **{
            "occurrence_id": OCCURRENCE_ID,
            "typing_decision": TypingDecision.LINKABLE,
            "candidates": (candidate(),),
            "top_k": 5,
            **overrides,
        }
    )


def coverage_decision(**overrides: Any) -> CoverageDecision:
    return CoverageDecision(
        **{
            "occurrence_id": OCCURRENCE_ID,
            "outcome": CoverageOutcome.CANDIDATE_FOUND,
            "rationale": "A demographic age item exists in the reference model.",
            "considered_candidates": (TARGET_ID,),
            "review_status": "suggested",
            **overrides,
        }
    )


def dimension_assessment(
    dimension: DimensionId, state: str, **overrides: Any
) -> DimensionAssessment:
    return DimensionAssessment(
        **{
            "dimension": dimension,
            "state": state,
            "evidence_source": EvidenceSource.PROFILE,
            "method": AssessmentMethod.RULE,
            **overrides,
        }
    )


def dimension_set(
    assessments: tuple[DimensionAssessment, ...] | None = None, **overrides: Any
) -> DimensionAssessmentSet:
    if assessments is None:
        assessments = (
            dimension_assessment(DimensionId.D1, "same"),
            dimension_assessment(DimensionId.D2, "same"),
            dimension_assessment(DimensionId.D3, "compatible"),
            dimension_assessment(DimensionId.D4, "equivalent"),
            dimension_assessment(DimensionId.D5, "same"),
            dimension_assessment(DimensionId.D6, "same"),
        )
    return DimensionAssessmentSet(
        **{
            "occurrence_id": OCCURRENCE_ID,
            "target_standard_id": TARGET_ID,
            "assessments": assessments,
            "d4q_trigger_state": "incompatible",
            **overrides,
        }
    )


def correspondence_decision(**overrides: Any) -> CorrespondenceDecision:
    return CorrespondenceDecision(
        **{
            "relation": "conformsTo",
            "decision_outcome": DecisionOutcome.ASSERT,
            "predicate_version": "1.7-RC1",
            "predicate_trace": PredicateTrace(
                rule_expression='D1="same" AND D2="same"',
                dimension_inputs={DimensionId.D1: "same", DimensionId.D2: "same"},
                evaluated_rules=("conformsTo",),
            ),
            **overrides,
        }
    )


def transformation_decision(**overrides: Any) -> TransformationDecision:
    return TransformationDecision(
        **{
            "final_transformation_outcome": "canDerive",
            "candidate_rule_id": "TR-012",
            "candidate_rule_ids": ("TR-012",),
            "candidate_transform_kind": "derivation",
            "precondition_status": PreconditionState.YES,
            "evidence": (EvidencePointer(side="source", attribute="source_derivation_raw"),),
            **overrides,
        }
    )


def governed_assertion(**overrides: Any) -> GovernedAssertion:
    return GovernedAssertion(
        **{
            "assertion_id": "ASSERT-0001",
            "source_occurrence_id": OCCURRENCE_ID,
            "target_standard_id": TARGET_ID,
            "component_typing": component_typing(),
            "classification": classification_result(),
            "coverage": coverage_decision(),
            "dimensions": dimension_set(),
            "correspondence": correspondence_decision(),
            "transformation": transformation_decision(),
            "link_status": "suggested",
            "created_at": NOW,
            "created_by": Actor(kind=ActorKind.AUTOMATED, identifier="pipeline-run-1"),
            **overrides,
        }
    )
