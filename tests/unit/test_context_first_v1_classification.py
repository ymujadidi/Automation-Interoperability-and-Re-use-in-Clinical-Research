"""Stage B/B2: the three classification axes.

Contexts are constructed directly rather than imported, so each test states exactly which
evidence it is giving the classifier — which is the whole subject of the experiment.

Stage B2 corrected two things this file previously asserted, and the corrections are recorded
here rather than silently dropped:

* `field_name` was exclusive to role. It is now available to all three axes, because a
  component identifier is evidence about the concept and the purpose as much as the position.
  Independence lives in separate outputs, vocabularies, evidence and calibration.
* The form prior was absolute. It is now overridable by explicit operational scope.
"""

from __future__ import annotations

import pytest

from ovg_crf_mapper.contracts.enums import SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.experiments.context_first_v1.classification import (
    AxisPrediction,
    ClassificationMethod,
    ClassificationPolicy,
    MethodLadder,
    UnavailableProvider,
    classify_context,
)
from ovg_crf_mapper.experiments.context_first_v1.context import (
    ContextSource,
    OccurrenceContext,
    ParentField,
)
from ovg_crf_mapper.experiments.context_first_v1.scopes import ContextScope, StructureScope
from ovg_crf_mapper.experiments.context_first_v1.terminology import (
    ClassificationAxis,
)
from ovg_crf_mapper.experiments.context_first_v1.views import (
    procedural_role_view,
    semantic_intent_view,
    standards_domain_view,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

FULL_STRUCTURE = StructureScope.FULL_STRUCTURED_OCCURRENCE
LADDER = MethodLadder.RULES_AND_CLASSIFIER


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bound(model):
    with use_reference_model(model):
        yield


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


class RecordingProvider:
    """A provider that returns a fixed prediction, so fusion can be tested without a model."""

    def __init__(self, method, label, strength=0.9, axes=None) -> None:
        self.name = f"recording-{method.value}"
        self.method = method
        self._label = label
        self._strength = strength
        self._axes = axes
        self.calls: list[ClassificationAxis] = []

    @property
    def available(self) -> bool:
        return True

    @property
    def unavailable_reason(self) -> str | None:
        return None

    def predict(self, axis, view, permitted):
        self.calls.append(axis)
        if self._axes is not None and axis not in self._axes:
            return None
        return AxisPrediction(
            method=self.method, label=self._label, evidence_strength=self._strength
        )


# ======================================================================================
# Axis independence
# ======================================================================================


class TestTheAxesAreIndependent:
    def test_three_separate_results_never_one_combined_label(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        assert {axis.axis for axis in result.axes} == {
            ClassificationAxis.PROCEDURAL_ROLE,
            ClassificationAxis.STANDARDS_DOMAIN,
            ClassificationAxis.SEMANTIC_INTENT,
        }
        assert not hasattr(result, "label")

    def test_each_view_carries_only_its_own_axis_evidence(self) -> None:
        built = context(
            form_name="screening",
            datatype="decimal",
            unit="degC",
            field_note="Take orally.",
        )
        role = procedural_role_view(built, ContextScope.FULL_LOCAL_CONTEXT, FULL_STRUCTURE)
        domain = standards_domain_view(built, ContextScope.FULL_LOCAL_CONTEXT, FULL_STRUCTURE)
        intent = semantic_intent_view(built, ContextScope.FULL_LOCAL_CONTEXT, FULL_STRUCTURE)

        assert not hasattr(role, "datatype"), "role must not see the response representation"
        assert not hasattr(role, "field_note")
        assert not hasattr(domain, "previous_question")
        assert not hasattr(intent, "datatype"), "intent must not see the answer shape"

    def test_field_name_is_shared_and_that_is_not_a_loss_of_independence(self) -> None:
        """Stage B2 correction: a component identifier is evidence for all three axes."""
        built = context(field_name="sc_dob")
        scope = ContextScope.LABEL_PLUS_FIELD_NAME
        assert procedural_role_view(built, scope, FULL_STRUCTURE).field_name == "sc_dob"
        assert standards_domain_view(built, scope, FULL_STRUCTURE).field_name == "sc_dob"
        assert semantic_intent_view(built, scope, FULL_STRUCTURE).field_name == "sc_dob"

    def test_a_role_label_is_not_accepted_as_an_intent(self, model) -> None:
        """`administrative` is an intent and `study_administration` a role; a provider
        offering one for the other axis is discarded, not coerced."""
        provider = RecordingProvider(ClassificationMethod.CLASSIFIER, "study_administration", 0.99)
        result = classify_context(
            context(),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=LADDER),
        )
        assert result.semantic_intent.label is None
        assert result.procedural_role.label == "study_administration"

    def test_each_axis_records_which_view_fields_it_may_read(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        assert "clinical_scope_route" in result.procedural_role.evidence_fields
        assert "datatype" in result.standards_domain.evidence_fields
        assert "field_note" in result.semantic_intent.evidence_fields
        assert "datatype" not in result.procedural_role.evidence_fields

    def test_provider_floors_are_per_axis(self) -> None:
        """Role, domain and intent are calibrated separately, so one shared threshold would
        import whichever axis calibrated worst into the other two."""
        policy = ClassificationPolicy(
            provider_floor={
                "procedural_role": 0.9,
                "standards_domain": 0.5,
                "semantic_intent": 0.7,
            }
        )
        assert policy.floor_for(ClassificationAxis.PROCEDURAL_ROLE) == 0.9
        assert policy.floor_for(ClassificationAxis.STANDARDS_DOMAIN) == 0.5


# ======================================================================================
# Structural context decides role and intent
# ======================================================================================


class TestStructuralContextDecidesRoleAndIntent:
    def test_the_form_supplies_the_role(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        assert result.procedural_role.label == "screening"
        assert result.procedural_role.method is ClassificationMethod.RULE
        assert result.procedural_role.evidence[0].attribute == "form_name"

    def test_a_section_supplies_the_role_where_the_form_does_not(self, model) -> None:
        result = classify_context(
            context(form_name="visit_2", section_path=("visit_2", "Vaccination")),
            model=model,
        )
        assert result.procedural_role.label == "vaccination"
        assert result.procedural_role.evidence[0].attribute == "section_path"

    def test_the_same_label_gets_a_different_role_on_a_different_form(self, model) -> None:
        label = "Date"
        screening = classify_context(
            context(form_name="screening", cleaned_field_label=label), model=model
        )
        vaccination = classify_context(
            context(form_name="vaccination", cleaned_field_label=label), model=model
        )
        assert screening.procedural_role.label == "screening"
        assert vaccination.procedural_role.label == "vaccination"

    def test_the_form_supplies_the_intent(self, model) -> None:
        result = classify_context(context(form_name="eligibility"), model=model)
        assert result.semantic_intent.label == "eligibility"

    def test_wording_alone_does_not_settle_the_role(self, model) -> None:
        """DL-051: a field is not `vaccination` because its text says "vaccination"."""
        result = classify_context(
            context(form_name="a_form", cleaned_field_label="Prior vaccination history"),
            model=model,
        )
        assert result.procedural_role.label is None
        assert result.procedural_role.method is ClassificationMethod.ABSTAINED
        assert result.procedural_role.considered, "the wording proposal is recorded, not discarded"
        assert result.procedural_role.considered[0][1] == "vaccination"

    def test_removing_the_form_removes_the_role(self, model) -> None:
        with_form = classify_context(
            context(form_name="screening"),
            model=model,
            policy=ClassificationPolicy(context_scope=ContextScope.LABEL_PLUS_FORM),
        )
        without = classify_context(
            context(form_name="screening"),
            model=model,
            policy=ClassificationPolicy(context_scope=ContextScope.LABEL_ONLY),
        )
        assert with_form.procedural_role.label == "screening"
        assert without.procedural_role.label is None


class TestTheFormPriorIsNotAbsolute:
    """Stage B2 correction, and the increment the ablation attributes to structure."""

    def test_operational_scope_overrides_the_form_prior(self, model) -> None:
        result = classify_context(
            context(
                form_name="screening",
                cleaned_field_label="CRF status",
                clinical_scope_route="workflow_or_edc_operational",
            ),
            model=model,
        )
        assert result.procedural_role.label == "study_administration"
        assert result.procedural_role.evidence[0].attribute == "clinical_scope_route"

    def test_without_the_structural_factor_the_prior_stands(self, model) -> None:
        """The override is a *structural* fact, so a no-structure arm cannot see it."""
        result = classify_context(
            context(
                form_name="screening",
                cleaned_field_label="CRF status",
                clinical_scope_route="workflow_or_edc_operational",
            ),
            model=model,
            policy=ClassificationPolicy(structure_scope=StructureScope.NO_STRUCTURE),
        )
        assert result.procedural_role.label == "screening"

    def test_an_unsettled_scope_applies_the_prior_and_flags_it(self, model) -> None:
        result = classify_context(
            context(form_name="screening", clinical_scope_route="uncertain"),
            model=model,
        )
        assert result.procedural_role.label == "screening"
        assert result.procedural_role.needs_review
        assert "did not settle" in (result.procedural_role.rationale or "")

    def test_a_clinical_scope_route_does_not_flag_the_prior(self, model) -> None:
        result = classify_context(
            context(form_name="screening", clinical_scope_route="clinical_candidate_search"),
            model=model,
        )
        assert result.procedural_role.label == "screening"
        assert not result.procedural_role.needs_review


# ======================================================================================
# The domain rule requires a verbatim code
# ======================================================================================


class TestTheDomainRuleRequiresAVerbatimCode:
    """A two-letter code that happens to spell an English word is not evidence.

    Case-folded matching read `RE` out of "re-engagement", `IS` out of "is" and `VS` out of
    "vs" on a real study, and agreed with the production classifier on none of the 47 cases
    where both assigned a domain.
    """

    def test_a_verbatim_uppercase_code_is_accepted(self, model) -> None:
        result = classify_context(context(form_name="AE log"), model=model)
        assert result.standards_domain.label == "AE"
        assert result.standards_domain.method is ClassificationMethod.RULE

    @pytest.mark.parametrize(
        "text",
        [
            "Participant could not be reached after re-engagement",
            "Any symptom in the participant vaccination diary",
            "Comparison of dose A vs dose B",
            "Re-consent",
        ],
    )
    def test_an_ordinary_word_is_not_a_domain_code(self, model, text) -> None:
        result = classify_context(
            context(form_name="a_form", section_path=("a_form", text)), model=model
        )
        assert result.standards_domain.label is None

    def test_two_codes_in_one_string_is_ambiguity_not_a_decision(self, model) -> None:
        result = classify_context(context(form_name="AE and VS review"), model=model)
        assert result.standards_domain.label is None


# ======================================================================================
# The method ladder, disagreement and abstention
# ======================================================================================


class TestTheMethodLadder:
    def test_no_provider_configured_leaves_the_ladder_at_rules(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        assert result.procedural_role.method is ClassificationMethod.RULE
        assert [entry[0] for entry in result.procedural_role.considered] == ["rule"]

    def test_an_unavailable_provider_contributes_nothing_and_says_so(self, model) -> None:
        provider = UnavailableProvider(ClassificationMethod.CLASSIFIER, "no checkpoint configured")
        assert provider.unavailable_reason
        result = classify_context(
            context(),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=LADDER),
        )
        assert result.standards_domain.method is ClassificationMethod.ABSTAINED

    def test_a_classifier_answers_where_no_rule_fires(self, model) -> None:
        provider = RecordingProvider(
            ClassificationMethod.CLASSIFIER, "VS", 0.88, axes=(ClassificationAxis.STANDARDS_DOMAIN,)
        )
        result = classify_context(
            context(),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=LADDER),
        )
        assert result.standards_domain.label == "VS"
        assert result.standards_domain.method is ClassificationMethod.CLASSIFIER
        assert result.standards_domain.needs_review, (
            "a model answer is a suggestion, not a decision"
        )

    def test_a_low_strength_answer_is_recorded_and_not_accepted(self, model) -> None:
        provider = RecordingProvider(
            ClassificationMethod.CLASSIFIER, "VS", 0.40, axes=(ClassificationAxis.STANDARDS_DOMAIN,)
        )
        result = classify_context(
            context(),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=LADDER),
        )
        assert result.standards_domain.label is None
        assert result.standards_domain.considered[0] == ("classifier", "VS", 0.40)
        assert "below the floor" in (result.standards_domain.rationale or "")

    @pytest.mark.parametrize(
        ("ladder", "expect_rules", "expect_classifier"),
        [
            (MethodLadder.RULES_ONLY, True, False),
            (MethodLadder.CLASSIFIER_ONLY, False, True),
            (MethodLadder.RULES_AND_CLASSIFIER, True, True),
            (MethodLadder.RULES_CLASSIFIER_AND_LLM, True, True),
        ],
    )
    def test_each_ladder_configuration_runs_what_it_names(
        self, model, ladder, expect_rules, expect_classifier
    ) -> None:
        provider = RecordingProvider(ClassificationMethod.CLASSIFIER, None, 0.0)
        result = classify_context(
            context(form_name="screening"),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=ladder),
        )
        ran_rule = any(entry[0] == "rule" for entry in result.procedural_role.considered)
        assert ran_rule is expect_rules
        assert bool(provider.calls) is expect_classifier

    def test_the_llm_runs_only_in_the_ladder_that_names_it(self, model) -> None:
        llm = RecordingProvider(ClassificationMethod.LLM, "VS")
        classify_context(
            context(),
            model=model,
            llm=llm,
            policy=ClassificationPolicy(ladder=MethodLadder.RULES_AND_CLASSIFIER),
        )
        assert llm.calls == []
        classify_context(
            context(),
            model=model,
            llm=llm,
            policy=ClassificationPolicy(ladder=MethodLadder.RULES_CLASSIFIER_AND_LLM),
        )
        assert llm.calls


class TestDisagreementIsKept:
    def test_two_methods_proposing_different_labels_abstain_and_record_both(self, model) -> None:
        provider = RecordingProvider(
            ClassificationMethod.CLASSIFIER,
            "vaccination",
            0.95,
            axes=(ClassificationAxis.PROCEDURAL_ROLE,),
        )
        result = classify_context(
            context(form_name="screening"),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=LADDER),
        )
        assert result.procedural_role.disagreement
        assert set(result.procedural_role.disagreeing_labels) == {"screening", "vaccination"}
        assert result.procedural_role.label is None
        assert result.procedural_role.needs_review

    def test_agreement_between_two_methods_is_not_a_disagreement(self, model) -> None:
        provider = RecordingProvider(
            ClassificationMethod.CLASSIFIER,
            "screening",
            0.95,
            axes=(ClassificationAxis.PROCEDURAL_ROLE,),
        )
        result = classify_context(
            context(form_name="screening"),
            model=model,
            classifier=provider,
            policy=ClassificationPolicy(ladder=LADDER),
        )
        assert not result.procedural_role.disagreement
        assert result.procedural_role.label == "screening"


class TestAbstentionIsAnOutcome:
    def test_no_evidence_abstains_with_a_reason(self, model) -> None:
        result = classify_context(context(form_name="a_form"), model=model)
        for axis in result.axes:
            assert axis.label is None
            assert axis.abstained
            assert axis.rationale
            assert axis.needs_review

    def test_an_abstained_axis_names_the_evidence_it_looked_for(self, model) -> None:
        result = classify_context(context(form_name="a_form"), model=model)
        assert result.procedural_role.evidence_fields
        assert result.procedural_role.method is ClassificationMethod.ABSTAINED


class TestEveryResultCarriesItsTrace:
    def test_the_label_strength_method_and_evidence_travel_together(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        role = result.procedural_role
        assert role.label == "screening"
        assert role.evidence_strength > 0
        assert role.method is ClassificationMethod.RULE
        assert role.evidence
        assert role.evidence[0].quote
        assert role.rationale
        assert role.context_scope is ContextScope.FULL_LOCAL_CONTEXT
        assert role.structure_scope is FULL_STRUCTURE
        assert role.classifier_version

    def test_a_score_is_never_presented_as_a_probability(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        assert result.procedural_role.calibrated is False
        assert result.procedural_role.intended_use == "routing_only"
        assert not hasattr(result.procedural_role, "confidence")


class TestParentEvidence:
    def test_a_parent_label_appears_only_at_full_local_context(self) -> None:
        built = context(
            cleaned_field_label="Reason",
            parent_fields=(
                ParentField(
                    component_id="p",
                    occurrence_id="OCC-p",
                    label="Was the sample collected?",
                    relation=ContextSource.BRANCHING_PARENT,
                ),
            ),
        )
        assert (
            semantic_intent_view(built, ContextScope.LABEL_ONLY, FULL_STRUCTURE).parent_label
            is None
        )
        assert (
            semantic_intent_view(
                built, ContextScope.FULL_LOCAL_CONTEXT, FULL_STRUCTURE
            ).parent_label
            == "Was the sample collected?"
        )

    def test_an_unresolved_parent_supplies_no_label(self) -> None:
        """A branching name matching no occurrence is listed, never turned into evidence."""
        built = context(
            cleaned_field_label="Reason",
            parent_fields=(
                ParentField(component_id="not_here", relation=ContextSource.BRANCHING_PARENT),
            ),
        )
        view = semantic_intent_view(built, ContextScope.FULL_LOCAL_CONTEXT, FULL_STRUCTURE)
        assert view.parent_label is None
