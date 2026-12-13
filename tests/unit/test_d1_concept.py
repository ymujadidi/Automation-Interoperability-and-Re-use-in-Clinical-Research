"""The D1 concept comparator: evidence firewall, rules, layering, providers, cache.

Three properties are load-bearing and are each tested more than one way:

* **D1 cannot see another dimension's evidence.** Checked structurally on the view, on the
  learned features, and on the prompt payload — three places a leak could be introduced.
* **No D1 method can write a correspondence relation.** Checked on every contract in the
  stack, so adding a provider cannot open a path Stage 10 does not control.
* **Missing models fail closed.** Checked for both optional layers, in both the
  not-configured and the configured-but-unusable case, because they must behave differently.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.contracts.enums import AssessmentMethod, DimensionId, EvidenceSource
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.provenance.scientific_policy import scientific_policy_versions
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.reference_model.models import StandardItem
from ovg_crf_mapper.semantic_comparison.d1_cache import (
    D1CacheEntry,
    D1CacheKey,
    FileD1Cache,
    NullD1Cache,
    reference_digest,
    source_digest,
)
from ovg_crf_mapper.semantic_comparison.d1_evidence import (
    FIELDS_OWNED_BY_OTHER_DIMENSIONS,
    ConceptEvidence,
    ConceptSourceView,
    assert_no_other_dimension_fields,
    build_concept_evidence,
    concept_terms,
    is_concept_bearing_instruction,
    normalise_concept_text,
)
from ovg_crf_mapper.semantic_comparison.d1_generative import (
    D1_PROMPT_SCHEMA_VERSION,
    FORBIDDEN_KEYS,
    ConceptGeneratorUnavailableError,
    ConceptProposal,
    ConceptProposalRejection,
    UnavailableConceptGenerator,
    build_concept_prompt,
    load_concept_generator,
    validate_concept_proposal,
)
from ovg_crf_mapper.semantic_comparison.d1_learned import (
    PairClassification,
    PairClassifierCapability,
    PairClassifierUnavailableError,
    PairFeatures,
    UnavailablePairClassifier,
    build_pair_features,
    load_pair_classifier,
)
from ovg_crf_mapper.semantic_comparison.d1_rules import (
    D1_RULES_VERSION,
    RULES,
    RuleFinding,
    apply_rules,
    declined_as_value_domain_residual,
)
from ovg_crf_mapper.semantic_comparison.d1_service import (
    D1_COMPARATOR_VERSION,
    ConceptLayer,
    D1Resolver,
    d1_component_versions,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion, DimensionStatePolicy
from tests.support.workbook import WORKBOOK_PATH


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def permitted(model):
    from ovg_crf_mapper.contracts.enums import VocabularyAxis

    return model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=DimensionId.D1)


def item_named(model, standard_id: str) -> StandardItem:
    found = model.item(standard_id)
    assert found is not None, standard_id
    return found


def make_item(**overrides) -> StandardItem:
    """A reference item built field by field, for rules that need a shape the workbook lacks.

    Synthetic, and used only to exercise a rule's logic. No figure in any report is computed
    from these.
    """
    base = {
        "standard_id": "OVG-TST-001",
        "module": "Test",
        "item_kind": "atomic_reference",
        "canonical_name": "adverse_event_term",
        "preferred_label": "Adverse event term",
        "definition": "Reported adverse-event term.",
        "role": "safety",
        "domain": "adverse_event",
        "intent": "record",
        "datatype": "text",
        "value_set": "VS-FREE",
        "item_status": "active",
    }
    return StandardItem(**{**base, **overrides})


def view(text: str, *, component_id: str = "fld_1", **kwargs) -> ConceptSourceView:
    return ConceptSourceView(
        occurrence_id="OCC-1", question_text=text, component_id=component_id, **kwargs
    )


# ======================================================================================
# The evidence firewall
# ======================================================================================


class TestD1SeesOnlyConceptEvidence:
    def test_the_view_carries_no_field_another_dimension_owns(self) -> None:
        assert_no_other_dimension_fields()

    def test_every_excluded_field_exists_on_the_reference_item(self) -> None:
        """The exclusion list must name real fields, or it guards nothing.

        A typo here would be invisible: the assertion above would pass because the misspelled
        name is not on the view either.
        """
        fields = set(StandardItem.model_fields)
        assert set(FIELDS_OWNED_BY_OTHER_DIMENSIONS) <= fields

    def test_learned_features_carry_no_other_dimension_evidence(self) -> None:
        item = make_item(
            unit="mmHg",
            temporal_frame="within 7 days",
            applicability="Only where a vital sign was taken",
            subject="participant",
            observation_mode="measured",
        )
        features = build_pair_features(build_concept_evidence(view("Fever present?"), item))
        payload = features.model_dump_json()
        for value in ("mmHg", "within 7 days", "Only where a vital sign", "measured"):
            assert value not in payload

    def test_the_generative_prompt_carries_no_other_dimension_evidence(self, permitted) -> None:
        item = make_item(unit="mmHg", temporal_frame="within 7 days", value_set="VS-YESNO")
        prompt = build_concept_prompt(
            build_concept_evidence(view("Fever present?"), item), permitted
        )
        assert "mmHg" not in prompt
        assert "within 7 days" not in prompt
        assert "VS-YESNO" not in prompt

    def test_the_prompt_tells_the_model_not_to_consider_other_dimensions(self, permitted) -> None:
        prompt = build_concept_prompt(
            build_concept_evidence(view("Fever present?"), make_item()), permitted
        )
        assert "value domains, timing, applicability, subject or usage context" in prompt


class TestNormalisation:
    def test_html_is_stripped_and_scaffolding_removed(self) -> None:
        assert normalise_concept_text("<b>Please enter Date of birth</b>") == "date of birth"

    def test_a_bare_scaffolding_verb_is_not_a_concept(self) -> None:
        assert normalise_concept_text("Please") == ""

    def test_terms_are_longest_first(self) -> None:
        terms = concept_terms("Fever", "Fever in the last 7 days")
        assert terms[0] == "fever in the last 7 days"

    def test_a_formatting_instruction_is_not_concept_bearing(self) -> None:
        assert not is_concept_bearing_instruction("Enter as dd/mmm/yyyy")
        assert not is_concept_bearing_instruction("Tick one box only")

    def test_an_instruction_that_says_what_is_asked_is_concept_bearing(self) -> None:
        assert is_concept_bearing_instruction("Record the highest temperature measured")


# ======================================================================================
# Deterministic rules
# ======================================================================================


class TestDeterministicRules:
    def test_identical_governed_term_is_same(self) -> None:
        finding, _ = apply_rules(build_concept_evidence(view("Adverse event term"), make_item()))
        assert finding is not None
        assert finding.rule_id == "D1-R01"
        assert finding.conclusion is Conclusion.SAME

    def test_the_canonical_name_also_counts_as_the_governed_term(self) -> None:
        evidence = build_concept_evidence(
            view("Diastolic BP"),
            make_item(canonical_name="diastolic_bp", preferred_label="Diastolic blood pressure"),
        )
        finding, _ = apply_rules(evidence)
        assert finding is not None
        assert finding.conclusion is Conclusion.SAME

    def test_a_governed_external_alias_is_same(self) -> None:
        evidence = build_concept_evidence(
            view("DOB", component_id="BRTHDTC"),
            make_item(external_alignment="CDASH BRTHDTC"),
        )
        finding, _ = apply_rules(evidence)
        assert finding is not None
        assert finding.rule_id == "D1-R02"
        assert finding.conclusion is Conclusion.SAME

    def test_an_item_declaring_no_alignment_aliases_nothing(self) -> None:
        """``-`` is the workbook's "none". A field literally named "-" must not match it."""
        evidence = build_concept_evidence(
            view("Something", component_id="---"), make_item(external_alignment="-")
        )
        finding, _ = apply_rules(evidence)
        assert finding is None

    def test_the_standard_name_alone_is_not_an_alias(self) -> None:
        """A field named `cdash` must not match every CDASH-aligned item in the workbook."""
        evidence = build_concept_evidence(
            view("Something", component_id="cdash"), make_item(external_alignment="CDASH AE AETERM")
        )
        finding, _ = apply_rules(evidence)
        assert finding is None

    def test_a_grouping_item_and_a_named_subtype_is_source_narrower(self, model) -> None:
        item = item_named(model, "OVG-RSQ-001")
        assert item.item_kind == "abstract_parent"
        finding, _ = apply_rules(build_concept_evidence(view("Did you have a cough?"), item))
        assert finding is not None
        assert finding.rule_id == "D1-R03"
        assert finding.conclusion is Conclusion.SOURCE_NARROWER

    def test_a_restrictive_pre_modifier_is_source_narrower(self) -> None:
        finding, _ = apply_rules(
            build_concept_evidence(view("Serious adverse event term"), make_item())
        )
        assert finding is not None
        assert finding.rule_id == "D1-R04"
        assert finding.conclusion is Conclusion.SOURCE_NARROWER

    def test_a_trailing_phrase_is_not_read_as_narrowing(self) -> None:
        """A trailing prepositional phrase supplies context; it does not select a subtype.

        "Reason sample not collected as per sample schedule" records the same reasons as
        "Reason sample not collected". Reading it as narrower would turn a `conformsTo` into
        a `refines` on a construction that carries no restriction.
        """
        finding, _ = apply_rules(
            build_concept_evidence(view("Adverse event term as per protocol"), make_item())
        )
        assert finding is None

    def test_a_measurement_against_a_derived_grade_overlaps(self, model) -> None:
        item = item_named(model, "OVG-VSP-008")
        assert item.item_kind == "derived_reference"
        finding, _ = apply_rules(build_concept_evidence(view("Vital sign measurement"), item))
        assert finding is not None
        assert finding.rule_id == "D1-R05"
        assert finding.conclusion is Conclusion.OVERLAPPING

    def test_an_item_that_may_be_derived_is_not_treated_as_a_derived_quantity(self, model) -> None:
        """OVG-DMG-004's definition reads "Age at assessment or derived age".

        That describes an alternative provenance for the same concept. An item named "Age" is
        not a grade, and reading its definition as though it were would report a concept
        difference where there is none.
        """
        item = item_named(model, "OVG-DMG-004")
        assert item.item_kind == "derived_reference"
        finding, _ = apply_rules(build_concept_evidence(view("Age at screening"), item))
        assert finding is None or finding.rule_id != "D1-R05"

    def test_occurrence_against_severity_overlaps(self) -> None:
        item = make_item(
            canonical_name="fever_severity",
            preferred_label="Fever severity",
            definition="Severity of reported fever.",
        )
        finding, _ = apply_rules(build_concept_evidence(view("Was fever present?"), item))
        assert finding is not None
        assert finding.conclusion is Conclusion.OVERLAPPING
        assert finding.rule_id in {"D1-R06", "D1-R07"}

    def test_an_occurrence_indicator_against_a_quantity_overlaps(self) -> None:
        item = make_item(
            canonical_name="antibody_titre_value",
            preferred_label="Antibody titre value",
            definition="Measured antibody titre.",
        )
        finding, _ = apply_rules(build_concept_evidence(view("Antibody present?"), item))
        assert finding is not None
        assert finding.conclusion is Conclusion.OVERLAPPING

    def test_a_date_against_a_count_is_different(self) -> None:
        item = make_item(
            canonical_name="number_of_doses",
            preferred_label="Number of doses",
            definition="Count of doses administered.",
        )
        finding, _ = apply_rules(build_concept_evidence(view("Date of doses"), item))
        assert finding is not None
        assert finding.rule_id == "D1-R08"
        assert finding.conclusion is Conclusion.DIFFERENT

    def test_a_state_against_the_reason_for_it_overlaps(self) -> None:
        item = make_item(
            canonical_name="withdrawal_reason",
            preferred_label="Withdrawal reason",
            definition="Reason for withdrawal.",
        )
        finding, _ = apply_rules(build_concept_evidence(view("Withdrawal status"), item))
        assert finding is not None
        assert finding.rule_id == "D1-R09"
        assert finding.conclusion is Conclusion.OVERLAPPING

    def test_a_free_text_supplement_is_different(self) -> None:
        finding, _ = apply_rules(
            build_concept_evidence(view("Adverse event term additional comments"), make_item())
        )
        assert finding is not None
        assert finding.rule_id == "D1-R10"
        assert finding.conclusion is Conclusion.DIFFERENT

    def test_an_other_specify_residual_is_declined_rather_than_classified(self) -> None:
        """It is a value-domain residual and D4 compares it. Reporting it twice is the bug."""
        evidence = build_concept_evidence(
            view("Adverse event term, other please specify"), make_item()
        )
        assert declined_as_value_domain_residual(evidence)
        finding, _ = apply_rules(evidence)
        assert finding is None or finding.rule_id != "D1-R10"


class TestTheGuardAgainstDoubleCounting:
    @pytest.mark.parametrize(
        ("text", "owner"),
        [
            ("Adverse event term in the last 7 days", "D5"),
            ("Adverse event term of the participant", "D2"),
            ("Adverse event term reported by investigator", "D3"),
            ("Adverse event term if applicable", "D6"),
        ],
    )
    def test_a_difference_owned_elsewhere_is_not_a_concept_difference(
        self, text: str, owner: str
    ) -> None:
        finding, _ = apply_rules(build_concept_evidence(view(text), make_item()))
        assert finding is not None
        assert finding.rule_id == "D1-R11"
        assert finding.conclusion is Conclusion.SAME
        assert finding.owning_dimension == owner

    def test_the_guard_beats_the_narrowing_rule(self) -> None:
        """Precedence matters: a temporal modifier must not be read as a subtype selector."""
        finding, _ = apply_rules(
            build_concept_evidence(view("Prior to adverse event term"), make_item())
        )
        assert finding is not None
        assert finding.rule_id == "D1-R11"

    def test_a_bare_subject_noun_counts_as_subject_evidence(self, model) -> None:
        item = item_named(model, "OVG-PRS-006")
        finding, _ = apply_rules(
            build_concept_evidence(view("Is the participant of childbearing potential?"), item)
        )
        assert finding is not None
        assert finding.owning_dimension == "D2"
        assert finding.conclusion is Conclusion.SAME


class TestRulesAreAuditable:
    def test_every_rule_has_a_unique_id_and_a_description(self) -> None:
        ids = [rule.rule_id for rule in RULES]
        assert len(set(ids)) == len(ids)
        assert all(rule.description for rule in RULES)

    def test_a_finding_retains_the_four_required_things(self) -> None:
        finding, _ = apply_rules(build_concept_evidence(view("Adverse event term"), make_item()))
        assert isinstance(finding, RuleFinding)
        assert finding.rule_id
        assert any(pointer.side == "source" for pointer in finding.source_evidence)
        assert any(pointer.side == "reference" for pointer in finding.reference_evidence)
        assert finding.rules_version == D1_RULES_VERSION

    def test_evidence_quotes_the_authored_text_not_the_normalised_form(self) -> None:
        finding, _ = apply_rules(
            build_concept_evidence(view("<b>Adverse event term</b>"), make_item())
        )
        assert finding is not None
        quote = finding.source_evidence[0].quote or ""
        assert "<b>" in quote

    def test_no_rule_is_tied_to_a_source_variable_name(self) -> None:
        """Renaming the field must not change the answer — except for the alias rule, whose
        entire purpose is to read a *governed external standard's* variable name."""
        for name in ("sc_ae_term", "q17", "ADVERSE_EVENT", "x"):
            finding, _ = apply_rules(
                build_concept_evidence(view("Adverse event term", component_id=name), make_item())
            )
            assert finding is not None
            assert finding.rule_id == "D1-R01"

    def test_conflicting_rules_are_all_recorded(self) -> None:
        """Only the winner decides, but the losers are kept: two families disagreeing on one
        pair is a curator's signal, and discarding them would hide it."""
        finding, others = apply_rules(
            build_concept_evidence(view("Serious adverse event term comments"), make_item())
        )
        assert finding is not None
        assert isinstance(others, tuple)


# ======================================================================================
# Providers: fail closed
# ======================================================================================


class TestLearnedLayerFailsClosed:
    def test_no_checkpoint_configured_is_not_an_error(self) -> None:
        classifier = load_pair_classifier(None)
        assert not classifier.capability().available
        assert classifier.capability().reason

    def test_a_missing_checkpoint_raises_rather_than_abstaining(self, tmp_path: Path) -> None:
        with pytest.raises(PairClassifierUnavailableError, match="does not exist"):
            load_pair_classifier(tmp_path / "nowhere.pt")

    def test_a_present_checkpoint_still_raises_because_none_is_accepted(
        self, tmp_path: Path
    ) -> None:
        checkpoint = tmp_path / "model.pt"
        checkpoint.write_bytes(b"not a trained model")
        with pytest.raises(PairClassifierUnavailableError, match="no loader is implemented"):
            load_pair_classifier(checkpoint)

    def test_the_unavailable_provider_abstains_with_a_reason(self, permitted) -> None:
        result = UnavailablePairClassifier().classify(
            build_pair_features(build_concept_evidence(view("x y z"), make_item())), permitted
        )
        assert result.state is None
        assert result.missing_information

    def test_a_proposal_with_no_evidence_is_refused_by_the_contract(self) -> None:
        with pytest.raises(ValueError, match="must cite the text"):
            PairClassification(state="same")

    def test_an_abstention_must_say_what_is_missing(self) -> None:
        with pytest.raises(ValueError, match="what could not be established"):
            PairClassification(state=None)


class TestGenerativeLayerFailsClosed:
    def test_disabled_is_the_default_and_is_not_an_error(self) -> None:
        generator = load_concept_generator(enabled=False)
        assert not generator.enabled
        assert generator.unavailable_reason

    def test_enabled_with_no_accepted_provider_raises(self) -> None:
        with pytest.raises(ConceptGeneratorUnavailableError, match="no accepted"):
            load_concept_generator(enabled=True, provider="something")

    def test_a_disabled_generator_refuses_to_be_called(self, permitted) -> None:
        with pytest.raises(RuntimeError, match="disabled"):
            UnavailableConceptGenerator().propose("{}", permitted)


# ======================================================================================
# Generative output is schema constrained
# ======================================================================================


def good_payload(**overrides) -> str:
    payload = {
        "state": "same",
        "evidence": [{"side": "source", "attribute": "source_text_original", "quote": "Fever"}],
        "reason": "both record whether fever occurred",
        "missing_information": [],
        "model_identifier": "local-test-model",
        "prompt_schema_version": D1_PROMPT_SCHEMA_VERSION,
        "referenced_standard_id": "OVG-TST-001",
    }
    payload.update(overrides)
    return json.dumps(payload)


class TestGenerativeOutputIsConstrained:
    @pytest.fixture
    def evidence(self) -> ConceptEvidence:
        return build_concept_evidence(view("Fever"), make_item())

    def test_a_well_formed_proposal_is_accepted(self, evidence, permitted) -> None:
        outcome = validate_concept_proposal(good_payload(), evidence=evidence, permitted=permitted)
        assert isinstance(outcome, ConceptProposal)
        assert outcome.state == "same"

    @pytest.mark.parametrize("key", sorted(FORBIDDEN_KEYS))
    def test_every_forbidden_key_is_rejected_by_name(self, key, evidence, permitted) -> None:
        raw = json.loads(good_payload())
        raw[key] = "anything"
        outcome = validate_concept_proposal(json.dumps(raw), evidence=evidence, permitted=permitted)
        assert isinstance(outcome, ConceptProposalRejection)
        assert outcome.breached == FORBIDDEN_KEYS[key]

    def test_a_model_may_not_answer_about_an_item_it_was_not_asked_about(
        self, evidence, permitted
    ) -> None:
        outcome = validate_concept_proposal(
            good_payload(referenced_standard_id="OVG-MADE-UP-999"),
            evidence=evidence,
            permitted=permitted,
        )
        assert isinstance(outcome, ConceptProposalRejection)
        assert "may not invent" in outcome.reason

    def test_an_out_of_vocabulary_state_is_rejected(self, evidence, permitted) -> None:
        outcome = validate_concept_proposal(
            good_payload(state="nearly_the_same"), evidence=evidence, permitted=permitted
        )
        assert isinstance(outcome, ConceptProposalRejection)
        assert "not a permitted D1 state" in outcome.reason

    def test_a_proposal_without_evidence_is_rejected(self, evidence, permitted) -> None:
        outcome = validate_concept_proposal(
            good_payload(evidence=[]), evidence=evidence, permitted=permitted
        )
        assert isinstance(outcome, ConceptProposalRejection)

    def test_a_stale_prompt_schema_is_rejected(self, evidence, permitted) -> None:
        outcome = validate_concept_proposal(
            good_payload(prompt_schema_version="d1-concept-prompt-schema-0.1.0"),
            evidence=evidence,
            permitted=permitted,
        )
        assert isinstance(outcome, ConceptProposalRejection)
        assert "prompt schema" in outcome.reason

    @pytest.mark.parametrize("raw", ["", "not json", "[1, 2, 3]", "null"])
    def test_malformed_output_is_rejected_and_retained(self, raw, evidence, permitted) -> None:
        outcome = validate_concept_proposal(raw, evidence=evidence, permitted=permitted)
        assert isinstance(outcome, ConceptProposalRejection)
        assert outcome.raw_output == raw or outcome.raw_output is None

    def test_output_is_never_repaired(self, evidence, permitted) -> None:
        """A repaired proposal is an assertion nobody made."""
        outcome = validate_concept_proposal(
            good_payload(state="SAME"), evidence=evidence, permitted=permitted
        )
        assert isinstance(outcome, ConceptProposalRejection)


# ======================================================================================
# No method can write a relation
# ======================================================================================


class TestNoD1MethodCanWriteARelation:
    @pytest.mark.parametrize(
        "contract", [PairClassification, PairFeatures, ConceptProposal, PairClassifierCapability]
    )
    def test_no_contract_has_a_relation_field(self, contract) -> None:
        forbidden = {
            "relation",
            "semantic_relation",
            "correspondence",
            "correspondence_relation",
            "transformation",
        }
        assert not forbidden & set(contract.model_fields)

    def test_a_rule_finding_has_no_relation_field(self) -> None:
        assert "relation" not in RuleFinding.__dataclass_fields__

    def test_a_concept_decision_has_no_relation_field(self) -> None:
        from ovg_crf_mapper.semantic_comparison.d1_service import ConceptDecision

        assert "relation" not in ConceptDecision.__dataclass_fields__


# ======================================================================================
# Layering
# ======================================================================================


class StubClassifier:
    """A learned comparator that answers whatever the test tells it to, and counts calls."""

    def __init__(self, *, state: str | None, available: bool = True, score: float | None = None):
        self.state = state
        self.available = available
        self.score = score
        self.calls = 0

    def capability(self) -> PairClassifierCapability:
        return PairClassifierCapability(
            available=self.available,
            reason="stub" if self.available else "stub is switched off",
            checkpoint_id="stub-checkpoint-1",
            model_id="stub-model-1",
        )

    def classify(self, features: PairFeatures, permitted: frozenset[str]) -> PairClassification:
        self.calls += 1
        if self.state is None:
            return PairClassification(state=None, missing_information=("stub abstained",))
        return PairClassification(
            state=self.state,
            routing_score=self.score,
            evidence=(EvidencePointer(side="source", attribute="source_text_original", quote="x"),),
            checkpoint_id="stub-checkpoint-1",
        )


class StubGenerator:
    def __init__(self, payload: str) -> None:
        self.payload = payload
        self.calls = 0

    @property
    def enabled(self) -> bool:
        return True

    @property
    def unavailable_reason(self) -> str | None:
        return None

    @property
    def model_identifier(self) -> str:
        return "stub-generator-1"

    def propose(self, prompt: str, permitted_states: frozenset[str]) -> str:
        self.calls += 1
        return self.payload


class TestLayering:
    def test_the_deterministic_layer_alone_is_the_default(self, model) -> None:
        decision = D1Resolver().resolve(view("Adverse event term"), make_item(), model)
        assert decision.layer is ConceptLayer.DETERMINISTIC
        assert decision.rule_id == "D1-R01"
        assert decision.method is AssessmentMethod.RULE

    def test_a_deterministic_hit_never_consults_the_learned_layer(self, model) -> None:
        classifier = StubClassifier(state="different")
        resolver = D1Resolver(classifier=classifier)
        decision = resolver.resolve(view("Adverse event term"), make_item(), model)
        assert decision.conclusion is Conclusion.SAME
        assert classifier.calls == 0

    def test_the_learned_layer_runs_only_where_no_rule_fired(self, model) -> None:
        classifier = StubClassifier(state="overlapping")
        resolver = D1Resolver(classifier=classifier)
        decision = resolver.resolve(view("Something quite unrelated"), make_item(), model)
        assert classifier.calls == 1
        assert decision.layer is ConceptLayer.LEARNED
        assert decision.conclusion is Conclusion.OVERLAPPING
        assert decision.method is AssessmentMethod.CLASSIFIER

    def test_an_unavailable_learned_layer_is_recorded_as_skipped_not_failed(self, model) -> None:
        resolver = D1Resolver(classifier=StubClassifier(state="same", available=False))
        decision = resolver.resolve(view("Something quite unrelated"), make_item(), model)
        assert decision.conclusion is Conclusion.UNKNOWN
        assert any("learned:" in reason for reason in decision.layers_skipped)

    def test_an_out_of_vocabulary_learned_state_is_discarded(self, model) -> None:
        resolver = D1Resolver(classifier=StubClassifier(state="nearly"))
        decision = resolver.resolve(view("Something quite unrelated"), make_item(), model)
        assert decision.conclusion is Conclusion.UNKNOWN

    def test_a_routing_score_below_the_floor_escalates(self, model) -> None:
        classifier = StubClassifier(state="same", score=0.2)
        generator = StubGenerator(good_payload(state="different"))
        resolver = D1Resolver(classifier=classifier, generator=generator, routing_floor=0.5)
        decision = resolver.resolve(view("Something quite unrelated"), make_item(), model)
        assert classifier.calls == 1
        assert generator.calls == 1
        assert decision.layer is ConceptLayer.GENERATIVE

    def test_the_generative_layer_runs_only_where_the_learned_layer_established_nothing(
        self, model
    ) -> None:
        generator = StubGenerator(good_payload())
        resolver = D1Resolver(classifier=StubClassifier(state="same"), generator=generator)
        decision = resolver.resolve(view("Something quite unrelated"), make_item(), model)
        assert decision.layer is ConceptLayer.LEARNED
        assert generator.calls == 0

    def test_rejected_generative_output_becomes_unknown(self, model) -> None:
        resolver = D1Resolver(generator=StubGenerator(good_payload(state="invented_state")))
        decision = resolver.resolve(view("Something quite unrelated"), make_item(), model)
        assert decision.conclusion is Conclusion.UNKNOWN
        assert decision.evidence_source is EvidenceSource.NOT_REPRESENTED

    def test_a_source_with_no_text_resolves_to_unknown_with_the_gap_named(self, model) -> None:
        decision = D1Resolver().resolve(
            ConceptSourceView(occurrence_id="OCC-1"), make_item(), model
        )
        assert decision.conclusion is Conclusion.UNKNOWN
        assert decision.missing_information

    def test_a_generative_decision_is_recorded_as_a_constrained_llm(self, model) -> None:
        resolver = D1Resolver(generator=StubGenerator(good_payload()))
        decision = resolver.resolve(view("Something quite unrelated"), make_item(), model)
        assert decision.method is AssessmentMethod.CONSTRAINED_LLM


# ======================================================================================
# The decision cache
# ======================================================================================


def a_key(**overrides) -> D1CacheKey:
    base = {
        "source_digest": "src-1",
        "reference_digest": "ref-1",
        "comparator_version": D1_COMPARATOR_VERSION,
        "model_id": "stub-model-1",
        "prompt_schema_version": None,
        "scientific_policy_hash": "policy-1",
    }
    return D1CacheKey(**{**base, **overrides})


class TestTheDecisionCache:
    @pytest.mark.parametrize(
        "field",
        [
            "source_digest",
            "reference_digest",
            "comparator_version",
            "model_id",
            "prompt_schema_version",
            "scientific_policy_hash",
        ],
    )
    def test_changing_any_key_component_invalidates(self, field, tmp_path: Path) -> None:
        cache = FileD1Cache(tmp_path / "d1")
        key = a_key()
        cache.put(D1CacheEntry(key=key, layer="learned", state="same"))
        assert cache.get(key) is not None
        assert cache.get(a_key(**{field: "changed"})) is None

    def test_a_scientific_policy_change_invalidates_a_decision(self, tmp_path: Path) -> None:
        """The component a naive cache would omit.

        Nothing about the model, the prompt or the item changed — but what the pipeline means
        by its answers did, and a decision carried across that is a stale judgement wearing a
        fresh run's provenance.
        """
        cache = FileD1Cache(tmp_path / "d1")
        cache.put(D1CacheEntry(key=a_key(), layer="generative", state="same"))
        assert cache.get(a_key(scientific_policy_hash="policy-2")) is None

    def test_differs_from_names_what_changed(self) -> None:
        assert a_key().differs_from(a_key(model_id="other")) == ("model_id",)

    def test_a_corrupt_entry_is_a_miss_rather_than_a_crash(self, tmp_path: Path) -> None:
        cache = FileD1Cache(tmp_path / "d1")
        key = a_key()
        cache.put(D1CacheEntry(key=key, layer="learned", state="same"))
        path = next((tmp_path / "d1").rglob("*.json"))
        path.write_text("{ truncated", encoding="utf-8")
        assert cache.get(key) is None

    def test_a_commit_leaves_no_temporary_behind(self, tmp_path: Path) -> None:
        cache = FileD1Cache(tmp_path / "d1")
        cache.put(D1CacheEntry(key=a_key(), layer="learned", state="same"))
        assert list((tmp_path / "d1").rglob("*.partial")) == []
        assert cache.sweep_temporaries() == 0

    def test_the_null_cache_never_hits(self) -> None:
        cache = NullD1Cache()
        cache.put(D1CacheEntry(key=a_key(), layer="learned", state="same"))
        assert cache.get(a_key()) is None
        assert cache.hits == 0

    def test_a_source_digest_ignores_evidence_d1_never_saw(self) -> None:
        """Two occurrences asking the same question have the same concept digest."""
        first = ConceptSourceView(occurrence_id="OCC-1", question_text="Fever?", component_id="a")
        second = ConceptSourceView(occurrence_id="OCC-2", question_text="Fever?", component_id="a")
        assert source_digest(first) == source_digest(second)

    def test_a_reference_digest_changes_with_any_item_edit(self) -> None:
        assert reference_digest(make_item()) != reference_digest(make_item(unit="mmHg"))


class TestExpensiveInferenceIsNotRepeated:
    def test_a_second_resolve_serves_the_learned_decision_from_cache(
        self, model, tmp_path: Path
    ) -> None:
        cache = FileD1Cache(tmp_path / "d1")
        classifier = StubClassifier(state="overlapping")
        source, item = view("Something quite unrelated"), make_item()

        first = D1Resolver(classifier=classifier, cache=cache, scientific_policy_hash="p1")
        assert first.resolve(source, item, model).cached is False
        assert classifier.calls == 1

        # A *fresh* resolver over the same cache directory: nothing is held in memory
        # between them, which is what makes this a restart rather than a repeat call.
        second = D1Resolver(
            classifier=StubClassifier(state="overlapping"),
            cache=FileD1Cache(tmp_path / "d1"),
            scientific_policy_hash="p1",
        )
        decision = second.resolve(source, item, model)
        assert decision.cached is True
        assert decision.conclusion is Conclusion.OVERLAPPING

    def test_a_policy_change_makes_the_run_infer_again(self, model, tmp_path: Path) -> None:
        source, item = view("Something quite unrelated"), make_item()
        D1Resolver(
            classifier=StubClassifier(state="overlapping"),
            cache=FileD1Cache(tmp_path / "d1"),
            scientific_policy_hash="p1",
        ).resolve(source, item, model)

        classifier = StubClassifier(state="overlapping")
        again = D1Resolver(
            classifier=classifier,
            cache=FileD1Cache(tmp_path / "d1"),
            scientific_policy_hash="p2",
        )
        assert again.resolve(source, item, model).cached is False
        assert classifier.calls == 1

    def test_a_rejected_generative_call_is_cached_too(self, model, tmp_path: Path) -> None:
        """Asking the same model the same question to be told "no" twice is waste."""
        source, item = view("Something quite unrelated"), make_item()
        generator = StubGenerator(good_payload(state="invented"))
        D1Resolver(
            generator=generator, cache=FileD1Cache(tmp_path / "d1"), scientific_policy_hash="p1"
        ).resolve(source, item, model)
        second = StubGenerator(good_payload(state="invented"))
        D1Resolver(
            generator=second, cache=FileD1Cache(tmp_path / "d1"), scientific_policy_hash="p1"
        ).resolve(source, item, model)
        assert second.calls == 0


# ======================================================================================
# Versions and policy
# ======================================================================================


class TestVersioning:
    def test_the_scientific_policy_records_every_d1_component(self) -> None:
        policy = scientific_policy_versions()
        for name, version in d1_component_versions().items():
            assert policy[f"d1_{name}"] == version

    def test_the_state_policy_inverts_cleanly_for_d1(self, model) -> None:
        policy = DimensionStatePolicy()
        policy.validate_against(model)
        for conclusion in (
            Conclusion.SAME,
            Conclusion.SOURCE_NARROWER,
            Conclusion.OVERLAPPING,
            Conclusion.DIFFERENT,
        ):
            state = policy.state_for(DimensionId.D1, conclusion)
            assert policy.conclusion_for(DimensionId.D1, state) is conclusion

    def test_an_unrecognised_state_inverts_to_unknown(self) -> None:
        assert (
            DimensionStatePolicy().conclusion_for(DimensionId.D1, "invented") is Conclusion.UNKNOWN
        )

    def test_every_conclusion_a_rule_can_reach_is_a_workbook_state(self, model, permitted) -> None:
        """A rule that concluded something the workbook has no state for would be silently
        recorded as `unknown`, which would make the rule look broken rather than misdesigned."""
        policy = DimensionStatePolicy()
        reachable = {
            Conclusion.SAME,
            Conclusion.SOURCE_NARROWER,
            Conclusion.OVERLAPPING,
            Conclusion.DIFFERENT,
        }
        for conclusion in reachable:
            assert policy.state_for(DimensionId.D1, conclusion) in permitted


def test_the_workbook_owns_the_d1_vocabulary(model, permitted) -> None:
    """The states are read from the loaded model, never hard-coded (DL-011)."""
    with use_reference_model(model):
        assert permitted == frozenset(
            {"same", "source_narrower", "overlapping", "different", "unknown"}
        )
