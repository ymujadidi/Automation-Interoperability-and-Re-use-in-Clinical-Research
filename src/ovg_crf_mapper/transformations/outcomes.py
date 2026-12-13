"""Deciding which of the workbook's five transformation outcomes a pair has earned.

The five meanings are the workbook's, quoted in DL-085, and each names its own condition:

* ``normalisesTo`` — a **total** purpose-valid representation normalisation exists, under a
  named rule, with every required precondition established;
* ``canDerive`` — the reference value is a deterministic function of the source under a named
  **active** rule, with every required precondition established;
* ``none`` — the representations already agree and no transformation is required. Absence of a
  named rule does not establish this; positive evidence does;
* ``noSafeTransform`` — a governed no-safe-transform rule applies, or represented evidence
  positively establishes that the meaning cannot be preserved;
* ``unknown`` — a potentially relevant rule exists but a required precondition or evidential
  fact is unknown or not represented.

Nothing here reads a correspondence relation. It reads the reference item's guidance, the
rules that guidance names, the normalised source representation, and — for the second route
to ``noSafeTransform`` only — the D4 and D4q **dimension states**, which are statements about
value domains rather than about the pair's relation.
"""

from __future__ import annotations

from dataclasses import dataclass

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.contracts.dimensions import DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import DimensionId, PreconditionState
from ovg_crf_mapper.contracts.transformation import preconditions_established
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import StandardItem, TransformationRule

__all__ = [
    "TRANSFORMATION_POLICY_VERSION",
    "OutcomeDecision",
    "PreconditionAssessment",
    "assess_preconditions",
    "decide_outcome",
    "representations_already_agree",
]

#: Bumped when any rule below changes. Joins the correspondence tier of the stage-scoped
#: policy hash, so a change invalidates `transform` and leaves everything upstream alone.
TRANSFORMATION_POLICY_VERSION = "transformation-outcomes-1.0.0"

#: Text a workbook cell uses to mean "there are none". Compared after casefolding and
#: stripping; anything else is prose and is not interpreted.
_DECLARES_NONE = frozenset({"", "-", "--", "n/a", "na", "none", "not applicable", "nil"})

#: Workbook `transform_kind` values, mapped onto the outcome each *could* justify. The mapping
#: alone never decides anything: it says which outcome is in question, and the preconditions
#: decide whether it is reached.
_KIND_TO_OUTCOME = {
    "normalisation": "normalisesTo",
    "derivation": "canDerive",
    "no_safe_transform": "noSafeTransform",
}


@dataclass(frozen=True)
class PreconditionAssessment:
    """Whether a candidate rule's preconditions are established, and what is outstanding."""

    status: PreconditionState
    missing: tuple[str, ...] = ()


def assess_preconditions(rule: TransformationRule) -> PreconditionAssessment:
    """Read what the rule *declares*. Its prose is quoted, never interpreted (DL-085).

    Two outcomes and no third. A rule that declares no preconditions has none outstanding. A
    rule that declares them in prose cannot be verified by automation, and ``unknown`` naming
    the prose is the honest answer — a matcher per rule identifier would be inventing
    scientific semantics and would tie the pipeline to one workbook's rules.
    """
    declared = (rule.preconditions or "").strip()
    if declared.casefold() in _DECLARES_NONE:
        return PreconditionAssessment(status=PreconditionState.NOT_APPLICABLE)
    return PreconditionAssessment(
        status=PreconditionState.UNKNOWN,
        missing=(
            "the rule states its preconditions in prose, which automation does not interpret; "
            f"a curator must establish them: {declared[:200]}",
        ),
    )


def representations_already_agree(
    normalised: NormalisedOccurrence | None,
    item: StandardItem | None,
    model: LoadedReferenceModel | None = None,
) -> tuple[bool, str]:
    """Whether the source and reference representations are compatible as they stand.

    This is the positive evidence ``none`` requires. It is deliberately **not** taken from
    D4: the workbook's own ``D4=equivalent`` "includes total meaning-preserving normalisation",
    which is a transformation, so D4 agreeing does not mean no transformation is needed.

    Three things must agree, and each must be represented on both sides. Anything absent
    yields ``False`` with the reason, because an unstated datatype is not an agreeing one.
    """
    if normalised is None or item is None:
        return False, "the source or reference representation was not available to compare"

    source_type = (normalised.datatype.datatype.value or "").strip().casefold()
    reference_type = (item.datatype or "").strip().casefold()
    if not source_type or not reference_type:
        return False, "a datatype is not stated on one side, so agreement cannot be established"
    if source_type != reference_type:
        return False, f"datatypes differ: source {source_type!r}, reference {reference_type!r}"

    source_unit = (normalised.unit.canonical if normalised.unit else None) or ""
    reference_unit = (item.unit or "").strip()
    if source_unit.casefold() != reference_unit.casefold():
        return False, (
            f"units differ: source {source_unit or 'none'!r}, "
            f"reference {reference_unit or 'none'!r}"
        )

    source_enumerated = normalised.response_domain is not None and bool(
        normalised.response_domain.options
    )
    # A value set naming a *measurement domain* is not an enumeration. The workbook has both
    # kinds under one column: OVG-VS-YESNO lists its values, while OVG-VS-TEMP-C and
    # OVG-VS-DATE name a scale and list none. Reading the identifier alone would treat every
    # date field as enumerated and make `none` unreachable for any of them.
    named_value_set = (item.value_set or "").strip()
    resolved = (
        next(
            (
                candidate
                for candidate in model.value_sets
                if candidate.value_set_id == named_value_set
            ),
            None,
        )
        if model is not None and named_value_set
        else None
    )
    reference_enumerated = bool(resolved.values) if resolved is not None else bool(named_value_set)
    if source_enumerated != reference_enumerated:
        return False, (
            "one side is enumerated and the other is not, so a value-domain mapping is in question"
        )
    if source_enumerated:
        return False, (
            "both sides are enumerated; whether the code sets correspond is a value-domain "
            "judgement, not an absence of transformation"
        )

    return True, (
        f"datatype {source_type!r} and unit {source_unit or 'none'!r} agree and neither side is "
        "enumerated, so the source value is already in the reference representation"
    )


def _decisive_value_domain_mismatch(dimensions: DimensionAssessmentSet | None) -> bool:
    """Whether represented evidence positively establishes the meaning cannot be preserved.

    ``D4=incompatible`` with ``D4q=yes`` is the workbook's own statement that the source
    answer structure cannot represent the reference proposition. That is a value-domain fact,
    not a correspondence relation, and reading it here does not make transformation depend on
    a relation (design rule 7).
    """
    if dimensions is None:
        return False
    states = {assessment.dimension: assessment.state for assessment in dimensions.assessments}
    return states.get(DimensionId.D4) == "incompatible" and states.get(DimensionId.D4Q) == "yes"


@dataclass(frozen=True)
class OutcomeDecision:
    """One outcome, the policy rule that produced it, and why."""

    outcome: str
    rule_id: str
    rationale: str
    evidence: tuple[EvidencePointer, ...] = ()


def _available(outcome: str, model: LoadedReferenceModel) -> str:
    """Fall back to `unknown` if a workbook somehow lacks the outcome we would return."""
    outcomes = model.transformation_outcomes
    if outcome in outcomes:
        return outcome
    return "unknown" if "unknown" in outcomes else next(iter(sorted(outcomes)))


def decide_outcome(
    *,
    model: LoadedReferenceModel,
    item: StandardItem | None,
    candidates: tuple[TransformationRule, ...],
    normalised: NormalisedOccurrence | None,
    dimensions: DimensionAssessmentSet | None,
) -> tuple[OutcomeDecision, PreconditionAssessment, TransformationRule | None]:
    """Decide the final outcome for one pair.

    Rules, in precedence order:

    ``TX-O01``  a single active normalisation rule with established preconditions → normalisesTo
    ``TX-O02``  a single active derivation rule with established preconditions   → canDerive
    ``TX-O03``  a governed no-safe-transform rule with established preconditions → noSafeTransform
    ``TX-O04``  D4=incompatible and D4q=yes: represented evidence that the meaning
                cannot be preserved                                              → noSafeTransform
    ``TX-O05``  a candidate exists but a precondition or evidential fact is unknown → unknown
    ``TX-O06``  no candidate, and the representations positively agree             → none
    ``TX-O07``  no candidate, and agreement could not be established               → unknown
    """
    # TX-O04 is checked before the candidate ladder: represented evidence that the meaning
    # cannot be preserved settles the question whatever rule the item happens to name.
    if _decisive_value_domain_mismatch(dimensions):
        return (
            OutcomeDecision(
                outcome=_available("noSafeTransform", model),
                rule_id="TX-O04",
                rationale=(
                    "D4=incompatible with a decisive answer-semantic mismatch (D4q=yes): "
                    "represented evidence establishes that the source answer structure cannot "
                    "represent the reference proposition, so no purpose-valid transformation is "
                    "justified"
                ),
                evidence=(
                    EvidencePointer(
                        side="source", attribute="D4", quote="incompatible", locator="dimension"
                    ),
                    EvidencePointer(
                        side="source", attribute="D4q", quote="yes", locator="dimension"
                    ),
                ),
            ),
            PreconditionAssessment(status=PreconditionState.NOT_APPLICABLE),
            None,
        )

    if len(candidates) > 1:
        identifiers = ", ".join(candidate.rule_id for candidate in candidates)
        return (
            OutcomeDecision(
                outcome=_available("unknown", model),
                rule_id="TX-O05",
                rationale=(
                    f"the reference item names more than one transformation rule ({identifiers}); "
                    "selecting between them is a semantic decision this stage does not make. "
                    "Every candidate is retained for curator review"
                ),
            ),
            PreconditionAssessment(
                status=PreconditionState.UNKNOWN,
                missing=(
                    f"which of {identifiers} applies to this source has not been established",
                ),
            ),
            None,
        )

    if candidates:
        rule = candidates[0]
        preconditions = assess_preconditions(rule)
        executable = model.is_executable(rule.rule_id)
        kind = rule.transform_kind.strip().casefold()
        implied = _KIND_TO_OUTCOME.get(kind)

        if not executable:
            return (
                OutcomeDecision(
                    outcome=_available("unknown", model),
                    rule_id="TX-O05",
                    rationale=(
                        f"{rule.rule_id} is the named candidate but is not executable under the "
                        f"configured policy ({model.executability_reason(rule.rule_id)}), so it "
                        "cannot have been applied"
                    ),
                ),
                PreconditionAssessment(
                    status=PreconditionState.UNKNOWN,
                    missing=(
                        f"{rule.rule_id} is not executable under the configured policy, so "
                        "whether a transformation is available is undetermined",
                    ),
                ),
                rule,
            )

        if implied is None:
            return (
                OutcomeDecision(
                    outcome=_available("unknown", model),
                    rule_id="TX-O05",
                    rationale=(
                        f"{rule.rule_id} declares transform_kind {rule.transform_kind!r}, which "
                        "this policy does not recognise; the candidate is retained and the "
                        "outcome is undetermined"
                    ),
                ),
                PreconditionAssessment(
                    status=PreconditionState.UNKNOWN,
                    missing=(f"transform_kind {rule.transform_kind!r} is not recognised",),
                ),
                rule,
            )

        if not preconditions_established(preconditions.status):
            return (
                OutcomeDecision(
                    outcome=_available("unknown", model),
                    rule_id="TX-O05",
                    rationale=(
                        f"{rule.rule_id} is a relevant candidate for {implied}, but its "
                        "preconditions are not established from represented evidence. The "
                        "workbook defines this outcome for exactly that case, and the candidate "
                        "is retained for curator review (DL-085)"
                    ),
                    evidence=(
                        EvidencePointer(
                            side="reference",
                            attribute="transformation_rule.preconditions",
                            quote=(rule.preconditions or "not stated")[:200],
                        ),
                    ),
                ),
                preconditions,
                rule,
            )

        policy_rule = {
            "normalisesTo": "TX-O01",
            "canDerive": "TX-O02",
            "noSafeTransform": "TX-O03",
        }[implied]
        return (
            OutcomeDecision(
                outcome=_available(implied, model),
                rule_id=policy_rule,
                rationale=(
                    f"{rule.rule_id} is active, executable, and declares no preconditions "
                    f"outstanding, so {implied} is established under a named rule"
                ),
                evidence=(
                    EvidencePointer(
                        side="reference",
                        attribute="transformation_rule",
                        quote=(rule.rule or "")[:200],
                    ),
                ),
            ),
            preconditions,
            rule,
        )

    # No candidate rule. Absence of one is not evidence that no transformation is required.
    agrees, reason = representations_already_agree(normalised, item, model)
    if agrees:
        return (
            OutcomeDecision(
                outcome=_available("none", model),
                rule_id="TX-O06",
                rationale=(
                    f"the reference item names no transformation rule and {reason}, so no "
                    "transformation is required beyond preserving the source value"
                ),
                evidence=(
                    EvidencePointer(side="source", attribute="representation", quote=reason[:200]),
                ),
            ),
            PreconditionAssessment(status=PreconditionState.NOT_APPLICABLE),
            None,
        )

    return (
        OutcomeDecision(
            outcome=_available("unknown", model),
            rule_id="TX-O07",
            rationale=(
                "the reference item names no transformation rule, and whether any is required "
                f"could not be established: {reason}. Absence of a named rule is not evidence "
                "that the representations already agree (DL-085)"
            ),
        ),
        PreconditionAssessment(
            status=PreconditionState.UNKNOWN,
            missing=(
                "no transformation rule is named and representational agreement could not be "
                f"established: {reason}",
            ),
        ),
        None,
    )
