"""The four derived flags the workbook's predicates reference but never define.

`NARROWING_PRESENT`, `KNOWN_MISMATCH_OR_OVERLAP`, `REQUIRED_UNKNOWN_PRESENT` and
`NO_RELATION_RULE_RESOLVES` each appear exactly once in `Correspondence_Rules`, inside their
own `logic_expression`, and nowhere else in the workbook. Their definitions are the approved
ones from DL-001.

They are **evaluator-derived**, never stored as workbook vocabulary, and the policy version
that produced them travels with every predicate trace.

`REQUIRED_UNKNOWN_PRESENT` is the one that cannot be computed by inspection. Whether an
unknown matters depends on whether resolving it differently would change the relation, so it
is computed **counterfactually**: enumerate the valid resolutions of the unresolved
dimensions, derive the relation each would produce, and check whether they agree.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from itertools import product

from ovg_crf_mapper.contracts.enums import DEFINING_DIMENSIONS, DimensionId

__all__ = [
    "FLAG_POLICY_VERSION",
    "CounterfactualResult",
    "FlagValues",
    "derive_known_mismatch_or_overlap",
    "derive_narrowing_present",
    "required_unknown_present",
]

#: Version of these derivations. Recorded in every predicate trace so a stored decision can
#: be traced to the definitions that produced it.
FLAG_POLICY_VERSION = "DL-001-approved-1"

#: The states that count as genuine narrowing, per dimension (DL-001).
_NARROWING: dict[DimensionId, frozenset[str]] = {
    DimensionId.D1: frozenset({"source_narrower"}),
    DimensionId.D4: frozenset({"source_more_granular", "source_restricted"}),
    DimensionId.D5: frozenset({"source_narrower"}),
    DimensionId.D6: frozenset({"source_narrower"}),
}

#: The states that count as a known mismatch or overlap, per dimension (DL-001).
#: D4 is deliberately absent: `incompatible` counts only when qualified by D4q, which is
#: handled separately below.
_MISMATCH: dict[DimensionId, frozenset[str]] = {
    DimensionId.D1: frozenset({"overlapping"}),
    DimensionId.D3: frozenset({"incompatible"}),
    DimensionId.D5: frozenset({"different"}),
    DimensionId.D6: frozenset({"different"}),
}

#: D4q values under which an incompatible D4 counts as a known mismatch rather than a
#: decisive one (DL-001).
_D4Q_NON_DECISIVE: frozenset[str] = frozenset({"no", "not_applicable"})

_UNKNOWN = "unknown"


@dataclass(frozen=True)
class FlagValues:
    """The derived flags for one pair, with what produced each."""

    narrowing_present: bool
    known_mismatch_or_overlap: bool
    required_unknown_present: bool | None
    no_relation_rule_resolves: bool
    policy_version: str = FLAG_POLICY_VERSION
    narrowing_evidence: tuple[str, ...] = ()
    mismatch_evidence: tuple[str, ...] = ()
    counterfactual: CounterfactualResult | None = None

    def as_mapping(self) -> dict[str, bool]:
        """The flags in the form a predicate environment consumes."""
        return {
            "NARROWING_PRESENT": self.narrowing_present,
            "KNOWN_MISMATCH_OR_OVERLAP": self.known_mismatch_or_overlap,
            "REQUIRED_UNKNOWN_PRESENT": bool(self.required_unknown_present),
            "NO_RELATION_RULE_RESOLVES": self.no_relation_rule_resolves,
        }


@dataclass(frozen=True)
class CounterfactualResult:
    """What enumerating the unknowns showed."""

    unresolved_dimensions: tuple[str, ...]
    combinations_evaluated: int
    distinct_outcomes: tuple[str | None, ...]
    relationship_determining: bool
    truncated: bool = False
    note: str | None = None


def derive_narrowing_present(states: dict[str, str]) -> tuple[bool, tuple[str, ...]]:
    """Whether at least one dimension is genuinely narrower than the reference item."""
    evidence = [
        f"{dimension.value}={states[dimension.value]}"
        for dimension, narrowing in _NARROWING.items()
        if states.get(dimension.value) in narrowing
    ]
    return bool(evidence), tuple(evidence)


def derive_known_mismatch_or_overlap(states: dict[str, str]) -> tuple[bool, tuple[str, ...]]:
    """Whether a *known* defining mismatch or overlap is present.

    "Known" is read strictly: an ``unknown`` state never satisfies this. D4 `incompatible`
    counts only when D4q says the incompatibility is not decisive — an incompatibility that
    *is* decisive belongs to `doesNotMatch`, not to `closeMatch`.
    """
    evidence = [
        f"{dimension.value}={states[dimension.value]}"
        for dimension, mismatch in _MISMATCH.items()
        if states.get(dimension.value) in mismatch
    ]

    if states.get(DimensionId.D4.value) == "incompatible":
        d4q = states.get(DimensionId.D4Q.value)
        if d4q in _D4Q_NON_DECISIVE:
            evidence.append(f"D4=incompatible with D4q={d4q}")

    return bool(evidence), tuple(evidence)


def unresolved_defining_dimensions(states: dict[str, str]) -> tuple[str, ...]:
    """Defining dimensions holding ``unknown``.

    D7 is excluded because it never participates in correspondence. D4q is included only
    where D4 is incompatible, since it is otherwise not assessable.
    """
    unresolved = [
        dimension.value
        for dimension in sorted(DEFINING_DIMENSIONS, key=lambda d: d.value)
        if states.get(dimension.value, _UNKNOWN) == _UNKNOWN
    ]
    if (
        states.get(DimensionId.D4.value) == "incompatible"
        and states.get(DimensionId.D4Q.value, _UNKNOWN) == _UNKNOWN
    ):
        unresolved.append(DimensionId.D4Q.value)
    return tuple(unresolved)


def required_unknown_present(
    states: dict[str, str],
    permitted_states: dict[str, frozenset[str]],
    derive_relation: Callable[[dict[str, str]], str | None],
    *,
    combination_limit: int = 20_000,
) -> CounterfactualResult:
    """Whether an unresolved dimension could change the derived relation.

    Counterfactual, as DL-001 requires. Every valid resolution of the unresolved dimensions
    is enumerated, the relation derived for each, and the outcomes compared. If they agree,
    the unknowns do not matter and the relation stands. If they differ, at least one unknown
    is relationship-determining.

    Where no unknown remains, the answer is trivially no — which is what makes a fully
    determined combination eligible to be a framework gap rather than an abstention.
    """
    unresolved = unresolved_defining_dimensions(states)
    if not unresolved:
        return CounterfactualResult(
            unresolved_dimensions=(),
            combinations_evaluated=0,
            distinct_outcomes=(derive_relation(states),),
            relationship_determining=False,
            note="every defining dimension is resolved",
        )

    # Enumerate real resolutions only: the workbook's own permitted states, minus unknown.
    options: list[list[str]] = []
    for dimension in unresolved:
        candidates = sorted(permitted_states.get(dimension, frozenset()) - {_UNKNOWN})
        if not candidates:
            return CounterfactualResult(
                unresolved_dimensions=unresolved,
                combinations_evaluated=0,
                distinct_outcomes=(),
                relationship_determining=True,
                note=(
                    f"{dimension} has no resolvable state in the loaded model, so the "
                    "unknown cannot be discharged"
                ),
            )
        options.append(candidates)

    total = 1
    for candidates in options:
        total *= len(candidates)

    if total > combination_limit:
        # Reported, never silently sampled. With this many free dimensions the outcome is
        # certainly sensitive to them, but the claim is made explicitly rather than assumed.
        return CounterfactualResult(
            unresolved_dimensions=unresolved,
            combinations_evaluated=0,
            distinct_outcomes=(),
            relationship_determining=True,
            truncated=True,
            note=(
                f"{total} resolutions exceed the {combination_limit} evaluation limit; the "
                "unknowns are treated as relationship-determining and the count is reported "
                "rather than sampled"
            ),
        )

    outcomes: set[str | None] = set()
    for combination in product(*options):
        counterfactual = dict(states)
        counterfactual.update(dict(zip(unresolved, combination, strict=True)))
        outcomes.add(derive_relation(counterfactual))

    return CounterfactualResult(
        unresolved_dimensions=unresolved,
        combinations_evaluated=total,
        distinct_outcomes=tuple(sorted(outcomes, key=lambda value: value or "")),
        relationship_determining=len(outcomes) > 1,
        note=(
            "every resolution yields the same relation"
            if len(outcomes) == 1
            else "resolutions disagree, so at least one unknown determines the relation"
        ),
    )
