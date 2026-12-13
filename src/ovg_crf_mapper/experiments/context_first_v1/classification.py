"""Stage B2: three independent classification axes over the two-factor ablation design.

Procedural role, standards domain and semantic intent are decided separately, from different
evidence, by a ladder of
methods that each record what they did:

    high-precision rule  →  calibrated supervised classifier  →  local LLM  →  abstain

The ladder is ordered by evidential standing. A rule that fires has matched a workbook
vocabulary value against represented text and can quote it. A later method never silently
overwrites a determinate accepted earlier one; where two methods disagree **both are kept** and
the axis goes to review.

Every label is validated against the loaded workbook vocabulary, so no method can invent a
category. Abstention is an outcome, not a failure.

**Scores are not probabilities.** The numeric value a rule attaches is an `evidence_strength`
used for routing, and every result carries `calibrated=false` and
`intended_use="routing_only"` so that it cannot be read as *the probability the label is
correct*. A provider that has been calibrated on development data may set `calibrated=true`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext
from ovg_crf_mapper.experiments.context_first_v1.scopes import (
    ContextScope,
    StructureScope,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import (
    FORBIDDEN_LABELS,
    ClassificationAxis,
    ClassificationDecisionBasis,
    SecondaryDomainDecisionBasis,
    VocabularyGapOrigin,
)
from ovg_crf_mapper.experiments.context_first_v1.views import (
    ProceduralRoleView,
    SemanticIntentView,
    StandardsDomainView,
    procedural_role_view,
    semantic_intent_view,
    standards_domain_view,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "CLASSIFIER_VERSION",
    "AxisPrediction",
    "AxisProvider",
    "AxisResult",
    "ClassificationAxis",
    "ClassificationDecisionBasis",
    "ClassificationMethod",
    "ClassificationPolicy",
    "MethodLadder",
    "OccurrenceClassification",
    "SecondaryDomainDecisionBasis",
    "UnavailableProvider",
    "VocabularyGapConflictError",
    "VocabularyGapDeclaration",
    "VocabularyGapOrigin",
    "classify_context",
    "classify_contexts",
]

CLASSIFIER_VERSION = "context-first-v1-classification-3.0.0"

#: The route value that says the field records the operation of the data capture system.
_OPERATIONAL_ROUTE = "workflow_or_edc_operational"
_UNCERTAIN_ROUTE = "uncertain"

#: The workbook procedural role a field carries when it is about running the study rather than the
#: participant. Looked up rather than assumed: a workbook without it simply gets no override.
_OPERATIONAL_ROLE = "study_administration"


class ClassificationMethod(StrEnum):
    """How an axis was decided.

    Production's ``ClassificationSource`` folds a supervised classifier and a generative model
    into one ``model`` value. Their failure modes, costs and evidential standing differ, so the
    experiment separates them (DL-087).
    """

    RULE = "rule"
    CLASSIFIER = "classifier"
    LLM = "llm"
    HUMAN = "human"
    ABSTAINED = "abstained"


class MethodLadder(StrEnum):
    """The configurations evaluated separately, per the Stage B2 specification."""

    RULES_ONLY = "rules_only"
    CLASSIFIER_ONLY = "classifier_only"
    LLM_ONLY = "llm_only"
    RULES_AND_CLASSIFIER = "rules_and_classifier"
    RULES_CLASSIFIER_AND_LLM = "rules_classifier_and_llm"

    @property
    def uses_rules(self) -> bool:
        return self in (
            MethodLadder.RULES_ONLY,
            MethodLadder.RULES_AND_CLASSIFIER,
            MethodLadder.RULES_CLASSIFIER_AND_LLM,
        )

    @property
    def uses_classifier(self) -> bool:
        return self in (
            MethodLadder.CLASSIFIER_ONLY,
            MethodLadder.RULES_AND_CLASSIFIER,
            MethodLadder.RULES_CLASSIFIER_AND_LLM,
        )

    @property
    def uses_llm(self) -> bool:
        return self in (MethodLadder.LLM_ONLY, MethodLadder.RULES_CLASSIFIER_AND_LLM)


@dataclass(frozen=True)
class AxisPrediction:
    """What one method proposed for one axis, before fusion."""

    method: ClassificationMethod
    label: str | None
    evidence_strength: float
    evidence: tuple[EvidencePointer, ...] = ()
    rationale: str | None = None
    calibrated: bool = False
    requires_review: bool = False
    #: Set where a method can say *why* it proposed nothing. Left None where it merely did
    #: not fire, so fusion decides the basis from what actually happened. A method may **not**
    #: set `vocabulary_gap` here: see `VocabularyGapDeclaration`.
    decision_basis: ClassificationDecisionBasis | None = None
    #: The value a provider named that the workbook does not define, retained after the
    #: proposal is discarded. Kept so the discard stays auditable -- and kept *as a discarded
    #: string*, because an out-of-vocabulary prediction is a fact about the provider, not
    #: evidence that the vocabulary is missing something (DL-091).
    out_of_vocabulary_label: str | None = None


class AxisProvider(Protocol):
    """A supervised classifier or a local generative model, behind one interface.

    A provider **proposes and never decides**: its output is fused, validated against the
    workbook vocabulary, and discarded if it names a value the workbook does not define.
    """

    name: str
    method: ClassificationMethod

    @property
    def available(self) -> bool: ...

    @property
    def unavailable_reason(self) -> str | None: ...

    def predict(
        self,
        axis: ClassificationAxis,
        view: ProceduralRoleView | StandardsDomainView | SemanticIntentView,
        permitted: frozenset[str],
    ) -> AxisPrediction | None: ...


class UnavailableProvider:
    """The default. Declares itself absent rather than silently doing nothing.

    A zero contribution then reads as "no provider was configured" rather than "the model found
    nothing", which are different facts and only the second is about the data.
    """

    def __init__(self, method: ClassificationMethod, reason: str) -> None:
        self.name = f"unavailable-{method.value}"
        self.method = method
        self._reason = reason

    @property
    def available(self) -> bool:
        return False

    @property
    def unavailable_reason(self) -> str | None:
        return self._reason

    def predict(
        self,
        axis: ClassificationAxis,
        view: ProceduralRoleView | StandardsDomainView | SemanticIntentView,
        permitted: frozenset[str],
    ) -> AxisPrediction | None:
        return None


class VocabularyGapConflictError(ValueError):
    """A vocabulary gap was declared for an axis that fusion resolved to a governed label."""


class VocabularyGapDeclaration(Contract):
    """An auditable finding that the governed vocabulary has no adequate value for this axis.

    A vocabulary gap says something about the **reference model**: the represented evidence was
    sufficient to identify the concept or purpose, and the workbook offers nothing that
    represents it. That is a substantive claim, and the only honest way to record one is beside
    the evidence supporting it -- which is why every field below is required rather than
    optional (DL-091).

    It is **not** inferable from a model naming a value the workbook does not define. That is a
    fact about the model. Treating it as a gap would let a confused classifier author findings
    about the standard, and those findings would then be indistinguishable from ones a reviewer
    actually made.
    """

    axis: ClassificationAxis
    origin: VocabularyGapOrigin
    declared_by: str = Field(
        min_length=1,
        description="The named reviewer, or the identifier of the gap-detection rule.",
    )
    rule_version: str | None = Field(
        default=None,
        description="Required for `gap_detection_rule`, so the basis can be replayed.",
    )
    evidence_fields: tuple[str, ...] = Field(
        default=(),
        description=(
            "The represented view fields that identified the concept or purpose. Non-empty: a "
            "gap claimed from no evidence is indistinguishable from insufficient evidence."
        ),
    )
    evidence: tuple[EvidencePointer, ...] = ()
    nearest_rejected_values: tuple[str, ...] = Field(
        default=(),
        description=(
            "Governed values considered and found inadequate. Required of a detection rule, so "
            "its claim can be replayed. Optional for a human reviewer, who establishes that no "
            "governed value is adequate by reading the vocabulary, and need not nominate "
            "runners-up to have done so (DL-093)."
        ),
    )
    rationale: str = Field(
        min_length=1, description="Why no governed value adequately represents the concept."
    )

    @model_validator(mode="after")
    def _the_basis_is_actually_auditable(self) -> VocabularyGapDeclaration:
        if not self.evidence_fields:
            raise ValueError(
                "a vocabulary gap must name the represented evidence that identified the "
                "concept; without it the finding is insufficient_evidence, not a gap."
            )
        if self.origin is VocabularyGapOrigin.GAP_DETECTION_RULE:
            # A rule's claim is only worth as much as its replayability, so a rule must show
            # both what it rejected and which version of itself rejected it.
            if not self.nearest_rejected_values:
                raise ValueError(
                    "a vocabulary gap declared by a detection rule must name the governed "
                    "values it considered and rejected; otherwise its claim cannot be replayed."
                )
            if not self.rule_version:
                raise ValueError(
                    "a gap declared by a detection rule must carry the rule version, so the "
                    "declaration can be replayed against the rule that made it."
                )
        return self


class ClassificationPolicy(Contract):
    """Thresholds, factors and ladder, declared rather than scattered through the code."""

    context_scope: ContextScope = ContextScope.FULL_LOCAL_CONTEXT
    structure_scope: StructureScope = StructureScope.FULL_STRUCTURED_OCCURRENCE
    ladder: MethodLadder = MethodLadder.RULES_ONLY

    rule_strength_floor: float = Field(
        default=0.60,
        ge=0.0,
        le=1.0,
        description="Below this a rule proposes but does not settle the axis.",
    )
    #: Per-axis provider floors. The three axes are calibrated separately, so one
    #: shared threshold would import whichever axis calibrated worst into the other two.
    provider_floor: dict[str, float] = Field(
        default_factory=lambda: {
            "procedural_role": 0.70,
            "standards_domain": 0.70,
            "semantic_intent": 0.70,
        },
        description="Keyed by canonical v1.2 axis name.",
    )
    policy_version: str = CLASSIFIER_VERSION

    def floor_for(self, axis: ClassificationAxis) -> float:
        return self.provider_floor.get(axis.value, 0.70)


class AxisResult(Contract):
    """The outcome for one axis, with every method's proposal retained."""

    axis: ClassificationAxis
    label: str | None = Field(
        default=None,
        description=(
            "A governed workbook label, or None. `unknown` is never a label: uncertainty is "
            "carried by `decision_basis` (schema v1.2 §0.2)."
        ),
    )
    decision_basis: ClassificationDecisionBasis = ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE
    ambiguous_between: tuple[str, ...] = Field(
        default=(),
        description="Populated only where decision_basis is ambiguous_between; at least two.",
    )

    evidence_strength: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description=("Routing score, not a probability. See `calibrated` and `intended_use`."),
    )
    calibrated: bool = Field(
        default=False,
        description="True only where the producing method was calibrated on development data.",
    )
    intended_use: str = Field(
        default="routing_only",
        description="`routing_only` until a calibration procedure has been validated.",
    )

    method: ClassificationMethod
    evidence: tuple[EvidencePointer, ...] = ()
    evidence_fields: tuple[str, ...] = Field(
        default=(), description="Which named view fields the decision rested on."
    )
    rationale: str | None = None

    considered: tuple[tuple[str, str | None, float], ...] = Field(
        default=(),
        description="(method, label, evidence_strength) for every method that ran, in order.",
    )
    disagreement: bool = False
    disagreeing_labels: tuple[str, ...] = ()
    needs_review: bool = True

    vocabulary_gap: VocabularyGapDeclaration | None = Field(
        default=None,
        description=(
            "Required by, and only permitted with, decision_basis=vocabulary_gap. The contract "
            "enforces it, so a gap cannot be recorded without its evidence (DL-091)."
        ),
    )

    context_scope: ContextScope = ContextScope.FULL_LOCAL_CONTEXT
    structure_scope: StructureScope = StructureScope.FULL_STRUCTURED_OCCURRENCE
    classifier_version: str = CLASSIFIER_VERSION

    @model_validator(mode="after")
    def _basis_and_label_agree(self) -> AxisResult:
        """Schema v1.2 §4 canonical invariants, enforced rather than trusted to the engine."""
        if self.decision_basis.requires_label and self.label is None:
            raise ValueError(
                f"decision_basis={self.decision_basis.value} requires a label; an assigned axis "
                "without one is not a classification."
            )
        if self.decision_basis.forbids_label and self.label is not None:
            raise ValueError(
                f"decision_basis={self.decision_basis.value} cannot carry the label "
                f"{self.label!r}; a label is only ever carried by `assigned`."
            )
        if (
            self.decision_basis is ClassificationDecisionBasis.AMBIGUOUS_BETWEEN
            and len(self.ambiguous_between) < 2
        ):
            raise ValueError(
                "decision_basis=ambiguous_between requires at least two candidate labels; "
                "one candidate is not an ambiguity."
            )
        if (
            self.decision_basis is not ClassificationDecisionBasis.AMBIGUOUS_BETWEEN
            and self.ambiguous_between
        ):
            raise ValueError(
                "ambiguous_between is populated but decision_basis is "
                f"{self.decision_basis.value}; the candidates would have no meaning."
            )
        return self

    @model_validator(mode="after")
    def _a_vocabulary_gap_carries_its_evidence(self) -> AxisResult:
        """`vocabulary_gap` is a finding about the reference model, so it must be auditable.

        Enforced in the contract rather than in fusion, so that no code path anywhere can record
        a gap by inference -- including a future one nobody has written yet (DL-091).
        """
        if self.decision_basis is ClassificationDecisionBasis.VOCABULARY_GAP:
            if self.vocabulary_gap is None:
                raise ValueError(
                    "decision_basis=vocabulary_gap requires a VocabularyGapDeclaration. A gap is "
                    "a claim about the reference model and may only be declared by a human "
                    "reviewer or an explicitly implemented gap-detection rule; it is never "
                    "inferred from out-of-vocabulary model output."
                )
            if self.vocabulary_gap.axis is not self.axis:
                raise ValueError(
                    f"the declaration is for {self.vocabulary_gap.axis.value} but this result "
                    f"is for {self.axis.value}."
                )
        elif self.vocabulary_gap is not None:
            raise ValueError(
                "a VocabularyGapDeclaration is attached but decision_basis is "
                f"{self.decision_basis.value}; the declaration would have no meaning."
            )
        return self

    @model_validator(mode="after")
    def _the_label_is_not_a_decision_state(self) -> AxisResult:
        """`unknown` is not a vocabulary value (schema v1.2 §0.2, §8.4, §8.5)."""
        if self.label is not None and self.label.strip().casefold() in FORBIDDEN_LABELS:
            raise ValueError(
                f"{self.label!r} is a decision state, not a governed classification label. "
                "Use decision_basis to record uncertainty."
            )
        return self

    @property
    def assigned(self) -> bool:
        return self.decision_basis is ClassificationDecisionBasis.ASSIGNED

    @property
    def abstained(self) -> bool:
        """Retained for readability. `decision_basis` says *why*, which is the useful part."""
        return not self.assigned


class OccurrenceClassification(Contract):
    """The three axes for one occurrence. Never combined into a single label."""

    occurrence_id: str = Field(min_length=1)
    procedural_role: AxisResult
    standards_domain: AxisResult
    semantic_intent: AxisResult

    #: The optional second standards-domain alignment. Deliberately **not** a fourth classifier
    #: axis (schema v1.2 §4) and never a second OVG module.
    standards_domain_secondary: str | None = None
    standards_domain_secondary_basis: SecondaryDomainDecisionBasis = (
        SecondaryDomainDecisionBasis.INSUFFICIENT_EVIDENCE
    )

    context_scope: ContextScope = ContextScope.FULL_LOCAL_CONTEXT
    structure_scope: StructureScope = StructureScope.FULL_STRUCTURED_OCCURRENCE
    ladder: MethodLadder = MethodLadder.RULES_ONLY
    classifier_version: str = CLASSIFIER_VERSION

    @model_validator(mode="after")
    def _secondary_domain_and_its_basis_agree(self) -> OccurrenceClassification:
        """`none` asserts absence and must never stand in for uncertainty (schema §0.2)."""
        basis = self.standards_domain_secondary_basis
        if basis.requires_label and self.standards_domain_secondary is None:
            raise ValueError("standards_domain_secondary_basis=assigned requires a label.")
        if basis.forbids_label and self.standards_domain_secondary is not None:
            raise ValueError(
                f"standards_domain_secondary_basis={basis.value} cannot carry the label "
                f"{self.standards_domain_secondary!r}."
            )
        return self

    @property
    def axes(self) -> tuple[AxisResult, ...]:
        return (self.procedural_role, self.standards_domain, self.semantic_intent)

    @property
    def needs_review(self) -> bool:
        return any(axis.needs_review for axis in self.axes)


# ======================================================================================
# High-precision contextual rules
# ======================================================================================


def _tokens(text: str | None) -> set[str]:
    """Whole normalised tokens. Substring matching would fire on `date` inside `update`."""
    return set(re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).split())


def _match_vocabulary(text: str | None, permitted: frozenset[str]) -> str | None:
    """A permitted value whose every token appears in ``text``.

    Requiring *all* tokens is what makes this high precision: `study_administration` matches a
    section called "Study administration" and not one merely mentioning a study. Two values
    both named by one string is ambiguity, not a decision.
    """
    present = _tokens(text)
    if not present:
        return None
    matches = [
        value for value in sorted(permitted) if (wanted := _tokens(value)) and wanted <= present
    ]
    return matches[0] if len(matches) == 1 else None


def _rule_role(view: ProceduralRoleView, permitted: frozenset[str]) -> AxisPrediction | None:
    """Precedence: event → operational scope → form → section → heading → wording.

    The **form is a strong prior, not an absolute rule.** Stage B applied it absolutely: every
    occurrence on a form named `screening` became `screening`, including the CRF-status and
    database-lock fields. The development reference marks 9 of that form's 154 targets
    `study_administration`. Explicit operational scope, where the structural factor makes it
    visible, therefore overrides the form prior rather than deferring to it.
    """
    if view.event_or_visit:
        matched = _match_vocabulary(view.event_or_visit, permitted)
        if matched:
            return AxisPrediction(
                method=ClassificationMethod.RULE,
                label=matched,
                evidence_strength=0.95,
                evidence=(
                    EvidencePointer(
                        side="source",
                        attribute="event_or_visit",
                        quote=view.event_or_visit[:160],
                        locator="procedural_role_view",
                    ),
                ),
                rationale=f"the event or visit names the role {matched!r}",
            )

    if view.clinical_scope_route == _OPERATIONAL_ROUTE and _OPERATIONAL_ROLE in permitted:
        return AxisPrediction(
            method=ClassificationMethod.RULE,
            label=_OPERATIONAL_ROLE,
            evidence_strength=0.90,
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="clinical_scope_route",
                    quote=_OPERATIONAL_ROUTE,
                    locator="procedural_role_view",
                ),
            ),
            rationale=(
                "the pre-retrieval scope router established that this field records the "
                "operation of the data capture system, which overrides the form prior "
                "(DL-083)"
            ),
        )

    structural: list[tuple[str, str, float]] = []
    if view.form_name:
        structural.append(("form_name", view.form_name, 0.85))
    for section in reversed(view.section_path[1:]):
        structural.append(("section_path", section, 0.80))
    if view.nearest_preceding_heading:
        structural.append(("nearest_preceding_heading", view.nearest_preceding_heading, 0.72))

    for attribute, text, strength in structural:
        matched = _match_vocabulary(text, permitted)
        if matched:
            # Uncertain scope is not an override, but it is a reason not to accept the prior
            # silently: the field may or may not be operational and nobody has settled it.
            uncertain = view.clinical_scope_route == _UNCERTAIN_ROUTE
            return AxisPrediction(
                method=ClassificationMethod.RULE,
                label=matched,
                evidence_strength=strength,
                evidence=(
                    EvidencePointer(
                        side="source",
                        attribute=attribute,
                        quote=text[:160],
                        locator="procedural_role_view",
                    ),
                ),
                rationale=(
                    f"the {attribute} names the role {matched!r}"
                    + (
                        "; the scope router did not settle whether this field is operational, "
                        "so the prior is applied and flagged"
                        if uncertain
                        else ""
                    )
                ),
                requires_review=uncertain,
            )

    wording: tuple[tuple[str, str | None], ...] = (
        ("field_name", view.field_name),
        ("label", view.label),
    )
    for attribute, wording_text in wording:
        from_wording = _match_vocabulary(wording_text, permitted)
        if from_wording:
            return AxisPrediction(
                method=ClassificationMethod.RULE,
                label=from_wording,
                evidence_strength=0.45,
                evidence=(
                    EvidencePointer(
                        side="source",
                        attribute=attribute,
                        quote=(wording_text or "")[:160],
                        locator="procedural_role_view",
                    ),
                ),
                rationale=(
                    f"no structural level names a role; the {attribute} mentions {from_wording!r}, "
                    "which is wording evidence and does not settle the axis on its own"
                ),
            )
    return None


def _rule_domain(view: StandardsDomainView, permitted: frozenset[str]) -> AxisPrediction | None:
    """A CDISC domain code must appear as a **verbatim uppercase whole token**.

    Case-folded matching is not merely weaker, it is wrong: on a real study it read `RE` out of
    "re-engagement", `IS` out of "is", and `VS` out of "vs", and agreed with the production
    classifier on none of the 47 cases where both assigned a domain. Two letters that happen to
    spell an English word are not evidence of a standards domain.

    Form and section are searched, in that order, and neither is sufficient on its own for
    anything but an explicit code. Inferring `VS` from the word "temperature" is a mapping the
    experiment is measuring, not one it assumes, so no such rule exists here.
    """
    for attribute, text in (
        ("form_name", view.form_name),
        ("section_path", " ".join(view.section_path)),
        ("nearest_preceding_heading", view.nearest_preceding_heading),
    ):
        if not text:
            continue
        present = set(re.split(r"[^A-Za-z0-9]+", text))
        matches = sorted(present & permitted)
        if len(matches) == 1:
            return AxisPrediction(
                method=ClassificationMethod.RULE,
                label=matches[0],
                evidence_strength=0.75,
                evidence=(
                    EvidencePointer(
                        side="source",
                        attribute=attribute,
                        quote=text[:160],
                        locator="standards_domain_view",
                    ),
                ),
                rationale=(
                    f"the {attribute} carries the domain code {matches[0]!r} verbatim as an "
                    "uppercase whole token"
                ),
            )
    return None


def _rule_intent(view: SemanticIntentView, permitted: frozenset[str]) -> AxisPrediction | None:
    """Purpose is declared by the form and section, and only then by the wording."""
    levels: list[tuple[str, str, float]] = []
    if view.form_name:
        levels.append(("form_name", view.form_name, 0.85))
    for section in reversed(view.section_path[1:]):
        levels.append(("section_path", section, 0.80))
    if view.nearest_preceding_heading:
        levels.append(("nearest_preceding_heading", view.nearest_preceding_heading, 0.72))
    if view.label:
        levels.append(("label", view.label, 0.50))
    if view.field_note:
        levels.append(("field_note", view.field_note, 0.45))

    for attribute, text, strength in levels:
        matched = _match_vocabulary(text, permitted)
        if matched:
            return AxisPrediction(
                method=ClassificationMethod.RULE,
                label=matched,
                evidence_strength=strength,
                evidence=(
                    EvidencePointer(
                        side="source",
                        attribute=attribute,
                        quote=text[:160],
                        locator="semantic_intent_view",
                    ),
                ),
                rationale=f"the {attribute} names the intent {matched!r}",
            )
    return None


# ======================================================================================
# Fusion
# ======================================================================================

_EVIDENCE_FIELDS: dict[ClassificationAxis, tuple[str, ...]] = {
    ClassificationAxis.PROCEDURAL_ROLE: (
        "event_or_visit",
        "clinical_scope_route",
        "form_name",
        "section_path",
        "nearest_preceding_heading",
        "field_name",
        "label",
    ),
    ClassificationAxis.STANDARDS_DOMAIN: (
        "field_name",
        "label",
        "parent_label",
        "section_path",
        "nearest_preceding_heading",
        "form_name",
        "field_type",
        "datatype",
        "choices",
        "unit",
        "validation_limits",
        "calculation_expression",
        "derived_from",
    ),
    ClassificationAxis.SEMANTIC_INTENT: (
        "field_name",
        "form_name",
        "section_path",
        "nearest_preceding_heading",
        "preceding_descriptive_text",
        "parent_label",
        "label",
        "field_note",
        "previous_question",
        "next_question",
    ),
}


def _fuse(
    axis: ClassificationAxis,
    proposals: Sequence[AxisPrediction],
    policy: ClassificationPolicy,
    declaration: VocabularyGapDeclaration | None = None,
) -> AxisResult:
    """Accept the first sufficiently strong proposal; record every proposal either way.

    A later method never overwrites a determinate accepted earlier one: the ladder is walked in
    order and the first acceptance wins. Disagreement is not resolved by preferring the larger
    number — no calibrated fusion rule has been validated, so a comparison between an
    uncalibrated rule score and an uncalibrated model score would be arithmetic, not evidence.
    """
    considered = tuple(
        (proposal.method.value, proposal.label, proposal.evidence_strength)
        for proposal in proposals
    )
    labelled = [proposal for proposal in proposals if proposal.label is not None]
    distinct = {proposal.label for proposal in labelled if proposal.label}
    disagreement = len(distinct) > 1

    accepted: AxisPrediction | None = None
    for proposal in labelled:
        floor = (
            policy.rule_strength_floor
            if proposal.method is ClassificationMethod.RULE
            else policy.floor_for(axis)
        )
        if proposal.evidence_strength >= floor:
            accepted = proposal
            break

    common = {
        "axis": axis,
        "evidence_fields": _EVIDENCE_FIELDS[axis],
        "considered": considered,
        "context_scope": policy.context_scope,
        "structure_scope": policy.structure_scope,
    }

    if disagreement or accepted is None:
        candidates = tuple(sorted(label for label in distinct if label))
        basis = _basis_for_unassigned(disagreement, candidates, declaration)
        return AxisResult(
            label=None,
            decision_basis=basis,
            ambiguous_between=(
                candidates if basis is ClassificationDecisionBasis.AMBIGUOUS_BETWEEN else ()
            ),
            evidence_strength=0.0,
            calibrated=False,
            method=ClassificationMethod.ABSTAINED,
            evidence=() if accepted is None else accepted.evidence,
            rationale=(
                "methods proposed different labels; the axis is unresolved and both are kept"
                if disagreement
                else _abstention_reason(proposals)
            ),
            disagreement=disagreement,
            disagreeing_labels=candidates,
            # Every unassigned axis goes to review, a declared gap included: a gap is a finding
            # about the reference model and is triaged, not filed and forgotten.
            needs_review=True,
            vocabulary_gap=(
                declaration if basis is ClassificationDecisionBasis.VOCABULARY_GAP else None
            ),
            **common,
        )

    if declaration is not None:
        raise VocabularyGapConflictError(
            f"a vocabulary gap was declared for {axis.value} by {declaration.declared_by!r}, but "
            f"fusion assigned the governed label {accepted.label!r} from "
            f"{accepted.method.value}. One says no governed value is adequate and the other "
            "names one; choosing between them is a scientific judgement, not a merge, so the "
            "conflict is raised rather than silently resolved."
        )

    return AxisResult(
        label=accepted.label,
        decision_basis=ClassificationDecisionBasis.ASSIGNED,
        evidence_strength=accepted.evidence_strength,
        calibrated=accepted.calibrated,
        method=accepted.method,
        evidence=accepted.evidence,
        rationale=accepted.rationale,
        disagreement=False,
        # A rule that fired on settled evidence is the only path to `needs_review=False`.
        # Every model proposal is a suggestion.
        needs_review=(accepted.method is not ClassificationMethod.RULE or accepted.requires_review),
        **common,
    )


def _basis_for_unassigned(
    disagreement: bool,
    candidates: tuple[str, ...],
    declaration: VocabularyGapDeclaration | None,
) -> ClassificationDecisionBasis:
    """Which of the three non-assigned bases this axis has earned.

    * an auditable declaration was supplied -> `vocabulary_gap`;
    * two or more methods proposed **different governed labels** -> `ambiguous_between`;
    * anything else, out-of-vocabulary model output included -> `insufficient_evidence`.

    **A gap is never inferred here.** Fusion sees only what methods proposed, and no arrangement
    of model output establishes that the represented evidence identified the concept while the
    vocabulary failed to represent it. A classifier emitting a value the workbook does not define
    is far more often a confused classifier than a defective standard, and the two are
    indistinguishable from fusion's seat. So the inference is not attempted: without a
    declaration the outcome is `insufficient_evidence` and the axis goes to review, where a
    human can see the discarded value and decide whether it is a gap (DL-091).
    """
    if declaration is not None:
        return ClassificationDecisionBasis.VOCABULARY_GAP
    if disagreement and len(candidates) >= 2:
        return ClassificationDecisionBasis.AMBIGUOUS_BETWEEN
    return ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE


def _abstention_reason(proposals: Sequence[AxisPrediction]) -> str:
    if not proposals:
        return "no method produced a proposal from the evidence this axis is permitted to read"
    # Surfaced first, because it is the one abstention a reviewer can act on: the discarded
    # values are what they would have to look at to decide whether this is a vocabulary gap.
    rejected = tuple(
        proposal.out_of_vocabulary_label
        for proposal in proposals
        if proposal.out_of_vocabulary_label is not None
    )
    if rejected and all(proposal.label is None for proposal in proposals):
        listed = ", ".join(repr(value) for value in rejected)
        return (
            f"every proposal named a value the workbook does not define ({listed}); discarded. "
            "This is not evidence of a vocabulary gap -- whether the vocabulary is inadequate "
            "is a question for a reviewer, who can see the rejected values here"
        )
    best = max(proposals, key=lambda proposal: proposal.evidence_strength)
    if best.label is None:
        return "every method that ran declined to propose a label"
    return (
        f"the strongest proposal ({best.label!r} from {best.method.value} at "
        f"{best.evidence_strength:.2f}) is below the floor for its method; wording evidence "
        "alone does not settle an axis"
    )


# ======================================================================================
# Entry points
# ======================================================================================

_RULES = {
    ClassificationAxis.PROCEDURAL_ROLE: _rule_role,
    ClassificationAxis.STANDARDS_DOMAIN: _rule_domain,
    ClassificationAxis.SEMANTIC_INTENT: _rule_intent,
}


def classify_context(
    context: OccurrenceContext,
    *,
    model: LoadedReferenceModel,
    policy: ClassificationPolicy | None = None,
    classifier: AxisProvider | None = None,
    llm: AxisProvider | None = None,
    vocabulary_gaps: Mapping[ClassificationAxis, VocabularyGapDeclaration] | None = None,
) -> OccurrenceClassification:
    """Classify one occurrence on all three axes, independently.

    `vocabulary_gaps` carries declarations made **outside** this function -- by a human reviewer,
    or by an explicitly implemented gap-detection rule. Nothing in here produces one, and that is
    deliberate: a vocabulary gap is a finding about the reference model, and no automated method
    in this experiment is entitled to make one (DL-091).
    """
    active = policy or ClassificationPolicy()
    vocabularies = {
        ClassificationAxis.PROCEDURAL_ROLE: frozenset(model.roles),
        ClassificationAxis.STANDARDS_DOMAIN: frozenset(model.domains),
        ClassificationAxis.SEMANTIC_INTENT: frozenset(model.intents),
    }
    views: dict[
        ClassificationAxis, ProceduralRoleView | StandardsDomainView | SemanticIntentView
    ] = {
        ClassificationAxis.PROCEDURAL_ROLE: procedural_role_view(
            context, active.context_scope, active.structure_scope
        ),
        ClassificationAxis.STANDARDS_DOMAIN: standards_domain_view(
            context, active.context_scope, active.structure_scope
        ),
        ClassificationAxis.SEMANTIC_INTENT: semantic_intent_view(
            context, active.context_scope, active.structure_scope
        ),
    }

    results: dict[ClassificationAxis, AxisResult] = {}
    for axis, view in views.items():
        permitted = vocabularies[axis]
        proposals: list[AxisPrediction] = []

        if active.ladder.uses_rules:
            rule_proposal = _RULES[axis](view, permitted)  # type: ignore[operator]
            if rule_proposal is not None:
                proposals.append(rule_proposal)

        for provider, enabled in (
            (classifier, active.ladder.uses_classifier),
            (llm, active.ladder.uses_llm),
        ):
            if provider is None or not enabled or not provider.available:
                continue
            proposal = provider.predict(axis, view, permitted)
            if proposal is None:
                continue
            if proposal.label is not None and proposal.label not in permitted:
                # A provider naming a value the workbook does not define is discarded, not
                # coerced: DL-011 keeps the vocabulary in the workbook.
                #
                # The discard is recorded as `insufficient_evidence`, **not** as a vocabulary
                # gap. The provider showed that it produced a string; it did not show that the
                # represented evidence identified the concept, and it did not consult the
                # vocabulary. The rejected value is kept so a reviewer can see it and decide
                # (DL-091).
                proposals.append(
                    AxisPrediction(
                        method=proposal.method,
                        label=None,
                        evidence_strength=0.0,
                        decision_basis=ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE,
                        out_of_vocabulary_label=proposal.label,
                        rationale=(
                            f"{provider.name} proposed {proposal.label!r}, which is not a "
                            f"permitted {axis.value} value; discarded. An out-of-vocabulary "
                            "prediction is not evidence of a vocabulary gap"
                        ),
                    )
                )
                continue
            proposals.append(proposal)

        results[axis] = _fuse(axis, proposals, active, (vocabulary_gaps or {}).get(axis))

    return OccurrenceClassification(
        occurrence_id=context.occurrence_id,
        procedural_role=results[ClassificationAxis.PROCEDURAL_ROLE],
        standards_domain=results[ClassificationAxis.STANDARDS_DOMAIN],
        semantic_intent=results[ClassificationAxis.SEMANTIC_INTENT],
        # No method assesses a second standards domain, so nothing has established the
        # question either way. `none` would assert absence, which would be a claim nobody
        # made (schema v1.2 §0.2).
        standards_domain_secondary=None,
        standards_domain_secondary_basis=(SecondaryDomainDecisionBasis.INSUFFICIENT_EVIDENCE),
        context_scope=active.context_scope,
        structure_scope=active.structure_scope,
        ladder=active.ladder,
    )


def classify_contexts(
    contexts: Sequence[OccurrenceContext],
    *,
    model: LoadedReferenceModel,
    policy: ClassificationPolicy | None = None,
    classifier: AxisProvider | None = None,
    llm: AxisProvider | None = None,
    vocabulary_gaps: Mapping[str, Mapping[ClassificationAxis, VocabularyGapDeclaration]]
    | None = None,
) -> tuple[OccurrenceClassification, ...]:
    """Classify every context supplied.

    The caller selects the target population; this function classifies exactly what it is
    given. Passing every occurrence including headings would make the denominator wrong, which
    is why `targets.classification_targets` exists.

    `vocabulary_gaps` is keyed by `occurrence_id`, because a declaration is a finding about one
    occurrence on one axis and never a blanket claim about a corpus.
    """
    declarations = vocabulary_gaps or {}
    return tuple(
        classify_context(
            context,
            model=model,
            policy=policy,
            classifier=classifier,
            llm=llm,
            vocabulary_gaps=declarations.get(context.occurrence_id),
        )
        for context in contexts
    )
