"""Stage D — automated D1-D7 assessment on the frozen challenge set (DL-098).

**What this evaluates, and what it cannot.** The frozen 50-pair development set contains 44
`doesNotMatch` and 6 `abstain`. It contains no `conformsTo`, `refines` or `closeMatch`. So Stage D
evaluates dimension assessment, `doesNotMatch` detection, abstention behaviour and false-positive
linking — and reports the three absent relation classes as **not estimable in the development
reference set**. A precision figure for a class with zero instances is not a small sample; it is
no sample, and reporting one would invent an estimate out of an empty cell.

**It is a challenge set, not a prevalence sample.** The 50 pairs were deliberately enriched with
near-lexical confounders and distant controls. Every figure here is *challenge-set performance*
and none of it estimates how often correspondence occurs in a real form.

**Nothing about the frozen method changes.** D1-D7 definitions, the correspondence predicates and
the reference model are untouched; this module assembles frozen components and scores what they
produce. D7 stays outside correspondence derivation, excluded by the deriver itself.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from enum import StrEnum

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.experiments.context_first_v1.terminology import TERMINOLOGY_VERSION

__all__ = [
    "D4Q_TRIGGER_STATE",
    "NOT_ESTIMABLE",
    "NOT_ESTIMABLE_NO_ASSERTIONS",
    "STAGE_D_VERSION",
    "ConditionalDimensionScore",
    "CorrespondenceScore",
    "DimensionScore",
    "PairConstruction",
    "RelationClass",
    "StageDArm",
    "cohens_kappa",
    "score_conditional_dimension",
    "score_correspondence",
    "score_dimension",
]

STAGE_D_VERSION = "context-first-v1-stage-d-1.1.0"

#: The marker written wherever the reference set cannot support a metric. Never a zero, never a
#: blank: both would read as a measurement.
NOT_ESTIMABLE = "not estimable in the development reference set"

#: Written where a rate has no denominator because the system never made the assertion the
#: rate would be about. Distinct from NOT_ESTIMABLE: the reference set is fine, the system
#: simply produced nothing to score.
NOT_ESTIMABLE_NO_ASSERTIONS = "not_estimable_no_assertions"

#: The D4 state that makes D4q applicable. Read from the frozen policy, not redefined here.
D4Q_TRIGGER_STATE = "incompatible"

#: The dimensions assessed, in the order every table reports them. D4q is conditional on D4.
DIMENSIONS = ("D1", "D2", "D3", "D4", "D4q", "D5", "D6", "D7")

#: Dimensions that feed correspondence derivation. D7 is absent by design and stays absent.
CORRESPONDENCE_DIMENSIONS = ("D1", "D2", "D3", "D4", "D4q", "D5", "D6")

#: States that mean "the evidence did not settle this", not a verdict about the pair.
ABSTAINING_STATES = frozenset({"unknown", "not_represented", ""})


class RelationClass(StrEnum):
    """The correspondence relations the workbook defines."""

    CONFORMS_TO = "conformsTo"
    REFINES = "refines"
    CLOSE_MATCH = "closeMatch"
    DOES_NOT_MATCH = "doesNotMatch"


#: A system emitting any of these against a human `doesNotMatch` is a false positive link: it
#: has asserted a correspondence a reviewer rejected.
POSITIVE_RELATIONS = frozenset(
    {RelationClass.CONFORMS_TO, RelationClass.REFINES, RelationClass.CLOSE_MATCH}
)


class PairConstruction(StrEnum):
    """How a challenge pair was built. Declared at sampling, never inferred afterwards."""

    NEAR_LEXICAL = "near_lexical"
    DISTANT_CONTROL = "distant_control"


class StageDArm(Contract):
    """One pre-specified assessment condition.

    The arms differ in what the assessment may *read* and which frozen layers are engaged. They
    do not differ in the dimension definitions, the state vocabulary or the predicates.
    """

    name: str = Field(min_length=1)
    description: str
    #: Wording only: the source's own text, with no structural occurrence representation.
    wording_only: bool = False
    #: The Stage 16/17 per-dimension evidence views, which are the deterministic semantic
    #: assessment layer. Off in D-A and D-B, on in D-C and D-D.
    dimension_views: bool = False
    #: Selective local model assistance under the already-defined policy. Never overrides a
    #: deterministic or human-governed rule; provenance is retained per dimension.
    assistance: bool = False


STAGE_D_ARMS: tuple[StageDArm, ...] = (
    StageDArm(
        name="D-A",
        description="wording only: source label/question wording and the named reference item",
        wording_only=True,
    ),
    StageDArm(
        name="D-B",
        description="full bounded Chapter 3 occurrence representation plus reference metadata",
    ),
    StageDArm(
        name="D-C",
        description="full representation plus the deterministic per-dimension evidence views",
        dimension_views=True,
    ),
    StageDArm(
        name="D-D",
        description="D-C plus selective local model assistance under the frozen policy",
        dimension_views=True,
        assistance=True,
    ),
)


class DimensionScore(Contract):
    """Automated agreement with the adjudicated human state, for one dimension in one arm.

    Determinate and unknown outcomes are counted separately throughout. Agreeing with a human
    `unknown` by also returning `unknown` is **not** successful substantive assessment: both
    parties declined, and reporting that as agreement inflates a refusal into a result. The
    substantive figure is `agreement_among_system_determinate_rate`.
    """

    arm: str
    dimension: str
    #: Cases where the human recorded a state at all. Everything below is over these.
    n: int = Field(ge=0)

    system_determinate_n: int = 0
    system_determinate_rate: float = 0.0
    system_unknown_n: int = 0
    system_unknown_rate: float = 0.0
    human_unknown_n: int = 0
    human_unknown_rate: float = 0.0

    exact_agreement_all_n: int = 0
    exact_agreement_all_rate: float = 0.0
    #: Agreement restricted to cases where the system actually committed to a state.
    agreement_among_system_determinate_n: int = 0
    agreement_among_system_determinate_rate: float | str = NOT_ESTIMABLE_NO_ASSERTIONS

    kappa: float | str = NOT_ESTIMABLE
    constant_system_output: bool = Field(
        default=False,
        description=(
            "The system returned one state for every case. Kappa may still be mathematically "
            "defined, and is then 0.0, but it is not substantively informative."
        ),
    )
    macro_f1: float | str = NOT_ESTIMABLE
    confusion_matrix: tuple[tuple[str, str, int], ...] = Field(
        default=(), description="(human state, system state, count)."
    )
    errors_by_construction: tuple[tuple[str, int, int], ...] = Field(
        default=(), description="(construction, errors, cases)."
    )
    stage_d_version: str = STAGE_D_VERSION
    terminology_version: str = TERMINOLOGY_VERSION


class ConditionalDimensionScore(Contract):
    """D4q, on the conditional denominator that actually defines it.

    D4q qualifies an incompatible value domain. Scoring it over all 50 pairs would put 15 cases
    in the denominator where the question was never asked, and count `not_applicable` as an
    abstention -- which it is not. It is the correct answer to a question that did not arise.
    """

    arm: str
    dimension: str = "D4q"
    trigger: str = D4Q_TRIGGER_STATE
    #: Cases where the adjudicated D4 reached the trigger state, so D4q genuinely applies.
    eligible_n: int = 0
    not_applicable_n: int = Field(
        default=0,
        description="Human `not_applicable`: the condition did not arise. Never an abstention.",
    )
    system_determinate_n: int = 0
    system_determinate_rate: float = 0.0
    system_unknown_n: int = 0
    exact_agreement_n: int = 0
    exact_agreement_rate: float | str = NOT_ESTIMABLE
    by_human_state: tuple[tuple[str, int, int], ...] = Field(
        default=(), description="(human state within eligible cases, agreed, total)."
    )
    confusion_matrix: tuple[tuple[str, str, int], ...] = ()
    kappa: float | str = NOT_ESTIMABLE
    constant_system_output: bool = False
    stage_d_version: str = STAGE_D_VERSION


class CorrespondenceScore(Contract):
    """Derived-relation behaviour, reported only where the reference set supports it."""

    arm: str
    cases: int = Field(ge=0)

    #: What the system did, before any comparison with a human.
    system_abstention_n: int = 0
    system_abstention_rate: float = 0.0
    system_determinate_relation_n: int = 0
    system_determinate_relation_rate: float = 0.0

    #: Agreement on the decision outcome itself (assert vs abstain), not on the relation.
    exact_decision_outcome_agreement_n: int = 0
    exact_decision_outcome_agreement_rate: float = 0.0

    human_abstention_n: int = 0
    human_abstention_prevalence: float = 0.0
    #: Of the human abstentions, how many the system also abstained on.
    abstention_sensitivity: float | str = NOT_ESTIMABLE
    #: Of the system's abstentions, how many the humans also abstained on. Low precision with
    #: perfect sensitivity is the signature of a system that abstains indiscriminately.
    abstention_precision: float | str = NOT_ESTIMABLE

    human_does_not_match: int = 0
    does_not_match_recall: float | str = NOT_ESTIMABLE

    #: Positive relations the system asserted: conformsTo, refines or closeMatch.
    positive_relation_assertions: int = 0
    #: Positive assertions made against a human `doesNotMatch`, per pair.
    unsupported_positive_assertions: int = 0
    unsupported_positive_assertions_per_pair: float = 0.0
    unsupported_positive_examples: tuple[tuple[str, str], ...] = ()
    positive_assertion_precision: float | str = NOT_ESTIMABLE_NO_ASSERTIONS
    vacuity_note: str = Field(
        default="",
        description=(
            "Set where zero unsupported positive assertions is vacuous rather than earned, "
            "because the system asserted no positive relation at all."
        ),
    )

    #: Classes with no instance in the reference set. Recorded by name so the absence is visible
    #: rather than inferred from a missing row.
    not_estimable_classes: tuple[str, ...] = ()
    reference_set_character: str = (
        "challenge set, enriched for near-lexical confounders and distant controls; not a "
        "prevalence sample"
    )
    stage_d_version: str = STAGE_D_VERSION


def cohens_kappa(human: Sequence[str], system: Sequence[str]) -> float | str:
    """Cohen's kappa, or the not-estimable marker only where the denominator vanishes.

    A constant rater does **not** by itself make kappa undefined. Where one rater assigns a
    single state and the other varies, expected agreement equals observed agreement and kappa is
    a well-defined 0.0 -- the correct reading: the constant rater carries no information beyond
    chance. Refusing to compute it there, as an earlier version did, hid a real zero behind a
    marker meant for genuinely unmeasurable quantities.

    The marker is returned only where `1 - expected_agreement` is zero, which happens when both
    raters are constant on the same state and every quantity in the formula degenerates.
    """
    if not human or len(human) != len(system):
        return NOT_ESTIMABLE

    total = len(human)
    observed = sum(1 for a, b in zip(human, system, strict=True) if a == b) / total
    human_counts = Counter(human)
    system_counts = Counter(system)
    expected = sum(
        (human_counts[state] / total) * (system_counts[state] / total)
        for state in {*human, *system}
    )
    if 1 - expected == 0:
        return NOT_ESTIMABLE
    return (observed - expected) / (1 - expected)


def _macro_f1(human: Sequence[str], system: Sequence[str]) -> float | str:
    """Macro F1 over the states the humans actually used.

    Not estimable where the humans used one state: a macro average over a single class is that
    class's F1 wearing a more impressive name.
    """
    classes = sorted({*human})
    if len(classes) < 2:
        return NOT_ESTIMABLE
    scores: list[float] = []
    for state in classes:
        true_positive = sum(
            1 for a, b in zip(human, system, strict=True) if a == state and b == state
        )
        predicted = sum(1 for b in system if b == state)
        actual = sum(1 for a in human if a == state)
        precision = true_positive / predicted if predicted else 0.0
        recall = true_positive / actual if actual else 0.0
        scores.append(
            2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
        )
    return sum(scores) / len(scores)


def score_dimension(
    *,
    arm: str,
    dimension: str,
    human_states: Sequence[str],
    system_states: Sequence[str],
    constructions: Sequence[str],
) -> DimensionScore:
    """Score one dimension in one arm against the adjudicated human states.

    Only cases where the human recorded a state are counted. Determinate and unknown outcomes
    are then separated: agreeing with a human `unknown` by also returning `unknown` is two
    parties declining, not a substantive assessment, so it is reported apart from
    `agreement_among_system_determinate_rate` rather than folded into one headline.
    """
    if not (len(human_states) == len(system_states) == len(constructions)):
        raise ValueError("dimension scoring needs one system state per human state")

    triples = [
        (human, system, construction)
        for human, system, construction in zip(
            human_states, system_states, constructions, strict=True
        )
        if human
    ]
    if not triples:
        return DimensionScore(arm=arm, dimension=dimension, n=0)

    humans = [human for human, _, _ in triples]
    systems = [system for _, system, _ in triples]
    total = len(triples)

    determinate = [
        (human, system)
        for human, system in zip(humans, systems, strict=True)
        if system not in ABSTAINING_STATES
    ]
    agreed_all = sum(1 for human, system in zip(humans, systems, strict=True) if human == system)
    agreed_determinate = sum(1 for human, system in determinate if human == system)

    errors_by_construction: dict[str, list[int]] = {}
    for human, system, construction in triples:
        bucket = errors_by_construction.setdefault(construction or "unrecorded", [0, 0])
        bucket[1] += 1
        if human != system:
            bucket[0] += 1

    return DimensionScore(
        arm=arm,
        dimension=dimension,
        n=total,
        system_determinate_n=len(determinate),
        system_determinate_rate=len(determinate) / total,
        system_unknown_n=total - len(determinate),
        system_unknown_rate=(total - len(determinate)) / total,
        human_unknown_n=sum(1 for human in humans if human in ABSTAINING_STATES),
        human_unknown_rate=sum(1 for human in humans if human in ABSTAINING_STATES) / total,
        exact_agreement_all_n=agreed_all,
        exact_agreement_all_rate=agreed_all / total,
        agreement_among_system_determinate_n=agreed_determinate,
        agreement_among_system_determinate_rate=(
            agreed_determinate / len(determinate) if determinate else NOT_ESTIMABLE_NO_ASSERTIONS
        ),
        kappa=cohens_kappa(humans, systems),
        constant_system_output=len({*systems}) == 1,
        macro_f1=_macro_f1(humans, systems),
        confusion_matrix=tuple(
            (human, system, count)
            for (human, system), count in sorted(Counter(zip(humans, systems, strict=True)).items())
        ),
        errors_by_construction=tuple(
            (name, errors, cases)
            for name, (errors, cases) in sorted(errors_by_construction.items())
        ),
    )


def score_conditional_dimension(
    *,
    arm: str,
    human_d4: Sequence[str],
    human_d4q: Sequence[str],
    system_d4q: Sequence[str],
) -> ConditionalDimensionScore:
    """Score D4q on the denominator that defines it: the adjudicated D4 reached its trigger.

    `not_applicable` is counted and reported, never treated as an abstention. It is the correct
    answer to a question that did not arise, and folding it into an abstention rate would score
    the system for declining something nobody asked.
    """
    if not (len(human_d4) == len(human_d4q) == len(system_d4q)):
        raise ValueError("D4q scoring needs one system state per human state")

    eligible = [
        (human, system)
        for d4, human, system in zip(human_d4, human_d4q, system_d4q, strict=True)
        if d4 == D4Q_TRIGGER_STATE and human
    ]
    not_applicable = sum(1 for state in human_d4q if state == "not_applicable")

    if not eligible:
        return ConditionalDimensionScore(arm=arm, eligible_n=0, not_applicable_n=not_applicable)

    humans = [human for human, _ in eligible]
    systems = [system for _, system in eligible]
    determinate = [system for system in systems if system not in ABSTAINING_STATES]
    agreed = sum(1 for human, system in eligible if human == system)

    by_state: dict[str, list[int]] = {}
    for human, system in eligible:
        bucket = by_state.setdefault(human, [0, 0])
        bucket[1] += 1
        if human == system:
            bucket[0] += 1

    return ConditionalDimensionScore(
        arm=arm,
        eligible_n=len(eligible),
        not_applicable_n=not_applicable,
        system_determinate_n=len(determinate),
        system_determinate_rate=len(determinate) / len(eligible),
        system_unknown_n=len(eligible) - len(determinate),
        exact_agreement_n=agreed,
        exact_agreement_rate=agreed / len(eligible),
        by_human_state=tuple(
            (state, agreed_count, total)
            for state, (agreed_count, total) in sorted(by_state.items())
        ),
        confusion_matrix=tuple(
            (human, system, count) for (human, system), count in sorted(Counter(eligible).items())
        ),
        kappa=cohens_kappa(humans, systems),
        constant_system_output=len({*systems}) == 1,
    )


def score_correspondence(
    *,
    arm: str,
    human_relations: Sequence[str],
    system_relations: Sequence[str | None],
    pair_ids: Sequence[str],
) -> CorrespondenceScore:
    """Relation-level behaviour, reported only where the 50-pair set supports it.

    `human_relations` uses the recorded value, with `abstain` meaning no relation was derived.
    `system_relations` uses None for the same thing, so the two are compared on meaning.

    Abstention is reported with **both** sensitivity and precision. A system that abstains on
    everything scores perfect sensitivity, and only precision reveals that it did so
    indiscriminately.
    """
    if not (len(human_relations) == len(system_relations) == len(pair_ids)):
        raise ValueError("correspondence scoring needs one system relation per human relation")

    total = len(human_relations)
    if total == 0:
        return CorrespondenceScore(arm=arm, cases=0)

    human_abstained = [index for index, value in enumerate(human_relations) if value == "abstain"]
    does_not_match = [
        index
        for index, value in enumerate(human_relations)
        if value == RelationClass.DOES_NOT_MATCH
    ]
    system_abstained = [index for index, value in enumerate(system_relations) if value is None]
    system_determinate = [
        index for index, value in enumerate(system_relations) if value is not None
    ]

    both_abstained = sum(1 for index in human_abstained if system_relations[index] is None)
    outcome_agreement = both_abstained + sum(
        1 for index in system_determinate if human_relations[index] != "abstain"
    )
    detected = sum(
        1 for index in does_not_match if system_relations[index] == RelationClass.DOES_NOT_MATCH
    )

    positive = [
        index
        for index, value in enumerate(system_relations)
        if value is not None and value in POSITIVE_RELATIONS
    ]
    unsupported = [
        index for index in positive if human_relations[index] == RelationClass.DOES_NOT_MATCH
    ]

    present = {value for value in human_relations if value != "abstain"}
    absent = tuple(relation.value for relation in RelationClass if relation.value not in present)

    return CorrespondenceScore(
        arm=arm,
        cases=total,
        system_abstention_n=len(system_abstained),
        system_abstention_rate=len(system_abstained) / total,
        system_determinate_relation_n=len(system_determinate),
        system_determinate_relation_rate=len(system_determinate) / total,
        exact_decision_outcome_agreement_n=outcome_agreement,
        exact_decision_outcome_agreement_rate=outcome_agreement / total,
        human_abstention_n=len(human_abstained),
        human_abstention_prevalence=len(human_abstained) / total,
        abstention_sensitivity=(
            both_abstained / len(human_abstained) if human_abstained else NOT_ESTIMABLE
        ),
        abstention_precision=(
            both_abstained / len(system_abstained)
            if system_abstained
            else NOT_ESTIMABLE_NO_ASSERTIONS
        ),
        human_does_not_match=len(does_not_match),
        does_not_match_recall=(detected / len(does_not_match) if does_not_match else NOT_ESTIMABLE),
        positive_relation_assertions=len(positive),
        unsupported_positive_assertions=len(unsupported),
        unsupported_positive_assertions_per_pair=len(unsupported) / total,
        unsupported_positive_examples=tuple(
            (pair_ids[index], str(system_relations[index])) for index in unsupported[:10]
        ),
        positive_assertion_precision=(
            (len(positive) - len(unsupported)) / len(positive)
            if positive
            else NOT_ESTIMABLE_NO_ASSERTIONS
        ),
        vacuity_note=(
            ""
            if positive
            else (
                "Zero unsupported positive assertions is VACUOUS, not earned: the system "
                "asserted no positive relation at all, so there was no opportunity to make an "
                "unsupported one. This figure is evidence of abstention, not of precision."
            )
        ),
        not_estimable_classes=absent,
    )
