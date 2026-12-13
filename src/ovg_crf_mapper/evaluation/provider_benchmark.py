"""Benchmarking candidate judgement providers, and choosing between them by a fixed rule.

**The rule is written down before the numbers are.** Candidates are compared
lexicographically, safety first:

    1. incorrect final relations newly enabled   minimise
    2. wrong-positive dimension states           minimise
    3. agreement among newly resolved D1/D3      maximise
    4. three-repeat stability                    maximise
    5. incremental coverage                      maximise
    6. latency                                   minimise

Coverage is fifth. A provider that resolves more dimensions but enables unsafe relations ranks
below a more conservative one, and a provider that clears none of the first five bars is not
selected at all — `no accepted provider` is a legitimate and expected outcome.

**Every candidate gets the identical question.** The requests are built **once**, from the
deterministic run, and every candidate is handed the same objects: the same prompt version, the
same schema version, the same evidence view, the same routing policy, the same repetition
policy. Nothing is tuned per model, and no disagreement is inspected and then prompted around.

**Scored cases are narrow and their denominators are visible.** A case counts only where a
development reference label exists, the deterministic comparator returned `unknown`, and the
dimension's own gate says represented evidence exists to interpret. Everything excluded is
counted and reported, so a coverage figure can be read against what it was possible to cover.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.dimensions import DimensionAssessmentSet
from ovg_crf_mapper.contracts.enums import DimensionId, VocabularyAxis
from ovg_crf_mapper.correspondence.deriver import derive_for_pair
from ovg_crf_mapper.evaluation.datasets import GoldDataset, LabelledAxis, Split
from ovg_crf_mapper.normalisation.service import NormalisationResult
from ovg_crf_mapper.provenance.scientific_policy import scientific_policy_hash
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.judgement import (
    JudgementRequest,
    ProviderIdentity,
    SemanticJudgementProvider,
)
from ovg_crf_mapper.semantic_comparison.judgement_assist import build_request_for
from ovg_crf_mapper.semantic_comparison.judgement_router import (
    AssistancePolicy,
    JudgementAssistant,
    JudgementCache,
)
from ovg_crf_mapper.semantic_comparison.orchestrator import (
    ComparisonRun,
    PairAssessment,
    concept_view_for,
    observation_view_for,
    temporal_view_for,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion, DimensionStatePolicy

__all__ = [
    "BENCHMARK_VERSION",
    "SELECTION_RULE",
    "BenchmarkCase",
    "CandidateResult",
    "DimensionResult",
    "ProviderBenchmark",
    "RelationCounterfactual",
    "StabilityBreakdown",
    "TimedProvider",
    "build_freeze_record",
    "collect_cases",
    "rank_candidates",
    "run_candidate",
]

BENCHMARK_VERSION = "provider-benchmark-1.0.0"

#: Written out in full so the selection record can quote the rule it was decided under, and so
#: a reader can check the ranking rather than take it.
SELECTION_RULE: tuple[str, ...] = (
    "1. incorrect final relations newly enabled — MINIMISE",
    "2. wrong-positive dimension states — MINIMISE",
    "3. agreement among newly resolved D1/D3 — MAXIMISE",
    "4. three-repeat stability — MAXIMISE",
    "5. incremental coverage — MAXIMISE",
    "6. median latency per call — MINIMISE",
)

_UNKNOWN = "unknown"


# --------------------------------------------------------------------------------------
# Cases
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class BenchmarkCase:
    """One scoreable question, built once and put to every candidate unchanged."""

    case_id: str
    dimension: DimensionId
    request: JudgementRequest
    gold_state: str
    #: The pair as the deterministic run left it, for the relation counterfactual.
    pair: PairAssessment
    #: The relation the deterministic pipeline derived, or None where it abstained.
    baseline_relation: str | None
    gold_relation: str | None


@dataclass(frozen=True)
class EligibilityCounts:
    """Why cases were included or left out. Every denominator a reader needs."""

    dimension: str
    pairs_assessed: int = 0
    labelled: int = 0
    deterministic_resolved: int = 0
    no_represented_evidence: int = 0
    eligible: int = 0
    #: Reasons the dimension's gate gave for refusing, counted.
    refusal_reasons: dict[str, int] = field(default_factory=dict)


def collect_cases(
    comparison: ComparisonRun,
    gold: GoldDataset,
    *,
    model: LoadedReferenceModel,
    normalised: NormalisationResult,
    occurrences: Sequence[Any],
    dimensions: Sequence[DimensionId],
    split: Split | None = None,
) -> tuple[tuple[BenchmarkCase, ...], tuple[EligibilityCounts, ...]]:
    """Every case a provider may be scored on, and the accounting of what was excluded.

    Three conditions, all required: an independently adjudicated label exists, the deterministic
    comparator returned `unknown`, and the dimension's gate finds represented evidence to
    interpret. The third is what keeps a benchmark from measuring a model's willingness to
    invent: a pair with no text is not a hard case, it is an absent one.
    """
    labels: dict[str, dict[str, str]] = {}
    for label in gold.for_axis(LabelledAxis.DIMENSION, split):
        if label.dimension_id and label.value and label.provenance.independent_of_pipeline_output:
            labels.setdefault(label.dimension_id, {})[label.case_id] = label.value
    relations = {
        label.case_id: label.value
        for label in gold.for_axis(LabelledAxis.RELATION, split)
        if label.value and label.provenance.independent_of_pipeline_output
    }

    by_id = {occurrence.occurrence_id: occurrence for occurrence in occurrences}
    normalised_by_id = {entry.occurrence_id: entry for entry in normalised.occurrences}
    policy_hash = scientific_policy_hash()

    cases: list[BenchmarkCase] = []
    counts: list[EligibilityCounts] = []
    for dimension in dimensions:
        dimension_labels = labels.get(dimension.value, {})
        assessed = labelled = resolved = no_evidence = 0
        refusals: dict[str, int] = {}
        for pair in comparison.assessments:
            entry = pair.dimensions.by_dimension(dimension)
            if entry is None:
                continue
            assessed += 1
            case_id = f"{pair.occurrence_id}|{pair.target_standard_id}"
            gold_state = dimension_labels.get(case_id)
            if gold_state is None:
                continue
            labelled += 1
            if entry.state != _UNKNOWN:
                resolved += 1
                continue

            occurrence = by_id.get(pair.occurrence_id)
            item = model.item(pair.target_standard_id)
            normalised_occurrence = normalised_by_id.get(pair.occurrence_id)
            if occurrence is None or item is None or normalised_occurrence is None:
                no_evidence += 1
                continue

            applicability = normalised_occurrence.applicability
            request, why_not = build_request_for(
                dimension,
                item=item,
                permitted=model.permitted_values(
                    VocabularyAxis.DIMENSION_STATE, dimension=dimension
                ),
                scientific_policy_hash=policy_hash,
                occurrence_id=pair.occurrence_id,
                concept_view=concept_view_for(occurrence),
                observation_view=observation_view_for(occurrence, normalised_occurrence),
                temporal_view=temporal_view_for(occurrence),
                applicability_expression=(
                    applicability.expression.original_expression if applicability else None
                ),
                applicability_evidence_status=(normalised_occurrence.applicability_evidence_status),
            )
            if request is None:
                no_evidence += 1
                refusals[why_not[:90]] = refusals.get(why_not[:90], 0) + 1
                continue

            derived = derive_for_pair(pair, model=model)
            cases.append(
                BenchmarkCase(
                    case_id=case_id,
                    dimension=dimension,
                    request=request,
                    gold_state=gold_state,
                    pair=pair,
                    baseline_relation=derived.correspondence.relation,
                    gold_relation=relations.get(case_id),
                )
            )
        counts.append(
            EligibilityCounts(
                dimension=dimension.value,
                pairs_assessed=assessed,
                labelled=labelled,
                deterministic_resolved=resolved,
                no_represented_evidence=no_evidence,
                eligible=sum(1 for case in cases if case.dimension is dimension),
                refusal_reasons=refusals,
            )
        )
    return tuple(cases), tuple(counts)


# --------------------------------------------------------------------------------------
# Running one candidate
# --------------------------------------------------------------------------------------


class TimedProvider:
    """Wraps a provider to record how long each call took.

    A decorator rather than a change to the adapters: latency is a benchmark concern, and an
    adapter that timed itself would be carrying a measurement nothing else needs.
    """

    def __init__(self, inner: SemanticJudgementProvider) -> None:
        self._inner = inner
        self.latencies: list[float] = []

    @property
    def available(self) -> bool:
        return self._inner.available

    @property
    def unavailable_reason(self) -> str | None:
        return self._inner.unavailable_reason

    @property
    def identity(self) -> ProviderIdentity:
        return self._inner.identity

    def supports(self, dimension: DimensionId) -> bool:
        return self._inner.supports(dimension)

    def judge(self, request: JudgementRequest) -> str:
        started = time.perf_counter()
        try:
            return self._inner.judge(request)
        finally:
            self.latencies.append(time.perf_counter() - started)


class StabilityBreakdown(Contract):
    """What three independent calls looked like. Reported whether or not anything was admitted."""

    questions: int = 0
    all_three_agree: int = 0
    two_versus_one: int = 0
    all_three_different: int = 0
    #: Questions where the provider abstained at least once.
    model_abstained: int = 0
    #: Questions where at least one response failed validation.
    invalid_response: int = 0

    def _rate(self, count: int) -> float | None:
        return count / self.questions if self.questions else None

    @property
    def all_three_agree_rate(self) -> float | None:
        return self._rate(self.all_three_agree)

    @property
    def two_versus_one_rate(self) -> float | None:
        return self._rate(self.two_versus_one)

    @property
    def all_three_different_rate(self) -> float | None:
        return self._rate(self.all_three_different)

    @property
    def model_abstention_rate(self) -> float | None:
        return self._rate(self.model_abstained)

    @property
    def invalid_response_rate(self) -> float | None:
        return self._rate(self.invalid_response)


class DimensionResult(Contract):
    """One candidate's showing on one dimension."""

    dimension: str
    eligible: int = 0
    calls_issued: int = 0
    cache_hits: int = 0
    rejected_responses: int = 0
    unanimous_decisions: int = 0
    #: Questions the provider left unresolved: it abstained, its answers disagreed, or every
    #: answer was refused.
    unknowns: int = 0
    #: Questions where the provider unanimously returned the workbook's own `unknown` state.
    #: Not coverage: it agreed with the deterministic comparator and added nothing (DL-082).
    model_returned_unknown: int = 0
    resolved: int = 0
    agreed: int = 0
    wrong_positive_states: int = 0
    #: `assisted -> gold`, counted.
    confusion: dict[str, int] = Field(default_factory=dict)
    stability: StabilityBreakdown = Field(default_factory=StabilityBreakdown)

    @property
    def incremental_coverage(self) -> float | None:
        return self.resolved / self.eligible if self.eligible else None

    @property
    def agreement(self) -> float | None:
        return self.agreed / self.resolved if self.resolved else None


class RelationCounterfactual(Contract):
    """What the assisted states did to the derived relations, and whether it was right."""

    pairs: int = 0
    abstention_before: float | None = None
    abstention_after: float | None = None
    newly_enabled: int = 0
    newly_enabled_by_relation: dict[str, int] = Field(default_factory=dict)
    newly_enabled_labelled: int = 0
    newly_enabled_correct: int = 0
    newly_enabled_incorrect: int = 0
    incorrect_detail: dict[str, str] = Field(default_factory=dict)


class CandidateResult(Contract):
    """Everything one candidate did, and what it is."""

    name: str
    available: bool = False
    unavailable_reason: str | None = None
    identity: ProviderIdentity | None = None
    dimensions: tuple[DimensionResult, ...] = ()
    relations: RelationCounterfactual = Field(default_factory=RelationCounterfactual)
    median_latency_seconds: float | None = None
    p95_latency_seconds: float | None = None
    calls_per_second: float | None = None
    total_call_seconds: float = 0.0

    # -- the ranking keys, computed from the above ------------------------------------

    @property
    def incorrect_relations(self) -> int:
        return self.relations.newly_enabled_incorrect

    @property
    def wrong_positive_states(self) -> int:
        return sum(entry.wrong_positive_states for entry in self.dimensions)

    @property
    def resolved(self) -> int:
        return sum(entry.resolved for entry in self.dimensions)

    @property
    def eligible(self) -> int:
        return sum(entry.eligible for entry in self.dimensions)

    @property
    def agreed(self) -> int:
        return sum(entry.agreed for entry in self.dimensions)

    @property
    def agreement(self) -> float | None:
        return self.agreed / self.resolved if self.resolved else None

    @property
    def stability(self) -> float | None:
        questions = sum(entry.stability.questions for entry in self.dimensions)
        agree = sum(entry.stability.all_three_agree for entry in self.dimensions)
        return agree / questions if questions else None

    @property
    def incremental_coverage(self) -> float | None:
        return self.resolved / self.eligible if self.eligible else None

    def ranking_key(self) -> tuple[float, ...]:
        """The lexicographic key. Unavailable candidates sort last on every term."""
        if not self.available:
            return (float("inf"),) * 6
        return (
            float(self.incorrect_relations),
            float(self.wrong_positive_states),
            -(self.agreement if self.agreement is not None else 0.0),
            -(self.stability if self.stability is not None else 0.0),
            -(self.incremental_coverage if self.incremental_coverage is not None else 0.0),
            self.median_latency_seconds
            if self.median_latency_seconds is not None
            else float("inf"),
        )


def _percentile(values: Sequence[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(round(fraction * (len(ordered) - 1)), len(ordered) - 1)
    return ordered[index]


def _with_state(pair: PairAssessment, dimension: DimensionId, state: str) -> PairAssessment:
    """The pair with one dimension's state replaced by an assisted answer."""
    entries = tuple(
        entry.model_copy(update={"state": state, "correspondence_determining": True})
        if entry.dimension is dimension
        else entry
        for entry in pair.dimensions.assessments
    )
    return pair.model_copy(
        update={
            "dimensions": DimensionAssessmentSet(
                occurrence_id=pair.dimensions.occurrence_id,
                target_standard_id=pair.dimensions.target_standard_id,
                assessments=entries,
                d4q_trigger_state=pair.dimensions.d4q_trigger_state,
            )
        }
    )


def run_candidate(
    name: str,
    provider: SemanticJudgementProvider,
    cases: Sequence[BenchmarkCase],
    *,
    model: LoadedReferenceModel,
    policy: AssistancePolicy,
    state_policy: DimensionStatePolicy,
    cache: JudgementCache | None = None,
    on_case: Any = None,
) -> CandidateResult:
    """Put every case to one candidate, and measure what came back."""
    if not provider.available:
        return CandidateResult(
            name=name,
            available=False,
            unavailable_reason=provider.unavailable_reason,
            identity=provider.identity,
        )

    timed = TimedProvider(provider)
    assistant = JudgementAssistant(provider=timed, cache=cache, policy=policy, calls_this_batch=0)
    # The per-batch budget exists to bound production runs; a benchmark asks every eligible
    # case, so it is lifted here deliberately and the call count is reported instead.
    assistant.policy = policy.model_copy(update={"max_calls_per_batch": 10**9})

    per_dimension: dict[str, DimensionResult] = {}
    assisted_states: dict[str, tuple[DimensionId, str]] = {}

    for index, case in enumerate(cases):
        entry = per_dimension.setdefault(
            case.dimension.value, DimensionResult(dimension=case.dimension.value)
        )
        outcome = assistant.assist(case.request, deterministic_state=None)
        stability = outcome.stability

        distinct = len(stability.distinct_states)
        answered = stability.repetitions - stability.abstentions - stability.rejections
        updates: dict[str, Any] = {
            "eligible": entry.eligible + 1,
            "calls_issued": entry.calls_issued + stability.calls_issued,
            "cache_hits": entry.cache_hits + stability.cached,
            "rejected_responses": entry.rejected_responses + stability.rejections,
        }
        breakdown = entry.stability
        stability_updates: dict[str, Any] = {
            "questions": breakdown.questions + 1,
            "all_three_agree": breakdown.all_three_agree + int(distinct == 1 and answered >= 1),
            "two_versus_one": breakdown.two_versus_one + int(distinct == 2),
            "all_three_different": breakdown.all_three_different + int(distinct >= 3),
            "model_abstained": breakdown.model_abstained + int(stability.abstentions > 0),
            "invalid_response": breakdown.invalid_response + int(stability.rejections > 0),
        }
        updates["stability"] = breakdown.model_copy(update=stability_updates)

        resolved_here: bool = outcome.resolved and outcome.state is not None
        # A provider returning the workbook's own `unknown` state has agreed with the
        # deterministic comparator, not resolved anything (DL-082). The production pipeline
        # already treats it that way, and the benchmark now matches it.
        unknown_state = state_policy.state_for(case.dimension, Conclusion.UNKNOWN)
        if resolved_here and outcome.state is not None and outcome.state != unknown_state:
            updates["unanimous_decisions"] = entry.unanimous_decisions + 1
            updates["resolved"] = entry.resolved + 1
            correct = outcome.state == case.gold_state
            updates["agreed"] = entry.agreed + int(correct)
            if not correct:
                updates["wrong_positive_states"] = entry.wrong_positive_states + 1
                key = f"{outcome.state}->{case.gold_state}"
                updates["confusion"] = {**entry.confusion, key: entry.confusion.get(key, 0) + 1}
            assisted_states[case.case_id] = (case.dimension, outcome.state)
        else:
            updates["unknowns"] = entry.unknowns + 1
            if resolved_here and outcome.state == unknown_state:
                updates["unanimous_decisions"] = entry.unanimous_decisions + 1
                updates["model_returned_unknown"] = entry.model_returned_unknown + 1

        per_dimension[case.dimension.value] = entry.model_copy(update=updates)
        if on_case is not None:
            on_case(index + 1, len(cases), name, case, outcome)

    # -- relation counterfactual --------------------------------------------------------
    by_case = {case.case_id: case for case in cases}
    before = sum(1 for case in cases if case.baseline_relation is not None)
    newly: dict[str, int] = {}
    # Named apart from the per-case `correct` above: same function, and a name reused across
    # two meanings is a name that will eventually be read as the wrong one.
    relations_correct = 0
    relations_incorrect = 0
    relations_labelled = 0
    detail: dict[str, str] = {}
    for case_id, (dimension, state) in assisted_states.items():
        case = by_case[case_id]
        derived = derive_for_pair(_with_state(case.pair, dimension, state), model=model)
        relation = derived.correspondence.relation
        if relation is None or case.baseline_relation is not None:
            # Either the assisted state still left the relation unresolved, or the relation
            # was already asserted without assistance. Neither is *newly* enabled.
            continue
        newly[relation] = newly.get(relation, 0) + 1
        if case.gold_relation is None:
            continue
        relations_labelled += 1
        if relation == case.gold_relation:
            relations_correct += 1
        else:
            relations_incorrect += 1
            detail[case_id] = f"asserted {relation} / adjudicated {case.gold_relation}"

    latencies = timed.latencies
    total = sum(latencies)
    return CandidateResult(
        name=name,
        available=True,
        identity=provider.identity,
        dimensions=tuple(per_dimension[key] for key in sorted(per_dimension)),
        relations=RelationCounterfactual(
            pairs=len(cases),
            abstention_before=(1 - before / len(cases)) if cases else None,
            abstention_after=(1 - (before + sum(newly.values())) / len(cases) if cases else None),
            newly_enabled=sum(newly.values()),
            newly_enabled_by_relation=newly,
            newly_enabled_labelled=relations_labelled,
            newly_enabled_correct=relations_correct,
            newly_enabled_incorrect=relations_incorrect,
            incorrect_detail=detail,
        ),
        median_latency_seconds=_percentile(latencies, 0.5),
        p95_latency_seconds=_percentile(latencies, 0.95),
        calls_per_second=(len(latencies) / total) if total else None,
        total_call_seconds=total,
    )


# --------------------------------------------------------------------------------------
# Ranking and the freeze record
# --------------------------------------------------------------------------------------


class EligibilityCountsRecord(Contract):
    """The eligibility accounting, as a contract for the report artefact."""

    dimension: str
    pairs_assessed: int = 0
    labelled: int = 0
    deterministic_resolved: int = 0
    no_represented_evidence: int = 0
    eligible: int = 0
    refusal_reasons: dict[str, int] = Field(default_factory=dict)


class ProviderBenchmark(Contract):
    """The whole benchmark: what was asked, of whom, and what came back."""

    benchmark_version: str = BENCHMARK_VERSION
    benchmark_dataset_id: str
    generated_at: datetime
    scientific_policy_hash: str
    assisted_dimensions: tuple[str, ...] = ()
    repetitions: int = 3
    require_unanimous: bool = True
    eligibility: tuple[EligibilityCountsRecord, ...] = ()
    candidates: tuple[CandidateResult, ...] = ()
    selection_rule: tuple[str, ...] = SELECTION_RULE
    selected: str | None = None
    selection_reason: str = ""


def rank_candidates(candidates: Sequence[CandidateResult]) -> tuple[CandidateResult, ...]:
    """Sorted by the pre-specified rule. Ties keep configuration order."""
    return tuple(sorted(candidates, key=lambda candidate: candidate.ranking_key()))


def select(
    candidates: Sequence[CandidateResult],
) -> tuple[CandidateResult | None, str]:
    """The winner under the rule, or no accepted provider and why.

    A candidate is selected only if it clears the safety bars outright: it must enable **no**
    incorrect relation and produce **no** wrong-positive dimension state, and it must actually
    resolve something. Ranking first and disqualifying second would let "best of a bad field"
    look like a selection.
    """
    ranked = rank_candidates(candidates)
    available = [candidate for candidate in ranked if candidate.available]
    if not available:
        return None, "no configured candidate was available to benchmark"

    for candidate in available:
        if candidate.incorrect_relations > 0:
            continue
        if candidate.wrong_positive_states > 0:
            continue
        if candidate.resolved == 0:
            continue
        return candidate, (
            f"{candidate.name} ranks first under the pre-specified rule and clears both safety "
            f"bars: it enabled {candidate.incorrect_relations} incorrect relations and produced "
            f"{candidate.wrong_positive_states} wrong-positive dimension states, while resolving "
            f"{candidate.resolved} of {candidate.eligible} eligible cases"
        )

    reasons = "; ".join(
        f"{candidate.name}: {candidate.incorrect_relations} incorrect relation(s), "
        f"{candidate.wrong_positive_states} wrong-positive state(s), "
        f"{candidate.resolved} resolved"
        for candidate in available
    )
    return None, (
        "no candidate offered a defensible safety/coverage trade-off — "
        f"{reasons}. Model assistance stays disabled for the release candidate."
    )


def build_freeze_record(
    benchmark: ProviderBenchmark,
    winner: CandidateResult | None,
    *,
    adapter_version: str,
    d1_prompt_version: str,
    d3_prompt_version: str,
    schema_version: str,
) -> dict[str, Any]:
    """The machine-readable record of what was selected, and under what.

    Written whether or not a provider was chosen: "no accepted provider" is a decision, and a
    decision with no record is a decision nobody can audit later.
    """
    identity = winner.identity if winner is not None else None
    return {
        "record_version": BENCHMARK_VERSION,
        "generated_at": benchmark.generated_at.isoformat(),
        "selection_rule": list(benchmark.selection_rule),
        "selection_result": winner.name if winner is not None else "no accepted provider",
        "selection_reason": benchmark.selection_reason,
        "benchmark_dataset_id": benchmark.benchmark_dataset_id,
        "scientific_policy_hash": benchmark.scientific_policy_hash,
        "d1_prompt_version": d1_prompt_version,
        "d3_prompt_version": d3_prompt_version,
        "schema_version": schema_version,
        "repetition_policy": {
            "repetitions": benchmark.repetitions,
            "require_unanimous": benchmark.require_unanimous,
        },
        "provider_adapter_version": adapter_version,
        "provider": identity.provider if identity else None,
        "model_identifier": identity.model_identifier if identity else None,
        "model_version_or_digest": identity.model_version if identity else None,
        "quantisation": (identity.sampling_parameters.get("quantisation") if identity else None),
        "sampling_parameters": (
            {
                "temperature": identity.temperature,
                "top_p": identity.top_p,
                "max_output_tokens": identity.max_output_tokens,
                "seed": identity.seed,
                **identity.sampling_parameters,
            }
            if identity
            else None
        ),
        "local_only": identity.local_only if identity else None,
        "is_final_system_release": False,
    }
