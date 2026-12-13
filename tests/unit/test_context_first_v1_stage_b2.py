"""Stage B2: the corrected target population, two-factor ablation, and provider controls.

Numbered against the Stage B2 test requirements. Fixtures are constructed data dictionaries
except where a requirement names `instrument.csv` explicitly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.experiments.context_first_v1 import (
    LLM_BENCHMARK_ARMS,
    WORDING_ONLY,
    BioClinicalBertProvider,
    ClassificationAxis,
    ClassificationMethod,
    ClassificationPolicy,
    ContextScope,
    EncoderDeclaration,
    LabelProvenance,
    LlmDeclaration,
    OllamaClassificationProvider,
    StructureScope,
    audit_repository,
    build_contexts,
    classification_targets,
    classify_context,
    classify_contexts,
    describe_population,
    dry_run_llm_benchmark,
    factorial_arms,
)
from ovg_crf_mapper.experiments.context_first_v1.classification import AxisPrediction
from ovg_crf_mapper.experiments.context_first_v1.context import (
    ContextSource,
    NeighbourQuestion,
    OccurrenceContext,
    ParentField,
)
from ovg_crf_mapper.experiments.context_first_v1.providers import TrainingRecord
from ovg_crf_mapper.experiments.context_first_v1.serialisation import (
    serialise_view,
    tags_present,
)
from ovg_crf_mapper.experiments.context_first_v1.views import (
    procedural_role_view,
    semantic_intent_view,
    standards_domain_view,
)
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

FULL = (ContextScope.FULL_LOCAL_CONTEXT, StructureScope.FULL_STRUCTURED_OCCURRENCE)


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bound(model):
    with use_reference_model(model):
        yield


@pytest.fixture(scope="module")
def audit():
    return audit_repository(ROOT)


@pytest.fixture(scope="module")
def instrument(model):
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=INSTRUMENT,
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )
    with use_reference_model(model):
        imported = import_source_package(package, model=model)
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        contexts = build_contexts(imported, normalised, eligibility)
    return contexts


def context(**overrides) -> OccurrenceContext:
    base = {
        "occurrence_id": "OCC-constructed",
        "platform": SourcePlatform.REDCAP,
        "field_name": "q1",
        "field_label": "A question",
        "cleaned_field_label": "A question",
        "form_name": "a_form",
        "typing_decision": TypingDecision.LINKABLE,
    }
    return OccurrenceContext(**{**base, **overrides})


class Recorder:
    """A provider returning a fixed proposal, so fusion can be tested without a model."""

    def __init__(self, method, label, strength=0.9, axes=None):
        self.name = f"recording-{method.value}"
        self.method = method
        self._label = label
        self._strength = strength
        self._axes = axes
        self.seen: list[str] = []

    @property
    def available(self) -> bool:
        return True

    @property
    def unavailable_reason(self) -> str | None:
        return None

    def predict(self, axis, view, permitted):
        self.seen.append(serialise_view(view))
        if self._axes is not None and axis not in self._axes:
            return None
        return AxisPrediction(
            method=self.method, label=self._label, evidence_strength=self._strength
        )


# ======================================================================================
# 1-5  The target population
# ======================================================================================


class TestTheTargetPopulation:
    def test_1_only_linkable_occurrences_are_targets(self, instrument) -> None:
        targets = classification_targets(instrument)
        assert targets
        assert all(c.typing_decision is TypingDecision.LINKABLE for c in targets)

    def test_2_descriptive_rows_remain_context_but_are_not_targets(self, instrument) -> None:
        targets = {c.occurrence_id for c in classification_targets(instrument)}
        descriptive = [c for c in instrument if c.typing_decision is TypingDecision.NOT_APPLICABLE]
        assert descriptive
        assert not any(c.occurrence_id in targets for c in descriptive)
        # ...and they are still reachable as context: some target read one.
        read = {cid for c in instrument for cid in c.provenance.read_component_ids}
        assert read & {c.field_name for c in descriptive}

    def test_3_the_44_descriptive_rows_are_excluded_from_the_154(self, instrument) -> None:
        population = describe_population(instrument)
        assert population.imported_components == 198
        assert population.linkable_targets == 154
        assert population.context_only_components == 44
        assert population.accounted_for == 198

    def test_4_instrument_is_one_form_named_screening(self, instrument) -> None:
        population = describe_population(instrument)
        assert population.forms == 1
        assert population.form_names == ("screening",)
        assert population.single_form

    def test_5_form_contribution_to_role_is_marked_not_estimable(self, instrument) -> None:
        population = describe_population(instrument)
        assert population.form_effect_estimable is False
        assert population.form_effect_note
        assert "not independently estimable" in population.form_effect_note

    def test_component_kind_is_not_the_denominator(self, instrument) -> None:
        """Ordinary questions stay `ComponentKind.UNKNOWN` while being linkable targets."""
        population = describe_population(instrument)
        assert population.targets_with_unknown_kind > 0
        assert population.targets_with_unknown_kind <= population.linkable_targets

    def test_the_same_population_is_used_in_every_arm(self, instrument, model) -> None:
        targets = classification_targets(instrument)
        for arm in factorial_arms():
            results = classify_contexts(
                targets,
                model=model,
                policy=ClassificationPolicy(context_scope=arm[0], structure_scope=arm[1]),
            )
            assert len(results) == len(targets)


# ======================================================================================
# 6-11  The corrected two-factor ablation
# ======================================================================================


class TestTheWordingOnlyArmIsGenuine:
    def test_6_the_wording_only_arm_exposes_no_structure_or_context(self) -> None:
        built = context(
            form_name="screening",
            section_path=("screening", "Demographics"),
            nearest_preceding_heading="Demographics",
            field_type="radio",
            datatype="coded",
            choices=(("1", "Yes"), ("0", "No")),
            unit="degC",
            validation_limits=(("min", "0"),),
            branching_expression="[parent] = '1'",
            calculation_expression="[a]+[b]",
            derived_from=("a", "b"),
            clinical_scope_route="workflow_or_edc_operational",
            previous_question=NeighbourQuestion(
                component_id="p",
                occurrence_id="OCC-p",
                label="Previous",
                component_kind="unknown",
                typing_decision=TypingDecision.LINKABLE,
            ),
            parent_fields=(
                ParentField(
                    component_id="p",
                    occurrence_id="OCC-p",
                    label="Parent",
                    relation=ContextSource.BRANCHING_PARENT,
                ),
            ),
        )
        scope, structure = WORDING_ONLY
        for view in (
            procedural_role_view(built, scope, structure),
            standards_domain_view(built, scope, structure),
            semantic_intent_view(built, scope, structure),
        ):
            serialised = serialise_view(view)
            assert tags_present(serialised) == {"[LABEL]"}, serialised

    def test_7_every_arm_exposes_only_its_declared_evidence(self) -> None:
        """Monotonicity: a wider arm's tags are a superset of every narrower one's."""
        built = context(
            form_name="screening",
            section_path=("screening", "Demographics"),
            nearest_preceding_heading="Demographics",
            field_type="radio",
            datatype="coded",
            unit="degC",
            calculation_expression="[a]+[b]",
        )
        for builder in (procedural_role_view, standards_domain_view, semantic_intent_view):
            previous: frozenset[str] | None = None
            for scope in ContextScope:
                tags = tags_present(
                    serialise_view(builder(built, scope, StructureScope.FULL_STRUCTURED_OCCURRENCE))
                )
                if previous is not None:
                    assert previous <= tags, f"{builder.__name__} {scope} lost evidence"
                previous = tags

            previous = None
            for structure in StructureScope:
                tags = tags_present(
                    serialise_view(builder(built, ContextScope.FULL_LOCAL_CONTEXT, structure))
                )
                if previous is not None:
                    assert previous <= tags, f"{builder.__name__} {structure} lost evidence"
                previous = tags

    def test_structure_and_context_are_independent_factors(self) -> None:
        """Widening structure must not add surrounding context, and vice versa."""
        built = context(form_name="screening", datatype="coded", unit="degC")
        no_structure = tags_present(
            serialise_view(
                standards_domain_view(built, ContextScope.LABEL_ONLY, StructureScope.NO_STRUCTURE)
            )
        )
        with_structure = tags_present(
            serialise_view(
                standards_domain_view(
                    built, ContextScope.LABEL_ONLY, StructureScope.INTRINSIC_STRUCTURE
                )
            )
        )
        assert "[FORM]" not in with_structure
        assert with_structure - no_structure <= {"[DATATYPE]", "[UNIT]", "[FIELD_TYPE]"}

    def test_8_field_name_is_available_to_all_three_axes(self) -> None:
        built = context(field_name="sc_dob")
        scope = ContextScope.LABEL_PLUS_FIELD_NAME
        structure = StructureScope.FULL_STRUCTURED_OCCURRENCE
        assert procedural_role_view(built, scope, structure).field_name == "sc_dob"
        assert standards_domain_view(built, scope, structure).field_name == "sc_dob"
        assert semantic_intent_view(built, scope, structure).field_name == "sc_dob"

    def test_9_neighbour_questions_appear_only_in_full_local_context(self) -> None:
        built = context(
            previous_question=NeighbourQuestion(
                component_id="p",
                occurrence_id="OCC-p",
                label="Was the sample collected?",
                component_kind="unknown",
                typing_decision=TypingDecision.LINKABLE,
            )
        )
        structure = StructureScope.FULL_STRUCTURED_OCCURRENCE
        for scope in ContextScope:
            view = semantic_intent_view(built, scope, structure)
            if scope is ContextScope.FULL_LOCAL_CONTEXT:
                assert view.previous_question is not None
            else:
                assert view.previous_question is None

    def test_10_parent_evidence_stays_separate_from_the_child_wording(self) -> None:
        built = context(
            cleaned_field_label="Reason",
            parent_fields=(
                ParentField(
                    component_id="p",
                    occurrence_id="OCC-p",
                    label="Was the sample collected as scheduled?",
                    relation=ContextSource.BRANCHING_PARENT,
                ),
            ),
        )
        view = semantic_intent_view(built, *FULL)
        assert view.label == "Reason"
        assert view.parent_label == "Was the sample collected as scheduled?"
        serialised = serialise_view(view)
        assert "[LABEL] Reason" in serialised
        assert "[PARENT] Was the sample collected as scheduled?" in serialised
        # The child's wording is never rewritten by concatenation.
        assert "Reason Was the sample" not in serialised

    def test_11_bounds_are_enforced_and_truncation_recorded(self, instrument) -> None:
        for built in instrument:
            bounds = built.provenance.bounds
            ceiling = (
                1
                + bounds.preceding_descriptive_rows
                + 2 * bounds.neighbour_questions
                + bounds.parent_fields
            )
            assert len(built.provenance.read_component_ids) <= ceiling
        assert any(c.provenance.truncated for c in instrument)


# ======================================================================================
# 12-13  The labelled-data audit
# ======================================================================================


class TestTheLabelledDataAudit:
    def test_the_occurrence_gold_is_found_and_described(self, audit) -> None:
        assert audit.datasets
        dataset = audit.datasets[0]
        assert dataset.rows == 198
        assert dataset.unique_occurrences == 198
        assert dataset.duplicate_rows == 0
        assert dataset.checksum

    def test_12_weak_labels_cannot_enter_held_out_metrics(self, audit) -> None:
        """The only provenance admitted to an evaluation denominator is a blind human label."""
        for dataset in audit.datasets:
            if dataset.provenance is not LabelProvenance.HUMAN_BLIND:
                assert not dataset.suitable_for_held_out_evaluation
                assert not dataset.suitable_for_development_evaluation

    def test_a_dataset_that_shaped_the_rules_cannot_evaluate_them(self, audit) -> None:
        dataset = audit.datasets[0]
        assert dataset.influenced_rule_design
        assert not dataset.suitable_for_held_out_evaluation

    def test_weak_labels_may_still_train(self, audit) -> None:
        assert audit.datasets[0].suitable_for_training

    def test_training_is_refused_without_a_held_out_set(self, audit) -> None:
        may_train, reason = audit.may_train()
        assert may_train is False
        assert "held-out" in reason

    def test_13_random_row_splitting_is_rejected_where_lineage_exists(self) -> None:
        with pytest.raises(ValueError, match="never by random rows"):
            TrainingRecord(
                base_model_identifier="emilyalsentzer/Bio_ClinicalBERT",
                training_dataset_version="v0_1",
                human_label_count=154,
                weak_label_count=0,
                # The same lineage on both sides is exactly what a random row split produces.
                lineage_split={
                    "train": ("instrument-screening",),
                    "evaluate": ("instrument-screening",),
                },
                max_sequence_length=256,
                learning_rate=2e-5,
                batch_size=16,
                epochs=3,
                random_seed=0,
                early_stopping_rule="macro-F1 on the evaluation lineage, patience 2",
                calibration_method="temperature scaling per axis",
            )

    def test_the_class_frequencies_expose_the_minority_classes(self, audit) -> None:
        smallest = audit.datasets[0].smallest_class
        assert smallest is not None
        assert smallest[2] >= 1


# ======================================================================================
# 14-15  Provider proposals, disagreement
# ======================================================================================


class TestProviderProposalsAreValidatedAndFused:
    def test_14_out_of_vocabulary_provider_labels_are_rejected(self, model) -> None:
        from ovg_crf_mapper.experiments.context_first_v1 import MethodLadder

        provider = Recorder(ClassificationMethod.CLASSIFIER, "not_a_real_role", 0.99)
        result = classify_context(
            context(),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=MethodLadder.RULES_AND_CLASSIFIER),
        )
        assert result.procedural_role.label is None
        assert any(entry[1] is None for entry in result.procedural_role.considered)

    def test_15_disagreement_is_retained_and_routed_to_review(self, model) -> None:
        from ovg_crf_mapper.experiments.context_first_v1 import MethodLadder

        provider = Recorder(
            ClassificationMethod.CLASSIFIER,
            "vaccination",
            0.95,
            axes=(ClassificationAxis.PROCEDURAL_ROLE,),
        )
        result = classify_context(
            context(form_name="screening"),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=MethodLadder.RULES_AND_CLASSIFIER),
        )
        assert result.procedural_role.disagreement
        assert set(result.procedural_role.disagreeing_labels) == {"screening", "vaccination"}
        assert result.procedural_role.label is None
        assert result.procedural_role.needs_review

    def test_a_later_method_does_not_overwrite_an_accepted_earlier_one(self, model) -> None:
        from ovg_crf_mapper.experiments.context_first_v1 import MethodLadder

        provider = Recorder(
            ClassificationMethod.CLASSIFIER,
            "screening",
            0.99,
            axes=(ClassificationAxis.PROCEDURAL_ROLE,),
        )
        result = classify_context(
            context(form_name="screening"),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=MethodLadder.RULES_AND_CLASSIFIER),
        )
        assert result.procedural_role.method is ClassificationMethod.RULE

    def test_a_provider_never_sees_evidence_outside_its_arm(self, model) -> None:
        from ovg_crf_mapper.experiments.context_first_v1 import MethodLadder

        provider = Recorder(ClassificationMethod.CLASSIFIER, None, 0.0)
        classify_context(
            context(form_name="screening", datatype="coded", unit="degC"),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(
                context_scope=WORDING_ONLY[0],
                structure_scope=WORDING_ONLY[1],
                ladder=MethodLadder.RULES_AND_CLASSIFIER,
            ),
        )
        assert provider.seen
        for serialised in provider.seen:
            assert tags_present(serialised) <= {"[LABEL]"}

    def test_scores_are_declared_uncalibrated_routing_scores(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        assert result.procedural_role.evidence_strength > 0
        assert result.procedural_role.calibrated is False
        assert result.procedural_role.intended_use == "routing_only"


# ======================================================================================
# 18-20  Provider resource controls
# ======================================================================================


class TestProvidersFailClosed:
    def test_18_an_undeclared_encoder_is_unavailable_with_a_reason(self) -> None:
        provider = BioClinicalBertProvider(None)
        assert not provider.available
        assert "nothing is discovered or downloaded" in (provider.unavailable_reason or "")
        assert provider.predict(ClassificationAxis.PROCEDURAL_ROLE, None, frozenset()) is None  # type: ignore[arg-type]

    def test_18b_an_undeclared_llm_is_unavailable_with_a_reason(self) -> None:
        provider = OllamaClassificationProvider(None)
        assert not provider.available
        assert "nothing is discovered or downloaded" in (provider.unavailable_reason or "")

    def test_19_a_declared_encoder_without_a_checkpoint_does_not_substitute(self) -> None:
        provider = BioClinicalBertProvider(
            EncoderDeclaration(base_model_identifier="emilyalsentzer/Bio_ClinicalBERT")
        )
        assert not provider.available
        assert "no trained checkpoint" in (provider.unavailable_reason or "")

    def test_19b_a_missing_checkpoint_refuses_rather_than_falling_back(self, tmp_path) -> None:
        provider = BioClinicalBertProvider(
            EncoderDeclaration(
                base_model_identifier="emilyalsentzer/Bio_ClinicalBERT",
                checkpoint_path=tmp_path / "absent.pt",
            )
        )
        assert not provider.available
        assert "will not substitute" in (provider.unavailable_reason or "")

    def test_heads_must_be_the_three_axes(self) -> None:
        with pytest.raises(ValueError, match="combined class over the"):
            EncoderDeclaration(base_model_identifier="x", heads=("all_three_axes",))

    def test_an_unapproved_llm_is_unavailable(self) -> None:
        provider = OllamaClassificationProvider(LlmDeclaration(model_identifier="qwen3:8b"))
        assert not provider.available
        assert "not approved for benchmarking" in (provider.unavailable_reason or "")

    def test_20_a_dry_run_refuses_to_project_without_a_measured_latency(self) -> None:
        run = dry_run_llm_benchmark(
            LlmDeclaration(model_identifier="qwen3:8b", approved_for_benchmark=True),
            arms=LLM_BENCHMARK_ARMS,
            targets=1230,
        )
        assert run.estimated_duration_seconds is None
        assert run.refusal_reason
        assert not run.may_run

    def test_20b_a_dry_run_projects_from_a_measured_latency(self) -> None:
        run = dry_run_llm_benchmark(
            LlmDeclaration(model_identifier="qwen3:8b", approved_for_benchmark=True),
            arms=LLM_BENCHMARK_ARMS,
            targets=1230,
            measured_warm_latency_seconds=2.5,
            stratified_sample_size=150,
        )
        assert run.total_calls == 3 * 3 * 150
        assert run.estimated_duration_seconds == pytest.approx(3375.0)
        assert run.may_run

    def test_the_llm_benchmark_is_capped_to_three_arms(self) -> None:
        """Fifteen arms would be a multi-hour sweep buying development coverage only."""
        assert len(LLM_BENCHMARK_ARMS) == 3
        assert WORDING_ONLY in LLM_BENCHMARK_ARMS
        assert len(factorial_arms()) == 15
