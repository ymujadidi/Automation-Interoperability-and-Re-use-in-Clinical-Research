"""Artefacts supplied for one source form."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import field_validator, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.enums import ExternalRulesExpected, SourcePlatform
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

__all__ = ["SourcePackage"]


class SourcePackage(Contract):
    """One CRF's supplied artefacts.

    For OpenClinica 3, ``rule_files`` is optional and may be empty. An empty list never
    means "no rule exists" — only ``external_rules_expected = false`` carries that claim,
    and only because the source owner stated it.
    """

    source_platform: SourcePlatform
    study_id: str | None = None
    primary_crf_file: Path
    optional_rule_files: tuple[Path, ...] = ()
    external_rules_expected: ExternalRulesExpected = ExternalRulesExpected.UNKNOWN
    #: Whether the source owner states this form records one enrolled participant. Declared,
    #: never inferred: DL-054 permits the participant reading of D2 only on an explicit
    #: statement, because "it looks like a CRF" is not evidence about whose data it holds.
    subject_scope: SubjectScope = SubjectScope.UNKNOWN
    source_owner: str | None = None
    form_version: str | None = None
    import_notes: str | None = None

    @field_validator("external_rules_expected", mode="before")
    @classmethod
    def _coerce_yaml_booleans(cls, value: Any) -> Any:
        """Accept YAML's native booleans for a tri-state field.

        ``external_rules_expected: false`` parses as a Python ``bool``, not the string
        ``"false"``. Without this the manifest shape documented in
        ``config/source_package.example.yaml`` would fail to load.
        """
        if isinstance(value, bool):
            return ExternalRulesExpected.TRUE if value else ExternalRulesExpected.FALSE
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @model_validator(mode="after")
    def _rule_files_only_where_supported(self) -> SourcePackage:
        """REDCap has no external rule artefacts.

        Accepting them would produce an applicability provenance trail pointing at files
        the REDCap adapter can never read.
        """
        if self.source_platform is SourcePlatform.REDCAP and self.optional_rule_files:
            raise ValueError(
                "optional_rule_files is not supported for the redcap platform: REDCap "
                "branching logic is carried in the data dictionary itself."
            )
        return self

    @property
    def declares_no_external_rules(self) -> bool:
        """True only where the source owner explicitly confirmed no external rules.

        Guards the distinction between ``none_encoded_in_supplied_sources`` and
        ``not_available``. ``UNKNOWN`` must never reach the former.
        """
        return self.external_rules_expected is ExternalRulesExpected.FALSE

    def with_rule_files(self, *paths: Path) -> SourcePackage:
        """Return a copy carrying additional rule files. Contracts are frozen."""
        return self.model_copy(update={"optional_rule_files": (*self.optional_rule_files, *paths)})
