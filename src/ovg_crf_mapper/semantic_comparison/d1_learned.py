"""Layer 2: the pairwise learned concept comparator, and the interface it must satisfy.

No trained checkpoint exists. This module therefore ships the interface, the feature contract
and a provider that **fails closed** — it never substitutes an arbitrary model, and it never
degrades quietly into `unknown` while looking like it ran.

Two failure modes are distinguished on purpose:

* **No checkpoint configured.** The layer is skipped and the run records that it was skipped.
  That is the normal state today and is not an error.
* **A checkpoint configured but unusable.** :class:`PairClassifierUnavailableError` is raised.
  An operator who asked for a learned comparator and silently got abstentions instead would
  read the resulting `unknown` rate as a property of their data rather than of their
  deployment.

**What a provider is allowed to see.** :class:`PairFeatures` is built from
:class:`~ovg_crf_mapper.semantic_comparison.d1_evidence.ConceptEvidence` and nothing else, so
a provider cannot condition on a value set, a unit, a temporal frame, an applicability
sentence or a classification axis. This is the mechanism behind the stage requirement that a
D4, D5, D6 or D7 difference must not automatically produce a D1 difference: the model is not
shown those differences, so it cannot learn to relay them.

**What a provider may return.** A workbook D1 state or an abstention, with evidence. Not a
relation — there is no field for one, here or in
:class:`~ovg_crf_mapper.semantic_comparison.d1_interface.ConceptAssessment`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract, EvidencePointer
from ovg_crf_mapper.provenance.hashing import hash_mapping
from ovg_crf_mapper.semantic_comparison.d1_evidence import ConceptEvidence

__all__ = [
    "D1_FEATURES_VERSION",
    "D1_LEARNED_INTERFACE_VERSION",
    "PairClassification",
    "PairClassifierCapability",
    "PairClassifierUnavailableError",
    "PairConceptClassifier",
    "PairFeatures",
    "UnavailablePairClassifier",
    "build_pair_features",
    "load_pair_classifier",
]

D1_LEARNED_INTERFACE_VERSION = "d1-pair-classifier-interface-1.0.0"

#: Bumped when the feature contract changes. Part of a cached decision's key, because a
#: decision made on different inputs is a different decision.
D1_FEATURES_VERSION = "d1-pair-features-1.0.0"


class PairClassifierUnavailableError(RuntimeError):
    """A learned comparator was configured and cannot be used.

    Raised rather than swallowed. The alternative — abstaining — would report a deployment
    problem as a property of the data.
    """


class PairFeatures(Contract):
    """Everything a learned comparator is shown for one pair.

    Concept-bearing text on both sides, and nothing else. Every field is derived from the D1
    evidence view, which is itself an allowlist, so the exclusion of other dimensions'
    evidence is enforced twice.
    """

    features_version: str = D1_FEATURES_VERSION
    #: Displayed question text. The primary concept statement on the source side.
    source_question: str | None = None
    #: Included only where the adapter judged it concept-bearing rather than formatting.
    source_instruction: str | None = None
    source_description: str | None = None
    #: Normalised concept terms, longest first.
    source_terms: tuple[str, ...] = ()

    reference_standard_id: str = Field(min_length=1)
    reference_preferred_label: str = Field(min_length=1)
    reference_canonical_name: str = Field(min_length=1)
    reference_definition: str = Field(min_length=1)
    #: The workbook's own concept parameters: what kind of proposition the item records and
    #: which external standard it aligns to. Not a value domain and not a usage axis.
    reference_item_kind: str = Field(min_length=1)
    reference_external_alignment: str | None = None

    def digest(self) -> str:
        """Stable digest of the model's inputs. One component of the decision cache key."""
        return hash_mapping(self.model_dump(mode="json"))


class PairClassifierCapability(Contract):
    """Whether a learned comparator can serve D1, and on what."""

    available: bool = False
    reason: str = Field(min_length=1)
    provider: str | None = None
    #: Identifies the trained artefact. Part of the cache key: a new checkpoint invalidates
    #: every decision the previous one made.
    checkpoint_id: str | None = None
    model_id: str | None = None
    local_only: bool = True
    #: The states this checkpoint was trained to emit. Validated against the workbook by the
    #: caller regardless — a checkpoint does not own the vocabulary (DL-011).
    trained_states: tuple[str, ...] = ()


class PairClassification(Contract):
    """One learned comparator's proposal for one pair."""

    interface_version: str = D1_LEARNED_INTERFACE_VERSION
    state: str | None = None
    #: A routing signal, never a probability of correctness. No calibration has been
    #: demonstrated for this comparator on this task (design rule 11, DL-027).
    routing_score: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence: tuple[EvidencePointer, ...] = ()
    missing_information: tuple[str, ...] = ()
    concise_reason: str | None = None
    checkpoint_id: str | None = None
    model_id: str | None = None

    @model_validator(mode="after")
    def _a_state_needs_evidence(self) -> PairClassification:
        if self.state is not None and not self.evidence:
            raise ValueError(
                "a learned D1 proposal that names a state must cite the text it rested on; a "
                "concept judgement with no evidence cannot be audited or reviewed."
            )
        return self

    @model_validator(mode="after")
    def _an_abstention_says_what_is_missing(self) -> PairClassification:
        if self.state is None and not self.missing_information:
            raise ValueError("a learned D1 abstention must record what could not be established.")
        return self


@runtime_checkable
class PairConceptClassifier(Protocol):
    """A trained pairwise comparator over concept text.

    Deliberately narrow. It sees :class:`PairFeatures` and returns a state or an abstention;
    it is not given the pipeline, the reference model or the other dimensions.
    """

    def capability(self) -> PairClassifierCapability:
        """Whether this comparator can run, and why not if it cannot."""
        ...

    def classify(self, features: PairFeatures, permitted: frozenset[str]) -> PairClassification:
        """Propose a D1 state for one pair, or abstain.

        ``permitted`` is the loaded workbook's D1 vocabulary. A value outside it is discarded
        by the caller with the reason recorded; the provider does not own the vocabulary.
        """
        ...


class UnavailablePairClassifier:
    """The learned comparator in force today: none.

    Abstains with a reason and reports itself unavailable, so a reader can tell "this layer
    did not run" from "this layer ran and could not decide".
    """

    def __init__(self, reason: str | None = None) -> None:
        self.reason = reason or (
            "no trained D1 pair-classification checkpoint is configured; the layer is "
            "skipped rather than served by an untrained or arbitrary model"
        )

    def capability(self) -> PairClassifierCapability:
        return PairClassifierCapability(available=False, reason=self.reason)

    def classify(self, features: PairFeatures, permitted: frozenset[str]) -> PairClassification:
        return PairClassification(state=None, missing_information=(self.reason,))


def build_pair_features(evidence: ConceptEvidence) -> PairFeatures:
    """The permitted input for one pair.

    Written as an explicit field-by-field construction for the same reason
    :func:`~ovg_crf_mapper.semantic_comparison.d1_evidence.build_concept_evidence` is:
    widening what a model may condition on should require an edit here, in the open.
    """
    return PairFeatures(
        source_question=evidence.source.question_text,
        source_instruction=evidence.source.instruction,
        source_description=evidence.source.description,
        source_terms=evidence.source.terms,
        reference_standard_id=evidence.standard_id,
        reference_preferred_label=evidence.preferred_label,
        reference_canonical_name=evidence.canonical_name,
        reference_definition=evidence.definition,
        reference_item_kind=evidence.item_kind,
        reference_external_alignment=evidence.external_alignment,
    )


def load_pair_classifier(checkpoint: Path | None) -> PairConceptClassifier:
    """Load a learned comparator, or fail closed.

    ``None`` means no learned layer was asked for, and the unavailable provider is returned.
    A path that was asked for and cannot be used raises: there is no third behaviour in which
    the run continues while quietly not doing what it was configured to do.
    """
    if checkpoint is None:
        return UnavailablePairClassifier()
    if not checkpoint.exists():
        raise PairClassifierUnavailableError(
            f"the configured D1 pair-classification checkpoint {str(checkpoint)!r} does not "
            "exist. No substitute model will be used; configure a valid checkpoint or remove "
            "the setting to run without the learned layer."
        )
    raise PairClassifierUnavailableError(
        f"a D1 pair-classification checkpoint was configured ({str(checkpoint)!r}) but no "
        "loader is implemented: no checkpoint has been trained or accepted for this task. "
        "Remove the setting to run with the deterministic layer alone."
    )
