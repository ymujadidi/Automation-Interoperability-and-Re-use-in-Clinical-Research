"""Role, domain and intent classification."""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.evidence import build_evidence_index
from ovg_crf_mapper.classification.model_interface import (
    ClassifierCapability,
    ModelPrediction,
    UnavailableClassifier,
    encode_occurrence,
)
from ovg_crf_mapper.classification.rule_engine import score_axis
from ovg_crf_mapper.classification.service import classify_form, classify_occurrence
from ovg_crf_mapper.config.settings import ClassificationPolicy
from ovg_crf_mapper.contracts.enums import (
    ClassificationAxis,
    ClassificationSource,
    ClassificationStatus,
    SourcePlatform,
    VocabularyAxis,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bind(model):
    """Classification results carry workbook vocabulary, so a model must be bound."""
    with use_reference_model(model):
        yield


@pytest.fixture(scope="module")
def pipeline(model):
    with use_reference_model(model):
        imported = import_source_package(
            SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
            model=model,
        )
        eligibility = assess_eligibility(imported, normalise_import(imported))
        return imported, eligibility


@pytest.fixture(scope="module")
def run(model, pipeline):
    imported, eligibility = pipeline
    with use_reference_model(model):
        return classify_form(imported.occurrences, eligibility, model=model)


class StubClassifier:
    """An explicit test double for a learned classifier.

    Not a model. It returns a fixed answer so the escalation and fusion paths can be
    exercised without pretending a checkpoint exists.
    """

    def __init__(self, value: str, score: float = 0.9, axes: set[ClassificationAxis] | None = None):
        self.value = value
        self.score = score
        self.axes = axes or set(ClassificationAxis)

    def capability(self, axis: ClassificationAxis) -> ClassifierCapability:
        available = axis in self.axes
        return ClassifierCapability(
            axis=axis,
            available=available,
            reason="stub double" if available else "stub does not serve this axis",
            model_name="stub",
            model_version="stub-1",
        )

    def predict(self, occurrence, axis, permitted_values) -> ModelPrediction:
        value = self.value if self.value in permitted_values else None
        return ModelPrediction(axis=axis, value=value, score=self.score, model_version="stub-1")


class TestEvidenceIsDerivedFromTheWorkbook:
    def test_every_axis_value_comes_from_the_reference_model(self, model) -> None:
        index = build_evidence_index(model)
        for axis, vocabulary in (
            (ClassificationAxis.ROLE, model.roles),
            (ClassificationAxis.DOMAIN, model.domains),
            (ClassificationAxis.INTENT, model.intents),
        ):
            assert index.values_for(axis) <= vocabulary

    def test_evidence_records_the_workbook_it_came_from(self, model) -> None:
        index = build_evidence_index(model)
        assert index.reference_model_checksum == model.binding.workbook_checksum

    def test_patterns_can_be_excluded_for_leakage_control(self, model) -> None:
        with_patterns = build_evidence_index(model, include_match_patterns=True)
        without = build_evidence_index(model, include_match_patterns=False)
        assert with_patterns.patterns_included is True
        assert without.patterns_included is False
        assert any(e.patterns for e in with_patterns.for_axis(ClassificationAxis.DOMAIN))
        assert not any(e.patterns for e in without.for_axis(ClassificationAxis.DOMAIN))


class TestRuleEngine:
    def test_scores_are_traceable(self, model, pipeline) -> None:
        imported, _ = pipeline
        index = build_evidence_index(model)
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        score = score_axis(occurrence, ClassificationAxis.DOMAIN, index)
        assert score.traces
        assert score.traces[0].matched_tokens or score.traces[0].matched_patterns
        assert score.traces[0].matched_fields

    def test_a_value_with_no_evidence_scores_nothing(self, model, pipeline) -> None:
        imported, _ = pipeline
        index = build_evidence_index(model)
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_hd")
        score = score_axis(occurrence, ClassificationAxis.ROLE, index)
        assert all(trace.raw_score > 0 for trace in score.traces)

    def test_confidence_and_margin_are_separate(self, model, pipeline) -> None:
        imported, _ = pipeline
        index = build_evidence_index(model)
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        score = score_axis(occurrence, ClassificationAxis.DOMAIN, index)
        assert 0.0 <= score.confidence <= 1.0
        assert 0.0 <= score.margin <= 1.0

    def test_patterns_can_be_disabled_per_call(self, model, pipeline) -> None:
        imported, _ = pipeline
        index = build_evidence_index(model)
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        assert (
            score_axis(
                occurrence, ClassificationAxis.DOMAIN, index, use_patterns=False
            ).patterns_used
            is False
        )


class TestAxesAreIndependent:
    def test_no_joint_label_exists(self, run) -> None:
        result = run.results[0]
        assert result.role.axis is ClassificationAxis.ROLE
        assert result.domain.axis is ClassificationAxis.DOMAIN
        assert result.intent.axis is ClassificationAxis.INTENT

    def test_axes_can_disagree_in_status(self, run) -> None:
        """Each axis carries its own threshold decision."""
        statuses = {(r.role.status, r.domain.status, r.intent.status) for r in run.results}
        assert any(len(set(triple)) > 1 for triple in statuses)

    def test_every_assigned_label_is_a_workbook_value(self, run, model) -> None:
        for result in run.results:
            for axis_result, vocabulary in (
                (result.role, model.roles),
                (result.domain, model.domains),
                (result.intent, model.intents),
            ):
                if axis_result.label is not None:
                    assert axis_result.label in vocabulary


class TestConfidenceGate:
    def test_a_clear_rule_result_is_accepted_without_escalation(self, model, pipeline) -> None:
        imported, _ = pipeline
        index = build_evidence_index(model)
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        result = classify_occurrence(occurrence, model=model, index=index)
        assigned = [r for r in (result.role, result.domain, result.intent) if r.label]
        assert any(r.source is ClassificationSource.RULE for r in assigned)

    def test_a_weak_result_is_needs_review_not_forced(self, run) -> None:
        """Checked on `domain`. `role` no longer reaches the gate at all on this form:
        structural context resolves it outright (DL-051), which is a different mechanism."""
        unresolved = [
            r for r in run.results if r.domain.status is ClassificationStatus.NEEDS_REVIEW
        ]
        assert unresolved
        assert all(r.domain.label is None for r in unresolved)
        assert all(r.domain.routing_reason for r in unresolved)

    def test_structural_context_resolves_role_without_the_gate(self, run) -> None:
        """The other half of the same fact: DL-051 means role is answered by the form."""
        assert all(r.role.label is not None for r in run.results)
        assert all("structural use context" in (r.role.routing_reason or "") for r in run.results)

    def test_thresholds_are_recorded_on_the_run(self, run) -> None:
        assert run.rule_accept_threshold == 0.55
        assert run.fused_accept_threshold == 0.55  # defaults to the rule threshold
        assert run.rule_weight == 0.70
        assert run.model_weight == 0.30

    def test_a_stricter_threshold_assigns_fewer_labels(self, model, pipeline) -> None:
        imported, eligibility = pipeline
        strict = classify_form(
            imported.occurrences,
            eligibility,
            model=model,
            policy=ClassificationPolicy(rule_accept_threshold=0.95),
        )
        lenient = classify_form(imported.occurrences, eligibility, model=model)
        # Measured on `domain`: `role` is settled by structural context before the
        # threshold is consulted, so no threshold moves it.
        assert sum(1 for r in strict.results if r.domain.label) < sum(
            1 for r in lenient.results if r.domain.label
        )


class TestLearnedClassifierIsOptional:
    def test_the_default_provider_reports_unavailable(self, run) -> None:
        assert run.learned_inference_available is False
        assert all(c.unavailable for c in run.capabilities)
        assert all(c.reason for c in run.capabilities)

    def test_rule_only_classification_still_produces_results(self, run) -> None:
        assert len(run.results) == 154

    def test_no_weights_are_downloaded(self) -> None:
        """UnavailableClassifier predicts nothing and reaches no network."""
        provider = UnavailableClassifier()
        prediction = provider.predict(None, ClassificationAxis.ROLE, frozenset())  # type: ignore[arg-type]
        assert prediction.value is None

    def test_escalation_reaches_a_provider(self, model, pipeline) -> None:
        imported, eligibility = pipeline
        run = classify_form(
            imported.occurrences,
            eligibility,
            model=model,
            classifier=StubClassifier("VS"),
            policy=ClassificationPolicy(rule_accept_threshold=0.99, fused_accept_threshold=0.2),
        )
        fused = [r for r in run.results if r.domain.source is ClassificationSource.FUSED]
        assert fused
        assert all(r.domain.fused_score is not None for r in fused)

    def test_a_value_outside_the_vocabulary_is_discarded(self, model, pipeline) -> None:
        """The model cannot invent a category."""
        imported, eligibility = pipeline
        run = classify_form(
            imported.occurrences,
            eligibility,
            model=model,
            classifier=StubClassifier("not_a_real_domain"),
            policy=ClassificationPolicy(rule_accept_threshold=0.99, fused_accept_threshold=0.2),
        )
        permitted = model.permitted_values(VocabularyAxis.DOMAIN)
        assert all(r.domain.label is None or r.domain.label in permitted for r in run.results)
        discarded = [r for r in run.results if "discarded" in (r.domain.routing_reason or "")]
        assert discarded

    def test_an_axis_the_provider_cannot_serve_falls_back(self, model, pipeline) -> None:
        imported, eligibility = pipeline
        run = classify_form(
            imported.occurrences,
            eligibility,
            model=model,
            classifier=StubClassifier("screening", axes={ClassificationAxis.ROLE}),
            policy=ClassificationPolicy(rule_accept_threshold=0.99, fused_accept_threshold=0.2),
        )
        domain_reasons = {r.domain.routing_reason for r in run.results}
        assert any("does not serve this axis" in (reason or "") for reason in domain_reasons)


class TestStructuredInput:
    def test_the_encoding_uses_the_specified_markers(self, pipeline) -> None:
        imported, _ = pipeline
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        encoded = encode_occurrence(occurrence)
        assert "[QUESTION]" in encoded
        assert "[FIELD_ID]" in encoded

    def test_absent_fields_are_omitted_not_blank(self, pipeline) -> None:
        imported, _ = pipeline
        occurrence = next(o for o in imported.occurrences if o.source_component_id == "sc_dob")
        encoded = encode_occurrence(occurrence)
        assert "[UNIT] " not in encoded or occurrence.source_unit_original


class TestOnlyEligibleComponentsAreClassified:
    def test_ineligible_components_are_not_classified(self, run, pipeline) -> None:
        _, eligibility = pipeline
        classified = {r.occurrence_id for r in run.results}
        not_applicable = {a.occurrence_id for a in eligibility.not_applicable}
        assert not (classified & not_applicable)


class TestProvenanceAndDeterminism:
    def test_every_axis_records_its_routing_reason(self, run) -> None:
        for result in run.results:
            assert result.role.routing_reason
            assert result.domain.routing_reason
            assert result.intent.routing_reason

    def test_the_rule_version_is_recorded(self, run) -> None:
        assert all(r.role.rule_version for r in run.results)

    def test_classification_is_deterministic(self, model, pipeline) -> None:
        imported, eligibility = pipeline
        first = classify_form(imported.occurrences, eligibility, model=model)
        second = classify_form(imported.occurrences, eligibility, model=model)
        assert first.canonical_digest() == second.canonical_digest()

    def test_pattern_use_is_recorded_on_the_run(self, model, pipeline) -> None:
        imported, eligibility = pipeline
        without = classify_form(
            imported.occurrences, eligibility, model=model, include_match_patterns=False
        )
        assert without.patterns_used is False


class TestNoCorrespondenceIsAsserted:
    def test_no_result_names_a_reference_item_or_relation(self, run) -> None:
        dumped = str(run.model_dump(exclude={"results"}))
        assert "conformsTo" not in dumped
        assert "OVG-" not in str([r.model_dump() for r in run.results[:5]])
