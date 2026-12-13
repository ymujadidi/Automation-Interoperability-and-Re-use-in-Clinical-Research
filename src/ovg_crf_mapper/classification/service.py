"""Confidence-gated classification across the three independent axes.

The gate follows plan Stage 6C: run the rules, accept the rule result if it clears the
configured threshold, otherwise escalate to the learned classifier and fuse. Every input
score, version, threshold and routing decision is recorded.

Three constraints shape the code:

* The axes are independent. There is no joint label anywhere, and each axis carries its own
  threshold decision.
* Nothing may return a value the workbook does not permit. The rule engine can only produce
  workbook values by construction; a learned provider is re-checked anyway.
* A score is a routing signal, not a probability (design rule 11, DL-027).
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import Field, model_validator

from ovg_crf_mapper.classification.evidence import EvidenceIndex, build_evidence_index
from ovg_crf_mapper.classification.model_interface import (
    ClassifierCapability,
    LearnedClassifier,
    UnavailableClassifier,
)
from ovg_crf_mapper.classification.occurrence_context import (
    historical_vaccination_signal,
    resolve_role_from_context,
)
from ovg_crf_mapper.classification.rule_engine import (
    RULE_ENGINE_VERSION,
    RuleScore,
    score_axis,
)
from ovg_crf_mapper.config.settings import ClassificationPolicy
from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.classification import AxisClassification, ClassificationResult
from ovg_crf_mapper.contracts.enums import (
    ClassificationAxis,
    ClassificationSource,
    ClassificationStatus,
    VocabularyAxis,
)
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.eligibility.engine import EligibilityResult
from ovg_crf_mapper.provenance.hashing import reproducible_digest
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "CLASSIFIER_VERSION",
    "ClassificationRun",
    "classify_form",
    "classify_occurrence",
]

#: 1.1.0 adds the DL-051 structural role precedence and the DL-053 prior-vaccination
#: suppression, both of which change assigned labels, so cached runs must not be reused.
CLASSIFIER_VERSION = "classification-1.1.0"

_AXIS_TO_VOCABULARY: dict[ClassificationAxis, VocabularyAxis] = {
    ClassificationAxis.ROLE: VocabularyAxis.ROLE,
    ClassificationAxis.DOMAIN: VocabularyAxis.DOMAIN,
    ClassificationAxis.INTENT: VocabularyAxis.INTENT,
}


class ClassificationRun(Contract):
    """Classification for every eligible occurrence in one form."""

    form_id: str = Field(min_length=1)
    results: tuple[ClassificationResult, ...] = ()
    capabilities: tuple[ClassifierCapability, ...] = ()
    classifier_version: str = CLASSIFIER_VERSION
    rule_engine_version: str = RULE_ENGINE_VERSION
    rule_accept_threshold: float
    fused_accept_threshold: float
    rule_weight: float
    model_weight: float
    patterns_used: bool = Field(
        description="Whether workbook match patterns contributed. False disables that evidence."
    )
    reference_model_version: str
    classified_at: datetime

    @model_validator(mode="after")
    def _ids_are_unique(self) -> ClassificationRun:
        ids = [r.occurrence_id for r in self.results]
        if len(set(ids)) != len(ids):
            raise ValueError("classification results must be unique per occurrence.")
        return self

    @property
    def learned_inference_available(self) -> bool:
        return any(capability.available for capability in self.capabilities)

    def canonical_digest(self) -> str:
        return reproducible_digest(self)


def _axis_result(
    occurrence: SourceOccurrence,
    axis: ClassificationAxis,
    index: EvidenceIndex,
    model: LoadedReferenceModel,
    classifier: LearnedClassifier,
    policy: ClassificationPolicy,
) -> AxisClassification:
    """Classify one axis under the confidence gate.

    Two approved readings run ahead of the gate. Structural context settles `role` outright
    where it exists (DL-051), and a prior-vaccination signal suppresses the
    current-administration value on `role` and `domain` (DL-053).
    """
    rule = score_axis(occurrence, axis, index)
    permitted = model.permitted_values(_AXIS_TO_VOCABULARY[axis])
    history = historical_vaccination_signal(occurrence)

    # DL-051. `role` is where the occurrence sits in the study process, so the study process
    # decides it. Wording is consulted only to record that it disagreed.
    if axis is ClassificationAxis.ROLE:
        context = resolve_role_from_context(
            occurrence, permitted, lexical_candidate=rule.best_value
        )
        if context.resolved:
            return _assigned(
                axis,
                context.role,
                source=ClassificationSource.RULE,
                rule_score=rule.confidence,
                routing_reason=(
                    f"structural use context ({context.level.value}) resolved the role; "
                    f"{'; '.join(context.evidence)} [{context.policy_version}]"
                ),
                permitted=permitted,
                rule=rule,
            )

    # DL-053. A prior vaccination is not administration in this study, whatever the words
    # "vaccine", "dose" and "date" suggest. Suppression only: nothing is asserted in its place.
    suppressed = {
        ClassificationAxis.ROLE: policy.current_administration_role,
        ClassificationAxis.DOMAIN: policy.current_administration_domain,
    }.get(axis)
    if suppressed is not None and rule.best_value == suppressed:
        if history.is_historical:
            return _unresolved(
                axis,
                rule,
                routing_reason=(
                    f"the wording proposed {suppressed!r}, but this occurrence records a "
                    f"prior vaccination (cues: {', '.join(history.cues)}; context: "
                    f"{', '.join(history.context_evidence)}). DL-053 suppresses the "
                    f"current-administration reading and asserts nothing in its place "
                    f"[{history.policy_version}]"
                ),
            )
        if history.ambiguous:
            return _unresolved(
                axis,
                rule,
                routing_reason=(
                    f"the wording proposed {suppressed!r} from vaccination terms alone, with "
                    "nothing establishing whether the vaccination is prior or given in this "
                    f"study; DL-053 routes this to review [{history.policy_version}]"
                ),
            )

    # 1. Accept the rule result outright where it clears the threshold.
    if rule.has_evidence and rule.confidence >= policy.rule_accept_threshold:
        return _assigned(
            axis,
            rule.best_value,
            source=ClassificationSource.RULE,
            rule_score=rule.confidence,
            routing_reason=(
                f"rule confidence {rule.confidence:.3f} met the configured accept threshold "
                f"{policy.rule_accept_threshold}"
            ),
            permitted=permitted,
            rule=rule,
        )

    # 2. Otherwise escalate. A provider that cannot serve this axis leaves the rule result
    #    standing on its own, which is a weaker basis and is recorded as needing review.
    capability = classifier.capability(axis)
    if not capability.available:
        return _unresolved(
            axis,
            rule,
            routing_reason=(
                f"rule confidence {rule.confidence:.3f} below threshold "
                f"{policy.rule_accept_threshold}; no learned classifier is available "
                f"({capability.reason})"
            ),
        )

    prediction = classifier.predict(occurrence, axis, permitted)
    if prediction.value is None or prediction.value not in permitted:
        return _unresolved(
            axis,
            rule,
            routing_reason=(
                "the learned classifier returned no value inside the workbook vocabulary; "
                "its output was discarded"
            ),
            model_version=prediction.model_version,
        )

    # 3. Fuse. Where rule and model agree the fused score is their weighted sum; where they
    #    disagree the model's own score carries only its weight, which is what makes
    #    disagreement land below the review threshold rather than above it.
    agree = rule.best_value == prediction.value
    fused = (
        policy.rule_weight * rule.confidence + policy.model_weight * (prediction.score or 0.0)
        if agree
        else policy.model_weight * (prediction.score or 0.0)
    )

    if fused < policy.effective_fused_threshold:
        return _unresolved(
            axis,
            rule,
            routing_reason=(
                f"fused score {fused:.3f} below the fused-accept threshold "
                f"{policy.effective_fused_threshold}"
            ),
            model_score=prediction.score,
            fused_score=fused,
            model_version=prediction.model_version,
        )

    return _assigned(
        axis,
        prediction.value,
        source=ClassificationSource.FUSED,
        rule_score=rule.confidence,
        model_score=prediction.score,
        fused_score=fused,
        routing_reason=(
            f"rule and model {'agreed' if agree else 'disagreed'}; fused score {fused:.3f}"
        ),
        permitted=permitted,
        rule=rule,
        model_version=prediction.model_version,
    )


def _assigned(
    axis: ClassificationAxis,
    value: str | None,
    *,
    source: ClassificationSource,
    rule_score: float | None,
    routing_reason: str,
    permitted: frozenset[str],
    rule: RuleScore,
    model_score: float | None = None,
    fused_score: float | None = None,
    model_version: str | None = None,
) -> AxisClassification:
    if value is None or value not in permitted:  # pragma: no cover - guarded by callers
        raise ValueError(f"{value!r} is not a permitted {axis.value} value.")
    return AxisClassification(
        axis=axis,
        label=value,
        source=source,
        status=ClassificationStatus.ASSIGNED,
        rule_score=rule_score,
        model_score=model_score,
        fused_score=fused_score,
        routing_reason=routing_reason,
        rule_version=rule.engine_version,
        model_version=model_version,
    )


def _unresolved(
    axis: ClassificationAxis,
    rule: RuleScore,
    *,
    routing_reason: str,
    model_score: float | None = None,
    fused_score: float | None = None,
    model_version: str | None = None,
) -> AxisClassification:
    """No defensible value. ``needs_review`` where there was some evidence, else unclassified.

    Plan Stage 6C step 5: return needs_review or unclassified rather than forcing a label.
    """
    status = (
        ClassificationStatus.NEEDS_REVIEW
        if rule.has_evidence
        else ClassificationStatus.UNCLASSIFIED
    )
    return AxisClassification(
        axis=axis,
        label=None,
        source=ClassificationSource.RULE,
        status=status,
        rule_score=rule.confidence if rule.has_evidence else None,
        model_score=model_score,
        fused_score=fused_score,
        routing_reason=routing_reason,
        rule_version=rule.engine_version,
        model_version=model_version,
    )


def classify_occurrence(
    occurrence: SourceOccurrence,
    *,
    model: LoadedReferenceModel,
    index: EvidenceIndex,
    classifier: LearnedClassifier | None = None,
    policy: ClassificationPolicy | None = None,
) -> ClassificationResult:
    """Classify one occurrence on all three axes independently."""
    active_policy = policy or ClassificationPolicy()
    provider = classifier or UnavailableClassifier()

    return ClassificationResult(
        occurrence_id=occurrence.occurrence_id,
        role=_axis_result(
            occurrence, ClassificationAxis.ROLE, index, model, provider, active_policy
        ),
        domain=_axis_result(
            occurrence, ClassificationAxis.DOMAIN, index, model, provider, active_policy
        ),
        intent=_axis_result(
            occurrence, ClassificationAxis.INTENT, index, model, provider, active_policy
        ),
    )


def classify_form(
    occurrences: tuple[SourceOccurrence, ...],
    eligibility: EligibilityResult,
    *,
    model: LoadedReferenceModel,
    classifier: LearnedClassifier | None = None,
    policy: ClassificationPolicy | None = None,
    include_match_patterns: bool = True,
) -> ClassificationRun:
    """Classify every eligible occurrence in one form.

    Only components Stage 5 decided are linkable are classified. Classifying an ineligible
    component would produce an axis label for something that records no value.
    """
    active_policy = policy or ClassificationPolicy()
    provider = classifier or UnavailableClassifier()
    index = build_evidence_index(model, include_match_patterns=include_match_patterns)

    eligible = {a.occurrence_id for a in eligibility.linkable}
    results = tuple(
        classify_occurrence(
            occurrence,
            model=model,
            index=index,
            classifier=provider,
            policy=active_policy,
        )
        for occurrence in occurrences
        if occurrence.occurrence_id in eligible
    )

    return ClassificationRun(
        form_id=eligibility.form_id,
        results=results,
        capabilities=tuple(provider.capability(axis) for axis in ClassificationAxis),
        rule_accept_threshold=active_policy.rule_accept_threshold,
        fused_accept_threshold=active_policy.effective_fused_threshold,
        rule_weight=active_policy.rule_weight,
        model_weight=active_policy.model_weight,
        patterns_used=index.patterns_included,
        reference_model_version=model.binding.framework_version,
        classified_at=datetime.now(UTC),
    )
