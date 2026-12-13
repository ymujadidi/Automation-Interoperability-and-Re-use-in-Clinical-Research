"""Workbook content validation, framework compatibility, and policy checks.

Three distinct jobs, kept apart because their failures mean different things:

* :func:`validate_content` — referential integrity within the workbook. Produces findings;
  errors prevent loading, warnings are reported and retained.
* :func:`check_dimension_compatibility` — whether the workbook describes the framework this
  code implements. A mismatch is never absorbed silently (DL-012).
* :func:`validate_policy_references` — whether configured policy names values the workbook
  actually contains. Fails closed (DL-013).

Nothing here repairs the workbook. An inconsistency is reported, not resolved.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence

from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.enums import CoverageOutcome, DecisionOutcome, DimensionId
from ovg_crf_mapper.contracts.validation import InvalidVocabularyValueError
from ovg_crf_mapper.reference_model.exceptions import (
    FrameworkCompatibilityError,
    PolicyReferenceError,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import (
    CorrespondenceRule,
    Dimension,
    ModuleEntry,
    SemanticLinkType,
    Severity,
    StandardItem,
    StatusEntry,
    ValidationFinding,
    ValidationReport,
    ValueSet,
    VocabularyCompatibility,
)

__all__ = [
    "check_dimension_compatibility",
    "validate_content",
    "validate_policy_references",
]

#: Values that belong to the coverage or decision axes and must never appear as a
#: correspondence relation or a dimension state — even if a malformed workbook lists them.
#: This is the loader half of the double guard the contract layer also enforces.
_RESERVED_NON_SEMANTIC_VALUES: frozenset[str] = frozenset(
    outcome.value for outcome in CoverageOutcome
) | frozenset(outcome.value for outcome in DecisionOutcome)

_TR_REFERENCE = re.compile(r"\bTR-\d{3}\b")


def _duplicates(values: Iterable[str]) -> list[str]:
    return sorted({value for value, count in Counter(values).items() if count > 1})


def validate_content(
    *,
    items: Sequence[StandardItem],
    modules: Sequence[ModuleEntry],
    value_sets: Sequence[ValueSet],
    dimensions: Sequence[Dimension],
    correspondence_rules: Sequence[CorrespondenceRule],
    transformation_rule_ids: Sequence[str],
    semantic_link_types: Sequence[SemanticLinkType],
    item_statuses: Sequence[StatusEntry],
    link_statuses: Sequence[StatusEntry],
    roles: frozenset[str],
    domains: frozenset[str],
    intents: frozenset[str],
) -> ValidationReport:
    """Check the workbook's internal consistency."""
    findings: list[ValidationFinding] = []

    def error(code: str, message: str, locator: str | None = None) -> None:
        findings.append(
            ValidationFinding(severity=Severity.ERROR, code=code, message=message, locator=locator)
        )

    def warn(code: str, message: str, locator: str | None = None) -> None:
        findings.append(
            ValidationFinding(
                severity=Severity.WARNING, code=code, message=message, locator=locator
            )
        )

    def info(code: str, message: str, locator: str | None = None) -> None:
        findings.append(
            ValidationFinding(severity=Severity.INFO, code=code, message=message, locator=locator)
        )

    # -- uniqueness --------------------------------------------------------------------
    for label, values, sheet in (
        ("standard_id", [i.standard_id for i in items], "Standard_Items"),
        ("module_code", [m.module_code for m in modules], "Module_Catalogue"),
        ("value_set_id", [v.value_set_id for v in value_sets], "Value_Sets"),
        ("rule_id", list(transformation_rule_ids), "Transformation_Rules"),
        ("dimension", [d.dimension_id for d in dimensions], "Dimensions"),
        ("item_status", [s.value for s in item_statuses], "Item_Statuses"),
        ("link_status", [s.value for s in link_statuses], "Link_Statuses"),
        (
            "relation_or_outcome",
            [r.relation_or_outcome for r in correspondence_rules],
            "Correspondence_Rules",
        ),
    ):
        duplicated = _duplicates(values)
        if duplicated:
            error(
                "duplicate_identifier",
                f"{label} must be unique but is duplicated: {duplicated}.",
                sheet,
            )

    # -- referential integrity of standard items ---------------------------------------
    known_value_sets = {v.value_set_id for v in value_sets}
    known_modules = {m.module_code for m in modules}
    known_item_statuses = {s.value for s in item_statuses}

    for item in items:
        locator = f"Standard_Items::{item.standard_id}"
        if item.value_set not in known_value_sets:
            error(
                "unknown_value_set",
                f"value_set {item.value_set!r} is not defined in Value_Sets.",
                locator,
            )
        if item.module not in known_modules:
            error(
                "unknown_module",
                f"module {item.module!r} is not defined in Module_Catalogue.",
                locator,
            )
        if item.role not in roles:
            error("unknown_role", f"role {item.role!r} is not in Classification_Vocab.", locator)
        if item.domain not in domains:
            error(
                "unknown_domain", f"domain {item.domain!r} is not in Classification_Vocab.", locator
            )
        if item.domain_secondary and item.domain_secondary not in domains:
            error(
                "unknown_domain",
                f"domain_secondary {item.domain_secondary!r} is not in Classification_Vocab.",
                locator,
            )
        if item.intent not in intents:
            error(
                "unknown_intent", f"intent {item.intent!r} is not in Classification_Vocab.", locator
            )
        if item.item_status not in known_item_statuses:
            error(
                "unknown_item_status",
                f"item_status {item.item_status!r} is not in Item_Statuses.",
                locator,
            )

        # A pattern used for anything other than evidence would be a curated link in
        # disguise, which is the leakage the plan forbids at Stage 7.
        if item.match_pattern_use and item.match_pattern_use != "evidence_only":
            warn(
                "match_pattern_use_not_evidence_only",
                f"match_pattern_use is {item.match_pattern_use!r}; a match pattern is "
                "retrieval evidence, never a curated semantic link.",
                locator,
            )

        for referenced in _TR_REFERENCE.findall(item.transformation_guidance or ""):
            if referenced not in set(transformation_rule_ids):
                warn(
                    "dangling_transformation_reference",
                    f"transformation_guidance names {referenced}, which is not in "
                    "Transformation_Rules.",
                    locator,
                )

    # -- dimension states used by correspondence rules ---------------------------------
    states_by_dimension = {d.dimension_id: d.permitted_states for d in dimensions}
    for rule in correspondence_rules:
        locator = f"Correspondence_Rules::{rule.relation_or_outcome}"
        for dimension_id, tokens in rule.parsed_conditions.items():
            permitted = states_by_dimension.get(dimension_id)
            if permitted is None:
                error(
                    "unknown_dimension_in_rule",
                    f"rule references dimension {dimension_id!r}, which is not in Dimensions.",
                    locator,
                )
                continue
            unknown = sorted(tokens - permitted)
            if unknown:
                error(
                    "state_not_permitted_by_dimension",
                    f"{dimension_id} condition uses state(s) {unknown} that Dimensions does "
                    f"not permit for {dimension_id}.",
                    locator,
                )

    # -- reserved values must not cross axes -------------------------------------------
    relations_from_link_types = {
        link.value for link in semantic_link_types if link.axis == "correspondence"
    }
    reserved_as_relation = sorted(relations_from_link_types & _RESERVED_NON_SEMANTIC_VALUES)
    if reserved_as_relation:
        error(
            "reserved_value_used_as_relation",
            f"{reserved_as_relation} are coverage or decision outcomes and must never be "
            "correspondence relations.",
            "Semantic_Link_Types",
        )
    for dimension in dimensions:
        reserved_as_state = sorted(dimension.permitted_states & _RESERVED_NON_SEMANTIC_VALUES)
        if reserved_as_state:
            error(
                "reserved_value_used_as_dimension_state",
                f"{dimension.dimension_id} permits state(s) {reserved_as_state}, which are "
                "coverage or decision outcomes and must never be dimension states.",
                f"Dimensions::{dimension.dimension_id}",
            )

    # -- the two relation vocabularies must agree --------------------------------------
    relations_from_rules = {
        rule.relation_or_outcome for rule in correspondence_rules if rule.is_correspondence
    }
    if relations_from_link_types != relations_from_rules:
        error(
            "relation_vocabulary_disagreement",
            "Semantic_Link_Types and Correspondence_Rules disagree about the correspondence "
            f"relations. Only in Semantic_Link_Types: "
            f"{sorted(relations_from_link_types - relations_from_rules)}; only in "
            f"Correspondence_Rules: {sorted(relations_from_rules - relations_from_link_types)}.",
            "Semantic_Link_Types / Correspondence_Rules",
        )

    # -- non-fatal observations --------------------------------------------------------
    counted = Counter(item.module for item in items)
    for module in modules:
        if module.declared_items is not None and module.declared_items != counted.get(
            module.module_code, 0
        ):
            warn(
                "module_item_count_mismatch",
                f"Module_Catalogue declares {module.declared_items} items for "
                f"{module.module_code} but Standard_Items contains "
                f"{counted.get(module.module_code, 0)}.",
                f"Module_Catalogue::{module.module_code}",
            )

    unused_value_sets = sorted(known_value_sets - {item.value_set for item in items})
    if unused_value_sets:
        info(
            "value_set_unused",
            f"value set(s) {unused_value_sets} are defined but referenced by no reference item.",
            "Value_Sets",
        )

    return ValidationReport(findings=tuple(findings))


def check_dimension_compatibility(
    workbook_dimension_ids: frozenset[str],
) -> VocabularyCompatibility:
    """Compare the workbook's dimension identifiers against the code-supported set.

    A dimension added, removed, or renamed in the workbook means this code implements a
    different framework from the one the workbook describes. Structural rules — D4q's
    dependence on D4, D7's exclusion from correspondence — are written against these
    identifiers, so continuing would derive decisions over a framework the evaluator does
    not understand.

    Raises:
        FrameworkCompatibilityError: on any addition or removal. Renames appear as one of
            each and are reported as such.
    """
    supported = frozenset(dimension.value for dimension in DimensionId)
    added = workbook_dimension_ids - supported
    removed = supported - workbook_dimension_ids

    compatibility = VocabularyCompatibility(
        dimension_ids_supported=tuple(sorted(supported)),
        dimension_ids_in_workbook=tuple(sorted(workbook_dimension_ids)),
        dimensions_added=tuple(sorted(added)),
        dimensions_removed=tuple(sorted(removed)),
        compatible=not (added or removed),
    )

    if added or removed:
        parts = []
        if added:
            parts.append(f"workbook adds {sorted(added)}")
        if removed:
            parts.append(f"workbook omits {sorted(removed)}")
        detail = "; ".join(parts)
        rename_hint = (
            " A dimension appearing in both lists is a rename and must be treated as a "
            "framework change, not a relabelling."
            if added and removed
            else ""
        )
        raise FrameworkCompatibilityError(
            f"framework compatibility conflict: {detail}. Code supports "
            f"{sorted(supported)}. Loading stopped; a new or renamed dimension must not be "
            f"accepted silently.{rename_hint}",
            added=added,
            removed=removed,
        )

    return compatibility


def validate_policy_references(model: LoadedReferenceModel, settings: Settings) -> tuple[str, ...]:
    """Check every configured policy value against the loaded workbook.

    Returns the descriptions of the references that were checked, for the compatibility
    record. Raises on the first configured value the workbook does not contain, because a
    policy referencing an absent value is a rule that has stopped being enforced.
    """
    governance = settings.governance
    semantic = settings.semantic

    # The policy objects own their own vocabulary checks, so there is one implementation of
    # "is this configured value permitted?" rather than a second copy that could drift.
    try:
        governance.validate_against(model)
        semantic.validate_against(model)
    except (InvalidVocabularyValueError, ValueError) as error:
        raise PolicyReferenceError(
            f"configured policy references a value the workbook does not contain: {error}"
        ) from error

    # Transformation-rule status has no published vocabulary sheet, so it is validated
    # against the statuses the workbook actually uses.
    observed_statuses = {rule.rule_status for rule in model.transformation_rules}
    for status in semantic.executable_transformation_rule_statuses:
        if status not in observed_statuses:
            raise PolicyReferenceError(
                f"semantic.executable_transformation_rule_statuses: {status!r} does not appear "
                f"in Transformation_Rules. Observed statuses: {sorted(observed_statuses)}."
            )

    checked = [
        f"governance.automated_default_status={governance.automated_default_status}",
        f"governance.review_required_status={governance.review_required_status}",
        *(f"governance.human_only_statuses={s}" for s in governance.human_only_statuses),
        *(f"governance.reviewed_statuses={s}" for s in governance.reviewed_statuses),
        f"semantic.d4q_trigger_state={semantic.d4q_trigger_state}",
        *(
            f"semantic.executable_transformation_rule_statuses={s}"
            for s in semantic.executable_transformation_rule_statuses
        ),
    ]
    return tuple(checked)
