"""Turn a Stage 3 import into normalised occurrences.

Deterministic and additive. Every normalised value sits beside the source value it came
from; nothing is replaced. A source that cannot be normalised keeps its raw form and gains a
finding, never a substitute.

The syntactic and semantic layers stay apart: expressions are parsed here, but their
*meaning* is decided by the applicability policy, which defaults to "requires specification"
while Chapter 3 is unavailable (DL-002, DL-023).
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, SourceImportWarning
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    ExpressionParseStatus,
    ImportFindingKind,
    ImportWarningSeverity,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.expressions.openclinica_parser import (
    parse_inline_condition,
    parse_openclinica_rule_expression,
)
from ovg_crf_mapper.expressions.parser_base import PARSER_VERSION, ExpressionKind, ParsedExpression
from ovg_crf_mapper.expressions.redcap_parser import parse_redcap_expression
from ovg_crf_mapper.expressions.semantics import (
    ApplicabilityInterpretation,
    ApplicabilityPolicy,
    interpret_applicability,
)
from ovg_crf_mapper.normalisation.constraints import ConstraintSet, normalise_constraints
from ovg_crf_mapper.normalisation.datatypes import NormalisedDatatype, normalise_datatype
from ovg_crf_mapper.normalisation.response_domains import (
    NormalisedDomain,
    normalise_response_domain,
)
from ovg_crf_mapper.normalisation.units import NormalisedUnit, normalise_unit
from ovg_crf_mapper.provenance.hashing import reproducible_digest

__all__ = ["NORMALISER_VERSION", "NormalisationResult", "NormalisedOccurrence", "normalise_import"]

#: Version of the normalisation behaviour, recorded on every result.
#: 1.1.0 carries applicability_evidence_status onto the normalised occurrence for D6.
NORMALISER_VERSION = "normalise-1.1.0"


class NormalisedOccurrence(Contract):
    """One occurrence with its canonical readings attached.

    Holds a reference to the source occurrence rather than replacing it: the canonical layer
    is additional (design rule 9).
    """

    occurrence_id: str = Field(min_length=1)
    source_platform: SourcePlatform
    source_order: int | None = None

    datatype: NormalisedDatatype
    response_domain: NormalisedDomain | None = None
    unit: NormalisedUnit | None = None
    constraints: ConstraintSet

    applicability: ApplicabilityInterpretation | None = None
    #: Carried from the source occurrence because D6 needs it and cannot otherwise tell
    #: "we looked and there is no condition" from "no rule artefact was supplied". This is a
    #: source *fact* the canonical layer forwards, not a second copy of a parse: DL-050
    #: removed duplicated parse status precisely so that this one status has a single origin,
    #: which is the adapter.
    applicability_evidence_status: ApplicabilityEvidenceStatus = (
        ApplicabilityEvidenceStatus.NOT_AVAILABLE
    )
    derivation: ParsedExpression | None = None
    external_rule_expressions: tuple[ParsedExpression, ...] = ()

    normaliser_version: str = NORMALISER_VERSION
    parser_version: str = PARSER_VERSION
    findings: tuple[SourceImportWarning, ...] = ()

    @property
    def applicability_is_semantic(self) -> bool:
        """Whether the applicability expression may be read as a semantic constraint."""
        return self.applicability is not None and self.applicability.is_applicability_constraint


class NormalisationResult(Contract):
    """Everything one import produced after normalisation."""

    form_id: str = Field(min_length=1)
    source_platform: SourcePlatform
    occurrences: tuple[NormalisedOccurrence, ...] = ()
    findings: tuple[SourceImportWarning, ...] = ()
    normaliser_version: str = NORMALISER_VERSION
    parser_version: str = PARSER_VERSION
    applicability_policy_version: str
    normalised_at: datetime

    @model_validator(mode="after")
    def _ids_are_unique(self) -> NormalisationResult:
        ids = [o.occurrence_id for o in self.occurrences]
        if len(set(ids)) != len(ids):
            raise ValueError("normalised occurrence ids must be unique.")
        return self

    def by_id(self, occurrence_id: str) -> NormalisedOccurrence | None:
        for occurrence in self.occurrences:
            if occurrence.occurrence_id == occurrence_id:
                return occurrence
        return None

    def canonical_digest(self) -> str:
        """Deterministic digest excluding runtime-varying fields."""
        return reproducible_digest(self)


def _finding(
    code: str, message: str, *, locator: str, severity: ImportWarningSeverity
) -> SourceImportWarning:
    return SourceImportWarning(
        kind=ImportFindingKind.RECOVERABLE_SOURCE_FORMAT,
        severity=severity,
        code=code,
        message=message,
        locator=locator,
    )


def normalise_occurrence(
    occurrence: SourceOccurrence, *, policy: ApplicabilityPolicy | None = None
) -> NormalisedOccurrence:
    """Normalise one occurrence."""
    findings: list[SourceImportWarning] = []
    locator = occurrence.occurrence_id

    datatype = normalise_datatype(
        platform=occurrence.source_platform,
        native_field_type=occurrence.source_native_field_type,
        native_datatype=occurrence.source_datatype,
        validation_type=(occurrence.source_validation or {}).get("validation_type"),
    )
    if not datatype.recognised:
        findings.append(
            _finding(
                "unrecognised_native_type",
                f"native type {occurrence.source_native_field_type!r} is not in the mapping; "
                "the canonical datatype is unknown and nothing was assumed.",
                locator=locator,
                severity=ImportWarningSeverity.WARNING,
            )
        )

    domain = normalise_response_domain(occurrence.source_response_domain)
    if domain is not None and (domain.has_duplicate_codes or domain.has_duplicate_labels):
        findings.append(
            _finding(
                "duplicate_response_options",
                "the response domain repeats a code or a label; it is retained as authored "
                "rather than de-duplicated.",
                locator=locator,
                severity=ImportWarningSeverity.WARNING,
            )
        )

    unit = normalise_unit(occurrence.source_unit_original)
    if unit is not None and not unit.recognised:
        findings.append(
            _finding(
                "unrecognised_unit",
                f"unit {unit.original!r} is not recognised: {unit.note}",
                locator=locator,
                severity=ImportWarningSeverity.INFO,
            )
        )

    constraints = normalise_constraints(
        validation=occurrence.source_validation,
        required=occurrence.source_requiredness,
        width_decimal=(occurrence.source_validation or {}).get("width_decimal"),
    )
    if constraints.dynamic_bounds:
        findings.append(
            _finding(
                "dynamic_constraint_bound",
                f"validation bound(s) {list(constraints.dynamic_bounds)} are evaluated at "
                "entry time rather than stated as constants; they are well-formed but not "
                "comparable without a data context.",
                locator=locator,
                severity=ImportWarningSeverity.INFO,
            )
        )
    if constraints.unparsed:
        findings.append(
            _finding(
                "unparsed_constraint",
                f"validation bound(s) {list(constraints.unparsed)} are not machine-readable; "
                "they are retained verbatim.",
                locator=locator,
                severity=ImportWarningSeverity.INFO,
            )
        )

    applicability = _parse_applicability(occurrence, findings, locator)
    derivation = _parse_derivation(occurrence, findings, locator)
    external = _parse_external_rules(occurrence)

    return NormalisedOccurrence(
        occurrence_id=occurrence.occurrence_id,
        source_platform=occurrence.source_platform,
        source_order=occurrence.source_order,
        datatype=datatype,
        response_domain=domain,
        unit=unit,
        constraints=constraints,
        applicability_evidence_status=occurrence.applicability_evidence_status,
        applicability=(
            interpret_applicability(applicability, policy=policy)
            if applicability is not None
            else None
        ),
        derivation=derivation,
        external_rule_expressions=external,
        findings=tuple(findings),
    )


def _parse_applicability(
    occurrence: SourceOccurrence,
    findings: list[SourceImportWarning],
    locator: str,
) -> ParsedExpression | None:
    raw = occurrence.source_applicability_raw
    if raw is None:
        return None

    if occurrence.source_platform is SourcePlatform.REDCAP:
        parsed = parse_redcap_expression(raw, kind=ExpressionKind.BRANCHING_LOGIC)
    else:
        condition = (occurrence.platform_profile or {}).get("inline_condition") or {}
        parsed = parse_inline_condition(
            control_item=condition.get("control_item"),
            control_value=condition.get("control_value"),
            raw=raw,
        )

    if parsed is not None and parsed.parse_status is not ExpressionParseStatus.PARSED:
        findings.append(
            _finding(
                f"applicability_{parsed.parse_status.value}",
                f"the applicability expression parsed as {parsed.parse_status.value}: "
                + "; ".join(f.message for f in parsed.parse_findings[:3]),
                locator=locator,
                severity=ImportWarningSeverity.WARNING,
            )
        )
    return parsed


def _parse_derivation(
    occurrence: SourceOccurrence,
    findings: list[SourceImportWarning],
    locator: str,
) -> ParsedExpression | None:
    raw = occurrence.source_derivation_raw
    if raw is None:
        return None

    parsed = (
        parse_redcap_expression(raw, kind=ExpressionKind.CALCULATION)
        if occurrence.source_platform is SourcePlatform.REDCAP
        # OpenClinica calculations use the same dotted-OID expression syntax as rules.
        else parse_openclinica_rule_expression(raw, kind=ExpressionKind.CALCULATION)
    )
    if parsed is not None and parsed.parse_status is not ExpressionParseStatus.PARSED:
        findings.append(
            _finding(
                f"derivation_{parsed.parse_status.value}",
                f"the derivation expression parsed as {parsed.parse_status.value}; the raw "
                "formula is retained.",
                locator=locator,
                severity=ImportWarningSeverity.INFO,
            )
        )
    return parsed


def _parse_external_rules(occurrence: SourceOccurrence) -> tuple[ParsedExpression, ...]:
    """Parse any external rule expressions carried in the platform profile."""
    profile = occurrence.platform_profile or {}
    expressions = profile.get("external_rule_expressions") or []
    parsed = [
        result
        for expression in expressions
        if (result := parse_openclinica_rule_expression(str(expression))) is not None
    ]
    return tuple(parsed)


def normalise_import(
    result: CanonicalImportResult, *, policy: ApplicabilityPolicy | None = None
) -> NormalisationResult:
    """Normalise every occurrence in one import result."""
    active = policy or ApplicabilityPolicy()
    occurrences = tuple(
        normalise_occurrence(occurrence, policy=active) for occurrence in result.occurrences
    )

    findings: list[SourceImportWarning] = []
    if active.defers_every_gating_role():
        findings.append(
            SourceImportWarning(
                kind=ImportFindingKind.UNSUPPORTED_SOURCE_FEATURE,
                severity=ImportWarningSeverity.INFO,
                code="applicability_semantics_deferred",
                message=(
                    "expressions were parsed syntactically only. No gating expression has "
                    "been read as a semantic applicability constraint, because this run was "
                    "configured with the deferred reading rather than the specification's "
                    "(design decision DL-048)."
                ),
                locator=result.form_id,
            )
        )

    return NormalisationResult(
        form_id=result.form_id,
        source_platform=result.source_platform,
        occurrences=occurrences,
        findings=tuple(findings),
        applicability_policy_version=active.version,
        normalised_at=datetime.now(UTC),
    )
