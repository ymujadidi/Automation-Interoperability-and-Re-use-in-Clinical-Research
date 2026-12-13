"""Load the OVG reference workbook into a validated, immutable model.

The workbook is authority and is never modified. Loading is: read the tables, parse them
into typed objects, validate the content, check framework compatibility, build the binding,
then check policy references against what was actually loaded.

Order matters. Compatibility is checked before policy, because a policy reference to D4's
states is meaningless if the workbook's dimension set is not the one this code implements.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from ovg_crf_mapper.config.settings import Settings, get_settings
from ovg_crf_mapper.reference_model.checksum import workbook_checksum
from ovg_crf_mapper.reference_model.exceptions import (
    WorkbookStructureError,
    WorkbookValidationError,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import (
    CorrespondenceRule,
    CoverageGapDecision,
    DecisionOutcomeEntry,
    Dimension,
    FrameworkRelease,
    ModuleEntry,
    ReferenceModelBinding,
    ReferenceModelManifest,
    SemanticLinkType,
    Severity,
    SourceProfileMappingEntry,
    StandardItem,
    StatusEntry,
    TransformationRule,
    ValidationFinding,
    ValidationReport,
    ValueSet,
)
from ovg_crf_mapper.reference_model.validators import (
    check_dimension_compatibility,
    validate_content,
    validate_policy_references,
)
from ovg_crf_mapper.reference_model.workbook_schema import WorkbookTables, read_workbook_tables

__all__ = ["LOADER_VERSION", "build_manifest", "load_reference_model"]

#: Version of the loading and parsing behaviour, distinct from the package version, so a
#: change in how the workbook is interpreted is visible in every audit record.
LOADER_VERSION = "1.0.0"

#: Dimension condition cells separate alternatives inconsistently in 1.7-RC1: some use
#: " or ", one uses "/". Both are accepted for validation; the inconsistency is reported.
_STATE_SEPARATORS = re.compile(r"\s*/\s*|\s+or\s+|\s*\|\s*|\s*,\s*")

#: A condition cell meaning "no constraint on this dimension".
_WILDCARD = "any"

#: Status words that mark a release as not yet a dated freeze.
_UNFROZEN_MARKERS = ("pending", "candidate", "draft", "reserved")

_DIMENSION_CONDITION_COLUMNS = ("D1", "D2", "D3", "D4", "D5", "D6")


def _split_states(text: str) -> frozenset[str]:
    return frozenset(part.strip() for part in _STATE_SEPARATORS.split(text) if part.strip())


def _int_or_none(text: str | None) -> int | None:
    if text is None:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


# --------------------------------------------------------------------------------------
# Row parsing
# --------------------------------------------------------------------------------------


def _require(row: Mapping[str, str | None], column: str, sheet: str, index: int) -> str:
    value = row.get(column)
    if value is None:
        raise WorkbookStructureError(
            f"sheet {sheet!r} row {index}: required column {column!r} is empty."
        )
    return value


def _parse_releases(rows: Sequence[Mapping[str, str | None]]) -> tuple[FrameworkRelease, ...]:
    return tuple(
        FrameworkRelease(
            version=_require(row, "version", "Framework_Version", i),
            date=row.get("date"),
            status=_require(row, "status", "Framework_Version", i),
            change=row.get("change"),
            author=row.get("author"),
        )
        for i, row in enumerate(rows, start=1)
    )


def _parse_modules(rows: Sequence[Mapping[str, str | None]]) -> tuple[ModuleEntry, ...]:
    return tuple(
        ModuleEntry(
            module_code=_require(row, "module_code", "Module_Catalogue", i),
            module=_require(row, "module", "Module_Catalogue", i),
            description=row.get("description"),
            applicable_scope=row.get("applicable_scope"),
            declared_items=_int_or_none(row.get("items")),
            indicative_evidence_fields=row.get("indicative_evidence_fields"),
        )
        for i, row in enumerate(rows, start=1)
    )


def _parse_items(rows: Sequence[Mapping[str, str | None]]) -> tuple[StandardItem, ...]:
    items = []
    for i, row in enumerate(rows, start=1):
        items.append(
            StandardItem(
                standard_id=_require(row, "standard_id", "Standard_Items", i),
                module=_require(row, "module", "Standard_Items", i),
                item_kind=_require(row, "item_kind", "Standard_Items", i),
                canonical_name=_require(row, "canonical_name", "Standard_Items", i),
                preferred_label=_require(row, "preferred_label", "Standard_Items", i),
                definition=_require(row, "definition", "Standard_Items", i),
                role=_require(row, "role", "Standard_Items", i),
                domain=_require(row, "domain", "Standard_Items", i),
                domain_secondary=row.get("domain_secondary"),
                intent=_require(row, "intent", "Standard_Items", i),
                subject=row.get("subject"),
                observation_mode=row.get("observation_mode"),
                datatype=_require(row, "datatype", "Standard_Items", i),
                value_set=_require(row, "value_set", "Standard_Items", i),
                unit=row.get("unit"),
                temporal_frame=row.get("temporal_frame"),
                temporal_reference=row.get("temporal_reference"),
                applicability=row.get("applicability"),
                value_constraints=row.get("value_constraints"),
                external_alignment=row.get("external_alignment"),
                transformation_guidance=row.get("transformation_guidance"),
                curation_notes=row.get("curation_notes"),
                item_status=_require(row, "item_status", "Standard_Items", i),
                evidence_basis=row.get("evidence_basis"),
                indicative_evidence_fields=row.get("indicative_evidence_fields"),
                evidence_studies=row.get("evidence_studies"),
                evidence_forms=row.get("evidence_forms"),
                example_source_fields_indicative=row.get("example_source_fields_indicative"),
                match_pattern=row.get("match_pattern"),
                match_pattern_use=row.get("match_pattern_use"),
                dimension_review_status=row.get("dimension_review_status"),
            )
        )
    return tuple(items)


def _parse_value_sets(rows: Sequence[Mapping[str, str | None]]) -> tuple[ValueSet, ...]:
    value_sets = []
    for i, row in enumerate(rows, start=1):
        raw = _require(row, "values", "Value_Sets", i)
        # Only semicolon-separated cells enumerate members. Cells such as "decimal degC"
        # describe an open set, and splitting them would invent members that do not exist.
        members = (
            tuple(part.strip() for part in raw.split(";") if part.strip()) if ";" in raw else ()
        )
        value_sets.append(
            ValueSet(
                value_set_id=_require(row, "value_set_id", "Value_Sets", i),
                name=_require(row, "name", "Value_Sets", i),
                values_raw=raw,
                values=members,
                use=row.get("use"),
                mapping_notes=row.get("mapping_notes"),
            )
        )
    return tuple(value_sets)


def _parse_dimensions(rows: Sequence[Mapping[str, str | None]]) -> tuple[Dimension, ...]:
    dimensions = []
    for i, row in enumerate(rows, start=1):
        verdicts = _require(row, "adjudicator_verdicts", "Dimensions", i)
        dimensions.append(
            Dimension(
                dimension_id=_require(row, "dimension", "Dimensions", i),
                name=_require(row, "name", "Dimensions", i),
                reference_property=row.get("reference_property"),
                permitted_states=_split_states(verdicts),
                verdicts_raw=verdicts,
                verdict_meaning=row.get("verdict_meaning"),
                role_in_correspondence=row.get("role_in_correspondence"),
                typical_evidence=row.get("typical_evidence"),
            )
        )
    return tuple(dimensions)


def _parse_correspondence_rules(
    rows: Sequence[Mapping[str, str | None]], findings: list[ValidationFinding]
) -> tuple[CorrespondenceRule, ...]:
    rules = []
    for i, row in enumerate(rows, start=1):
        name = _require(row, "relation_or_outcome", "Correspondence_Rules", i)
        rule_type = _require(row, "type", "Correspondence_Rules", i)
        raw = {column: row.get(column) for column in _DIMENSION_CONDITION_COLUMNS}

        parsed: dict[str, frozenset[str]] = {}
        wildcards: set[str] = set()
        separators_used: set[str] = set()
        if rule_type.casefold() == "correspondence":
            for column, text in raw.items():
                if text is None:
                    continue
                if text.strip().casefold() == _WILDCARD:
                    wildcards.add(column)
                    continue
                if " or " in text:
                    separators_used.add("' or '")
                if "/" in text:
                    separators_used.add("'/'")
                parsed[column] = _split_states(text)

            # The inconsistency is across a rule's cells, not inside one: closeMatch lists
            # D3 with " or " and D4 with "/". Both parse, but a reader comparing rules could
            # reasonably take the difference for a semantic one.
            if len(separators_used) > 1:
                findings.append(
                    ValidationFinding(
                        severity=Severity.WARNING,
                        code="mixed_state_separators",
                        message=(
                            f"rule {name!r} separates alternative states inconsistently, "
                            f"using {sorted(separators_used)} across its dimension "
                            "conditions. Both are accepted; the inconsistency is reported "
                            "rather than normalised in the workbook."
                        ),
                        locator=f"Correspondence_Rules::{name}",
                    )
                )

        rules.append(
            CorrespondenceRule(
                relation_or_outcome=name,
                rule_type=rule_type,
                dimension_conditions_raw=raw,
                parsed_conditions=parsed,
                wildcard_dimensions=frozenset(wildcards),
                d4q_condition_raw=row.get("D4_decisive_mismatch"),
                additional_rule=row.get("additional_rule"),
                unknown_handling=row.get("unknown_handling"),
                logic_expression=row.get("logic_expression"),
            )
        )
    return tuple(rules)


def _parse_transformation_rules(
    rows: Sequence[Mapping[str, str | None]],
) -> tuple[TransformationRule, ...]:
    return tuple(
        TransformationRule(
            rule_id=_require(row, "rule_id", "Transformation_Rules", i),
            transform_kind=_require(row, "transform_kind", "Transformation_Rules", i),
            source=row.get("source"),
            target=row.get("target"),
            rule=_require(row, "rule", "Transformation_Rules", i),
            applicability=row.get("applicability"),
            preconditions=row.get("preconditions"),
            precondition_evidence=row.get("precondition_evidence"),
            reversible=row.get("reversible"),
            information_loss=row.get("information_loss"),
            risk=row.get("risk"),
            rule_status=_require(row, "rule_status", "Transformation_Rules", i),
        )
        for i, row in enumerate(rows, start=1)
    )


def _parse_semantic_link_types(
    rows: Sequence[Mapping[str, str | None]],
) -> tuple[SemanticLinkType, ...]:
    links = []
    for i, row in enumerate(rows, start=1):
        axis_raw = _require(row, "axis", "Semantic_Link_Types", i)
        # Axes are authored with an ordinal prefix ("1 correspondence"). The prefix is
        # presentation; the axis name is what downstream code matches on.
        axis = re.sub(r"^\s*\d+\s*", "", axis_raw).strip().casefold()
        links.append(
            SemanticLinkType(
                axis=axis,
                axis_raw=axis_raw,
                value=_require(row, "value", "Semantic_Link_Types", i),
                direction=row.get("direction"),
                meaning=row.get("meaning"),
                authority_required=row.get("authority_required"),
            )
        )
    return tuple(links)


def _select_effective_release(
    releases: Sequence[FrameworkRelease], findings: list[ValidationFinding]
) -> FrameworkRelease:
    """Determine which release row describes the workbook's current content.

    ``Framework_Version`` has no explicit "current" or "frozen" column, so the status must
    be read from prose. That is a workbook gap, reported here rather than hidden.

    A row is a candidate when it is neither superseded nor a reserved placeholder for a
    freeze that has not happened.
    """
    findings.append(
        ValidationFinding(
            severity=Severity.INFO,
            code="framework_status_interpreted_from_prose",
            message=(
                "Framework_Version carries no machine-readable current-release or frozen "
                "flag, so both are interpreted from the status text. A future workbook "
                "should publish them explicitly."
            ),
            locator="Framework_Version",
        )
    )

    candidates = [r for r in releases if not r.is_superseded and not r.is_reserved]
    if not candidates:
        raise WorkbookValidationError(
            "Framework_Version contains no current release: every row is superseded or "
            "reserved. The workbook does not state which version its content represents."
        )
    if len(candidates) > 1:
        findings.append(
            ValidationFinding(
                severity=Severity.WARNING,
                code="ambiguous_current_release",
                message=(
                    "Framework_Version has more than one non-superseded, non-reserved row "
                    f"({[r.version for r in candidates]}). The last is taken as current."
                ),
                locator="Framework_Version",
            )
        )
    return candidates[-1]


def _is_frozen(release: FrameworkRelease) -> bool:
    """Whether a release is a dated freeze.

    Requires a date and a status free of any marker that says the freeze has not happened.
    1.7-RC1 is dated but reads ``FINAL CONTENT CANDIDATE - HUMAN FREEZE PENDING``, so it is
    not frozen (DL-009).
    """
    if release.date is None:
        return False
    status = release.status.casefold()
    return not any(marker in status for marker in _UNFROZEN_MARKERS)


# --------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------


def load_reference_model(
    path: str | Path,
    *,
    settings: Settings | None = None,
    tables: WorkbookTables | None = None,
    sheet_names: Sequence[str] | None = None,
) -> LoadedReferenceModel:
    """Load, validate, and bind one reference workbook.

    ``tables`` and ``sheet_names`` allow a test to supply pre-read tables without a file on
    disk. When they are given, ``path`` is still used for the checksum and provenance.

    Raises:
        WorkbookStructureError: the workbook could not be parsed into the expected tables.
        WorkbookValidationError: the content is internally inconsistent.
        FrameworkCompatibilityError: the workbook describes a different framework.
        PolicyReferenceError: configured policy names a value the workbook lacks.
    """
    active_settings = settings if settings is not None else get_settings()
    workbook_path = Path(path)

    if tables is None:
        tables, discovered = read_workbook_tables(workbook_path)
        sheet_names = discovered
    sheets_present = tuple(sheet_names or ())

    findings: list[ValidationFinding] = []

    releases = _parse_releases(tables["Framework_Version"])
    modules = _parse_modules(tables["Module_Catalogue"])
    items = _parse_items(tables["Standard_Items"])
    value_sets = _parse_value_sets(tables["Value_Sets"])
    dimensions = _parse_dimensions(tables["Dimensions"])
    correspondence_rules = _parse_correspondence_rules(tables["Correspondence_Rules"], findings)
    transformation_rules = _parse_transformation_rules(tables["Transformation_Rules"])
    semantic_link_types = _parse_semantic_link_types(tables["Semantic_Link_Types"])

    item_statuses = tuple(
        StatusEntry(
            value=_require(row, "item_status", "Item_Statuses", i), meaning=row.get("meaning")
        )
        for i, row in enumerate(tables["Item_Statuses"], start=1)
    )
    link_statuses = tuple(
        StatusEntry(
            value=_require(row, "link_status", "Link_Statuses", i), meaning=row.get("meaning")
        )
        for i, row in enumerate(tables["Link_Statuses"], start=1)
    )
    decision_outcomes = tuple(
        DecisionOutcomeEntry(
            stage=_require(row, "stage", "Decision_Outcomes", i),
            outcome=_require(row, "outcome", "Decision_Outcomes", i),
            meaning=row.get("meaning"),
            denominator=row.get("denominator"),
        )
        for i, row in enumerate(tables["Decision_Outcomes"], start=1)
    )
    source_profile_mappings = tuple(
        SourceProfileMappingEntry(
            canonical_attribute=_require(row, "canonical_attribute", "Source_Profile_Mapping", i),
            semantic_purpose=row.get("semantic purpose"),
            redcap_source=row.get("REDCap source"),
            openclinica3_source=row.get("OpenClinica 3 source"),
            normalisation_caution=row.get("normalisation / caution"),
        )
        for i, row in enumerate(tables["Source_Profile_Mapping"], start=1)
    )
    coverage_gap_decisions = tuple(
        CoverageGapDecision(
            evidence_or_gap=_require(row, "evidence / gap", "Coverage_Gap_Decisions", i),
            development_evidence=row.get("development evidence"),
            decision=_require(row, "decision", "Coverage_Gap_Decisions", i),
            handling=row.get("reference item(s) / handling"),
            rationale=row.get("rationale"),
        )
        for i, row in enumerate(tables["Coverage_Gap_Decisions"], start=1)
    )

    classification = tables["Classification_Vocab"]
    roles = frozenset(r["value"] for r in classification if r.get("axis") == "role" and r["value"])
    domains = frozenset(
        r["value"] for r in classification if r.get("axis") == "domain" and r["value"]
    )
    intents = frozenset(
        r["value"] for r in classification if r.get("axis") == "intent" and r["value"]
    )
    for axis_name, values in (("role", roles), ("domain", domains), ("intent", intents)):
        if not values:
            raise WorkbookValidationError(
                f"Classification_Vocab defines no values for axis {axis_name!r}."
            )

    # Framework compatibility before anything that depends on the framework being ours.
    compatibility_base = check_dimension_compatibility(
        frozenset(dimension.dimension_id for dimension in dimensions)
    )

    content_report = validate_content(
        items=items,
        modules=modules,
        value_sets=value_sets,
        dimensions=dimensions,
        correspondence_rules=correspondence_rules,
        transformation_rule_ids=[rule.rule_id for rule in transformation_rules],
        semantic_link_types=semantic_link_types,
        item_statuses=item_statuses,
        link_statuses=link_statuses,
        roles=roles,
        domains=domains,
        intents=intents,
    )

    effective = _select_effective_release(releases, findings)
    report = ValidationReport(findings=(*findings, *content_report.findings))
    if not report.ok:
        raise WorkbookValidationError(
            f"reference workbook failed content validation ({report.summary()}): "
            + "; ".join(f"[{f.code}] {f.message}" for f in report.errors[:5]),
            report=report,
        )

    binding = ReferenceModelBinding(
        framework_version=effective.version,
        framework_status=effective.status,
        framework_frozen=_is_frozen(effective),
        workbook_checksum=workbook_checksum(workbook_path),
        workbook_path=str(workbook_path),
        loaded_at=datetime.now(UTC),
        loader_version=LOADER_VERSION,
        compatibility=compatibility_base,
    )

    model = LoadedReferenceModel(
        binding=binding,
        report=report,
        releases=releases,
        modules=modules,
        items=items,
        value_sets=value_sets,
        dimensions=dimensions,
        correspondence_rules=correspondence_rules,
        transformation_rules=transformation_rules,
        semantic_link_types=semantic_link_types,
        decision_outcomes=decision_outcomes,
        item_statuses=item_statuses,
        link_statuses=link_statuses,
        source_profile_mappings=source_profile_mappings,
        coverage_gap_decisions=coverage_gap_decisions,
        roles=roles,
        domains=domains,
        intents=intents,
        executable_transformation_rule_statuses=frozenset(
            active_settings.semantic.executable_transformation_rule_statuses
        ),
        sheets_present=sheets_present,
    )

    checked = validate_policy_references(model, active_settings)
    bound_compatibility = compatibility_base.model_copy(
        update={
            "policy_references_checked": checked,
            "policy_version": active_settings.semantic.policy_version,
        }
    )
    return LoadedReferenceModel(
        **{
            **{
                name: getattr(model, name) for name in model.__dataclass_fields__ if name != "index"
            },
            "binding": binding.model_copy(update={"compatibility": bound_compatibility}),
        }
    )


def build_manifest(model: LoadedReferenceModel) -> ReferenceModelManifest:
    """Machine-readable summary of a loaded model."""
    non_executable = model.non_executable_rules()
    return ReferenceModelManifest(
        binding=model.binding,
        item_count=len(model.items),
        module_count=len(model.modules),
        value_set_count=len(model.value_sets),
        dimension_count=len(model.dimensions),
        correspondence_rule_count=len(model.correspondence_rules),
        transformation_rule_count=len(model.transformation_rules),
        executable_transformation_rule_count=len(model.transformation_rules) - len(non_executable),
        non_executable_transformation_rules=tuple(rule.rule_id for rule in non_executable),
        role_count=len(model.roles),
        domain_count=len(model.domains),
        intent_count=len(model.intents),
        sheets_present=model.sheets_present,
        findings=model.report,
    )
