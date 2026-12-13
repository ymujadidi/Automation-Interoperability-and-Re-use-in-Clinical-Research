"""Assemble a governed assertion from the stage outputs.

One assertion per adjudicated pair, carrying everything needed to reconstruct how it was
reached: the typing, classification, coverage, dimension states, derivation, transformation,
and the versions of every component that contributed.

Automated output is always ``suggested`` or ``needs_review``. The contract already refuses a
human-only status without a human reviewer; this module never even attempts one.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.classification.service import ClassificationRun
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import (
    ActorKind,
    AuditEventType,
    ReviewReason,
    TypingDecision,
)
from ovg_crf_mapper.contracts.governance import (
    AuditEvent,
    GovernedAssertion,
    ModelVersionRef,
    SourceProvenance,
)
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.correspondence.deriver import DerivationRun, DerivationStatus
from ovg_crf_mapper.coverage.service import CoverageRun
from ovg_crf_mapper.eligibility.engine import EligibilityResult
from ovg_crf_mapper.normalisation.service import NormalisationResult
from ovg_crf_mapper.provenance.derived_from import build_derived_from_links
from ovg_crf_mapper.provenance.hashing import hash_text
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.retrieval.service import RetrievalRun
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun
from ovg_crf_mapper.transformations.engine import TransformationRun

__all__ = ["PipelineOutputs", "assemble_assertions"]


class PipelineOutputs(BaseModel):
    """Every stage's output for one form, gathered for assembly."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    imported: CanonicalImportResult
    eligibility: EligibilityResult
    #: Carried so the evaluation framework can measure the stages that do not contribute a
    #: field to the assertion. Assembly itself does not read them.
    normalised: NormalisationResult | None = None
    retrieval: RetrievalRun | None = None
    classification: ClassificationRun | None = None
    coverage: CoverageRun | None = None
    comparison: ComparisonRun | None = None
    derivation: DerivationRun | None = None
    transformation: TransformationRun | None = None
    code_version: str | None = Field(
        default=None, description="Commit or release identifier of the code that ran."
    )


def _assertion_id(occurrence_id: str, target: str | None, config_hash: str) -> str:
    """A stable identifier for one assertion.

    Derived from the pair and the configuration, so re-running the same pipeline over the
    same inputs re-creates the same assertion rather than a duplicate.
    """
    digest = hash_text(f"{occurrence_id}|{target or ''}|{config_hash}")[:20]
    return f"ASSERT-{digest}"


def _review_reasons(
    typing_decision: TypingDecision,
    derivation_status: DerivationStatus | None,
    coverage_outcome: str | None,
    classification_unresolved: bool,
) -> tuple[ReviewReason, ...]:
    """Why this assertion needs a human, stage by stage.

    Stage-specific rather than one generic flag, so a review queue is actionable.
    """
    reasons: list[ReviewReason] = []
    if typing_decision is TypingDecision.NEEDS_REVIEW:
        reasons.append(ReviewReason.ELIGIBILITY)
    if classification_unresolved:
        reasons.append(ReviewReason.CLASSIFICATION)
    if coverage_outcome == "uncertain":
        reasons.append(ReviewReason.COVERAGE)
    if derivation_status is DerivationStatus.ABSTAINED:
        reasons.append(ReviewReason.SEMANTIC_DIMENSION)
    if derivation_status is DerivationStatus.FRAMEWORK_GAP:
        # A framework gap is not an evidence problem, so it is not a dimension review. It is
        # incomplete *specification*, and the queue should say so.
        reasons.append(ReviewReason.INCOMPLETE_EVIDENCE)
    return tuple(reasons)


def assemble_assertions(
    outputs: PipelineOutputs,
    *,
    model: LoadedReferenceModel,
    settings: Settings | None = None,
    actor: Actor | None = None,
) -> tuple[GovernedAssertion, ...]:
    """Build one governed assertion per adjudicated pair.

    Occurrences that reached no pair still produce an assertion, so an ineligible or
    uncovered component is recorded rather than vanishing from the audit trail.
    """
    active_settings = settings or Settings()
    config_hash = active_settings.config_hash()
    automation = actor or Actor(kind=ActorKind.AUTOMATED, identifier="pipeline")
    now = datetime.now(UTC)

    typing_by_id = {a.occurrence_id: a for a in outputs.eligibility.assessments}
    classification_by_id = (
        {c.occurrence_id: c for c in outputs.classification.results}
        if outputs.classification
        else {}
    )
    coverage_by_id = (
        {d.occurrence_id: d for d in outputs.coverage.decisions} if outputs.coverage else {}
    )
    comparison_by_pair = (
        {(a.occurrence_id, a.target_standard_id): a for a in outputs.comparison.assessments}
        if outputs.comparison
        else {}
    )
    derivation_by_pair = (
        {(d.occurrence_id, d.target_standard_id): d for d in outputs.derivation.derivations}
        if outputs.derivation
        else {}
    )
    transformation_by_pair = (
        dict(zip(outputs.transformation.pair_keys, outputs.transformation.decisions, strict=True))
        if outputs.transformation
        else {}
    )
    # DL-086: source-to-source provenance for calculated fields. Built here because it needs
    # both the occurrences and their parsed derivations, and because the assembled assertion
    # is where a curator sees it.
    derived_from_by_id = (
        {
            link.derived_occurrence_id: link
            for link in build_derived_from_links(
                outputs.imported.occurrences, outputs.normalised.occurrences
            )
        }
        if outputs.normalised
        else {}
    )

    model_versions: tuple[ModelVersionRef, ...] = ()
    if outputs.classification:
        model_versions = (
            ModelVersionRef(
                name="rule-classifier",
                version=outputs.classification.rule_engine_version,
                role="classification",
            ),
        )

    assertions: list[GovernedAssertion] = []
    for occurrence in outputs.imported.occurrences:
        typing = typing_by_id.get(occurrence.occurrence_id)
        if typing is None:
            continue

        classification = classification_by_id.get(occurrence.occurrence_id)
        coverage = coverage_by_id.get(occurrence.occurrence_id)

        # One assertion per pair where a pair exists; otherwise one for the occurrence, so an
        # ineligible or uncovered component is still recorded.
        pairs: list[tuple[str, str | None]] = [
            key for key in derivation_by_pair if key[0] == occurrence.occurrence_id
        ] or [(occurrence.occurrence_id, None)]

        for occurrence_id, target in pairs:
            derivation = derivation_by_pair.get((occurrence_id, target)) if target else None
            comparison = comparison_by_pair.get((occurrence_id, target)) if target else None
            transformation = transformation_by_pair.get((occurrence_id, target)) if target else None

            unresolved_classification = bool(
                classification
                and any(
                    axis.label is None
                    for axis in (classification.role, classification.domain, classification.intent)
                )
            )
            reasons = _review_reasons(
                typing.typing.decision,
                derivation.derivation_status if derivation else None,
                coverage.outcome.value if coverage else None,
                unresolved_classification,
            )

            status = (
                active_settings.governance.review_required_status
                if reasons
                else active_settings.governance.automated_default_status
            )

            assertions.append(
                GovernedAssertion(
                    assertion_id=_assertion_id(occurrence_id, target, config_hash),
                    source_occurrence_id=occurrence_id,
                    target_standard_id=target,
                    component_typing=typing.typing,
                    classification=classification,
                    coverage=coverage,
                    dimensions=comparison.dimensions if comparison else None,
                    correspondence=derivation.correspondence if derivation else None,
                    transformation=transformation,
                    source_provenance=SourceProvenance(
                        source_package_checksum=(
                            outputs.imported.artefacts[0].checksum
                            if outputs.imported.artefacts
                            else None
                        ),
                        source_file_checksums={
                            artefact.path: artefact.checksum
                            for artefact in outputs.imported.artefacts
                        },
                        imported_at=outputs.imported.imported_at,
                        derived_from=(
                            derived_from_by_id[occurrence_id].source_occurrence_ids
                            if occurrence_id in derived_from_by_id
                            else ()
                        ),
                        derived_from_link=derived_from_by_id.get(occurrence_id),
                    ),
                    link_status=status,
                    review_reasons=reasons,
                    created_at=now,
                    created_by=automation,
                    code_version=outputs.code_version,
                    config_hash=config_hash,
                    reference_model_version=model.binding.framework_version,
                    reference_model_checksum=model.binding.workbook_checksum,
                    model_versions=model_versions,
                    audit_events=(
                        AuditEvent(
                            event_type=AuditEventType.CORRESPONDENCE_DERIVED
                            if derivation
                            else AuditEventType.TYPED,
                            at=now,
                            actor=automation,
                            detail=(
                                derivation.correspondence.abstention_reason
                                if derivation and derivation.correspondence.abstention_reason
                                else typing.typing.reason_codes[0]
                                if typing.typing.reason_codes
                                else None
                            ),
                        ),
                    ),
                )
            )

    return tuple(assertions)
