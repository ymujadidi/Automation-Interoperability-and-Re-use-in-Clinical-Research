"""Canonical, platform-independent contracts.

Every later stage communicates only through these models. No platform-specific column name
appears in any of them except under ``raw_platform_metadata`` or as profile evidence.
"""

from ovg_crf_mapper.contracts.base import (
    Actor,
    Contract,
    EvidencePointer,
    SourceImportWarning,
    WorkbookValidatedContract,
)
from ovg_crf_mapper.contracts.classification import AxisClassification, ClassificationResult
from ovg_crf_mapper.contracts.component_typing import ComponentTyping
from ovg_crf_mapper.contracts.correspondence import CorrespondenceDecision, PredicateTrace
from ovg_crf_mapper.contracts.coverage import CoverageDecision
from ovg_crf_mapper.contracts.dimensions import DimensionAssessment, DimensionAssessmentSet
from ovg_crf_mapper.contracts.governance import (
    AuditEvent,
    GovernedAssertion,
    ModelVersionRef,
    SourceProvenance,
)
from ovg_crf_mapper.contracts.retrieval import (
    CandidateReference,
    CandidateRetrievalResult,
    RetrievalEvidence,
)
from ovg_crf_mapper.contracts.source_occurrence import (
    ResponseOption,
    SourceOccurrence,
    ValueDomain,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.transformation import TransformationDecision
from ovg_crf_mapper.contracts.validation import (
    InvalidVocabularyValueError,
    ReferenceModelIdentity,
    ReferenceModelNotLoadedError,
    ReferenceModelValidator,
    VocabularyBinding,
    use_reference_model,
)

#: Every top-level contract, in pipeline order. Used by the schema-generation test to
#: guarantee no contract is added without a round-trip test.
ALL_CONTRACTS = (
    SourcePackage,
    SourceOccurrence,
    ComponentTyping,
    ClassificationResult,
    CandidateRetrievalResult,
    CoverageDecision,
    DimensionAssessmentSet,
    CorrespondenceDecision,
    TransformationDecision,
    GovernedAssertion,
)

__all__ = [
    "ALL_CONTRACTS",
    "Actor",
    "AuditEvent",
    "AxisClassification",
    "CandidateReference",
    "CandidateRetrievalResult",
    "ClassificationResult",
    "ComponentTyping",
    "Contract",
    "CorrespondenceDecision",
    "CoverageDecision",
    "DimensionAssessment",
    "DimensionAssessmentSet",
    "EvidencePointer",
    "GovernedAssertion",
    "InvalidVocabularyValueError",
    "ModelVersionRef",
    "PredicateTrace",
    "ReferenceModelIdentity",
    "ReferenceModelNotLoadedError",
    "ReferenceModelValidator",
    "ResponseOption",
    "RetrievalEvidence",
    "SourceImportWarning",
    "SourceOccurrence",
    "SourcePackage",
    "SourceProvenance",
    "TransformationDecision",
    "ValueDomain",
    "VocabularyBinding",
    "WorkbookValidatedContract",
    "use_reference_model",
]
