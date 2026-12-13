"""Stage C: retrieval, routing and classification, each answering its own question (DL-096).

The tests that matter here are the ones that would catch Stage C quietly becoming something it
must not be: a relation asserter, an opaque scorer, or an arm that can see evidence its scope
forbids.
"""

from __future__ import annotations

import json
import pytest

from ovg_crf_mapper.contracts.enums import SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext
from ovg_crf_mapper.experiments.context_first_v1.retrieval import (
    CLASSIFICATION_ARMS,
    REPRESENTATION_ARMS,
    CandidateSignalSet,
    ClassificationCondition,
    RankedCandidate,
    RetrievalResult,
    RetrievalWeights,
    SignalName,
    query_text,
    retrieve,
)
from ovg_crf_mapper.experiments.context_first_v1.scopes import ContextScope, StructureScope
from ovg_crf_mapper.experiments.context_first_v1.stage_c import (
    ROUTING_CLASSES,
    paired_difference,
    score_axis_classification,
    score_coverage,
    score_retrieval,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.documents import build_documents
from tests.support.workbook import WORKBOOK_PATH


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def documents(model):
    return build_documents(model)


@pytest.fixture(autouse=True)
def _bound(model):
    with use_reference_model(model):
        yield


def context(**overrides) -> OccurrenceContext:
    base = {
        "occurrence_id": "OCC-1",
        "platform": SourcePlatform.REDCAP,
        "field_name": "sc_temperature",
        "field_label": "Temperature",
        "cleaned_field_label": "Temperature",
        "form_name": "screening",
        "section_path": ("Screening", "Vital signs"),
        "nearest_preceding_heading": "Vital signs",
        "datatype": "decimal",
        "unit": "degC",
        "typing_decision": TypingDecision.LINKABLE,
    }
    return OccurrenceContext(**{**base, **overrides})


# ======================================================================================
# A rank is not a relation
# ======================================================================================


class TestARankIsNotARelation:
    def test_a_candidate_is_retrieval_evidence_only(self, model, documents) -> None:
        result = retrieve(context(), model=model, arm=REPRESENTATION_ARMS[2], documents=documents)
        assert result.candidates
        for candidate in result.candidates:
            assert candidate.intended_use == "retrieval_only"

    def test_the_contract_refuses_a_candidate_recast_as_a_relation(self) -> None:
        with pytest.raises(ValueError, match="not a semantic relation"):
            RankedCandidate(
                rank=1,
                score=1.0,
                signals=CandidateSignalSet(reference_item_id="OVG-VSP-007"),
                intended_use="conformsTo",
            )

    def test_no_stage_d_relation_is_produced_anywhere(self, model, documents) -> None:
        """Stage C proposes; Stage D decides. A relation here would collapse the two."""
        result = retrieve(context(), model=model, arm=REPRESENTATION_ARMS[2], documents=documents)
        payload = json.loads(result.model_dump_json())
        rendered = json.dumps(payload).casefold()
        for relation in ("conformsto", "doesnotmatch", "closematch", '"refines"'):
            assert relation not in rendered


# ======================================================================================
# Every signal stays named and separate
# ======================================================================================


class TestSignalsStayNamed:
    def test_a_candidate_retains_every_named_signal(self, model, documents) -> None:
        result = retrieve(context(), model=model, arm=REPRESENTATION_ARMS[2], documents=documents)
        signals = result.candidates[0].signals
        for name in SignalName:
            assert isinstance(signals.signal(name), float)

    def test_the_combined_score_is_reproducible_from_the_retained_signals(
        self, model, documents
    ) -> None:
        """If it were not, the ablations would be unreadable."""
        weights = RetrievalWeights()
        result = retrieve(context(), model=model, arm=REPRESENTATION_ARMS[2], documents=documents)
        for candidate in result.candidates:
            recomputed = sum(
                weights.for_signal(name) * candidate.signals.signal(name) for name in SignalName
            )
            assert recomputed == pytest.approx(candidate.score)

    def test_module_and_standards_domain_are_separate_candidate_fields(
        self, model, documents
    ) -> None:
        result = retrieve(context(), model=model, arm=REPRESENTATION_ARMS[2], documents=documents)
        differing = [
            candidate
            for candidate in result.candidates
            if candidate.signals.ovg_module and candidate.signals.standards_domain
        ]
        assert differing
        assert any(
            candidate.signals.ovg_module != candidate.signals.standards_domain
            for candidate in differing
        )

    def test_the_weights_are_declared_rather_than_fitted(self) -> None:
        assert RetrievalWeights().tuned is False


# ======================================================================================
# An arm cannot read what its scope forbids
# ======================================================================================


class TestScopeIsStructuralNotCosmetic:
    def test_r1_sees_wording_only(self) -> None:
        parts = query_text(context(), ContextScope.LABEL_ONLY, StructureScope.NO_STRUCTURE)
        assert parts == ("Temperature",)

    def test_r2_adds_identifier_form_and_section_but_no_structure(self) -> None:
        parts = query_text(
            context(), ContextScope.LABEL_PLUS_FORM_AND_SECTION, StructureScope.NO_STRUCTURE
        )
        assert "screening" in parts
        assert "Vital signs" in parts
        assert "decimal" not in parts
        assert "degC" not in parts

    def test_r3_adds_the_occurrence_structure(self) -> None:
        parts = query_text(
            context(), ContextScope.FULL_LOCAL_CONTEXT, StructureScope.FULL_STRUCTURED_OCCURRENCE
        )
        assert "decimal" in parts
        assert "degC" in parts

    def test_structural_compatibility_is_zero_where_structure_is_hidden(
        self, model, documents
    ) -> None:
        """Not because the item has no datatype, but because the arm may not read ours."""
        narrow = retrieve(context(), model=model, arm=REPRESENTATION_ARMS[0], documents=documents)
        assert all(
            candidate.signals.structural_compatibility == 0.0 for candidate in narrow.candidates
        )
        wide = retrieve(context(), model=model, arm=REPRESENTATION_ARMS[2], documents=documents)
        assert any(
            candidate.signals.structural_compatibility > 0.0 for candidate in wide.candidates
        )

    def test_the_three_representation_arms_are_the_pre_specified_ones(self) -> None:
        assert [arm.name for arm in REPRESENTATION_ARMS] == ["R1", "R2", "R3"]
        assert REPRESENTATION_ARMS[0].context_scope is ContextScope.LABEL_ONLY
        assert REPRESENTATION_ARMS[0].structure_scope is StructureScope.NO_STRUCTURE
        assert REPRESENTATION_ARMS[1].context_scope is ContextScope.LABEL_PLUS_FORM_AND_SECTION
        assert REPRESENTATION_ARMS[1].structure_scope is StructureScope.NO_STRUCTURE
        assert REPRESENTATION_ARMS[2].context_scope is ContextScope.FULL_LOCAL_CONTEXT
        assert REPRESENTATION_ARMS[2].structure_scope is StructureScope.FULL_STRUCTURED_OCCURRENCE
        assert all(not arm.classification_enabled for arm in REPRESENTATION_ARMS)


# ======================================================================================
# A null classification is an absent signal, never a guess
# ======================================================================================


class TestNullsStayNull:
    def test_a_null_axis_contributes_nothing(self, model, documents) -> None:
        arm = CLASSIFICATION_ARMS[1]
        without = retrieve(
            context(),
            model=model,
            arm=arm,
            documents=documents,
            human_classification={
                "procedural_role": None,
                "standards_domain": None,
                "semantic_intent": None,
            },
        )
        assert all(
            candidate.signals.procedural_role_signal == 0.0 for candidate in without.candidates
        )

    def test_a_null_is_not_a_penalty(self, model, documents) -> None:
        """It scores zero, and zero is what an unavailable signal contributes."""
        arm = CLASSIFICATION_ARMS[1]
        null_run = retrieve(
            context(),
            model=model,
            arm=arm,
            documents=documents,
            human_classification={"procedural_role": None},
        )
        c0 = retrieve(context(), model=model, arm=CLASSIFICATION_ARMS[0], documents=documents)
        assert [c.signals.reference_item_id for c in null_run.candidates] == [
            c.signals.reference_item_id for c in c0.candidates
        ]

    def test_an_assigned_axis_contributes_where_the_item_agrees(self, model, documents) -> None:
        item = next(document.item for document in documents if document.item.domain == "VS")
        run = retrieve(
            context(),
            model=model,
            arm=CLASSIFICATION_ARMS[1],
            documents=documents,
            human_classification={"standards_domain": item.domain},
        )
        agreeing = [
            candidate
            for candidate in run.candidates
            if candidate.signals.standards_domain == item.domain
        ]
        assert agreeing
        assert all(candidate.signals.standards_domain_signal == 1.0 for candidate in agreeing)

    def test_the_classification_arms_share_the_r3_representation(self) -> None:
        assert [arm.name for arm in CLASSIFICATION_ARMS] == ["C0", "CH", "CA"]
        scopes = {(arm.context_scope, arm.structure_scope) for arm in CLASSIFICATION_ARMS}
        assert scopes == {
            (ContextScope.FULL_LOCAL_CONTEXT, StructureScope.FULL_STRUCTURED_OCCURRENCE)
        }
        assert CLASSIFICATION_ARMS[0].classification is ClassificationCondition.NONE
        assert CLASSIFICATION_ARMS[1].classification is ClassificationCondition.HUMAN
        assert CLASSIFICATION_ARMS[2].classification is ClassificationCondition.AUTOMATED


# ======================================================================================
# Scoring
# ======================================================================================


def result_at(rank: int | None, occurrence_id: str = "OCC-1") -> RetrievalResult:
    return RetrievalResult(
        occurrence_id=occurrence_id,
        arm="test",
        target_reference_item_id="OVG-VSP-007",
        target_rank=rank,
    )


class TestScoring:
    def test_recall_and_mrr(self) -> None:
        score = score_retrieval(
            [result_at(1, "a"), result_at(3, "b"), result_at(None, "c"), result_at(9, "d")],
            arm="test",
            population="p",
        )
        assert score.cases == 4
        assert score.recall_at_1 == pytest.approx(0.25)
        assert score.recall_at_5 == pytest.approx(0.5)
        assert score.recall_at_10 == pytest.approx(0.75)
        assert score.mrr == pytest.approx((1 + 1 / 3 + 0 + 1 / 9) / 4)
        assert score.not_retrieved == 1

    def test_paired_difference_is_matched_on_occurrence(self) -> None:
        baseline = [result_at(4, "a"), result_at(2, "b")]
        comparison = [result_at(1, "a"), result_at(2, "b"), result_at(1, "unmatched")]
        difference = paired_difference(baseline, comparison, contrast="X - Y")
        assert difference.cases == 2
        assert difference.improved == 1
        assert difference.unchanged == 1
        assert difference.worsened == 0

    def test_coverage_scores_every_routing_class(self) -> None:
        expected = ["reference_item"] * 3 + ["out_of_scope"] * 2
        predicted = [
            "reference_item",
            "reference_item",
            "out_of_scope",
            "out_of_scope",
            "reference_item",
        ]
        score = score_coverage(expected, predicted, population="p")
        assert score.cases == 5
        assert score.accuracy == pytest.approx(3 / 5)
        assert {name for name, *_ in score.per_class} == set(ROUTING_CLASSES)

    def test_a_human_null_is_not_scored_as_a_wrong_class(self) -> None:
        """The rule that keeps an honest abstention from becoming an error."""
        score = score_axis_classification(
            "procedural_role",
            ["screening", None, "enrolment"],
            ["assigned", "vocabulary_gap", "assigned"],
            ["screening", "screening", None],
        )
        assert score.human_assigned == 2
        assert score.human_null == 1
        assert score.machine_assigned_where_human_assigned == 1
        assert score.correct == 1
        assert score.accuracy_on_assigned == pytest.approx(1.0)
        assert score.coverage_on_assigned == pytest.approx(0.5)
        assert score.machine_assigned_where_human_null == 1
        assert score.human_null_by_basis == (("vocabulary_gap", 1),)
