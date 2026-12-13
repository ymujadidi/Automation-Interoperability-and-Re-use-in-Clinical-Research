"""Closed states owned by the pipeline.

This module holds **only** vocabularies the pipeline itself defines. Vocabularies owned
by the OVG reference workbook are deliberately absent: role, domain, intent, dimension
states, value-set identifiers, semantic-link types, correspondence relations, item
statuses, link statuses, transformation outcomes, and transformation rule identifiers
are validated at runtime against a loaded reference model. See
``ovg_crf_mapper.contracts.validation`` and design decision DL-011.

Adding a workbook-owned vocabulary here would duplicate authority 1 into code and break
silently the first time the workbook is revised. Do not do it.
"""

from __future__ import annotations

from enum import StrEnum


class _Vocabulary(StrEnum):
    """Base for pipeline-owned closed states.

    A ``StrEnum`` so values serialise as plain strings in JSON, keeping the persisted form
    readable and stable across releases.
    """


# --------------------------------------------------------------------------------------
# Source packages and import
# --------------------------------------------------------------------------------------


class SourcePlatform(_Vocabulary):
    """Supported source platforms.

    Platform identity is provenance. ``Source_Profile_Mapping`` states that it must never
    be used as a semantic relation condition.
    """

    REDCAP = "redcap"
    OPENCLINICA3 = "openclinica3"


class ExternalRulesExpected(_Vocabulary):
    """Whether external OpenClinica rule artefacts were expected for a source package.

    Tri-state on purpose. ``UNKNOWN`` is not ``FALSE``: only an explicit statement from
    the source owner permits ``none_encoded_in_supplied_sources``.
    """

    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"


class RuleArtifactStatus(_Vocabulary):
    """Status of the optional Rule/RuleAssignment artefacts for a source package."""

    PROVIDED_AND_PARSED = "provided_and_parsed"
    NOT_SUPPLIED = "not_supplied"
    NOT_EXPECTED = "not_expected"
    PROVIDED_BUT_INVALID = "provided_but_invalid"


class ApplicabilityEvidenceStatus(_Vocabulary):
    """How applicability evidence is represented for one source occurrence.

    ``NOT_AVAILABLE`` and ``NONE_ENCODED_IN_SUPPLIED_SOURCES`` are distinct and must stay
    distinct: the first means evidence could exist but was not supplied, the second means
    the source owner confirmed no external rules are used. Neither may be read as an
    unconditional applicability assertion.
    """

    REPRESENTED_INLINE = "represented_inline"
    REPRESENTED_EXTERNAL = "represented_external"
    REPRESENTED_COMBINED = "represented_combined"
    NONE_ENCODED_IN_SUPPLIED_SOURCES = "none_encoded_in_supplied_sources"
    NOT_AVAILABLE = "not_available"
    PARSE_FAILED = "parse_failed"
    NOT_APPLICABLE = "not_applicable"


class ExpressionParseStatus(_Vocabulary):
    """Outcome of parsing a branching, conditional-display, or calculation expression."""

    NOT_PRESENT = "not_present"
    PARSED = "parsed"
    PARTIAL = "partial"
    PARSE_FAILED = "parse_failed"


class DerivationProvenanceStatus(_Vocabulary):
    """How completely a calculated field's dependencies could be resolved (DL-086).

    A dependency that could not be resolved is **listed**, never dropped and never guessed
    at. "We looked and found no dependencies" and "we could not tell" are different claims,
    and only the second is true of an expression the parser could not represent.
    """

    #: The expression parsed completely and every field it names resolves to an occurrence.
    RESOLVED = "resolved"
    #: Some names resolved and some did not, or the tree retains an unparsed fragment.
    PARTIALLY_RESOLVED = "partially_resolved"
    #: Nothing could be resolved.
    UNRESOLVED = "unresolved"


class ImportWarningSeverity(_Vocabulary):
    """Severity of a non-fatal import observation."""

    INFO = "info"
    WARNING = "warning"
    HIGH = "high"


class ImportFindingKind(_Vocabulary):
    """What kind of thing an import finding reports.

    Severity says how loud; kind says what happened. They are separate because a missing
    optional artefact and a source inconsistency can share a severity while requiring
    completely different responses.

    A fatal import error is not represented here: it is an exception, because there is no
    import result to attach a finding to.
    """

    RECOVERABLE_SOURCE_FORMAT = "recoverable_source_format_error"
    MISSING_OPTIONAL_ARTEFACT = "missing_optional_artefact"
    MISSING_EXPECTED_ARTEFACT = "missing_expected_artefact"
    UNSUPPORTED_SOURCE_FEATURE = "unsupported_source_feature"
    ENCODING = "encoding_warning"
    SOURCE_INCONSISTENCY = "source_inconsistency"
    PROFILE_MAPPING = "profile_mapping"


# --------------------------------------------------------------------------------------
# Component typing and eligibility
# --------------------------------------------------------------------------------------


class ComponentKind(_Vocabulary):
    """What kind of construct a source occurrence is."""

    CLINICAL_COLLECTION = "clinical_collection"
    ADMINISTRATIVE_COLLECTION = "administrative_collection"
    DERIVED_VALUE = "derived_value"
    SECTION_HEADING = "section_heading"
    INSTRUCTION = "instruction"
    INTERFACE_CONTROL = "interface_control"
    FILE_OR_ATTACHMENT = "file_or_attachment"
    PRESENTATION_ONLY = "presentation_only"
    UNKNOWN = "unknown"


class TypingDecision(_Vocabulary):
    """Whether a source occurrence may enter ordinary candidate retrieval."""

    LINKABLE = "linkable"
    NOT_APPLICABLE = "notApplicable"
    NEEDS_REVIEW = "needs_review"


# --------------------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------------------


class ClassificationAxis(_Vocabulary):
    """The three independent classification axes.

    Names the axes, not their permitted values. Values live in ``Classification_Vocab``
    and are validated at runtime.
    """

    ROLE = "role"
    DOMAIN = "domain"
    INTENT = "intent"


class ClassificationSource(_Vocabulary):
    """Which mechanism produced a per-axis classification label."""

    RULE = "rule"
    MODEL = "model"
    FUSED = "fused"
    HUMAN = "human"


class ClassificationStatus(_Vocabulary):
    """Disposition of a per-axis classification."""

    ASSIGNED = "assigned"
    NEEDS_REVIEW = "needs_review"
    UNCLASSIFIED = "unclassified"


# --------------------------------------------------------------------------------------
# Clinical scope routing
# --------------------------------------------------------------------------------------


class ClinicalScopeRoute(_Vocabulary):
    """Whether the clinical reference catalogue is the right place to look for a field.

    Decided **before** candidate retrieval, and deliberately distinct from the two states it
    sits between (DL-083):

    * ``TypingDecision`` answers *component eligibility* — is this row value-bearing at all?
      A workflow field is value-bearing, so ``notApplicable`` would assert something false
      about it.
    * ``CoverageOutcome`` answers *coverage* — given what retrieval considered, does the model
      contain a defensible target? Its inputs are the retrieved candidates, so it cannot
      decide whether retrieval should run.

    Pipeline-owned for the same reason as ``CoverageGapType``: the workbook governs the
    vocabulary of the reference model, not the vocabulary of the pipeline's control flow.

    ``UNCERTAIN`` changes no behaviour. Retrieval still runs and the unsettled scope is
    recorded, because inferring exclusion from weak evidence would turn an absence of
    information into a decision.
    """

    CLINICAL_CANDIDATE_SEARCH = "clinical_candidate_search"
    WORKFLOW_OR_EDC_OPERATIONAL = "workflow_or_edc_operational"
    UNCERTAIN = "uncertain"


# --------------------------------------------------------------------------------------
# Coverage
# --------------------------------------------------------------------------------------


class CoverageOutcome(_Vocabulary):
    """Source-level coverage against the reference model as a whole.

    ``OUT_OF_SCOPE`` is a coverage outcome, never a semantic relation. It does not
    suppress pair adjudication for a named candidate.
    """

    CANDIDATE_FOUND = "candidate_found"
    OUT_OF_SCOPE = "outOfScope"
    #: The reference model appears to lack a proposition this source records. A *curation*
    #: outcome: it is not a semantic relation, not a retrieval failure, and not authority to
    #: create a reference item. Automated `potential_gap` decisions stay `needs_review`.
    POTENTIAL_GAP = "potential_gap"
    UNCERTAIN = "uncertain"


class CoverageGapType(_Vocabulary):
    """Why the reference model may not cover a source occurrence.

    Pipeline-owned for reference model 1.7-RC1: the workbook's ``Coverage_Gap_Decisions``
    sheet records authored decisions but does not publish a controlled gap-type
    vocabulary. If a later workbook defines one, record a separate decision before moving
    ownership. See design decision DL-011.
    """

    GENUINE_MISSING_PROPOSITION = "genuine_missing_proposition"
    OUTSIDE_CLINICAL_SCOPE = "outside_clinical_scope"
    WORKFLOW_OR_SYSTEM_METADATA = "workflow_or_system_metadata"
    SUPPLEMENTARY_NARRATIVE = "supplementary_narrative"
    EXISTING_TARGET_NOT_RETRIEVED = "existing_target_not_retrieved"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    SCOPE_BOUNDARY_REVIEW = "scope_boundary_review"


# --------------------------------------------------------------------------------------
# Semantic comparison
# --------------------------------------------------------------------------------------


class DimensionId(_Vocabulary):
    """Dimension identifiers.

    Pipeline-owned because structural rules depend on dimension *identity*: D4q is
    conditional on D4, and D7 is excluded from correspondence derivation. The permitted
    *states* of each dimension remain workbook-owned and are validated at runtime.

    A loaded reference model whose dimension set differs from this enum is a genuine
    conflict, not a silent upgrade; ``ReferenceModelValidator`` exposes the loaded set so
    Stage 2 can detect the drift.
    """

    D1 = "D1"
    D2 = "D2"
    D3 = "D3"
    D4 = "D4"
    D4Q = "D4q"
    D5 = "D5"
    D6 = "D6"
    D7 = "D7"


#: Dimensions that may participate in correspondence derivation.
#: D7 is excluded by design rule 6 and by ``Dimensions.role_in_correspondence``.
#: D4q is a qualifier on D4 rather than an independent dimension.
DEFINING_DIMENSIONS: frozenset[DimensionId] = frozenset(
    {
        DimensionId.D1,
        DimensionId.D2,
        DimensionId.D3,
        DimensionId.D4,
        DimensionId.D5,
        DimensionId.D6,
    }
)

#: The dimension whose ``incompatible`` state is the sole precondition for assessing D4q.
D4Q_PARENT: DimensionId = DimensionId.D4

#: Contextual evidence only. Must never appear in a correspondence predicate trace.
CONTEXT_ONLY_DIMENSIONS: frozenset[DimensionId] = frozenset({DimensionId.D7})


class EvidenceSource(_Vocabulary):
    """Where the evidence for a dimension assessment came from.

    Mirrors ``Dimensions.typical_evidence``. ``NOT_REPRESENTED`` is the required value
    where evidence could exist but was not supplied — it is not a synonym for absence.
    """

    CH3 = "ch3"
    PROFILE = "profile"
    USAGE_CONTEXT = "usage_context"
    JUDGEMENT = "judgement"
    NOT_REPRESENTED = "not_represented"


class AssessmentMethod(_Vocabulary):
    """Which mechanism produced a dimension assessment."""

    RULE = "rule"
    SYMBOLIC = "symbolic"
    CLASSIFIER = "classifier"
    CONSTRAINED_LLM = "constrained_llm"
    HUMAN = "human"


# --------------------------------------------------------------------------------------
# Correspondence and transformation
# --------------------------------------------------------------------------------------


class DecisionOutcome(_Vocabulary):
    """Pair-adjudication outcome.

    ``ABSTAIN`` is a decision outcome, not a fifth semantic relation
    (design rule 5).
    """

    ASSERT = "assert"
    ABSTAIN = "abstain"
    NOT_APPLICABLE = "notApplicable"


class PreconditionState(_Vocabulary):
    """Whether a transformation rule's preconditions are met."""

    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class InformationLoss(_Vocabulary):
    """Whether applying a transformation loses information."""

    YES = "yes"
    NO = "no"
    CONDITIONAL = "conditional"
    UNKNOWN = "unknown"


class Reversibility(_Vocabulary):
    """Whether a transformation can be reversed."""

    YES = "yes"
    NO = "no"
    CONDITIONAL = "conditional"
    UNKNOWN = "unknown"


# --------------------------------------------------------------------------------------
# Governance and provenance
# --------------------------------------------------------------------------------------


class ActorKind(_Vocabulary):
    """Whether an action was taken by a person or by automation.

    Load-bearing: statuses the governance policy marks human-only require an actor of
    kind ``HUMAN``. Automation cannot promote its own output.
    """

    HUMAN = "human"
    AUTOMATED = "automated"


class AuditEventType(_Vocabulary):
    """Append-only audit event kinds."""

    IMPORTED = "imported"
    TYPED = "typed"
    CLASSIFIED = "classified"
    RETRIEVED = "retrieved"
    COVERAGE_ASSESSED = "coverage_assessed"
    DIMENSIONS_ASSESSED = "dimensions_assessed"
    CORRESPONDENCE_DERIVED = "correspondence_derived"
    TRANSFORMATION_ASSESSED = "transformation_assessed"
    STATUS_CHANGED = "status_changed"
    AMENDED = "amended"
    REVIEWED = "reviewed"
    EXPORTED = "exported"


class ReviewReason(_Vocabulary):
    """Why an assertion is queued for human review.

    Stage-specific rather than one generic flag, so the queue is actionable.
    """

    ELIGIBILITY = "eligibility_review"
    CLASSIFICATION = "classification_review"
    COVERAGE = "coverage_review"
    CANDIDATE = "candidate_review"
    SEMANTIC_DIMENSION = "semantic_dimension_review"
    TRANSFORMATION = "transformation_review"
    INCOMPLETE_EVIDENCE = "incomplete_evidence"
    IMPORT_ERROR = "import_error"


class VocabularyAxis(_Vocabulary):
    """Names a workbook-owned vocabulary for runtime validation.

    This enum names *which* vocabulary to validate against; it never holds the permitted
    values. Those come from the loaded reference model.
    """

    ROLE = "role"
    DOMAIN = "domain"
    INTENT = "intent"
    DIMENSION_STATE = "dimension_state"
    VALUE_SET_ID = "value_set_id"
    SEMANTIC_LINK_TYPE = "semantic_link_type"
    CORRESPONDENCE_RELATION = "correspondence_relation"
    TRANSFORMATION_OUTCOME = "transformation_outcome"
    TRANSFORMATION_RULE_ID = "transformation_rule_id"
    ITEM_STATUS = "item_status"
    LINK_STATUS = "link_status"
    STANDARD_ID = "standard_id"
    MODULE_CODE = "module_code"
