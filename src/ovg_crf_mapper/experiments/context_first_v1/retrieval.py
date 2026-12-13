"""Stage C — candidate retrieval over the governed reference model (DL-096).

**The question.** Does the platform-independent representation improve retrieval of the
human-selected OVG reference item beyond wording alone, and how much additional value comes
from contextual classification?

**The target is a retrieval target, not a relation.** The human-selected `reference_item_id` is
what a reviewer chose to look at; whether the pair actually corresponds is Stage D's question,
decided by the D1–D7 predicates on independently reviewed dimensions. Nothing here asserts a
semantic relation, and no ranking score ever becomes one.

**Every signal stays named and separate.** A candidate carries its wording, occurrence-context,
structural-compatibility and three per-axis classification contributions individually, and the
combined score is a declared weighted sum reproducible from exactly those retained numbers. An
opaque score would make the ablations unreadable: the whole point is to say *which* evidence
carried the improvement.

**Nothing is learned here.** BM25 over the governed items, token overlap, and vocabulary
equality — all deterministic and replayable. No embedding, no model, no LLM (the method's
Stage E is where those would arrive, under their own decision record).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from enum import StrEnum

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.experiments.context_first_v1.classification import OccurrenceClassification
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext
from ovg_crf_mapper.experiments.context_first_v1.scopes import (
    ContextScope,
    StructureScope,
    context_at_least,
    structure_at_least,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import (
    TERMINOLOGY_VERSION,
    ClassificationAxis,
    facets_for_item,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.retrieval.documents import ReferenceDocument, build_documents

__all__ = [
    "STAGE_C_VERSION",
    "CandidateSignalSet",
    "ClassificationCondition",
    "RankedCandidate",
    "RetrievalArm",
    "RetrievalResult",
    "RetrievalWeights",
    "SignalName",
    "retrieve",
]

STAGE_C_VERSION = "context-first-v1-stage-c-1.0.0"

#: Okapi BM25 parameters, taken from the production retrieval module so the experiment and
#: production score wording the same way. Not tuned here.
BM25_K1 = 1.5
BM25_B = 0.75

#: How many candidates a run keeps. The method returns 10 for evaluation and 5 as the default
#: review set; keeping 10 lets Recall@10 be computed without a second pass.
CANDIDATE_DEPTH = 10


class SignalName(StrEnum):
    """The named evidence a candidate carries. Never collapsed before it is recorded."""

    WORDING = "wording"
    OCCURRENCE_CONTEXT = "occurrence_context"
    STRUCTURAL_COMPATIBILITY = "structural_compatibility"
    PROCEDURAL_ROLE = "procedural_role"
    STANDARDS_DOMAIN = "standards_domain"
    SEMANTIC_INTENT = "semantic_intent"


class ClassificationCondition(StrEnum):
    """Where an arm's classification signals come from, if anywhere."""

    #: C0 — no classification signal contributes.
    NONE = "none"
    #: CH — the human development gold's labels.
    HUMAN = "human"
    #: CA — the deterministic context-first classifier's labels.
    AUTOMATED = "automated"


class RetrievalWeights(Contract):
    """The declared contribution of each named signal to the combined score.

    Declared rather than fitted. Stage C's question is which *evidence* helps, and a weight
    fitted per arm would let the fitting absorb the difference between arms and report it as a
    property of the representation. Any future tuning is leave-one-development-lineage-out and
    frozen before use (DL-096).
    """

    wording: float = Field(default=1.0, ge=0.0)
    occurrence_context: float = Field(default=0.35, ge=0.0)
    structural_compatibility: float = Field(default=0.25, ge=0.0)
    procedural_role: float = Field(default=0.20, ge=0.0)
    standards_domain: float = Field(default=0.30, ge=0.0)
    semantic_intent: float = Field(default=0.20, ge=0.0)
    weights_version: str = STAGE_C_VERSION
    tuned: bool = Field(
        default=False,
        description="False while the weights are declared rather than fitted on development.",
    )

    def for_signal(self, name: SignalName) -> float:
        return float(getattr(self, name.value))


class CandidateSignalSet(Contract):
    """Every named signal for one (occurrence, reference item) pair, kept apart.

    `ovg_module` and `standards_domain` are both carried and are **not** interchangeable: the
    module is where the reference model files an item, the standards domain is what the
    proposition is about. One module spans several domains (DL-090).
    """

    reference_item_id: str = Field(min_length=1)
    #: Candidate metadata, distinct fields.
    ovg_module: str | None = None
    standards_domain: str | None = None
    procedural_role: str | None = None
    semantic_intent: str | None = None

    #: The named signals. Each in [0, 1]; none is a probability.
    wording: float = Field(default=0.0, ge=0.0, le=1.0)
    occurrence_context: float = Field(default=0.0, ge=0.0, le=1.0)
    structural_compatibility: float = Field(default=0.0, ge=0.0, le=1.0)
    procedural_role_signal: float = Field(default=0.0, ge=0.0, le=1.0)
    standards_domain_signal: float = Field(default=0.0, ge=0.0, le=1.0)
    semantic_intent_signal: float = Field(default=0.0, ge=0.0, le=1.0)

    matched_terms: tuple[str, ...] = ()
    wording_raw_bm25: float = 0.0

    def signal(self, name: SignalName) -> float:
        attribute = {
            SignalName.WORDING: "wording",
            SignalName.OCCURRENCE_CONTEXT: "occurrence_context",
            SignalName.STRUCTURAL_COMPATIBILITY: "structural_compatibility",
            SignalName.PROCEDURAL_ROLE: "procedural_role_signal",
            SignalName.STANDARDS_DOMAIN: "standards_domain_signal",
            SignalName.SEMANTIC_INTENT: "semantic_intent_signal",
        }[name]
        return float(getattr(self, attribute))

    def combined_score(self, weights: RetrievalWeights) -> float:
        """The ranking score, reproducible from the retained signals alone."""
        return sum(weights.for_signal(name) * self.signal(name) for name in SignalName)


class RankedCandidate(Contract):
    """One candidate in its place, with the evidence that put it there."""

    rank: int = Field(ge=1)
    score: float = Field(ge=0.0)
    signals: CandidateSignalSet
    #: Never a probability and never a relation. Stage C proposes; Stage D decides.
    intended_use: str = "retrieval_only"

    @model_validator(mode="after")
    def _the_score_is_reproducible(self) -> RankedCandidate:
        if self.intended_use != "retrieval_only":
            raise ValueError(
                "a ranked candidate is retrieval evidence. A retrieval score is not a semantic "
                "relation and must not be recorded as one."
            )
        return self


class RetrievalArm(Contract):
    """One pre-specified condition: a representation, and where classification comes from."""

    name: str = Field(min_length=1)
    context_scope: ContextScope
    structure_scope: StructureScope
    classification: ClassificationCondition = ClassificationCondition.NONE
    description: str = ""

    @property
    def classification_enabled(self) -> bool:
        return self.classification is not ClassificationCondition.NONE


class RetrievalResult(Contract):
    """What one arm returned for one occurrence."""

    occurrence_id: str
    case_number: int | None = None
    lineage_id: str | None = None
    arm: str
    candidates: tuple[RankedCandidate, ...] = ()
    #: The human-selected item, where the occurrence has one. Held for scoring only; it is
    #: never an input to ranking.
    target_reference_item_id: str | None = None
    target_rank: int | None = Field(
        default=None, description="1-based rank of the target, or None if outside the depth kept."
    )
    stage_c_version: str = STAGE_C_VERSION
    terminology_version: str = TERMINOLOGY_VERSION

    @property
    def found_at(self) -> int | None:
        return self.target_rank

    def hit_at(self, k: int) -> bool:
        return self.target_rank is not None and self.target_rank <= k

    @property
    def reciprocal_rank(self) -> float:
        return 0.0 if self.target_rank is None else 1.0 / self.target_rank


# ======================================================================================
# The pre-specified arms
# ======================================================================================

#: R1-R3, the Chapter 3 representation contrasts. Classification is disabled throughout, so the
#: only thing varying is how much of the occurrence the retriever may read.
REPRESENTATION_ARMS: tuple[RetrievalArm, ...] = (
    RetrievalArm(
        name="R1",
        context_scope=ContextScope.LABEL_ONLY,
        structure_scope=StructureScope.NO_STRUCTURE,
        description="wording only",
    ),
    RetrievalArm(
        name="R2",
        context_scope=ContextScope.LABEL_PLUS_FORM_AND_SECTION,
        structure_scope=StructureScope.NO_STRUCTURE,
        description="wording + identifier + form/section",
    ),
    RetrievalArm(
        name="R3",
        context_scope=ContextScope.FULL_LOCAL_CONTEXT,
        structure_scope=StructureScope.FULL_STRUCTURED_OCCURRENCE,
        description="full Chapter 3 representation",
    ),
)

#: C0/CH/CA, all on the R3 representation, so the only thing varying is the classification.
CLASSIFICATION_ARMS: tuple[RetrievalArm, ...] = (
    RetrievalArm(
        name="C0",
        context_scope=ContextScope.FULL_LOCAL_CONTEXT,
        structure_scope=StructureScope.FULL_STRUCTURED_OCCURRENCE,
        classification=ClassificationCondition.NONE,
        description="R3 representation, no classification signal",
    ),
    RetrievalArm(
        name="CH",
        context_scope=ContextScope.FULL_LOCAL_CONTEXT,
        structure_scope=StructureScope.FULL_STRUCTURED_OCCURRENCE,
        classification=ClassificationCondition.HUMAN,
        description="R3 representation + human classification",
    ),
    RetrievalArm(
        name="CA",
        context_scope=ContextScope.FULL_LOCAL_CONTEXT,
        structure_scope=StructureScope.FULL_STRUCTURED_OCCURRENCE,
        classification=ClassificationCondition.AUTOMATED,
        description="R3 representation + deterministic context-first classification",
    ),
)


# ======================================================================================
# The scoped query
# ======================================================================================


def query_text(
    context: OccurrenceContext, scope: ContextScope, structure: StructureScope
) -> tuple[str, ...]:
    """The text this arm is allowed to search with, as named parts.

    Returned as parts rather than one blob so an arm's visible evidence is inspectable, and so a
    reader can see that `LABEL_ONLY × NO_STRUCTURE` really is wording alone.
    """
    parts: list[str] = [context.cleaned_field_label or context.field_label or ""]

    if context_at_least(scope, ContextScope.LABEL_PLUS_FIELD_NAME):
        parts.append(context.field_name.replace("_", " "))
    if context_at_least(scope, ContextScope.LABEL_PLUS_FORM):
        parts.append(context.form_name)
    if context_at_least(scope, ContextScope.LABEL_PLUS_FORM_AND_SECTION):
        parts.extend(context.section_path)
        if context.nearest_preceding_heading:
            parts.append(context.nearest_preceding_heading)
    if context_at_least(scope, ContextScope.FULL_LOCAL_CONTEXT):
        parts.extend(context.preceding_descriptive_text)
        if context.field_note:
            parts.append(context.field_note)
        for parent in context.parent_fields:
            if parent.label:
                parts.append(parent.label)

    if structure_at_least(structure, StructureScope.INTRINSIC_STRUCTURE):
        parts.extend(part for part in (context.datatype, context.unit) if part)
        parts.extend(label for _, label in context.choices if label)
    if structure_at_least(structure, StructureScope.FULL_STRUCTURED_OCCURRENCE):
        parts.extend(f"{name} {value}" for name, value in context.validation_limits)
        if context.calculation_expression:
            parts.append(context.calculation_expression)

    return tuple(part.strip() for part in parts if part and part.strip())


def _context_tokens(
    context: OccurrenceContext, scope: ContextScope, structure: StructureScope
) -> list[str]:
    """Tokens that describe the occurrence's *surroundings* rather than its own wording.

    Kept apart from the wording query so `occurrence_context` is a separate named signal and not
    a silent part of the lexical score.
    """
    parts = query_text(context, scope, structure)
    wording = query_text(context, ContextScope.LABEL_ONLY, StructureScope.NO_STRUCTURE)
    surrounding = [part for part in parts if part not in wording]
    return _tokenise(" ".join(surrounding))


_TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


def _tokenise(text: str | None) -> list[str]:
    """Lowercase alphanumeric tokens, matching production's tokeniser exactly."""
    return _TOKEN_PATTERN.findall(text.casefold()) if text else []


# ======================================================================================
# The signals
# ======================================================================================


def _bm25(
    query: list[str], documents: tuple[ReferenceDocument, ...]
) -> dict[str, tuple[float, float, tuple[str, ...]]]:
    """Field-weighted BM25 of one query against every governed item.

    Returns (normalised, raw, matched terms) per item. Normalised against the best score for
    *this* query so the signal is comparable across occurrences; the raw score is retained
    because a normalised 1.0 on a hopeless query would otherwise look like a strong match.
    """
    from ovg_crf_mapper.retrieval.documents import DOCUMENT_FIELDS

    if not query:
        return {document.standard_id: (0.0, 0.0, ()) for document in documents}

    lengths = [len(document.all_tokens) for document in documents]
    average = sum(lengths) / len(lengths) if lengths else 1.0
    total = len(documents)
    frequency: Counter[str] = Counter()
    for document in documents:
        frequency.update(set(document.all_tokens))

    raw: dict[str, float] = {}
    matched: dict[str, tuple[str, ...]] = {}
    for document in documents:
        score = 0.0
        hits: list[str] = []
        length = len(document.all_tokens) or 1
        for term in set(query):
            with_term = frequency.get(term, 0)
            if with_term == 0:
                continue
            idf = math.log(1 + (total - with_term + 0.5) / (with_term + 0.5))
            weighted = sum(
                document.field_tokens.get(name, []).count(term) * weight
                for name, weight in DOCUMENT_FIELDS.items()
            )
            if weighted <= 0:
                continue
            hits.append(term)
            denominator = weighted + BM25_K1 * (1 - BM25_B + BM25_B * length / (average or 1))
            score += idf * (weighted * (BM25_K1 + 1)) / denominator
        raw[document.standard_id] = score
        matched[document.standard_id] = tuple(sorted(hits))

    best = max(raw.values(), default=0.0)
    return {
        standard_id: ((score / best) if best > 0 else 0.0, score, matched[standard_id])
        for standard_id, score in raw.items()
    }


def _structural_compatibility(
    context: OccurrenceContext, document: ReferenceDocument, structure: StructureScope
) -> float:
    """Datatype, unit and value-set agreement, where the arm may see them at all.

    Zero under NO_STRUCTURE: not because the item has no datatype, but because the arm is not
    permitted to read the occurrence's. An arm that scored this anyway would not be the arm it
    claims to be.
    """
    if not structure_at_least(structure, StructureScope.INTRINSIC_STRUCTURE):
        return 0.0

    checks: list[float] = []
    item = document.item
    if context.datatype and item.datatype:
        checks.append(1.0 if context.datatype.casefold() == item.datatype.casefold() else 0.0)
    if context.unit and item.unit:
        checks.append(1.0 if context.unit.casefold() == item.unit.casefold() else 0.0)
    if context.choices and item.value_set:
        # A coded source against an item with a governed value set is compatible in kind. The
        # exact value-set membership is Stage D's D4, not a retrieval signal.
        checks.append(1.0)
    return sum(checks) / len(checks) if checks else 0.0


def _axis_agreement(occurrence_label: str | None, item_label: str | None) -> float:
    """1.0 where both sides name the same governed value, 0.0 otherwise.

    A null on either side scores **zero, not a penalty**: a missing role means the role signal is
    unavailable for that occurrence, which is exactly what the human gold's `vocabulary_gap` and
    `insufficient_evidence` record. Nothing is imputed to fill the hole.
    """
    if not occurrence_label or not item_label:
        return 0.0
    return 1.0 if occurrence_label.casefold() == item_label.casefold() else 0.0


def _classification_labels(
    arm: RetrievalArm,
    human: dict[str, str | None] | None,
    automated: OccurrenceClassification | None,
) -> dict[str, str | None]:
    """The label per axis this arm may use, or None where the signal is unavailable."""
    if arm.classification is ClassificationCondition.HUMAN:
        return dict(human or {})
    if arm.classification is ClassificationCondition.AUTOMATED and automated is not None:
        return {axis.value: getattr(automated, axis.value).label for axis in ClassificationAxis}
    return {axis.value: None for axis in ClassificationAxis}


def retrieve(
    context: OccurrenceContext,
    *,
    model: LoadedReferenceModel,
    arm: RetrievalArm,
    documents: tuple[ReferenceDocument, ...] | None = None,
    weights: RetrievalWeights | None = None,
    human_classification: dict[str, str | None] | None = None,
    automated_classification: OccurrenceClassification | None = None,
    target_reference_item_id: str | None = None,
    case_number: int | None = None,
    lineage_id: str | None = None,
    depth: int = CANDIDATE_DEPTH,
) -> RetrievalResult:
    """Rank the governed reference items for one occurrence under one arm.

    `target_reference_item_id` is carried for scoring and is **never** read while ranking.
    """
    active_weights = weights or RetrievalWeights()
    corpus = documents if documents is not None else build_documents(model)

    wording_query = _tokenise(
        " ".join(query_text(context, ContextScope.LABEL_ONLY, StructureScope.NO_STRUCTURE))
    )
    lexical = _bm25(wording_query, corpus)
    surroundings = _context_tokens(context, arm.context_scope, arm.structure_scope)
    contextual = _bm25(surroundings, corpus) if surroundings else {}

    labels = _classification_labels(arm, human_classification, automated_classification)

    signal_sets: list[CandidateSignalSet] = []
    for document in corpus:
        facets = facets_for_item(document.item)
        normalised, raw, matched = lexical[document.standard_id]
        context_score = contextual.get(document.standard_id, (0.0, 0.0, ()))[0]
        signal_sets.append(
            CandidateSignalSet(
                reference_item_id=document.standard_id,
                ovg_module=facets.ovg_module,
                standards_domain=facets.standards_domain,
                procedural_role=facets.procedural_role,
                semantic_intent=facets.semantic_intent,
                wording=normalised,
                wording_raw_bm25=raw,
                matched_terms=matched,
                occurrence_context=context_score,
                structural_compatibility=_structural_compatibility(
                    context, document, arm.structure_scope
                ),
                procedural_role_signal=_axis_agreement(
                    labels.get("procedural_role"), facets.procedural_role
                ),
                standards_domain_signal=_axis_agreement(
                    labels.get("standards_domain"), facets.standards_domain
                ),
                semantic_intent_signal=_axis_agreement(
                    labels.get("semantic_intent"), facets.semantic_intent
                ),
            )
        )

    scored = sorted(
        ((signals.combined_score(active_weights), signals) for signals in signal_sets),
        # Ties broken by standard id so a run is reproducible rather than dict-order dependent.
        key=lambda pair: (-pair[0], pair[1].reference_item_id),
    )

    target_rank: int | None = None
    if target_reference_item_id is not None:
        for position, (score, signals) in enumerate(scored, start=1):
            if signals.reference_item_id == target_reference_item_id and score > 0:
                target_rank = position
                break

    candidates = tuple(
        RankedCandidate(rank=position, score=score, signals=signals)
        for position, (score, signals) in enumerate(scored[:depth], start=1)
        if score > 0
    )

    return RetrievalResult(
        occurrence_id=context.occurrence_id,
        case_number=case_number,
        lineage_id=lineage_id,
        arm=arm.name,
        candidates=candidates,
        target_reference_item_id=target_reference_item_id,
        target_rank=target_rank,
    )
