"""Queryable view over a loaded workbook.

:class:`LoadedReferenceModel` is the concrete implementation of the Stage 1
``ReferenceModelValidator`` protocol. It holds the parsed content, the indexes later stages
need, and the binding that identifies the workbook it came from.

It answers questions. It does not classify, retrieve, compare, or derive.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ovg_crf_mapper.contracts.enums import VocabularyAxis
from ovg_crf_mapper.contracts.validation import ReferenceModelIdentity
from ovg_crf_mapper.reference_model.models import (
    CorrespondenceRule,
    CoverageGapDecision,
    DecisionOutcomeEntry,
    Dimension,
    FrameworkRelease,
    ModuleEntry,
    ReferenceModelBinding,
    SemanticLinkType,
    SourceProfileMappingEntry,
    StandardItem,
    StatusEntry,
    TransformationRule,
    ValidationReport,
    ValueSet,
)

__all__ = ["LoadedReferenceModel", "StandardItemIndex"]


@dataclass(frozen=True)
class StandardItemIndex:
    """Lookups over the reference items.

    Text keys are casefolded, because a retrieval lookup that misses on capitalisation
    would silently degrade recall rather than fail.
    """

    by_id: Mapping[str, StandardItem]
    by_module: Mapping[str, tuple[StandardItem, ...]]
    by_canonical_name: Mapping[str, tuple[StandardItem, ...]]
    by_preferred_label: Mapping[str, tuple[StandardItem, ...]]
    by_role: Mapping[str, tuple[StandardItem, ...]]
    by_domain: Mapping[str, tuple[StandardItem, ...]]
    by_intent: Mapping[str, tuple[StandardItem, ...]]
    by_datatype: Mapping[str, tuple[StandardItem, ...]]
    by_value_set: Mapping[str, tuple[StandardItem, ...]]
    with_match_pattern: tuple[StandardItem, ...]

    @staticmethod
    def build(items: tuple[StandardItem, ...]) -> StandardItemIndex:
        def group(key: str) -> dict[str, tuple[StandardItem, ...]]:
            grouped: dict[str, list[StandardItem]] = {}
            for item in items:
                value = getattr(item, key)
                if value is None:
                    continue
                grouped.setdefault(str(value), []).append(item)
            return {k: tuple(v) for k, v in grouped.items()}

        def group_casefolded(key: str) -> dict[str, tuple[StandardItem, ...]]:
            grouped: dict[str, list[StandardItem]] = {}
            for item in items:
                value = getattr(item, key)
                if value is None:
                    continue
                grouped.setdefault(str(value).casefold(), []).append(item)
            return {k: tuple(v) for k, v in grouped.items()}

        return StandardItemIndex(
            by_id={item.standard_id: item for item in items},
            by_module=group("module"),
            by_canonical_name=group_casefolded("canonical_name"),
            by_preferred_label=group_casefolded("preferred_label"),
            by_role=group("role"),
            by_domain=group("domain"),
            by_intent=group("intent"),
            by_datatype=group("datatype"),
            by_value_set=group("value_set"),
            with_match_pattern=tuple(item for item in items if item.match_pattern),
        )


@dataclass(frozen=True)
class LoadedReferenceModel:
    """A validated reference model, implementing ``ReferenceModelValidator``."""

    binding: ReferenceModelBinding
    report: ValidationReport

    releases: tuple[FrameworkRelease, ...]
    modules: tuple[ModuleEntry, ...]
    items: tuple[StandardItem, ...]
    value_sets: tuple[ValueSet, ...]
    dimensions: tuple[Dimension, ...]
    correspondence_rules: tuple[CorrespondenceRule, ...]
    transformation_rules: tuple[TransformationRule, ...]
    semantic_link_types: tuple[SemanticLinkType, ...]
    decision_outcomes: tuple[DecisionOutcomeEntry, ...]
    item_statuses: tuple[StatusEntry, ...]
    link_statuses: tuple[StatusEntry, ...]
    source_profile_mappings: tuple[SourceProfileMappingEntry, ...]
    coverage_gap_decisions: tuple[CoverageGapDecision, ...]

    roles: frozenset[str]
    domains: frozenset[str]
    intents: frozenset[str]
    executable_transformation_rule_statuses: frozenset[str]
    sheets_present: tuple[str, ...]

    index: StandardItemIndex = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "index", StandardItemIndex.build(self.items))

    # -- ReferenceModelValidator ------------------------------------------------------

    @property
    def identity(self) -> ReferenceModelIdentity:
        return ReferenceModelIdentity(
            version=self.binding.framework_version,
            checksum=self.binding.workbook_checksum,
            frozen=self.binding.framework_frozen,
            loaded_at=self.binding.loaded_at,
            source_path=self.binding.workbook_path,
        )

    def permitted_values(
        self,
        axis: VocabularyAxis,
        *,
        dimension: object | None = None,
    ) -> frozenset[str]:
        """Values the loaded workbook permits for ``axis``.

        For :attr:`VocabularyAxis.DIMENSION_STATE` the dimension is required, because each
        dimension carries its own state vocabulary and merging them would admit verdicts
        the workbook forbids.
        """
        if axis is VocabularyAxis.DIMENSION_STATE:
            if dimension is None:
                raise ValueError(
                    "dimension is required when validating a dimension state: permitted "
                    "states differ per dimension."
                )
            key = getattr(dimension, "value", dimension)
            for loaded in self.dimensions:
                if loaded.dimension_id == key:
                    return loaded.permitted_states
            raise ValueError(
                f"dimension {key!r} is not present in reference model "
                f"{self.binding.framework_version}."
            )

        return self._axis_values()[axis]

    def dimension_ids(self) -> frozenset[str]:
        return frozenset(dimension.dimension_id for dimension in self.dimensions)

    def _axis_values(self) -> Mapping[VocabularyAxis, frozenset[str]]:
        return {
            VocabularyAxis.ROLE: self.roles,
            VocabularyAxis.DOMAIN: self.domains,
            VocabularyAxis.INTENT: self.intents,
            VocabularyAxis.VALUE_SET_ID: frozenset(v.value_set_id for v in self.value_sets),
            VocabularyAxis.SEMANTIC_LINK_TYPE: frozenset(
                link.value for link in self.semantic_link_types
            ),
            VocabularyAxis.CORRESPONDENCE_RELATION: self.correspondence_relations,
            VocabularyAxis.TRANSFORMATION_OUTCOME: self.transformation_outcomes,
            VocabularyAxis.TRANSFORMATION_RULE_ID: frozenset(
                rule.rule_id for rule in self.transformation_rules
            ),
            VocabularyAxis.ITEM_STATUS: frozenset(entry.value for entry in self.item_statuses),
            VocabularyAxis.LINK_STATUS: frozenset(entry.value for entry in self.link_statuses),
            VocabularyAxis.STANDARD_ID: frozenset(item.standard_id for item in self.items),
            VocabularyAxis.MODULE_CODE: frozenset(module.module_code for module in self.modules),
        }

    # -- derived vocabularies ---------------------------------------------------------

    @property
    def correspondence_relations(self) -> frozenset[str]:
        """Relations, from ``Semantic_Link_Types`` axis 'correspondence'.

        ``Correspondence_Rules`` also names them; the loader cross-checks the two and
        reports disagreement rather than preferring one silently.
        """
        return frozenset(
            link.value for link in self.semantic_link_types if link.axis == "correspondence"
        )

    @property
    def transformation_outcomes(self) -> frozenset[str]:
        return frozenset(
            link.value for link in self.semantic_link_types if link.axis == "transformation"
        )

    # -- lookups ----------------------------------------------------------------------

    def item(self, standard_id: str) -> StandardItem | None:
        return self.index.by_id.get(standard_id)

    def dimension(self, dimension_id: str) -> Dimension | None:
        for loaded in self.dimensions:
            if loaded.dimension_id == dimension_id:
                return loaded
        return None

    def transformation_rule(self, rule_id: str) -> TransformationRule | None:
        for rule in self.transformation_rules:
            if rule.rule_id == rule_id:
                return rule
        return None

    def correspondence_rule(self, relation_or_outcome: str) -> CorrespondenceRule | None:
        for rule in self.correspondence_rules:
            if rule.relation_or_outcome == relation_or_outcome:
                return rule
        return None

    # -- executability ----------------------------------------------------------------

    def is_executable(self, rule_id: str) -> bool:
        """Whether a transformation rule may be executed.

        Existing in the workbook is not sufficient. A rule whose status is a development
        boundary, blocked, or reopened is loaded, preserved, and reported — but never
        executed (plan Stage 10 rule 5).
        """
        rule = self.transformation_rule(rule_id)
        if rule is None:
            return False
        return rule.rule_status in self.executable_transformation_rule_statuses

    def non_executable_rules(self) -> tuple[TransformationRule, ...]:
        return tuple(
            rule
            for rule in self.transformation_rules
            if rule.rule_status not in self.executable_transformation_rule_statuses
        )

    def executability_reason(self, rule_id: str) -> str:
        """Why a rule is or is not executable, for the audit record."""
        rule = self.transformation_rule(rule_id)
        if rule is None:
            return f"{rule_id} is not present in reference model {self.binding.framework_version}"
        if rule.rule_status in self.executable_transformation_rule_statuses:
            return f"{rule_id} status {rule.rule_status!r} is configured as executable"
        return (
            f"{rule_id} status {rule.rule_status!r} is not configured as executable; "
            f"executable statuses are {sorted(self.executable_transformation_rule_statuses)}"
        )
