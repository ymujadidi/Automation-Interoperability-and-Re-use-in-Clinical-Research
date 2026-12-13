"""The REDCap data-dictionary importer.

Deterministic: the same CSV under the same reference-model binding produces the same
canonical serialisation, apart from the import timestamp.

Makes no semantic judgement. Descriptive rows are retained as occurrences with their
presentation evidence; whether one is a heading, an instruction, or a display control is
Stage 5's decision. Branching logic and calculations are kept as raw platform expressions
for Stage 4.
"""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ovg_crf_mapper.adapters.base import (
    FindingCollector,
    SourceImportError,
    describe_artefact,
)
from ovg_crf_mapper.adapters.profile_mapping import (
    ProfileMappingResolution,
    ResolutionSource,
    resolve_profile_mapping,
)
from ovg_crf_mapper.adapters.redcap.choices import (
    collect_validation,
    multi_select_domain,
    normalise_text,
    parse_choices,
)
from ovg_crf_mapper.adapters.redcap.columns import (
    ACTION_TAG_PATTERN,
    CALC_FIELD_TYPES,
    CHOICE_FIELD_TYPES,
    DECLARED_COLUMNS,
    DESCRIPTIVE_FIELD_TYPE,
    REQUIRED_COLUMNS,
)
from ovg_crf_mapper.adapters.redcap.section_reconstruction import (
    collect_descriptive_evidence,
    reconstruct_sections,
)
from ovg_crf_mapper.contracts.base import SourceImportWarning
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    ImportFindingKind,
    ImportWarningSeverity,
    RuleArtifactStatus,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult, EvidenceAvailability
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence, SourceProvenanceRef
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.provenance.hashing import hash_file
from ovg_crf_mapper.provenance.identifiers import occurrence_id
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = ["ADAPTER_VERSION", "RedcapAdapter"]

#: Version of this adapter's import behaviour, recorded on every result.
ADAPTER_VERSION = "redcap-1.0.0"

#: Values REDCap uses for a true requiredness flag.
_TRUTHY = frozenset({"y", "yes", "true", "1"})


class RedcapAdapter:
    """Imports a REDCap data-dictionary CSV export."""

    platform = SourcePlatform.REDCAP

    def can_handle(self, package: SourcePackage) -> bool:
        return package.source_platform is SourcePlatform.REDCAP

    def validate_package(self, package: SourcePackage) -> tuple[SourceImportWarning, ...]:
        findings = FindingCollector()
        if not package.primary_crf_file.is_file():
            findings.add(
                ImportFindingKind.RECOVERABLE_SOURCE_FORMAT,
                ImportWarningSeverity.HIGH,
                "source_file_missing",
                f"data dictionary not found: {package.primary_crf_file}",
                locator=str(package.primary_crf_file),
            )
        if package.optional_rule_files:
            findings.add(
                ImportFindingKind.UNSUPPORTED_SOURCE_FEATURE,
                ImportWarningSeverity.WARNING,
                "rule_files_not_supported",
                "REDCap carries branching logic in the data dictionary; external rule files "
                "are not applicable to this platform.",
            )
        return findings.findings

    # -- reading -----------------------------------------------------------------------

    def _read_rows(
        self, path: Path, findings: FindingCollector
    ) -> tuple[list[dict[str, str | None]], list[str], str]:
        """Read the CSV without preprocessing, preserving every original cell.

        REDCap exports UTF-8, sometimes with a BOM. ``utf-8-sig`` removes a BOM if present
        and is identical to ``utf-8`` otherwise. Decoding never uses a replacing handler: an
        undecodable byte is a recoverable source-format error, not a substituted character.
        """
        encoding = "utf-8-sig"
        try:
            text = path.read_text(encoding=encoding)
        except UnicodeDecodeError as error:
            raise SourceImportError(
                f"{path.name} is not valid UTF-8 at byte {error.start}. The file was not "
                "decoded with a replacing handler, because substituting characters would "
                "silently corrupt source text."
            ) from error

        reader = csv.DictReader(text.splitlines())
        if reader.fieldnames is None:
            raise SourceImportError(f"{path.name} has no header row.")

        columns = [name.strip() for name in reader.fieldnames]
        missing = [c for c in REQUIRED_COLUMNS if c not in columns]
        if missing:
            raise SourceImportError(
                f"{path.name} is missing required REDCap column(s) {missing}; it does not "
                "appear to be a data-dictionary export."
            )

        rows: list[dict[str, str | None]] = []
        for record in reader:
            row: dict[str, str | None] = {}
            for raw_name, value in record.items():
                if raw_name is None:
                    findings.add(
                        ImportFindingKind.SOURCE_INCONSISTENCY,
                        ImportWarningSeverity.WARNING,
                        "extra_csv_columns",
                        "a row has more fields than the header declares; the surplus is "
                        "retained under the key 'ROW_OVERFLOW'.",
                        locator=path.name,
                    )
                    row["ROW_OVERFLOW"] = " | ".join(str(v) for v in (value or []))
                    continue
                text_value = (value or "").strip()
                row[raw_name.strip()] = text_value or None
            if all(v is None for v in row.values()):
                continue
            rows.append(row)

        if not rows:
            raise SourceImportError(f"{path.name} contains a header but no data rows.")
        return rows, columns, encoding

    # -- mapping -----------------------------------------------------------------------

    def _report_mapping(
        self, resolution: ProfileMappingResolution, findings: FindingCollector
    ) -> None:
        """Report how the workbook mapping resolved, including where it did not."""
        for attribute in resolution.attributes:
            if attribute.agrees_with_declared is False:
                findings.add(
                    ImportFindingKind.PROFILE_MAPPING,
                    ImportWarningSeverity.INFO,
                    "profile_mapping_disagreement",
                    f"{attribute.canonical_attribute}: Source_Profile_Mapping resolved to "
                    f"{list(attribute.matched_hints)} and the declared REDCap profile "
                    f"specifies {list(attribute.declared_columns)}. The declared profile was "
                    "used.",
                    locator=f"Source_Profile_Mapping::{attribute.canonical_attribute}",
                )
            elif (
                attribute.resolved_from == ResolutionSource.WORKBOOK
                and attribute.agrees_with_declared is None
            ):
                findings.add(
                    ImportFindingKind.PROFILE_MAPPING,
                    ImportWarningSeverity.INFO,
                    "profile_mapping_uncorroborated",
                    f"{attribute.canonical_attribute}: resolved from the workbook to "
                    f"{list(attribute.columns)}, which the declared REDCap profile does not "
                    "cover. Used as resolved.",
                    locator=f"Source_Profile_Mapping::{attribute.canonical_attribute}",
                )
            if attribute.ambiguous_hints:
                findings.add(
                    ImportFindingKind.PROFILE_MAPPING,
                    ImportWarningSeverity.INFO,
                    "profile_mapping_ambiguous_hint",
                    f"{attribute.canonical_attribute}: hint(s) "
                    f"{list(attribute.ambiguous_hints)} match more than one column and were "
                    "not resolved by a tie-break.",
                    locator=f"Source_Profile_Mapping::{attribute.canonical_attribute}",
                )
        if resolution.unresolved:
            findings.add(
                ImportFindingKind.PROFILE_MAPPING,
                ImportWarningSeverity.INFO,
                "profile_mapping_unresolved",
                f"canonical attribute(s) {list(resolution.unresolved)} have no REDCap column; "
                "a data dictionary does not export them.",
                locator="Source_Profile_Mapping",
            )

    # -- importing ---------------------------------------------------------------------

    def import_package(
        self, package: SourcePackage, *, model: LoadedReferenceModel
    ) -> CanonicalImportResult:
        path = package.primary_crf_file
        if not path.is_file():
            raise SourceImportError(f"data dictionary not found: {path}")

        findings = FindingCollector()
        for warning in self.validate_package(package):
            if warning.severity is not ImportWarningSeverity.HIGH:
                findings.add(
                    warning.kind,
                    warning.severity,
                    warning.code,
                    warning.message,
                    locator=warning.locator,
                )

        rows, columns, encoding = self._read_rows(path, findings)
        resolution = resolve_profile_mapping(
            model=model,
            platform=SourcePlatform.REDCAP,
            available_columns=columns,
            fallbacks=DECLARED_COLUMNS,
        )
        self._report_mapping(resolution, findings)

        def column(attribute: str, index: int = 0) -> str | None:
            found = resolution.columns_for(attribute)
            return found[index] if len(found) > index else None

        form_column = column("source_form") or "Form Name"
        id_column = column("source_component_id") or "Variable / Field Name"
        type_column = column("source_native_field_type") or "Field Type"
        label_column = column("source_text") or "Field Label"
        section_column = column("source_section")

        contexts, native_headers = reconstruct_sections(
            rows,
            section_header_column=section_column,
            field_type_column=type_column,
            label_column=label_column,
            component_id_column=id_column,
        )

        if section_column and not native_headers:
            findings.add(
                ImportFindingKind.SOURCE_INCONSISTENCY,
                ImportWarningSeverity.WARNING,
                "section_header_column_empty",
                f"the {section_column!r} column is present but empty on every row. Section "
                "context was reconstructed from descriptive heading rows instead. An empty "
                "column is not evidence that the form has no sections.",
                locator=path.name,
            )

        forms = {name for row in rows if (name := row.get(form_column))}
        if len(forms) > 1:
            findings.add(
                ImportFindingKind.SOURCE_INCONSISTENCY,
                ImportWarningSeverity.WARNING,
                "multiple_forms_in_one_dictionary",
                f"the data dictionary contains {len(forms)} forms: {sorted(forms)}. All "
                "occurrences are imported; form identity is retained per occurrence.",
                locator=path.name,
            )
        form_id = sorted(forms)[0] if forms else path.stem

        checksum = hash_file(path)
        occurrences: list[SourceOccurrence] = []
        applicability_count = 0

        for index, (row, context) in enumerate(zip(rows, contexts, strict=True), start=1):
            occurrence = self._build_occurrence(
                row=row,
                context=context,
                index=index,
                rows=rows,
                package=package,
                path=path,
                checksum=checksum,
                resolution=resolution,
                columns=columns,
                id_column=id_column,
                type_column=type_column,
                label_column=label_column,
                form_column=form_column,
                findings=findings,
            )
            occurrences.append(occurrence)
            if occurrence.source_applicability_raw:
                applicability_count += 1

        evidence = EvidenceAvailability(
            external_rules_expected=package.external_rules_expected,
            # REDCap has no external rule artefact concept; branching logic is inline.
            rule_artifact_status=RuleArtifactStatus.NOT_EXPECTED
            if package.declares_no_external_rules
            else RuleArtifactStatus.NOT_SUPPLIED,
            inline_applicability_present=applicability_count > 0,
            occurrences_with_applicability=applicability_count,
            default_applicability_status=ApplicabilityEvidenceStatus.NOT_APPLICABLE,
        )

        return CanonicalImportResult(
            subject_scope=package.subject_scope,
            package=package,
            source_platform=SourcePlatform.REDCAP,
            study_id=package.study_id,
            form_id=form_id,
            form_version=package.form_version,
            occurrences=tuple(occurrences),
            artefacts=(describe_artefact(path, "data_dictionary", declared_encoding=encoding),),
            evidence=evidence,
            findings=findings.findings,
            profile_mapping=resolution.model_dump(mode="json"),
            platform_profile={
                "columns": columns,
                "forms": sorted(forms),
                "native_section_headers_present": native_headers,
                "sections": [
                    {
                        "section_id": c.section_id,
                        "section_label": c.section_label,
                        "source": c.source,
                        "evidence_component_id": c.evidence_component_id,
                    }
                    for c in {id(c): c for c in contexts if c.section_id}.values()
                ],
            },
            adapter_version=ADAPTER_VERSION,
            imported_at=datetime.now(UTC),
        )

    def _build_occurrence(
        self,
        *,
        row: dict[str, str | None],
        context: Any,
        index: int,
        rows: list[dict[str, str | None]],
        package: SourcePackage,
        path: Path,
        checksum: str,
        resolution: ProfileMappingResolution,
        columns: list[str],
        id_column: str,
        type_column: str,
        label_column: str,
        form_column: str,
        findings: FindingCollector,
    ) -> SourceOccurrence:
        def value(attribute: str, position: int = 0) -> str | None:
            found = resolution.columns_for(attribute)
            return row.get(found[position]) if len(found) > position else None

        component_id = row.get(id_column)
        if not component_id:
            raise SourceImportError(
                f"{path.name} row {index}: {id_column!r} is empty. Every occurrence needs a "
                "stable local identifier."
            )

        field_type = (row.get(type_column) or "").strip()
        label = row.get(label_column)
        form = row.get(form_column) or path.stem
        choices_cell = value("source_response_domain")

        # One column carries three unrelated things. Field type decides which, so nothing is
        # inferred from the cell's content.
        is_calc = field_type in CALC_FIELD_TYPES
        domain, codes = (None, ()) if is_calc else parse_choices(choices_cell)
        if field_type not in CHOICE_FIELD_TYPES:
            codes = ()
        domain = multi_select_domain(domain, field_type=field_type)

        annotation = row.get("Field Annotation")
        action_tags = tuple(ACTION_TAG_PATTERN.findall(annotation or ""))

        platform_profile: dict[str, Any] = {
            "field_type": field_type,
            "action_tags": list(action_tags),
            "identifier_flag": row.get("Identifier?"),
            "custom_alignment": row.get("Custom Alignment"),
            "question_number": row.get("Question Number (surveys only)"),
            "matrix_group_name": row.get("Matrix Group Name"),
            "matrix_ranking": row.get("Matrix Ranking?"),
            "section_source": context.source,
        }

        if field_type == DESCRIPTIVE_FIELD_TYPE:
            following = sum(
                1
                for later in rows[index:]
                if (later.get(type_column) or "").strip() != DESCRIPTIVE_FIELD_TYPE
            )
            platform_profile["descriptive_evidence"] = collect_descriptive_evidence(
                label,
                is_first_in_form=index == 1,
                followed_by_collecting_rows=following,
            ).as_profile()

        applicability = value("source_applicability")
        derivation = choices_cell if is_calc else None

        return SourceOccurrence(
            occurrence_id=occurrence_id(
                source_platform=SourcePlatform.REDCAP,
                study_id=package.study_id,
                source_form=form,
                source_form_version=package.form_version,
                source_section=context.section_id,
                source_group=row.get("Matrix Group Name"),
                source_component_id=component_id,
            ),
            source_platform=SourcePlatform.REDCAP,
            source_study=package.study_id,
            source_form=form,
            source_form_version=package.form_version,
            source_section=context.section_label,
            source_group=row.get("Matrix Group Name"),
            source_group_layout="matrix" if row.get("Matrix Group Name") else None,
            source_order=index,
            source_component_id=component_id,
            source_text_original=label,
            source_text_normalised=normalise_text(label),
            source_description=value("source_description"),
            source_instruction=value("source_instruction"),
            source_native_field_type=field_type or None,
            source_response_type=field_type or None,
            source_datatype=value("source_datatype", 1),
            source_response_domain=domain,
            source_platform_codes=codes,
            source_validation=collect_validation(
                validation_type=value("source_validation", 0),
                minimum=value("source_validation", 1),
                maximum=value("source_validation", 2),
            ),
            source_applicability_raw=applicability,
            # Stage 4 parses branching logic. Stage 3 keeps it as a raw platform expression.
            applicability_evidence_status=(
                ApplicabilityEvidenceStatus.REPRESENTED_INLINE
                if applicability
                else ApplicabilityEvidenceStatus.NOT_APPLICABLE
            ),
            rule_artifact_status=RuleArtifactStatus.NOT_EXPECTED,
            source_requiredness=(
                (row.get("Required Field?") or "").strip().casefold() in _TRUTHY
                if row.get("Required Field?")
                else None
            ),
            source_derivation_raw=derivation,
            source_repeat_context=row.get("Matrix Group Name"),
            source_display_status="@HIDDEN" if any("HIDDEN" in t for t in action_tags) else None,
            platform_profile=platform_profile,
            source_profile_ref=f"{form}::{component_id}",
            source_provenance=SourceProvenanceRef(
                source_file=path.name,
                source_file_checksum=checksum,
                row_number=index + 1,  # +1 for the header row
                native_identifier=component_id,
            ),
            raw_platform_metadata={key: row.get(key) for key in columns},
        )
