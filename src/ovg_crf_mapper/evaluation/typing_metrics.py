"""Import, normalisation, and eligibility metrics.

Two of these need no gold data at all. Structural fidelity and the unrepresented-evidence rate
are properties of the import itself — how much of the source survived, and how much of what
did survive the pipeline could not represent — so they are computed and reported whether or
not anyone has adjudicated anything. They are labelled as fidelity, not as correctness: a
field that was read faithfully may still have been read into the wrong slot.

Eligibility precision and recall do need gold, and say so when it is absent.
"""

from __future__ import annotations

from collections.abc import Sequence

from ovg_crf_mapper.contracts.enums import (
    ComponentKind,
    ExpressionParseStatus,
    TypingDecision,
)
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.eligibility.engine import EligibilityResult
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.evaluation.metrics import (
    MetricResult,
    Prediction,
    accuracy,
    macro_f1,
    not_evaluable,
    per_class_scores,
)
from ovg_crf_mapper.normalisation.service import NormalisationResult

__all__ = [
    "evaluate_eligibility",
    "evaluate_import_fidelity",
    "evaluate_normalisation_fidelity",
]

#: Kinds that must never be judged linkable. A false inclusion here is the failure mode the
#: plan names, and it is counted separately from ordinary error.
_NON_CLINICAL_KINDS = frozenset(
    {
        ComponentKind.INTERFACE_CONTROL,
        ComponentKind.SECTION_HEADING,
        ComponentKind.INSTRUCTION,
        ComponentKind.PRESENTATION_ONLY,
    }
)


def evaluate_import_fidelity(imported: CanonicalImportResult) -> tuple[MetricResult, ...]:
    """How much of the source survived import, and how much could not be represented.

    Reproducibility, not correctness. Every figure is a count of what the import produced
    against what it read.
    """
    occurrences = imported.occurrences
    total = len(occurrences)
    if total == 0:
        return (not_evaluable("structural_fidelity", "the import produced no occurrences"),)

    with_text = sum(1 for o in occurrences if o.source_text_original or o.source_text_normalised)
    with_datatype = sum(1 for o in occurrences if o.source_datatype)
    with_domain = sum(1 for o in occurrences if o.source_response_domain is not None)
    # Native evidence with no canonical slot. Reported as a *volume* rather than a rate:
    # every REDCap row carries some platform profile, so "fraction of components with any"
    # is 1.0 on every run and says nothing. How much sits outside the canonical fields is
    # the figure that varies.
    profile_entries = sum(len(o.platform_profile) for o in occurrences)
    warned = sum(1 for o in occurrences if o.import_warnings)

    return (
        MetricResult(
            name="structural_fidelity/components_with_source_text",
            value=with_text / total,
            numerator=with_text,
            denominator=total,
        ),
        MetricResult(
            name="datatype_fidelity/components_with_a_source_datatype",
            value=with_datatype / total,
            numerator=with_datatype,
            denominator=total,
        ),
        MetricResult(
            name="value_domain_fidelity/components_with_a_response_domain",
            value=with_domain / total,
            numerator=with_domain,
            denominator=total,
        ),
        MetricResult(
            name="unrepresented_evidence/platform_profile_entries_per_component",
            value=profile_entries / total,
            numerator=profile_entries,
            denominator=total,
            detail={
                "components_with_any": float(sum(1 for o in occurrences if o.platform_profile))
            },
        ),
        MetricResult(
            name="unrepresented_evidence/components_with_an_import_warning",
            value=warned / total,
            numerator=warned,
            denominator=total,
            detail={"import_findings": float(len(imported.findings))},
        ),
    )


def evaluate_normalisation_fidelity(
    normalised: NormalisationResult,
) -> tuple[MetricResult, ...]:
    """How much applicability and derivation logic the parser could represent.

    A parse failure and an absent expression are different outcomes and are counted
    separately: "there was no branching logic" is not evidence that the parser works.
    """
    results = normalised.occurrences
    total = len(results)
    if total == 0:
        return (not_evaluable("applicability_extraction", "nothing was normalised"),)

    applicability_present = [o for o in results if o.applicability is not None]
    applicability_parsed = sum(
        1
        for o in applicability_present
        if o.applicability is not None
        and o.applicability.expression.parse_status is ExpressionParseStatus.PARSED
    )
    derivation_present = [o for o in results if o.derivation is not None]
    derivation_parsed = sum(
        1
        for o in derivation_present
        if o.derivation is not None and o.derivation.parse_status is ExpressionParseStatus.PARSED
    )

    metrics: list[MetricResult] = []
    if applicability_present:
        metrics.append(
            MetricResult(
                name="applicability_extraction/parsed_where_an_expression_exists",
                value=applicability_parsed / len(applicability_present),
                numerator=applicability_parsed,
                denominator=len(applicability_present),
                detail={
                    "components_without_any_expression": float(total - len(applicability_present))
                },
            )
        )
    else:
        metrics.append(
            not_evaluable(
                "applicability_extraction/parsed_where_an_expression_exists",
                "no component in this form carries an applicability expression",
                denominator=total,
            )
        )

    if derivation_present:
        metrics.append(
            MetricResult(
                name="derivation_extraction/parsed_where_an_expression_exists",
                value=derivation_parsed / len(derivation_present),
                numerator=derivation_parsed,
                denominator=len(derivation_present),
            )
        )
    else:
        metrics.append(
            not_evaluable(
                "derivation_extraction/parsed_where_an_expression_exists",
                "no component in this form carries a derivation expression",
                denominator=total,
            )
        )
    metrics.append(
        MetricResult(
            name="normalisation_findings",
            value=len(normalised.findings) / total,
            numerator=len(normalised.findings),
            denominator=total,
        )
    )
    return tuple(metrics)


def evaluate_eligibility(
    eligibility: EligibilityResult,
    gold: GoldDataset,
    *,
    split: Split | None = None,
) -> tuple[MetricResult, ...]:
    """Eligibility precision, recall, and the two named failure modes.

    False inclusion of an interface control and false exclusion of a derived clinical field
    are reported as their own counts, because they are the errors that matter and a single F1
    would let one hide behind the other.
    """
    eligibility_gold = gold.as_lookup(LabelledAxis.ELIGIBILITY, split)
    kind_gold = gold.as_lookup(LabelledAxis.COMPONENT_KIND, split)

    if not eligibility_gold and not kind_gold:
        return (
            not_evaluable(
                "eligibility/macro_f1",
                "no adjudicated eligibility or component-kind labels are available",
            ),
        )

    decisions = [
        Prediction(
            case_id=a.occurrence_id,
            gold=eligibility_gold.get(a.occurrence_id),
            predicted=a.typing.decision.value,
        )
        for a in eligibility.assessments
    ]
    kinds = [
        Prediction(
            case_id=a.occurrence_id,
            gold=kind_gold.get(a.occurrence_id),
            predicted=(
                None
                if a.typing.component_kind is ComponentKind.UNKNOWN
                else a.typing.component_kind.value
            ),
        )
        for a in eligibility.assessments
    ]

    metrics: list[MetricResult] = [
        accuracy(decisions, name="eligibility/decision_accuracy"),
        macro_f1(decisions, name="eligibility/decision_macro_f1"),
        macro_f1(kinds, name="component_kind/macro_f1"),
    ]

    for label, counts in sorted(per_class_scores(decisions).items()):
        if counts.precision is not None:
            metrics.append(
                MetricResult(
                    name=f"eligibility/precision[{label}]",
                    value=counts.precision,
                    numerator=counts.true_positive,
                    denominator=counts.true_positive + counts.false_positive,
                )
            )
        if counts.recall is not None:
            metrics.append(
                MetricResult(
                    name=f"eligibility/recall[{label}]",
                    value=counts.recall,
                    numerator=counts.true_positive,
                    denominator=counts.true_positive + counts.false_negative,
                )
            )

    metrics.extend(_named_failure_modes(eligibility, kind_gold, eligibility_gold))
    return tuple(metrics)


def _named_failure_modes(
    eligibility: EligibilityResult,
    kind_gold: dict[str, str | None],
    eligibility_gold: dict[str, str | None],
) -> Sequence[MetricResult]:
    """False inclusion of interface controls; false exclusion of derived clinical fields.

    Both denominators count only cases the run actually produced. A gold label naming a
    component this run never saw is ungraded, not a success: counting it as one would let a
    gold set drawn from a different form report a perfect false-inclusion rate.
    """
    by_id = {a.occurrence_id: a for a in eligibility.assessments}
    non_clinical = {kind.value for kind in _NON_CLINICAL_KINDS}

    labelled_controls = [case for case, kind in kind_gold.items() if kind in non_clinical]
    controls = [case for case in labelled_controls if case in by_id]
    included = [case for case in controls if by_id[case].typing.decision is TypingDecision.LINKABLE]

    labelled_derived = [
        case
        for case, kind in kind_gold.items()
        if kind == ComponentKind.DERIVED_VALUE.value
        and eligibility_gold.get(case) == TypingDecision.LINKABLE.value
    ]
    derived = [case for case in labelled_derived if case in by_id]
    # There is no "not linkable" decision: a component the pipeline declines to link is
    # notApplicable. needs_review is not an exclusion — it is a request for a human.
    excluded = [
        case for case in derived if by_id[case].typing.decision is TypingDecision.NOT_APPLICABLE
    ]

    results: list[MetricResult] = []
    if controls:
        results.append(
            MetricResult(
                name="eligibility/false_inclusion_of_interface_controls",
                value=len(included) / len(controls),
                numerator=len(included),
                denominator=len(controls),
                detail={
                    "labelled_but_absent_from_this_run": float(
                        len(labelled_controls) - len(controls)
                    )
                },
            )
        )
    else:
        results.append(
            not_evaluable(
                "eligibility/false_inclusion_of_interface_controls",
                (
                    f"{len(labelled_controls)} component(s) are labelled as an interface "
                    "control, heading, or instruction, but none of them appears in this run"
                )
                if labelled_controls
                else "no component is labelled as an interface control, heading, or instruction",
            )
        )

    if derived:
        results.append(
            MetricResult(
                name="eligibility/false_exclusion_of_derived_clinical_fields",
                value=len(excluded) / len(derived),
                numerator=len(excluded),
                denominator=len(derived),
                detail={
                    "labelled_but_absent_from_this_run": float(len(labelled_derived) - len(derived))
                },
            )
        )
    else:
        results.append(
            not_evaluable(
                "eligibility/false_exclusion_of_derived_clinical_fields",
                (
                    f"{len(labelled_derived)} component(s) are labelled as a derived value "
                    "that should be linkable, but none of them appears in this run"
                )
                if labelled_derived
                else "no component is labelled as a derived value that should be linkable",
            )
        )
    return results
