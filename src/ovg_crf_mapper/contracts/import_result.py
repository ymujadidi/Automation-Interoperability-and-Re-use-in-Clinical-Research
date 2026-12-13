"""The canonical structure both importers produce.

Stage 3C requires one shape regardless of platform, with six things kept apart:

* canonical attributes — on each :class:`SourceOccurrence`
* platform-specific profile attributes — ``SourceOccurrence.platform_profile``
* raw source artefact and provenance — :class:`SourceArtefact`, ``raw_platform_metadata``
* evidence-availability state — :class:`EvidenceAvailability`
* import findings — :class:`~ovg_crf_mapper.contracts.base.SourceImportWarning`
* reference-model binding — carried on the result and on every occurrence

Nothing here parses a platform expression into a platform-independent AST. Stage 3 preserves
enough raw and structured evidence that Stage 4 need never reopen the original file.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, SourceImportWarning, WorkbookValidatedContract
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    ExternalRulesExpected,
    ImportWarningSeverity,
    RuleArtifactStatus,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.provenance.hashing import reproducible_digest
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

__all__ = [
    "CanonicalImportResult",
    "EvidenceAvailability",
    "SourceArtefact",
]


class SourceArtefact(Contract):
    """One file that was read during an import."""

    path: str = Field(min_length=1)
    role: str = Field(
        min_length=1, description="e.g. 'crf', 'data_dictionary', 'rules_xml', 'manifest'."
    )
    checksum: str = Field(min_length=1, description="SHA-256 of the artefact's exact bytes.")
    byte_size: int = Field(ge=0)
    declared_encoding: str | None = Field(
        default=None,
        description="Encoding as declared by the artefact, e.g. a workbook's codepage.",
    )
    parsed: bool = Field(
        default=True, description="False where the artefact was supplied but could not be read."
    )


class EvidenceAvailability(Contract):
    """What behavioural evidence was supplied, and what was not.

    Kept as its own structure because "we looked and there is none" and "we could not look"
    are different claims, and only the first may ever support an unconditional reading.
    """

    external_rules_expected: ExternalRulesExpected = ExternalRulesExpected.UNKNOWN
    rule_artifact_status: RuleArtifactStatus = RuleArtifactStatus.NOT_SUPPLIED
    rule_files_supplied: int = Field(default=0, ge=0)
    rule_files_parsed: int = Field(default=0, ge=0)
    inline_applicability_present: bool = Field(
        default=False, description="Whether any occurrence carries inline conditional display."
    )
    occurrences_with_applicability: int = Field(default=0, ge=0)
    default_applicability_status: ApplicabilityEvidenceStatus = (
        ApplicabilityEvidenceStatus.NOT_AVAILABLE
    )

    @model_validator(mode="after")
    def _parsed_cannot_exceed_supplied(self) -> EvidenceAvailability:
        if self.rule_files_parsed > self.rule_files_supplied:
            raise ValueError("rule_files_parsed cannot exceed rule_files_supplied.")
        return self

    @model_validator(mode="after")
    def _absence_requires_an_explicit_statement(self) -> EvidenceAvailability:
        """``not_expected`` is a claim, and only the source owner can make it."""
        if (
            self.rule_artifact_status is RuleArtifactStatus.NOT_EXPECTED
            and self.external_rules_expected is not ExternalRulesExpected.FALSE
        ):
            raise ValueError(
                "rule_artifact_status=not_expected requires external_rules_expected=false; "
                "unknown is not a statement that no external rules exist."
            )
        return self


class CanonicalImportResult(WorkbookValidatedContract):
    """Everything one source package produced."""

    package: SourcePackage
    source_platform: SourcePlatform
    study_id: str | None = None
    form_id: str = Field(min_length=1)
    form_version: str | None = None

    #: Forwarded from the source package so later stages need not carry the package.
    subject_scope: SubjectScope = SubjectScope.UNKNOWN
    occurrences: tuple[SourceOccurrence, ...] = ()
    artefacts: tuple[SourceArtefact, ...] = ()
    evidence: EvidenceAvailability = Field(default_factory=EvidenceAvailability)
    findings: tuple[SourceImportWarning, ...] = ()

    profile_mapping: dict[str, object] = Field(
        default_factory=dict,
        description=(
            "How canonical attributes were mapped onto this source's columns, including "
            "which resolutions the workbook confirmed and which it did not."
        ),
    )
    platform_profile: dict[str, object] = Field(
        default_factory=dict,
        description="Package-level platform metadata: version history, groups, sections.",
    )

    adapter_version: str = Field(min_length=1)
    imported_at: datetime

    @model_validator(mode="after")
    def _occurrence_order_is_dense(self) -> CanonicalImportResult:
        """Field order is source evidence and must survive import intact."""
        orders = [o.source_order for o in self.occurrences if o.source_order is not None]
        if orders and sorted(orders) != list(range(1, len(self.occurrences) + 1)):
            raise ValueError(
                "source_order must number every occurrence 1..n without gaps or duplicates, "
                "so the authored field order is reconstructable."
            )
        return self

    @model_validator(mode="after")
    def _occurrence_ids_are_unique(self) -> CanonicalImportResult:
        ids = [o.occurrence_id for o in self.occurrences]
        if len(set(ids)) != len(ids):
            duplicated = sorted({i for i in ids if ids.count(i) > 1})
            raise ValueError(f"occurrence ids must be unique; duplicated: {duplicated}.")
        return self

    @property
    def has_errors(self) -> bool:
        return any(f.severity is ImportWarningSeverity.HIGH for f in self.findings)

    def findings_of_kind(self, kind: object) -> tuple[SourceImportWarning, ...]:
        return tuple(f for f in self.findings if f.kind == kind)

    def canonical_digest(self) -> str:
        """Deterministic digest of everything except runtime metadata.

        Two imports of the same files under the same reference-model binding must produce the
        same digest. Import timestamps are excluded because they legitimately differ; nothing
        else is.
        """
        return reproducible_digest(self)
