"""Derive the correspondence relation from dimension states.

The workbook's predicates are the rule source. This module supplies the environment they
evaluate against — dimension states from Stage 9, derived flags from DL-001 — and records
what happened.

Three derivation statuses stay distinct, and a framework gap is never quietly turned into
either of the others:

* ``resolved`` — a relation rule fired.
* ``abstained`` — no rule fired and an unresolved dimension could have changed that.
* ``framework_gap`` — no rule fired and **every** defining dimension is determined. The
  state combination is fully known and the framework has nothing to say about it. That is a
  finding about the framework, not about the pair.

D7 never participates: it is excluded from the environment entirely, so a predicate could
not read it even if one tried.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.correspondence import CorrespondenceDecision, PredicateTrace
from ovg_crf_mapper.contracts.enums import (
    CONTEXT_ONLY_DIMENSIONS,
    DecisionOutcome,
    DimensionId,
    VocabularyAxis,
)
from ovg_crf_mapper.correspondence.expressions import (
    Node,
    evaluate_expression,
    parse_expression,
)
from ovg_crf_mapper.correspondence.flags import (
    FLAG_POLICY_VERSION,
    FlagValues,
    derive_known_mismatch_or_overlap,
    derive_narrowing_present,
    required_unknown_present,
    unresolved_defining_dimensions,
)
from ovg_crf_mapper.provenance.hashing import reproducible_digest
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.orchestrator import ComparisonRun, PairAssessment

__all__ = [
    "DERIVER_VERSION",
    "DerivationRun",
    "DerivationStatus",
    "PairDerivation",
    "derive_for_pair",
    "derive_run",
]

DERIVER_VERSION = "correspondence-1.0.0"

#: The workbook column name for the D4 qualifier, as it appears in the predicates.
_D4Q_IDENTIFIER = "D4_decisive_mismatch"


class DerivationStatus(StrEnum):
    """How a derivation ended. Pipeline-owned; not a workbook vocabulary."""

    RESOLVED = "resolved"
    ABSTAINED = "abstained"
    FRAMEWORK_GAP = "framework_gap"


@dataclass
class _Environment:
    states: dict[str, str]
    flags: dict[str, bool]

    def dimension_state(self, name: str) -> str | None:
        if name == _D4Q_IDENTIFIER:
            return self.states.get(DimensionId.D4Q.value)
        return self.states.get(name)

    def flag(self, name: str) -> bool | None:
        return self.flags.get(name)


class PairDerivation(Contract):
    """The correspondence outcome for one pair, with its full derivation."""

    occurrence_id: str = Field(min_length=1)
    target_standard_id: str = Field(min_length=1)
    correspondence: CorrespondenceDecision
    derivation_status: DerivationStatus
    derivation_rule_version: str
    flag_policy_version: str = FLAG_POLICY_VERSION
    unresolved_dimensions: tuple[str, ...] = ()
    counterfactual_note: str | None = None

    @model_validator(mode="after")
    def _status_agrees_with_the_decision(self) -> PairDerivation:
        """A framework gap is never a resolved relation, and never a silent abstention."""
        if self.derivation_status is DerivationStatus.RESOLVED:
            if self.correspondence.decision_outcome is not DecisionOutcome.ASSERT:
                raise ValueError("a resolved derivation must assert a relation.")
        elif self.correspondence.relation is not None:
            raise ValueError(
                f"derivation_status={self.derivation_status.value} cannot carry a relation."
            )
        if self.derivation_status is DerivationStatus.FRAMEWORK_GAP:
            if not self.correspondence.framework_gap:
                raise ValueError(
                    "a framework-gap derivation must set framework_gap on the decision, so "
                    "it cannot be read as an ordinary abstention."
                )
        elif self.correspondence.framework_gap:
            raise ValueError("framework_gap must not be set unless the derivation status says so.")
        return self


class DerivationRun(Contract):
    """Every pair derived for one form."""

    form_id: str = Field(min_length=1)
    derivations: tuple[PairDerivation, ...] = ()
    deriver_version: str = DERIVER_VERSION
    flag_policy_version: str = FLAG_POLICY_VERSION
    predicate_version: str
    derived_at: datetime

    @property
    def resolved(self) -> tuple[PairDerivation, ...]:
        return tuple(
            d for d in self.derivations if d.derivation_status is DerivationStatus.RESOLVED
        )

    @property
    def abstained(self) -> tuple[PairDerivation, ...]:
        return tuple(
            d for d in self.derivations if d.derivation_status is DerivationStatus.ABSTAINED
        )

    @property
    def framework_gaps(self) -> tuple[PairDerivation, ...]:
        return tuple(
            d for d in self.derivations if d.derivation_status is DerivationStatus.FRAMEWORK_GAP
        )

    def canonical_digest(self) -> str:
        return reproducible_digest(self)


def _states_for(assessment: PairAssessment) -> dict[str, str]:
    """Dimension states for the predicate environment, excluding D7.

    D7 is dropped rather than merely ignored, so a predicate that tried to read it would find
    nothing rather than a usable value.
    """
    return {
        item.dimension.value: item.state
        for item in assessment.dimensions.assessments
        if item.dimension not in CONTEXT_ONLY_DIMENSIONS
    }


def _relation_rules(model: LoadedReferenceModel) -> list[tuple[str, Node, str]]:
    """The workbook's correspondence rules, parsed. Decision outcomes are excluded."""
    parsed = []
    for rule in model.correspondence_rules:
        if not rule.is_correspondence or not rule.logic_expression:
            continue
        parsed.append(
            (
                rule.relation_or_outcome,
                parse_expression(rule.logic_expression),
                rule.logic_expression,
            )
        )
    return parsed


def _derive_relation(
    states: dict[str, str], rules: list[tuple[str, Node, str]]
) -> tuple[str | None, list[str], dict[str, object]]:
    """Evaluate every relation rule and return the one that fired.

    Every rule is evaluated, not just until one matches, so the trace shows what was
    considered. More than one firing is a framework contradiction and is reported as such.
    """
    flags = _flags_for(states)
    environment = _Environment(states=states, flags=flags.as_mapping())

    fired: list[str] = []
    considered: list[str] = []
    detail: dict[str, object] = {}

    for name, tree, source in rules:
        considered.append(name)
        result, satisfied, unsatisfied, unresolved = evaluate_expression(tree, environment)
        detail[name] = {
            "expression": source,
            "result": result,
            "satisfied": satisfied,
            "unsatisfied": unsatisfied,
            "unresolved": unresolved,
        }
        if result:
            fired.append(name)

    if len(fired) > 1:
        detail["contradiction"] = (
            f"more than one relation rule fired: {fired}. The workbook's outcomes are "
            "expected to be mutually exclusive."
        )
        return None, considered, detail
    return (fired[0] if fired else None), considered, detail


def _flags_for(states: dict[str, str]) -> FlagValues:
    """Derive the flags a predicate may reference, except the two abstention flags.

    ``NO_RELATION_RULE_RESOLVES`` and ``REQUIRED_UNKNOWN_PRESENT`` are not derivable while
    deriving a relation — they describe the outcome of that derivation — so they are supplied
    as ``False`` here and computed properly by the caller.
    """
    narrowing, narrowing_evidence = derive_narrowing_present(states)
    mismatch, mismatch_evidence = derive_known_mismatch_or_overlap(states)
    return FlagValues(
        narrowing_present=narrowing,
        known_mismatch_or_overlap=mismatch,
        required_unknown_present=False,
        no_relation_rule_resolves=False,
        narrowing_evidence=narrowing_evidence,
        mismatch_evidence=mismatch_evidence,
    )


def derive_for_pair(assessment: PairAssessment, *, model: LoadedReferenceModel) -> PairDerivation:
    """Derive the correspondence outcome for one assessed pair."""
    states = _states_for(assessment)
    rules = _relation_rules(model)

    relation, considered, detail = _derive_relation(states, rules)
    flags = _flags_for(states)

    permitted = {
        dimension.value: model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=dimension)
        for dimension in DimensionId
        if dimension not in CONTEXT_ONLY_DIMENSIONS
    }
    counterfactual = required_unknown_present(
        states,
        permitted,
        lambda candidate: _derive_relation(candidate, rules)[0],
    )

    unresolved = unresolved_defining_dimensions(states)
    resolved_flags = FlagValues(
        narrowing_present=flags.narrowing_present,
        known_mismatch_or_overlap=flags.known_mismatch_or_overlap,
        required_unknown_present=counterfactual.relationship_determining,
        no_relation_rule_resolves=relation is None,
        narrowing_evidence=flags.narrowing_evidence,
        mismatch_evidence=flags.mismatch_evidence,
        counterfactual=counterfactual,
    )

    fired_detail = detail.get(relation) if relation else None
    expression = str(fired_detail["expression"]) if isinstance(fired_detail, dict) else None

    trace = PredicateTrace(
        rule_expression=expression,
        dimension_inputs={DimensionId(name): state for name, state in states.items()},
        derived_flags=resolved_flags.as_mapping(),
        flag_policy_version=FLAG_POLICY_VERSION,
        evaluated_rules=tuple(considered),
    )

    if relation is not None:
        decision = CorrespondenceDecision(
            relation=relation,
            decision_outcome=DecisionOutcome.ASSERT,
            predicate_version=model.binding.framework_version,
            predicate_trace=trace,
        )
        status = DerivationStatus.RESOLVED
    elif counterfactual.relationship_determining:
        decision = CorrespondenceDecision(
            decision_outcome=DecisionOutcome.ABSTAIN,
            predicate_version=model.binding.framework_version,
            predicate_trace=trace,
            abstention_reason=(
                f"no relation rule resolves, and {list(unresolved)} are unresolved in a way "
                f"that would change the outcome: {counterfactual.note}"
            ),
        )
        status = DerivationStatus.ABSTAINED
    else:
        # Fully determined and no rule fires. Reported as a framework gap, never converted
        # to abstain or doesNotMatch (DL-001).
        decision = CorrespondenceDecision(
            decision_outcome=DecisionOutcome.ABSTAIN,
            predicate_version=model.binding.framework_version,
            predicate_trace=trace,
            abstention_reason=(
                "every defining dimension is determined and no relation rule resolves; this "
                "is a framework gap, not an evidential one"
            ),
            framework_gap=True,
        )
        status = DerivationStatus.FRAMEWORK_GAP

    return PairDerivation(
        occurrence_id=assessment.occurrence_id,
        target_standard_id=assessment.target_standard_id,
        correspondence=decision,
        derivation_status=status,
        derivation_rule_version=model.binding.framework_version,
        unresolved_dimensions=unresolved,
        counterfactual_note=counterfactual.note,
    )


def derive_run(comparison: ComparisonRun, *, model: LoadedReferenceModel) -> DerivationRun:
    """Derive correspondence for every assessed pair."""
    return DerivationRun(
        form_id=comparison.form_id,
        derivations=tuple(
            derive_for_pair(assessment, model=model) for assessment in comparison.assessments
        ),
        predicate_version=model.binding.framework_version,
        derived_at=datetime.now(UTC),
    )
