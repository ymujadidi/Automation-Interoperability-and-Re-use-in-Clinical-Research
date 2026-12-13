"""``context_first_v1``: an experimental context-first mapping method.

Isolated from production by construction (DL-087, DL-088): this package imports from
``ovg_crf_mapper`` and nothing in ``ovg_crf_mapper`` imports it. It is reachable only through
``scripts/context_first_v1.py`` with an explicit ``--experiment context_first_v1`` flag.

The method is described in ``docs/CONTEXT_FIRST_METHOD.md``.
"""

from ovg_crf_mapper.experiments.context_first_v1.audit import (
    AUDIT_VERSION,
    DatasetAudit,
    LabelledDatasetAudit,
    LabelProvenance,
    audit_repository,
)
from ovg_crf_mapper.experiments.context_first_v1.classification import (
    CLASSIFIER_VERSION,
    AxisResult,
    ClassificationMethod,
    ClassificationPolicy,
    MethodLadder,
    OccurrenceClassification,
    UnavailableProvider,
    classify_context,
    classify_contexts,
)
from ovg_crf_mapper.experiments.context_first_v1.context import (
    CONTEXT_BUILDER_VERSION,
    ContextBounds,
    OccurrenceContext,
    build_contexts,
)
from ovg_crf_mapper.experiments.context_first_v1.legacy import (
    LEGACY_TO_CANONICAL,
    MigrationRecord,
    MixedTerminologyError,
    migrate_classification_payload,
    read_legacy_axis_labels,
)
from ovg_crf_mapper.experiments.context_first_v1.providers import (
    PROVIDERS_VERSION,
    BioClinicalBertProvider,
    EncoderDeclaration,
    LlmDeclaration,
    LlmDryRun,
    OllamaClassificationProvider,
    TrainingRecord,
    dry_run_llm_benchmark,
)
from ovg_crf_mapper.experiments.context_first_v1.scopes import (
    LLM_BENCHMARK_ARMS,
    SCOPE_VERSION,
    WORDING_ONLY,
    ArmId,
    ContextScope,
    StructureScope,
    arm_name,
    factorial_arms,
)
from ovg_crf_mapper.experiments.context_first_v1.sensitivity import (
    SENSITIVITY_VERSION,
    BlindPacket,
    BoundMeasurement,
    build_blind_packet,
    sweep_descriptive_rows,
)
from ovg_crf_mapper.experiments.context_first_v1.targets import (
    TARGETS_VERSION,
    PopulationReport,
    classification_targets,
    describe_population,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import (
    CANONICAL_AXIS_KEYS,
    CANONICAL_CLASSIFICATION_KEYS,
    FORBIDDEN_LABELS,
    TERMINOLOGY_VERSION,
    ClassificationAxis,
    ClassificationDecisionBasis,
    ReferenceItemFacets,
    SecondaryDomainDecisionBasis,
    facets_for_item,
)
from ovg_crf_mapper.experiments.context_first_v1.views import VIEW_VERSION

EXPERIMENT_NAME = "context_first_v1"

__all__ = [
    "AUDIT_VERSION",
    "CANONICAL_AXIS_KEYS",
    "CANONICAL_CLASSIFICATION_KEYS",
    "CLASSIFIER_VERSION",
    "CONTEXT_BUILDER_VERSION",
    "EXPERIMENT_NAME",
    "FORBIDDEN_LABELS",
    "LEGACY_TO_CANONICAL",
    "LLM_BENCHMARK_ARMS",
    "PROVIDERS_VERSION",
    "SCOPE_VERSION",
    "SENSITIVITY_VERSION",
    "TARGETS_VERSION",
    "TERMINOLOGY_VERSION",
    "VIEW_VERSION",
    "WORDING_ONLY",
    "ArmId",
    "AxisResult",
    "BioClinicalBertProvider",
    "BlindPacket",
    "BoundMeasurement",
    "ClassificationAxis",
    "ClassificationDecisionBasis",
    "ClassificationMethod",
    "ClassificationPolicy",
    "ContextBounds",
    "ContextScope",
    "DatasetAudit",
    "EncoderDeclaration",
    "LabelProvenance",
    "LabelledDatasetAudit",
    "LlmDeclaration",
    "LlmDryRun",
    "MethodLadder",
    "MigrationRecord",
    "MixedTerminologyError",
    "OccurrenceClassification",
    "OccurrenceContext",
    "OllamaClassificationProvider",
    "PopulationReport",
    "ReferenceItemFacets",
    "SecondaryDomainDecisionBasis",
    "StructureScope",
    "TrainingRecord",
    "UnavailableProvider",
    "arm_name",
    "audit_repository",
    "build_blind_packet",
    "build_contexts",
    "classification_targets",
    "classify_context",
    "classify_contexts",
    "describe_population",
    "dry_run_llm_benchmark",
    "facets_for_item",
    "factorial_arms",
    "migrate_classification_payload",
    "read_legacy_axis_labels",
    "sweep_descriptive_rows",
]
