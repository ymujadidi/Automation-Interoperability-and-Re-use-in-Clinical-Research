"""The routing ladder, the judgement cache, and repetition stability.

**The order is fixed and one-way:**

    deterministic comparator
        ↓  only if it returned `unknown`
    learned pair comparator, if configured
        ↓  only if still `unknown`
    constrained generative comparator, if configured
        ↓
    dimension state, or `unknown`

A later layer is **consulted** only where the earlier one established nothing, and can never
**override** it. That is enforced at the one entry point: :meth:`JudgementAssistant.assist`
takes the deterministic conclusion and returns it unchanged unless it is `unknown`. There is no
second path into the ladder.

**Repetition.** A single response from a sampling process is one draw, not a measurement. Where
the provider permits it, the same request is issued `repetitions` times as independent calls,
and the run records how often the answers agreed, how often the provider abstained, and how
often it contradicted itself. Under the default policy a state is admitted only if **every**
repetition returned the same one — a provider that cannot repeat itself has not established
anything.

**Caching.** Every call is keyed on the request digest (which covers the evidence, the prompt
version, the schema version, both digests and the scientific-policy hash), the full provider
identity (model, version, temperature, sampling parameters) and the repetition index. A
completed judgement therefore survives a process restart, and only genuinely new work is
issued after one.

**Concurrency.** Deliberately conservative: the provider interface takes one pair per call, so
a corpus cannot be submitted in one request, and `max_calls_per_batch` bounds how much a single
batch will ask for. A default that is fast on one deployment is an incident on another.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.contracts.enums import AssessmentMethod, DimensionId, EvidenceSource
from ovg_crf_mapper.provenance.hashing import hash_mapping
from ovg_crf_mapper.provenance.keyed_store import AtomicKeyedStore
from ovg_crf_mapper.semantic_comparison.judgement import (
    JudgementRejection,
    JudgementRequest,
    JudgementResponse,
    ProviderIdentity,
    SemanticJudgementProvider,
    UnavailableJudgementProvider,
    validate_response,
)

__all__ = [
    "ASSISTANCE_ROUTER_VERSION",
    "AssistanceOutcome",
    "AssistancePolicy",
    "JudgementAssistant",
    "JudgementCache",
    "JudgementCacheEntry",
    "JudgementCacheKey",
    "StabilityRecord",
]

#: Bumped when the ladder or the admission policy changes. Part of the scientific policy.
ASSISTANCE_ROUTER_VERSION = "semantic-judgement-router-1.0.0"


# --------------------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------------------


class JudgementCacheKey(Contract):
    """What must be unchanged for a stored judgement to be reusable.

    ``request_digest`` already covers the evidence, the prompt and schema versions, both side
    digests and the scientific-policy hash. ``provider_digest`` covers the model identifier,
    its version, the temperature and every remaining sampling parameter. ``repetition`` keeps
    independent draws apart, so a stability measurement is measured and not manufactured by a
    cache serving one answer three times.
    """

    request_digest: str = Field(min_length=1)
    provider_digest: str = Field(min_length=1)
    repetition: int = Field(ge=0)

    def digest(self) -> str:
        return hash_mapping(self.model_dump(mode="json"))


class JudgementCacheEntry(Contract):
    """One cached provider call: the answer, or the reason it was refused."""

    key: JudgementCacheKey
    dimension: DimensionId
    #: The admitted state, or None where the provider abstained or its answer was refused.
    state: str | None = None
    reason: str | None = None
    missing_information: tuple[str, ...] = ()
    #: The validated response, kept whole for audit. Absent where the answer was rejected.
    response: JudgementResponse | None = None
    #: Why an answer was refused, where it was. Kept: a refusal is evidence about the provider.
    rejection: JudgementRejection | None = None
    #: How long the call took when it was issued. Absent on entries written before this was
    #: recorded, and on entries that were themselves served from a cache.
    latency_seconds: float | None = None


class JudgementCache:
    """Provider calls on disk, one file per call, written atomically."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self._store: AtomicKeyedStore[JudgementCacheEntry] = AtomicKeyedStore(
            self.root, JudgementCacheEntry, digest_of=lambda entry: entry.key.digest()
        )

    def get(self, key: JudgementCacheKey) -> JudgementCacheEntry | None:
        return self._store.get(key.digest())

    def put(self, entry: JudgementCacheEntry) -> None:
        self._store.put(entry.key.digest(), entry)

    def sweep_temporaries(self) -> int:
        return self._store.sweep_temporaries()

    def summary(self) -> dict[str, object]:
        return self._store.summary()

    @property
    def hits(self) -> int:
        return self._store.hits

    @property
    def misses(self) -> int:
        return self._store.misses


# --------------------------------------------------------------------------------------
# Policy and outcome
# --------------------------------------------------------------------------------------


class AssistancePolicy(BaseModel):
    """How model assistance is allowed to behave. Conservative by default."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = ASSISTANCE_ROUTER_VERSION
    #: Independent calls per request. 1 measures nothing about stability; the default is 3
    #: because that is the smallest number that can show a provider contradicting itself.
    repetitions: int = Field(default=3, ge=1, le=16)
    #: Admit a state only where every repetition returned it. A provider that cannot repeat
    #: itself has not established anything, and majority voting over 3 draws of an
    #: uncalibrated process is not a measurement.
    require_unanimous: bool = True
    #: Upper bound on provider calls issued while assessing one batch. Not a performance
    #: tuning knob: it is the operational half of "never submit the whole corpus".
    max_calls_per_batch: int = Field(default=200, ge=0)
    #: In-flight calls. One by default — a concurrency figure that is safe on the smallest
    #: deployment is the right default, and raising it is a deliberate act.
    max_concurrent_calls: int = Field(default=1, ge=1, le=32)


@dataclass(frozen=True)
class StabilityRecord:
    """What repeated calls showed. Recorded whether or not a state was admitted."""

    repetitions: int = 0
    #: Distinct admitted states seen across repetitions, sorted.
    distinct_states: tuple[str, ...] = ()
    abstentions: int = 0
    rejections: int = 0
    #: Calls served from the cache rather than issued.
    cached: int = 0
    calls_issued: int = 0

    @property
    def consistent(self) -> bool:
        """Every repetition that answered gave the same state, and at least one did."""
        return len(self.distinct_states) == 1

    @property
    def disagreements(self) -> int:
        """Repetitions beyond the first distinct answer. 0 where the provider repeated itself."""
        return max(len(self.distinct_states) - 1, 0)

    def as_detail(self) -> dict[str, float]:
        return {
            "repetitions": float(self.repetitions),
            "distinct_states": float(len(self.distinct_states)),
            "abstentions": float(self.abstentions),
            "rejections": float(self.rejections),
            "disagreements": float(self.disagreements),
            "cached": float(self.cached),
            "calls_issued": float(self.calls_issued),
        }


@dataclass(frozen=True)
class AssistanceOutcome:
    """What assistance produced for one dimension of one pair."""

    #: The admitted workbook state, or None. None is the common case and not a failure.
    state: str | None = None
    reason: str = ""
    evidence: tuple[EvidencePointer, ...] = ()
    missing_information: tuple[str, ...] = ()
    stability: StabilityRecord = field(default_factory=StabilityRecord)
    rejections: tuple[JudgementRejection, ...] = ()
    #: Why assistance did not run at all, where it did not.
    skipped_reason: str | None = None
    method: AssessmentMethod = AssessmentMethod.CONSTRAINED_LLM
    evidence_source: EvidenceSource = EvidenceSource.JUDGEMENT
    router_version: str = ASSISTANCE_ROUTER_VERSION

    @property
    def resolved(self) -> bool:
        return self.state is not None


# --------------------------------------------------------------------------------------
# The assistant
# --------------------------------------------------------------------------------------


@dataclass
class JudgementAssistant:
    """Runs the generative layer of the ladder for one run.

    Constructed with an unavailable provider by default, which is the deployment in force: no
    provider has been accepted for this task, so `assist` records why it was skipped and
    returns the deterministic answer untouched.
    """

    provider: SemanticJudgementProvider = field(default_factory=UnavailableJudgementProvider)
    cache: JudgementCache | None = None
    policy: AssistancePolicy = field(default_factory=AssistancePolicy)
    #: Calls issued so far in the current batch, against `policy.max_calls_per_batch`.
    calls_this_batch: int = 0

    # ------------------------------------------------------------------ batch control

    def start_batch(self) -> None:
        """Reset the per-batch call budget. Called by the stage that owns the batch."""
        self.calls_this_batch = 0

    @property
    def available(self) -> bool:
        return self.provider.available

    # ------------------------------------------------------------------ the ladder

    def assist(
        self, request: JudgementRequest, *, deterministic_state: str | None
    ) -> AssistanceOutcome:
        """Consult the provider **only** where the deterministic layer established nothing.

        ``deterministic_state`` is the state the rules reached, or None where they abstained.
        A non-None value returns immediately: this is the single place a later layer could
        have overridden an earlier one, and it does not.
        """
        if deterministic_state is not None:
            return AssistanceOutcome(
                skipped_reason=(
                    f"the deterministic comparator established "
                    f"{deterministic_state!r}; a later layer never overrides an earlier one"
                )
            )
        if not self.provider.available:
            return AssistanceOutcome(
                skipped_reason=f"provider unavailable: {self.provider.unavailable_reason}"
            )
        if not self.provider.supports(request.dimension):
            return AssistanceOutcome(
                skipped_reason=(f"the configured provider does not serve {request.dimension.value}")
            )
        if self.calls_this_batch >= self.policy.max_calls_per_batch:
            return AssistanceOutcome(
                skipped_reason=(
                    f"this batch has reached its provider call budget "
                    f"({self.policy.max_calls_per_batch}); the remaining pairs are left "
                    "unresolved rather than silently deferred"
                )
            )

        identity = self.provider.identity
        states: list[str] = []
        rejections: list[JudgementRejection] = []
        responses: list[JudgementResponse] = []
        abstentions = 0
        cached = 0
        issued = 0

        for repetition in range(self.policy.repetitions):
            entry, was_cached = self._call(request, identity, repetition)
            cached += int(was_cached)
            issued += int(not was_cached)
            if entry.rejection is not None:
                rejections.append(entry.rejection)
            elif entry.state is None:
                abstentions += 1
            else:
                states.append(entry.state)
            if entry.response is not None:
                responses.append(entry.response)

        stability = StabilityRecord(
            repetitions=self.policy.repetitions,
            distinct_states=tuple(sorted(set(states))),
            abstentions=abstentions,
            rejections=len(rejections),
            cached=cached,
            calls_issued=issued,
        )
        return self._admit(request, stability, states, responses, tuple(rejections))

    # ------------------------------------------------------------------ one call

    def _call(
        self, request: JudgementRequest, identity: ProviderIdentity, repetition: int
    ) -> tuple[JudgementCacheEntry, bool]:
        key = JudgementCacheKey(
            request_digest=request.digest(),
            provider_digest=identity.digest(),
            repetition=repetition,
        )
        if self.cache is not None:
            hit = self.cache.get(key)
            if hit is not None:
                return hit, True

        self.calls_this_batch += 1
        started = time.perf_counter()
        raw = self.provider.judge(request)
        latency = time.perf_counter() - started
        outcome = validate_response(raw, request=request, identity=identity)
        if isinstance(outcome, JudgementRejection):
            entry = JudgementCacheEntry(
                key=key,
                dimension=request.dimension,
                state=None,
                reason=outcome.reason,
                missing_information=(outcome.reason,),
                rejection=outcome,
                latency_seconds=latency,
            )
        else:
            entry = JudgementCacheEntry(
                key=key,
                dimension=request.dimension,
                state=outcome.state,
                reason=outcome.concise_reason,
                missing_information=outcome.missing_information,
                response=outcome,
                latency_seconds=latency,
            )
        if self.cache is not None:
            # Rejections and abstentions are cached too: asking the same provider the same
            # question to be refused a second time is waste.
            self.cache.put(entry)
        return entry, False

    # ------------------------------------------------------------------ admission

    def _admit(
        self,
        request: JudgementRequest,
        stability: StabilityRecord,
        states: list[str],
        responses: list[JudgementResponse],
        rejections: tuple[JudgementRejection, ...],
    ) -> AssistanceOutcome:
        identity = self.provider.identity
        provenance = (
            f"[{identity.provider}:{identity.model_identifier}@{identity.model_version} "
            f"prompt={identity.prompt_version} temp={identity.temperature}]"
        )
        if not states:
            return AssistanceOutcome(
                reason=f"{provenance} the provider established no state",
                missing_information=(
                    f"the provider abstained on {stability.abstentions} of "
                    f"{stability.repetitions} repetitions and had "
                    f"{stability.rejections} answer(s) refused",
                ),
                stability=stability,
                rejections=rejections,
            )
        if self.policy.require_unanimous and not stability.consistent:
            return AssistanceOutcome(
                reason=(
                    f"{provenance} the provider gave {len(stability.distinct_states)} different "
                    f"answers over {stability.repetitions} repetitions "
                    f"({', '.join(stability.distinct_states)}); an unstable answer establishes "
                    "nothing"
                ),
                missing_information=(
                    "a stable provider answer: the same question returned "
                    f"{', '.join(stability.distinct_states)} across independent calls",
                ),
                stability=stability,
                rejections=rejections,
            )
        if len(states) < stability.repetitions and self.policy.require_unanimous:
            return AssistanceOutcome(
                reason=(
                    f"{provenance} only {len(states)} of {stability.repetitions} repetitions "
                    "produced an admissible answer"
                ),
                missing_information=(
                    "an answer on every repetition; the provider abstained or was refused on "
                    f"{stability.repetitions - len(states)} of them",
                ),
                stability=stability,
                rejections=rejections,
            )

        chosen = stability.distinct_states[0]
        first = next((response for response in responses if response.state == chosen), None)
        evidence = (*first.source_evidence, *first.reference_evidence) if first is not None else ()
        return AssistanceOutcome(
            state=chosen,
            reason=(
                f"{provenance} {first.concise_reason if first else 'provider answer'} "
                f"(stable over {stability.repetitions} repetitions)"
            ),
            evidence=evidence,
            missing_information=first.missing_information if first is not None else (),
            stability=stability,
            rejections=rejections,
        )
