"""The D1 concept comparator: three layers, in order, with escalation only on insufficiency.

    layer 1  deterministic concept rules          always runs, never cached
    layer 2  pairwise learned comparator          runs only if layer 1 established nothing
    layer 3  constrained generative fallback      runs only if layer 2 established nothing
    ——       unknown, with what was missing       the outcome when all three abstain

**Escalation is one-way and conditional.** A later layer never overrides an earlier one. It is
consulted only where the earlier layer did not establish a *sufficiently supported* state,
which means one of:

* no deterministic rule fired; or
* a learned comparator abstained, returned a value outside the workbook's D1 vocabulary,
  returned a state without evidence, or returned a routing score below the configured floor.

The floor is a **routing device**, not a probability of correctness. No calibration has been
demonstrated for this comparator on this task, so a score is used to decide whether to ask
something more expensive and never to decide how much to believe an answer (DL-027).

**No layer can write a correspondence relation.** Each returns a D1 *state*; the relation is
derived from the full dimension set by the workbook's predicates in Stage 10, which does not
know how D1 was reached. That is the same firewall
:mod:`~ovg_crf_mapper.semantic_comparison.d1_interface` describes, extended to all three
layers: none of :class:`~d1_rules.RuleFinding`,
:class:`~d1_learned.PairClassification` or :class:`~d1_generative.ConceptProposal` has a
relation field.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.contracts.enums import (
    AssessmentMethod,
    DimensionId,
    EvidenceSource,
    VocabularyAxis,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import StandardItem
from ovg_crf_mapper.semantic_comparison.d1_cache import (
    D1CacheEntry,
    D1CacheKey,
    D1DecisionCache,
    NullD1Cache,
    reference_digest,
    source_digest,
)
from ovg_crf_mapper.semantic_comparison.d1_evidence import (
    CONCEPT_EVIDENCE_VERSION,
    ConceptEvidence,
    ConceptSourceView,
    build_concept_evidence,
)
from ovg_crf_mapper.semantic_comparison.d1_generative import (
    D1_PROMPT_SCHEMA_VERSION,
    ConceptGenerator,
    ConceptProposal,
    UnavailableConceptGenerator,
    build_concept_prompt,
    validate_concept_proposal,
)
from ovg_crf_mapper.semantic_comparison.d1_learned import (
    D1_FEATURES_VERSION,
    D1_LEARNED_INTERFACE_VERSION,
    PairConceptClassifier,
    UnavailablePairClassifier,
    build_pair_features,
)
from ovg_crf_mapper.semantic_comparison.d1_rules import (
    D1_RULES_VERSION,
    RuleFinding,
    apply_rules,
    declined_as_value_domain_residual,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion, DimensionStatePolicy

__all__ = [
    "D1_COMPARATOR_VERSION",
    "ConceptDecision",
    "ConceptLayer",
    "D1Resolver",
    "d1_component_versions",
]

#: The D1 comparator as a whole. Bumped when the layering or the escalation policy changes;
#: the rules carry their own version, and both are recorded in the scientific policy.
D1_COMPARATOR_VERSION = "d1-comparator-1.0.0"

#: Below this, a learned proposal is treated as insufficient and the next layer is consulted.
#: A routing threshold, not a confidence claim. Deliberately not tuned: no calibration data
#: exists, and a number fitted to the development gold would be a number fitted to 52 pairs.
DEFAULT_ROUTING_FLOOR = 0.0


class ConceptLayer(StrEnum):
    """Which layer established the state."""

    DETERMINISTIC = "deterministic"
    LEARNED = "learned"
    GENERATIVE = "generative"
    #: No layer established anything. The honest outcome, not a failure.
    NONE = "none"


@dataclass(frozen=True)
class ConceptDecision:
    """One pair's D1 outcome, and the full account of how it was reached."""

    conclusion: Conclusion
    layer: ConceptLayer
    method: AssessmentMethod
    evidence_source: EvidenceSource
    reason: str
    evidence: tuple[EvidencePointer, ...] = ()
    missing_information: tuple[str, ...] = ()
    #: Set where a deterministic rule decided it. The audit handle.
    rule_id: str | None = None
    #: Other rules that also fired, if any. A pair where two families disagree is worth a
    #: curator's attention, and dropping the losers would hide that.
    also_fired: tuple[str, ...] = ()
    #: Set by the guard rule: the dimension that owns the difference D1 declined to report.
    owning_dimension: str | None = None
    #: Which layers were consulted, in order. ``["deterministic"]`` means the later layers
    #: were never asked, which is different from being asked and abstaining.
    layers_attempted: tuple[str, ...] = ()
    #: Why each skipped layer was skipped. Recorded so a zero learned-coverage figure can be
    #: read as "no checkpoint" rather than "the model was useless".
    layers_skipped: tuple[str, ...] = ()
    cached: bool = False
    comparator_version: str = D1_COMPARATOR_VERSION
    rules_version: str = D1_RULES_VERSION


def d1_component_versions() -> dict[str, str]:
    """Every versioned part of the D1 comparator, for the manifest and the policy hash."""
    return {
        "comparator": D1_COMPARATOR_VERSION,
        "rules": D1_RULES_VERSION,
        "evidence_view": CONCEPT_EVIDENCE_VERSION,
        "learned_interface": D1_LEARNED_INTERFACE_VERSION,
        "features": D1_FEATURES_VERSION,
        "prompt_schema": D1_PROMPT_SCHEMA_VERSION,
    }


@dataclass
class D1Resolver:
    """Runs the three layers in order for one pair.

    Constructed with unavailable providers by default, which is the deployment in force: the
    deterministic layer runs, the other two record why they were skipped, and unresolved pairs
    become `unknown` with their missing information stated.
    """

    policy: DimensionStatePolicy = field(default_factory=DimensionStatePolicy)
    classifier: PairConceptClassifier = field(default_factory=UnavailablePairClassifier)
    generator: ConceptGenerator = field(default_factory=UnavailableConceptGenerator)
    cache: D1DecisionCache = field(default_factory=NullD1Cache)
    scientific_policy_hash: str = ""
    routing_floor: float = DEFAULT_ROUTING_FLOOR

    # ------------------------------------------------------------------ helpers

    def _permitted(self, model: LoadedReferenceModel) -> frozenset[str]:
        return model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=DimensionId.D1)

    def _cache_key(
        self,
        source: ConceptSourceView,
        item: StandardItem,
        *,
        model_id: str | None,
        prompt_schema_version: str | None,
    ) -> D1CacheKey:
        return D1CacheKey(
            source_digest=source_digest(source),
            reference_digest=reference_digest(item),
            comparator_version=f"{D1_COMPARATOR_VERSION}+{D1_RULES_VERSION}",
            model_id=model_id,
            prompt_schema_version=prompt_schema_version,
            # An empty policy hash would be a silent hole in the key, so the absence is
            # named rather than left blank.
            scientific_policy_hash=self.scientific_policy_hash or "policy-hash-not-supplied",
        )

    # ------------------------------------------------------------------ layers

    def _from_rule(self, finding: RuleFinding, others: tuple[RuleFinding, ...]) -> ConceptDecision:
        return ConceptDecision(
            conclusion=finding.conclusion,
            layer=ConceptLayer.DETERMINISTIC,
            method=AssessmentMethod.RULE,
            evidence_source=EvidenceSource.JUDGEMENT,
            reason=f"[{finding.rule_id}] {finding.reason}",
            evidence=finding.evidence,
            rule_id=finding.rule_id,
            also_fired=tuple(other.rule_id for other in others),
            owning_dimension=finding.owning_dimension,
            layers_attempted=(ConceptLayer.DETERMINISTIC.value,),
        )

    def _unresolved(
        self,
        *,
        attempted: tuple[str, ...],
        skipped: tuple[str, ...],
        missing: tuple[str, ...],
        reason: str,
        evidence: tuple[EvidencePointer, ...] = (),
    ) -> ConceptDecision:
        return ConceptDecision(
            conclusion=Conclusion.UNKNOWN,
            layer=ConceptLayer.NONE,
            method=AssessmentMethod.RULE,
            evidence_source=EvidenceSource.NOT_REPRESENTED,
            reason=reason,
            evidence=evidence,
            missing_information=missing,
            layers_attempted=attempted,
            layers_skipped=skipped,
        )

    # ------------------------------------------------------------------ resolve

    def resolve(
        self,
        source: ConceptSourceView,
        item: StandardItem,
        model: LoadedReferenceModel,
    ) -> ConceptDecision:
        """Decide D1 for one pair, escalating only where a layer established nothing."""
        evidence = build_concept_evidence(source, item)
        permitted = self._permitted(model)
        attempted: list[str] = []
        skipped: list[str] = []
        missing: list[str] = []

        if not source.has_text:
            return self._unresolved(
                attempted=(),
                skipped=("every layer: the source carries no concept-bearing text to compare",),
                missing=("source question text, description or concept-bearing instruction",),
                reason=(
                    "the source occurrence carries no concept-bearing text, so there is "
                    "nothing to compare against the reference item's definition"
                ),
            )

        # --- layer 1 -----------------------------------------------------------------
        attempted.append(ConceptLayer.DETERMINISTIC.value)
        if declined_as_value_domain_residual(evidence):
            # Declining is a result, not a gap: the difference is real and D4 reports it.
            missing.append(
                "this field is an 'other, specify' residual of the reference value set; "
                "the difference is a value-domain difference and D4 compares it, so D1 "
                "declines rather than reporting the same difference twice"
            )
        else:
            finding, others = apply_rules(evidence)
            if finding is not None:
                return self._from_rule(finding, others)
            missing.append("no deterministic concept rule matched this pair")

        # --- layer 2 -----------------------------------------------------------------
        capability = self.classifier.capability()
        if not capability.available:
            skipped.append(f"learned: {capability.reason}")
        else:
            attempted.append(ConceptLayer.LEARNED.value)
            decision = self._run_learned(source, item, evidence, permitted, capability.model_id)
            if decision is not None:
                return decision
            missing.append("the learned pair comparator did not establish a supported state")

        # --- layer 3 -----------------------------------------------------------------
        if not self.generator.enabled:
            skipped.append(f"generative: {self.generator.unavailable_reason}")
        else:
            attempted.append(ConceptLayer.GENERATIVE.value)
            decision = self._run_generative(source, item, evidence, permitted)
            if decision is not None:
                return decision
            missing.append("the constrained generative fallback did not return an admissible state")

        return self._unresolved(
            attempted=tuple(attempted),
            skipped=tuple(skipped),
            missing=tuple(missing),
            reason=(
                "concept identity was not established by any available layer; it cannot be "
                "asserted from question wording alone (design rule 1)"
            ),
            evidence=(
                EvidencePointer(
                    side="reference",
                    attribute="definition",
                    quote=item.definition[:200],
                    locator=item.standard_id,
                ),
            ),
        )

    # ------------------------------------------------------------------ layer bodies

    def _run_learned(
        self,
        source: ConceptSourceView,
        item: StandardItem,
        evidence: ConceptEvidence,
        permitted: frozenset[str],
        model_id: str | None,
    ) -> ConceptDecision | None:
        key = self._cache_key(source, item, model_id=model_id, prompt_schema_version=None)
        hit = self.cache.get(key)
        if hit is not None:
            return self._from_cache(hit, ConceptLayer.LEARNED, AssessmentMethod.CLASSIFIER)

        proposal = self.classifier.classify(build_pair_features(evidence), permitted)
        admissible, why = self._admissible(
            proposal.state, proposal.evidence, permitted, proposal.routing_score
        )
        self.cache.put(
            D1CacheEntry(
                key=key,
                layer=ConceptLayer.LEARNED.value,
                state=admissible,
                reason=why,
                missing_information=proposal.missing_information,
                payload=proposal.model_dump(mode="json"),
            )
        )
        if admissible is None:
            return None
        return ConceptDecision(
            conclusion=self.policy.conclusion_for(DimensionId.D1, admissible),
            layer=ConceptLayer.LEARNED,
            method=AssessmentMethod.CLASSIFIER,
            evidence_source=EvidenceSource.JUDGEMENT,
            reason=f"[learned:{proposal.checkpoint_id or proposal.model_id}] {why}",
            evidence=proposal.evidence,
            layers_attempted=(ConceptLayer.DETERMINISTIC.value, ConceptLayer.LEARNED.value),
        )

    def _run_generative(
        self,
        source: ConceptSourceView,
        item: StandardItem,
        evidence: ConceptEvidence,
        permitted: frozenset[str],
    ) -> ConceptDecision | None:
        key = self._cache_key(
            source,
            item,
            model_id=self.generator.model_identifier,
            prompt_schema_version=D1_PROMPT_SCHEMA_VERSION,
        )
        hit = self.cache.get(key)
        if hit is not None:
            return self._from_cache(hit, ConceptLayer.GENERATIVE, AssessmentMethod.CONSTRAINED_LLM)

        raw = self.generator.propose(build_concept_prompt(evidence, permitted), permitted)
        outcome = validate_concept_proposal(raw, evidence=evidence, permitted=permitted)
        if not isinstance(outcome, ConceptProposal):
            # Invalid or out-of-vocabulary output becomes unknown, and the rejection is
            # cached: asking the same model the same question again would waste the call.
            self.cache.put(
                D1CacheEntry(
                    key=key,
                    layer=ConceptLayer.GENERATIVE.value,
                    state=None,
                    reason=outcome.reason,
                    missing_information=(outcome.reason,),
                    payload=outcome.model_dump(mode="json"),
                )
            )
            return None

        self.cache.put(
            D1CacheEntry(
                key=key,
                layer=ConceptLayer.GENERATIVE.value,
                state=outcome.state,
                reason=outcome.reason,
                missing_information=outcome.missing_information,
                payload=outcome.model_dump(mode="json"),
            )
        )
        return ConceptDecision(
            conclusion=self.policy.conclusion_for(DimensionId.D1, outcome.state),
            layer=ConceptLayer.GENERATIVE,
            method=AssessmentMethod.CONSTRAINED_LLM,
            evidence_source=EvidenceSource.JUDGEMENT,
            reason=f"[generative:{outcome.model_identifier}] {outcome.reason}",
            evidence=outcome.evidence,
            missing_information=outcome.missing_information,
            layers_attempted=(
                ConceptLayer.DETERMINISTIC.value,
                ConceptLayer.LEARNED.value,
                ConceptLayer.GENERATIVE.value,
            ),
        )

    def _from_cache(
        self, entry: D1CacheEntry, layer: ConceptLayer, method: AssessmentMethod
    ) -> ConceptDecision | None:
        """Rebuild a decision from a cache hit, including a cached abstention.

        A cached abstention returns ``None`` so the caller escalates exactly as it would
        have on a miss — the saving is the inference, not the control flow.
        """
        if entry.state is None:
            return None
        raw_evidence = entry.payload.get("evidence")
        pointers = (
            tuple(
                EvidencePointer.model_validate(item)
                for item in raw_evidence
                if isinstance(item, dict)
            )
            if isinstance(raw_evidence, list)
            else ()
        )
        return ConceptDecision(
            conclusion=self.policy.conclusion_for(DimensionId.D1, entry.state),
            layer=layer,
            method=method,
            evidence_source=EvidenceSource.JUDGEMENT,
            reason=f"[cached:{layer.value}] {entry.reason or 'previously decided'}",
            evidence=pointers,
            missing_information=entry.missing_information,
            layers_attempted=(ConceptLayer.DETERMINISTIC.value, layer.value),
            cached=True,
        )

    def _admissible(
        self,
        state: str | None,
        evidence: tuple[EvidencePointer, ...],
        permitted: frozenset[str],
        routing_score: float | None,
    ) -> tuple[str | None, str]:
        """Whether a layer's proposed state may be used, and why.

        Four ways to be inadmissible, each recorded rather than silently dropped: an
        abstention, a value the workbook does not permit, a state with no evidence, and a
        routing score below the floor.
        """
        if state is None:
            return None, "the provider abstained"
        if state not in permitted:
            return None, (
                f"the provider returned {state!r}, which is not a permitted D1 state in the "
                "loaded reference model; the output was discarded (DL-011)"
            )
        if not evidence:
            return None, "the provider proposed a state without evidence; the output was discarded"
        if routing_score is not None and routing_score < self.routing_floor:
            return None, (
                f"the provider's routing score {routing_score:.3f} is below the floor "
                f"{self.routing_floor:.3f}, so the next layer is consulted instead"
            )
        return state, "the provider proposed a permitted state supported by cited evidence"
