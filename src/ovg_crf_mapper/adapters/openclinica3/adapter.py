"""The OpenClinica 3 CRF importer.

Deterministic, and tolerant of the template variation the repository actually contains:
``*``-suffixed headers, a multi-row ``CRF`` version-history block, reusable response labels,
and legacy ``.xls`` alongside ``.xlsx``.

External Rule/RuleAssignment XML is optional throughout. Its absence never fails an import,
and a file that fails to parse is never turned into evidence that no rule exists.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ovg_crf_mapper.adapters.base import (
    FindingCollector,
    SourceImportError,
    describe_artefact,
)
from ovg_crf_mapper.adapters.openclinica3.columns import DECLARED_COLUMNS
from ovg_crf_mapper.adapters.openclinica3.inline_conditions import (
    parse_simple_conditional_display,
)
from ovg_crf_mapper.adapters.openclinica3.package_status import (
    applicability_status_for_item,
    decide_rule_artifact_status,
)
from ovg_crf_mapper.adapters.openclinica3.response_labels import build_response_label_registry
from ovg_crf_mapper.adapters.openclinica3.rules_xml import parse_rule_files
from ovg_crf_mapper.adapters.openclinica3.version_history import interpret_version_history
from ovg_crf_mapper.adapters.openclinica3.workbook_reader import read_crf_workbook
from ovg_crf_mapper.adapters.profile_mapping import resolve_profile_mapping
from ovg_crf_mapper.adapters.redcap.choices import normalise_text
from ovg_crf_mapper.contracts.base import SourceImportWarning
from ovg_crf_mapper.contracts.enums import (
    ExternalRulesExpected,
    ImportFindingKind,
    ImportWarningSeverity,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult, EvidenceAvailability
from ovg_crf_mapper.contracts.source_occurrence import (
    SourceOccurrence,
    SourceProvenanceRef,
    ValueDomain,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.provenance.hashing import hash_file
from ovg_crf_mapper.provenance.identifiers import occurrence_id
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = ["ADAPTER_VERSION", "OpenClinica3Adapter"]

ADAPTER_VERSION = "openclinica3-1.0.0"

_TRUTHY = frozenset({"1", "y", "yes", "true"})
_CALCULATION_TYPES = frozenset({"calculation", "group-calculation"})


class OpenClinica3Adapter:
    """Imports an OpenClinica 3 CRF template, with optional rule XML."""

    platform = SourcePlatform.OPENCLINICA3

    def can_handle(self, package: SourcePackage) -> bool:
        return package.source_platform is SourcePlatform.OPENCLINICA3

    def validate_package(self, package: SourcePackage) -> tuple[SourceImportWarning, ...]:
        findings = FindingCollector()
        if not package.primary_crf_file.is_file():
            findings.add(
                ImportFindingKind.RECOVERABLE_SOURCE_FORMAT,
                ImportWarningSeverity.HIGH,
                "source_file_missing",
                f"CRF template not found: {package.primary_crf_file}",
                locator=str(package.primary_crf_file),
            )
        for rule_file in package.optional_rule_files:
            if not rule_file.is_file():
                findings.add(
                    ImportFindingKind.MISSING_EXPECTED_ARTEFACT,
                    ImportWarningSeverity.HIGH,
                    "rule_file_missing",
                    f"a rule file was named in the package but does not exist: {rule_file}",
                    locator=str(rule_file),
                )
        return findings.findings

    def import_package(
        self, package: SourcePackage, *, model: LoadedReferenceModel
    ) -> CanonicalImportResult:
        path = package.primary_crf_file
        findings = FindingCollector()

        content = read_crf_workbook(path)
        if content.is_legacy_encoding:
            findings.add(
                ImportFindingKind.ENCODING,
                ImportWarningSeverity.WARNING,
                "legacy_single_byte_codepage",
                f"{path.name} declares codepage {content.codepage} "
                f"({content.declared_encoding}), a legacy single-byte encoding. Text was "
                "decoded using the declared codepage; no character was substituted.",
                locator=path.name,
            )

        item_rows = list(content.rows("Items"))
        if not item_rows:
            raise SourceImportError(f"{path.name}: the Items sheet has no data rows.")

        resolution = resolve_profile_mapping(
            model=model,
            platform=SourcePlatform.OPENCLINICA3,
            available_columns=content.columns("Items"),
            fallbacks=DECLARED_COLUMNS,
        )
        self._report_mapping(resolution, findings, path.name)

        history = interpret_version_history(content.rows("CRF"), fallback_name=path.stem)
        if history.lineage_crf_names:
            findings.add(
                ImportFindingKind.SOURCE_INCONSISTENCY,
                ImportWarningSeverity.INFO,
                "crf_sheet_names_other_crfs",
                f"the CRF sheet names {list(history.lineage_crf_names)} in addition to "
                f"{history.crf_name!r}. Those rows are retained as lineage provenance, not as "
                "versions of this CRF.",
                locator=f"{path.name}::CRF",
            )

        registry = build_response_label_registry(item_rows)
        for definition in registry.conflicts:
            findings.add(
                ImportFindingKind.SOURCE_INCONSISTENCY,
                ImportWarningSeverity.HIGH,
                "response_label_conflict",
                f"response label {definition.label!r} is defined more than once with "
                f"different options: {list(definition.conflicting_definitions)}. The first "
                "definition was used; the conflict is not resolved.",
                locator=f"{path.name}::Items",
            )
        for definition in registry.unresolved:
            findings.add(
                ImportFindingKind.SOURCE_INCONSISTENCY,
                ImportWarningSeverity.HIGH,
                "response_label_unresolved",
                f"response label {definition.label!r} is referenced by "
                f"{list(definition.referenced_by_items)} but defined nowhere in this CRF. No "
                "value domain was constructed for those items.",
                locator=f"{path.name}::Items",
            )

        rule_results = parse_rule_files(list(package.optional_rule_files))
        for result in rule_results:
            if not result.parsed:
                findings.add(
                    ImportFindingKind.RECOVERABLE_SOURCE_FORMAT,
                    ImportWarningSeverity.HIGH,
                    "rule_file_parse_failed",
                    f"{result.path} was supplied but could not be parsed: {result.error} "
                    "The CRF was imported. A failure to parse is not evidence that no rule "
                    "exists.",
                    locator=result.path,
                )

        status = decide_rule_artifact_status(
            files_supplied=len(package.optional_rule_files),
            files_parsed=sum(1 for r in rule_results if r.parsed),
            expected=package.external_rules_expected,
        )
        self._report_rule_status(status, package, findings, path.name)

        targeted: dict[str, list[str]] = {}
        for result in rule_results:
            if not result.parsed:
                continue
            for assignment in result.assignments:
                item = assignment.target_item_name
                if item:
                    targeted.setdefault(item, []).extend(assignment.rule_oids or [result.path])

        sections = {
            row.get("SECTION_LABEL"): row
            for row in content.rows("Sections")
            if row.get("SECTION_LABEL")
        }
        groups = {
            row.get("GROUP_LABEL"): row for row in content.rows("Groups") if row.get("GROUP_LABEL")
        }

        checksum = hash_file(path)
        occurrences: list[SourceOccurrence] = []
        inline_count = 0

        for index, row in enumerate(item_rows, start=1):
            occurrence, has_inline = self._build_occurrence(
                row=row,
                index=index,
                package=package,
                path=path,
                checksum=checksum,
                history=history,
                registry=registry,
                sections=sections,
                groups=groups,
                targeted=targeted,
                status=status,
                columns=content.columns("Items"),
                findings=findings,
            )
            occurrences.append(occurrence)
            inline_count += int(has_inline)

        artefacts = [describe_artefact(path, "crf", declared_encoding=content.declared_encoding)]
        for rule_file, result in zip(package.optional_rule_files, rule_results, strict=True):
            if rule_file.is_file():
                artefacts.append(describe_artefact(rule_file, "rules_xml", parsed=result.parsed))

        return CanonicalImportResult(
            subject_scope=package.subject_scope,
            package=package,
            source_platform=SourcePlatform.OPENCLINICA3,
            study_id=package.study_id,
            form_id=history.crf_name,
            form_version=history.current_version or package.form_version,
            occurrences=tuple(occurrences),
            artefacts=tuple(artefacts),
            evidence=EvidenceAvailability(
                external_rules_expected=package.external_rules_expected,
                rule_artifact_status=status.status,
                rule_files_supplied=status.files_supplied,
                rule_files_parsed=status.files_parsed,
                inline_applicability_present=inline_count > 0,
                occurrences_with_applicability=inline_count + len(targeted),
                default_applicability_status=applicability_status_for_item(
                    has_inline_condition=False,
                    has_external_assignment=False,
                    package=status,
                ),
            ),
            findings=findings.findings,
            profile_mapping=resolution.model_dump(mode="json"),
            platform_profile={
                "workbook_format": content.format,
                "declared_encoding": content.declared_encoding,
                "codepage": content.codepage,
                "sheets_present": list(content.sheet_names),
                "version_history": history.model_dump(mode="json"),
                "response_labels": registry.model_dump(mode="json"),
                "rule_files": [r.model_dump(mode="json") for r in rule_results],
                "sections": [dict(row) for row in content.rows("Sections")],
                "groups": [dict(row) for row in content.rows("Groups")],
            },
            adapter_version=ADAPTER_VERSION,
            imported_at=datetime.now(UTC),
        )

    # -- helpers -----------------------------------------------------------------------

    def _report_mapping(self, resolution: Any, findings: FindingCollector, source: str) -> None:
        for attribute in resolution.attributes:
            if attribute.agrees_with_declared is False:
                findings.add(
                    ImportFindingKind.PROFILE_MAPPING,
                    ImportWarningSeverity.INFO,
                    "profile_mapping_disagreement",
                    f"{attribute.canonical_attribute}: Source_Profile_Mapping resolved to "
                    f"{list(attribute.matched_hints)}; the declared OpenClinica profile "
                    f"specifies {list(attribute.declared_columns)}, which was used.",
                    locator=f"Source_Profile_Mapping::{attribute.canonical_attribute}",
                )
        if resolution.unresolved:
            findings.add(
                ImportFindingKind.PROFILE_MAPPING,
                ImportWarningSeverity.INFO,
                "profile_mapping_unresolved",
                f"canonical attribute(s) {list(resolution.unresolved)} have no column in this "
                "CRF template.",
                locator=source,
            )

    def _report_rule_status(
        self,
        status: Any,
        package: SourcePackage,
        findings: FindingCollector,
        source: str,
    ) -> None:
        """Report the rule-artefact state, distinguishing absence from unavailability."""
        if status.expected_but_absent:
            findings.add(
                ImportFindingKind.MISSING_EXPECTED_ARTEFACT,
                ImportWarningSeverity.HIGH,
                "expected_rule_files_not_supplied",
                "the source package states external_rules_expected=true but no rule file was "
                "supplied. The CRF was imported; behavioural evidence that was expected to "
                "exist is missing, and no item may be read as unconditional.",
                locator=source,
            )
        elif status.files_supplied == 0 and package.external_rules_expected is (
            ExternalRulesExpected.UNKNOWN
        ):
            findings.add(
                ImportFindingKind.MISSING_OPTIONAL_ARTEFACT,
                ImportWarningSeverity.INFO,
                "rule_files_not_supplied_expectation_unknown",
                "no external rule file was supplied and the source owner has made no "
                "statement about whether any exists. Applicability evidence is recorded as "
                "unavailable, not absent.",
                locator=source,
            )
        elif status.files_supplied == 0 and package.declares_no_external_rules:
            findings.add(
                ImportFindingKind.MISSING_OPTIONAL_ARTEFACT,
                ImportWarningSeverity.INFO,
                "no_external_rules_expected",
                "the source owner confirms that no external rules are used. Items with no "
                "inline condition are recorded as none_encoded_in_supplied_sources.",
                locator=source,
            )

    def _build_occurrence(
        self,
        *,
        row: Mapping[str, str | None],
        index: int,
        package: SourcePackage,
        path: Path,
        checksum: str,
        history: Any,
        registry: Any,
        sections: dict[str | None, Any],
        groups: dict[str | None, Any],
        targeted: dict[str, list[str]],
        status: Any,
        columns: tuple[str, ...],
        findings: FindingCollector,
    ) -> tuple[SourceOccurrence, bool]:
        item_name = row.get("ITEM_NAME")
        if not item_name:
            raise SourceImportError(
                f"{path.name}::Items row {index}: ITEM_NAME is empty. Every occurrence needs a "
                "stable local identifier."
            )

        section_label = row.get("SECTION_LABEL")
        section_row = sections.get(section_label)
        group_label = row.get("GROUP_LABEL")
        group_row = groups.get(group_label)

        response_label = row.get("RESPONSE_LABEL")
        definition = registry.get(response_label)
        domain: ValueDomain | None = definition.to_value_domain() if definition else None

        response_type = row.get("RESPONSE_TYPE")
        calculation = row.get("RESPONSE_VALUES_OR_CALCULATIONS")
        is_calculation = (response_type or "").casefold() in _CALCULATION_TYPES
        if is_calculation:
            # For a calculation the values column holds a formula, not codes. Keeping the
            # domain would present an expression as a value set.
            domain = None

        condition = parse_simple_conditional_display(row.get("SIMPLE_CONDITIONAL_DISPLAY"))
        if condition is not None and not condition.well_formed:
            findings.add(
                ImportFindingKind.RECOVERABLE_SOURCE_FORMAT,
                ImportWarningSeverity.WARNING,
                "malformed_conditional_display",
                f"{item_name}: SIMPLE_CONDITIONAL_DISPLAY does not have the expected "
                "CONTROL_ITEM,VALUE,MESSAGE shape. The cell is retained verbatim and no "
                "condition was inferred from it.",
                locator=f"{path.name}::Items::{item_name}",
                original_value=condition.raw,
            )

        has_inline = condition is not None and condition.expresses_equality
        external_rules = targeted.get(item_name, [])

        platform_profile: dict[str, Any] = {
            "response_type": response_type,
            "data_type": row.get("DATA_TYPE"),
            "response_label": response_label,
            "response_label_is_reused": bool(definition and definition.is_reused),
            "item_display_status": row.get("ITEM_DISPLAY_STATUS"),
            "phi": row.get("PHI"),
            "column_number": row.get("COLUMN_NUMBER"),
            "page_number": row.get("PAGE_NUMBER"),
            "question_number": row.get("QUESTION_NUMBER"),
            "parent_item": row.get("PARENT_ITEM"),
            "header": row.get("HEADER"),
            "subheader": row.get("SUBHEADER"),
            "section": dict(section_row) if section_row else None,
            "group": dict(group_row) if group_row else None,
            "group_display_status": (group_row or {}).get("GROUP_DISPLAY_STATUS"),
            "group_repeat_number": (group_row or {}).get("GROUP_REPEAT_NUMBER"),
            "group_repeat_max": (group_row or {}).get("GROUP_REPEAT_MAX"),
            "inline_condition": condition.model_dump(mode="json") if condition else None,
            "external_rule_refs": external_rules,
            "crf_version": history.current_version,
        }

        left_text = row.get("LEFT_ITEM_TEXT")
        validation = {
            key: value
            for key, value in (
                ("validation", row.get("VALIDATION")),
                ("validation_error_message", row.get("VALIDATION_ERROR_MESSAGE")),
                ("width_decimal", row.get("WIDTH_DECIMAL")),
            )
            if value
        }

        occurrence = SourceOccurrence(
            occurrence_id=occurrence_id(
                source_platform=SourcePlatform.OPENCLINICA3,
                study_id=package.study_id,
                source_form=history.crf_name,
                source_form_version=history.current_version,
                source_section=section_label,
                source_group=group_label,
                source_component_id=item_name,
            ),
            source_platform=SourcePlatform.OPENCLINICA3,
            source_study=package.study_id,
            source_form=history.crf_name,
            source_form_version=history.current_version,
            source_section=(section_row or {}).get("SECTION_TITLE") or section_label,
            source_group=group_label,
            source_group_layout=(group_row or {}).get("GROUP_LAYOUT"),
            source_order=index,
            source_component_id=item_name,
            source_text_original=left_text,
            source_text_normalised=normalise_text(left_text),
            source_description=row.get("DESCRIPTION_LABEL"),
            source_instruction=row.get("RIGHT_ITEM_TEXT"),
            source_native_field_type=response_type,
            source_response_type=response_type,
            source_datatype=row.get("DATA_TYPE"),
            source_response_domain=domain,
            source_platform_codes=(
                ()
                if is_calculation or not definition or not definition.values_text
                else tuple(v.strip() for v in definition.values_text.split(",") if v.strip())
            ),
            source_unit_original=row.get("UNITS"),
            source_validation=validation,
            source_applicability_raw=condition.raw if condition else None,
            # Stage 4 parses it. Stage 3 keeps the raw cell and its structured parts.
            applicability_evidence_status=applicability_status_for_item(
                has_inline_condition=has_inline,
                has_external_assignment=bool(external_rules),
                package=status,
            ),
            rule_artifact_status=status.status,
            source_requiredness=(
                (row.get("REQUIRED") or "").strip().casefold() in _TRUTHY
                if row.get("REQUIRED")
                else None
            ),
            source_derivation_raw=calculation if is_calculation else None,
            source_repeat_context=(group_row or {}).get("GROUP_LAYOUT"),
            source_display_status=row.get("ITEM_DISPLAY_STATUS"),
            platform_profile=platform_profile,
            source_profile_ref=(
                f"{history.crf_name}::{history.current_version}::{section_label}::{item_name}"
            ),
            source_provenance=SourceProvenanceRef(
                source_file=path.name,
                source_file_checksum=checksum,
                sheet="Items",
                row_number=index + 1,
                native_identifier=item_name,
            ),
            raw_platform_metadata={key: row.get(key) for key in columns},
        )
        return occurrence, has_inline
