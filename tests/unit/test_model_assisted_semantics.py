"""Stage 18: the model-assistance machinery, exercised without a model.

No provider has been accepted for this task, so everything here runs against **test doubles**
that are deterministic by construction and named for what they are. They validate the
machinery — routing, prohibitions, caching, stability accounting — and they say nothing about
any model's judgement. No figure in any report is computed from them.

The properties that carry the stage:

* **a determinate deterministic answer is never overridden**, because the branch that would
  consult a provider is unreachable when the rules decided;
* **the evidence firewall holds in the prompt** as well as in the rules;
* **no response can carry a relation**, checked by key and by token;
* **unavailable evidence stays unavailable** — a missing OpenClinica rule file is not an
  inference opportunity;
* **a completed judgement survives a restart**, and repetitions are kept apart so stability is
  measured rather than manufactured.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovg_crf_mapper.config.settings import JudgementPolicy, Settings
from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    DimensionId,
    VocabularyAxis,
)
from ovg_crf_mapper.provenance.scientific_policy import scientific_policy_versions
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.reference_model.models import StandardItem
from ovg_crf_mapper.semantic_comparison.d1_evidence import ConceptSourceView
from ovg_crf_mapper.semantic_comparison.d3_observation import ObservationSourceView
from ovg_crf_mapper.semantic_comparison.d5_temporal import TemporalSourceView
from ovg_crf_mapper.semantic_comparison.judgement import (
    ASSISTED_DIMENSIONS,
    FORBIDDEN_RESPONSE_KEYS,
    JUDGEMENT_PROMPT_VERSION,
    JUDGEMENT_SCHEMA_VERSION,
    RELATION_TOKENS,
    JudgementRejection,
    JudgementRequest,
    JudgementResponse,
    ProviderIdentity,
    ProviderUnavailableError,
    UnavailableJudgementProvider,
    load_judgement_provider,
    validate_response,
)
from ovg_crf_mapper.semantic_comparison.judgement_assist import build_request_for
from ovg_crf_mapper.semantic_comparison.judgement_prompts import (
    d5_assistance_eligible,
    d6_assistance_eligible,
)
from ovg_crf_mapper.semantic_comparison.judgement_router import (
    AssistancePolicy,
    JudgementAssistant,
    JudgementCache,
    JudgementCacheKey,
)
from tests.support.workbook import WORKBOOK_PATH


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


def make_item(**overrides) -> StandardItem:
    """A reference item built field by field. Synthetic; never a source of a reported figure."""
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
        "observation_mode": "self_reported",
        "temporal_frame": "window",
        "temporal_reference": "Vaccination event",
        "applicability": "Always collected.",
    }
    return StandardItem(**{**base, **overrides})


def permitted_for(model, dimension: DimensionId) -> frozenset[str]:
    return model.permitted_values(VocabularyAxis.DIMENSION_STATE, dimension=dimension)


def a_request(model, dimension: DimensionId = DimensionId.D1, **overrides) -> JudgementRequest:
    base = {
        "dimension": dimension,
        "permitted_states": tuple(sorted(permitted_for(model, dimension))),
        "evidence": {"source_question_text": "Fever?", "reference_definition": "Fever."},
        "question": "a narrow question",
        "occurrence_id": "OCC-1",
        "standard_id": "OVG-TST-001",
        "source_digest": "src-1",
        "reference_digest": "ref-1",
        "scientific_policy_hash": "policy-1",
    }
    return JudgementRequest(**{**base, **overrides})


IDENTITY = ProviderIdentity(
    provider="test-double",
    model_identifier="deterministic-stub",
    model_version="1",
    temperature=0.0,
    deterministic_claimed=True,
)


def payload(**overrides) -> str:
    body = {
        "state": "same",
        "concise_reason": "both record whether fever occurred",
        "source_evidence": [{"side": "source", "attribute": "source_text_original", "quote": "F"}],
        "reference_evidence": [{"side": "reference", "attribute": "definition", "quote": "F"}],
        "missing_information": [],
        "model_identifier": IDENTITY.model_identifier,
        "prompt_version": JUDGEMENT_PROMPT_VERSION,
        "schema_version": JUDGEMENT_SCHEMA_VERSION,
        "referenced_standard_id": "OVG-TST-001",
    }
    body.update(overrides)
    return json.dumps(body)


class StubProvider:
    """A deterministic test double. Answers from a fixed script and counts its calls.

    Not a model, and never described as one. It exists so the routing, the prohibitions and
    the cache can be exercised in the absence of any accepted provider.
    """

    def __init__(
        self,
        *,
        answers: list[str] | None = None,
        dimensions: tuple[DimensionId, ...] = ASSISTED_DIMENSIONS,
        available: bool = True,
    ) -> None:
        self.answers = answers if answers is not None else [payload()]
        self.dimensions = dimensions
        self._available = available
        self.calls = 0
        self.seen: list[JudgementRequest] = []

    @property
    def available(self) -> bool:
        return self._available

    @property
    def unavailable_reason(self) -> str | None:
        return None if self._available else "this test double is switched off"

    @property
    def identity(self) -> ProviderIdentity:
        return IDENTITY

    def supports(self, dimension: DimensionId) -> bool:
        return dimension in self.dimensions

    def judge(self, request: JudgementRequest) -> str:
        self.seen.append(request)
        answer = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        return answer


# ======================================================================================
# Provider availability
# ======================================================================================


class TestNoProviderIsSelectedSilently:
    def test_disabled_is_the_default_and_is_not_an_error(self) -> None:
        provider = load_judgement_provider(enabled=False)
        assert not provider.available
        assert provider.unavailable_reason

    def test_enabled_with_no_accepted_provider_raises(self) -> None:
        with pytest.raises(ProviderUnavailableError, match="no accepted provider"):
            load_judgement_provider(enabled=True, provider="something", endpoint="somewhere")

    def test_the_error_says_nothing_will_be_downloaded(self) -> None:
        with pytest.raises(ProviderUnavailableError, match="downloaded or selected"):
            load_judgement_provider(enabled=True)

    def test_the_unavailable_provider_refuses_to_be_called(self, model) -> None:
        with pytest.raises(RuntimeError, match="no judgement provider"):
            UnavailableJudgementProvider().judge(a_request(model))

    def test_it_supports_no_dimension(self) -> None:
        provider = UnavailableJudgementProvider()
        assert not any(provider.supports(dimension) for dimension in DimensionId)


class TestProviderNeutrality:
    @pytest.mark.parametrize(
        "module",
        [
            "src/ovg_crf_mapper/semantic_comparison/judgement.py",
            "src/ovg_crf_mapper/semantic_comparison/judgement_prompts.py",
            "src/ovg_crf_mapper/semantic_comparison/judgement_router.py",
            "src/ovg_crf_mapper/semantic_comparison/judgement_assist.py",
            "src/ovg_crf_mapper/config/settings.py",
        ],
    )
    def test_no_vendor_is_named_in_the_scientific_contracts(self, module: str) -> None:
        """A contract that names a model family has chosen one.

        ``DESIGN_RULES.md`` is removed before scanning: it is the name of this project's own
        instructions file, cited throughout the codebase as a governing document. Citing it is
        not selecting a provider, and a check that could not tell the two apart would be
        satisfied only by never mentioning the project's own rules.
        """
        text = Path(module).read_text(encoding="utf-8").casefold().replace("claude.md", "")
        for vendor in (
            "claude",
            "anthropic",
            "openai",
            "gpt-",
            "qwen",
            "llama",
            "gemini",
            "mistral",
        ):
            assert vendor not in text, f"{module} names {vendor!r}"


# ======================================================================================
# The response is schema constrained
# ======================================================================================


class TestResponsesAreConstrained:
    def test_a_well_formed_response_is_accepted(self, model) -> None:
        outcome = validate_response(payload(), request=a_request(model), identity=IDENTITY)
        assert isinstance(outcome, JudgementResponse)
        assert outcome.state == "same"

    @pytest.mark.parametrize("key", sorted(FORBIDDEN_RESPONSE_KEYS))
    def test_every_forbidden_key_is_rejected_by_name(self, key: str, model) -> None:
        raw = json.loads(payload())
        raw[key] = "anything"
        outcome = validate_response(json.dumps(raw), request=a_request(model), identity=IDENTITY)
        assert isinstance(outcome, JudgementRejection)
        assert outcome.breached == FORBIDDEN_RESPONSE_KEYS[key]

    @pytest.mark.parametrize("token", sorted(RELATION_TOKENS))
    def test_a_relation_token_anywhere_is_rejected(self, token: str, model) -> None:
        """Including inside a free-text reason. The four tokens are unambiguous."""
        outcome = validate_response(
            payload(concise_reason=f"the pair looks like a {token} to me"),
            request=a_request(model),
            identity=IDENTITY,
        )
        assert isinstance(outcome, JudgementRejection)
        assert "relation" in (outcome.breached or "")

    def test_an_invented_reference_item_is_rejected(self, model) -> None:
        outcome = validate_response(
            payload(referenced_standard_id="OVG-MADE-UP-9"),
            request=a_request(model),
            identity=IDENTITY,
        )
        assert isinstance(outcome, JudgementRejection)
        assert "may not substitute or invent" in outcome.reason

    def test_an_out_of_vocabulary_state_is_rejected(self, model) -> None:
        outcome = validate_response(
            payload(state="nearly_the_same"), request=a_request(model), identity=IDENTITY
        )
        assert isinstance(outcome, JudgementRejection)
        assert "not a permitted" in outcome.reason

    def test_a_state_from_another_dimensions_vocabulary_is_rejected(self, model) -> None:
        """`compatible` is D3's word. Offered for D1 it is a conclusion about another
        dimension, and the permitted-state check refuses it."""
        outcome = validate_response(
            payload(state="compatible"), request=a_request(model, DimensionId.D1), identity=IDENTITY
        )
        assert isinstance(outcome, JudgementRejection)

    def test_a_stale_schema_version_is_rejected(self, model) -> None:
        outcome = validate_response(
            payload(schema_version="older"), request=a_request(model), identity=IDENTITY
        )
        assert isinstance(outcome, JudgementRejection)

    def test_a_stale_prompt_version_is_rejected(self, model) -> None:
        outcome = validate_response(
            payload(prompt_version="older"), request=a_request(model), identity=IDENTITY
        )
        assert isinstance(outcome, JudgementRejection)

    def test_a_response_claiming_another_model_is_rejected(self, model) -> None:
        outcome = validate_response(
            payload(model_identifier="something-else"),
            request=a_request(model),
            identity=IDENTITY,
        )
        assert isinstance(outcome, JudgementRejection)

    @pytest.mark.parametrize("raw", ["", "not json", "[1,2]", "null"])
    def test_malformed_output_is_rejected_and_retained(self, raw: str, model) -> None:
        outcome = validate_response(raw, request=a_request(model), identity=IDENTITY)
        assert isinstance(outcome, JudgementRejection)

    def test_output_is_never_repaired(self, model) -> None:
        outcome = validate_response(
            payload(state="SAME"), request=a_request(model), identity=IDENTITY
        )
        assert isinstance(outcome, JudgementRejection)

    def test_a_state_needs_evidence_from_both_sides(self, model) -> None:
        outcome = validate_response(
            payload(reference_evidence=[]), request=a_request(model), identity=IDENTITY
        )
        assert isinstance(outcome, JudgementRejection)

    def test_an_abstention_must_say_what_is_missing(self) -> None:
        with pytest.raises(ValueError, match="what could not be established"):
            JudgementResponse(
                dimension=DimensionId.D1,
                state=None,
                concise_reason="cannot tell",
                model_identifier="m",
                prompt_version="p",
                schema_version="s",
                referenced_standard_id="OVG-TST-001",
            )

    def test_no_response_contract_has_a_relation_field(self) -> None:
        forbidden = {"relation", "semantic_relation", "correspondence", "transformation"}
        assert not forbidden & set(JudgementResponse.model_fields)


class TestOnlyAssistedDimensionsMayBeAsked:
    @pytest.mark.parametrize("dimension", [DimensionId.D2, DimensionId.D4, DimensionId.D7])
    def test_a_structural_dimension_cannot_be_the_subject_of_a_request(
        self, dimension: DimensionId, model
    ) -> None:
        with pytest.raises(ValueError, match="not a dimension model assistance"):
            a_request(model, dimension)


# ======================================================================================
# Evidence firewall in the prompt
# ======================================================================================


class TestThePromptCarriesOnlyItsOwnDimensionsEvidence:
    def test_the_d1_request_carries_no_other_dimensions_evidence(self, model) -> None:
        # The role and domain are given values that share no substring with the item's own
        # concept fields, so a hit is a leak rather than a coincidence: "adverse_event" would
        # match inside the canonical name "adverse_event_term", which D1 is entitled to see.
        item = make_item(
            unit="mmHg",
            temporal_frame="within 7 days",
            applicability="Only after dosing",
            role="eligibility",
            domain="demographics",
        )
        request, why = build_request_for(
            DimensionId.D1,
            item=item,
            permitted=permitted_for(model, DimensionId.D1),
            scientific_policy_hash="p",
            occurrence_id="OCC-1",
            concept_view=ConceptSourceView(occurrence_id="OCC-1", question_text="Fever?"),
        )
        assert request is not None, why
        prompt = request.prompt()
        for leaked in ("mmHg", "within 7 days", "Only after dosing", "eligibility", "demographics"):
            assert leaked not in prompt

    def test_the_d3_request_carries_no_role_domain_intent_timing_or_applicability(
        self, model
    ) -> None:
        item = make_item(
            role="reactogenicity",
            domain="local_reaction",
            intent="grade",
            temporal_frame="within 7 days",
            applicability="Only after dosing",
            value_set="OVG-VS-SEV-3",
        )
        request, why = build_request_for(
            DimensionId.D3,
            item=item,
            permitted=permitted_for(model, DimensionId.D3),
            scientific_policy_hash="p",
            occurrence_id="OCC-1",
            observation_view=ObservationSourceView(
                occurrence_id="OCC-1", question_text="Did you have a fever?"
            ),
        )
        assert request is not None, why
        prompt = request.prompt()
        for leaked in (
            "reactogenicity",
            "local_reaction",
            "within 7 days",
            "Only after dosing",
            "OVG-VS-SEV-3",
        ):
            assert leaked not in prompt

    def test_the_d3_question_names_the_inputs_that_must_not_decide_it(self, model) -> None:
        request, _ = build_request_for(
            DimensionId.D3,
            item=make_item(),
            permitted=permitted_for(model, DimensionId.D3),
            scientific_policy_hash="p",
            occurrence_id="OCC-1",
            observation_view=ObservationSourceView(
                occurrence_id="OCC-1", question_text="Did you have a fever?"
            ),
        )
        assert request is not None
        assert "role" in request.question
        assert "timing and applicability" in request.question

    def test_every_prompt_states_the_prohibitions(self, model) -> None:
        request = a_request(model)
        prompt = request.prompt()
        assert "correspondence relation" in prompt
        assert "any other dimension" in prompt


# ======================================================================================
# Unavailable evidence stays unavailable
# ======================================================================================


class TestAbsentEvidenceIsNeverReconstructed:
    def test_missing_openclinica_rule_material_blocks_a_d6_question(self) -> None:
        """The rule this stage most had to keep: missing evidence is not an inference chance."""
        eligible, why = d6_assistance_eligible(
            source_expression=None,
            evidence_status=ApplicabilityEvidenceStatus.NOT_AVAILABLE,
            item=make_item(),
        )
        assert not eligible
        assert "not supplied" in why
        assert "never reconstructed" in why

    def test_a_completed_look_with_a_represented_condition_may_be_asked(self) -> None:
        eligible, _ = d6_assistance_eligible(
            source_expression="[sc_yn] = '1'",
            evidence_status=ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES,
            item=make_item(),
        )
        assert eligible

    def test_a_pair_stating_no_condition_at_all_is_not_asked(self) -> None:
        eligible, why = d6_assistance_eligible(
            source_expression=None,
            evidence_status=ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES,
            item=make_item(applicability=None),
        )
        assert not eligible
        assert "nothing to interpret" in why

    def test_a_source_with_no_text_is_not_asked_about_time(self) -> None:
        eligible, why = d5_assistance_eligible(
            TemporalSourceView(occurrence_id="OCC-1"), make_item()
        )
        assert not eligible
        assert "no human-readable text" in why

    def test_a_reference_without_a_frame_is_not_asked_about_time(self) -> None:
        eligible, why = d5_assistance_eligible(
            TemporalSourceView(occurrence_id="OCC-1", question_text="Fever in the last week"),
            make_item(temporal_frame=None),
        )
        assert not eligible
        assert "declares no temporal frame" in why

    def test_a_source_with_no_concept_text_is_not_asked_about_concept(self, model) -> None:
        request, why = build_request_for(
            DimensionId.D1,
            item=make_item(),
            permitted=permitted_for(model, DimensionId.D1),
            scientific_policy_hash="p",
            occurrence_id="OCC-1",
            concept_view=ConceptSourceView(occurrence_id="OCC-1"),
        )
        assert request is None
        assert "never supplies it" in why

    def test_a_source_with_no_production_wording_is_not_asked_about_d3(self, model) -> None:
        request, why = build_request_for(
            DimensionId.D3,
            item=make_item(),
            permitted=permitted_for(model, DimensionId.D3),
            scientific_policy_hash="p",
            occurrence_id="OCC-1",
            observation_view=ObservationSourceView(occurrence_id="OCC-1"),
        )
        assert request is None
        assert "cannot be invented" in why


# ======================================================================================
# Routing
# ======================================================================================


class TestDeterministicAnswersAreNeverOverridden:
    def test_a_determinate_answer_is_returned_untouched_and_no_call_is_made(self, model) -> None:
        provider = StubProvider()
        assistant = JudgementAssistant(provider=provider)
        outcome = assistant.assist(a_request(model), deterministic_state="different")
        assert outcome.state is None
        assert provider.calls == 0
        assert "never overrides" in (outcome.skipped_reason or "")

    def test_assistance_runs_only_where_the_rules_established_nothing(self, model) -> None:
        provider = StubProvider()
        assistant = JudgementAssistant(provider=provider, policy=AssistancePolicy(repetitions=1))
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert provider.calls == 1
        assert outcome.state == "same"

    def test_an_unavailable_provider_is_recorded_as_skipped_not_failed(self, model) -> None:
        assistant = JudgementAssistant(provider=StubProvider(available=False))
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert outcome.state is None
        assert "provider unavailable" in (outcome.skipped_reason or "")

    def test_a_provider_that_does_not_serve_the_dimension_is_skipped(self, model) -> None:
        assistant = JudgementAssistant(provider=StubProvider(dimensions=(DimensionId.D1,)))
        outcome = assistant.assist(a_request(model, DimensionId.D3), deterministic_state=None)
        assert "does not serve" in (outcome.skipped_reason or "")

    def test_a_rejected_answer_leaves_the_dimension_unresolved(self, model) -> None:
        provider = StubProvider(answers=[payload(state="invented")])
        assistant = JudgementAssistant(provider=provider, policy=AssistancePolicy(repetitions=1))
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert outcome.state is None
        assert outcome.rejections


class TestTheBatchCallBudget:
    def test_calls_stop_at_the_budget(self, model) -> None:
        provider = StubProvider()
        assistant = JudgementAssistant(
            provider=provider,
            policy=AssistancePolicy(repetitions=1, max_calls_per_batch=2),
        )
        for _ in range(5):
            assistant.assist(a_request(model), deterministic_state=None)
        assert provider.calls == 2

    def test_the_budget_reset_is_per_batch(self, model) -> None:
        provider = StubProvider()
        assistant = JudgementAssistant(
            provider=provider,
            policy=AssistancePolicy(repetitions=1, max_calls_per_batch=1),
        )
        assistant.assist(a_request(model), deterministic_state=None)
        assistant.assist(a_request(model), deterministic_state=None)
        assert provider.calls == 1
        assistant.start_batch()
        assistant.assist(a_request(model), deterministic_state=None)
        assert provider.calls == 2

    def test_the_provider_interface_takes_one_pair_at_a_time(self) -> None:
        """The structural half of "never submit the whole corpus in one request"."""
        from ovg_crf_mapper.semantic_comparison.judgement import SemanticJudgementProvider

        methods = {name for name in dir(SemanticJudgementProvider) if not name.startswith("_")}
        assert "judge" in methods
        assert not {"judge_batch", "judge_all", "judge_many"} & methods

    def test_the_default_concurrency_is_conservative(self) -> None:
        assert AssistancePolicy().max_concurrent_calls == 1


# ======================================================================================
# Repetition and stability
# ======================================================================================


class TestRepetitionStability:
    def test_a_stable_answer_over_repetitions_is_admitted(self, model) -> None:
        provider = StubProvider(answers=[payload(), payload(), payload()])
        assistant = JudgementAssistant(provider=provider, policy=AssistancePolicy(repetitions=3))
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert outcome.state == "same"
        assert outcome.stability.consistent
        assert outcome.stability.repetitions == 3
        assert "stable over 3 repetitions" in outcome.reason

    def test_an_unstable_answer_establishes_nothing(self, model) -> None:
        """A single response is one draw. Three that disagree are three draws and no answer."""
        provider = StubProvider(
            answers=[payload(state="same"), payload(state="different"), payload(state="same")]
        )
        assistant = JudgementAssistant(provider=provider, policy=AssistancePolicy(repetitions=3))
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert outcome.state is None
        assert not outcome.stability.consistent
        assert outcome.stability.disagreements == 1
        assert outcome.missing_information

    def test_an_abstention_on_any_repetition_blocks_admission_when_unanimity_is_required(
        self, model
    ) -> None:
        abstain = payload(state=None, missing_information=["cannot tell"])
        provider = StubProvider(answers=[payload(), abstain, payload()])
        assistant = JudgementAssistant(provider=provider, policy=AssistancePolicy(repetitions=3))
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert outcome.state is None
        assert outcome.stability.abstentions == 1

    def test_majority_is_admissible_only_when_unanimity_is_switched_off(self, model) -> None:
        abstain = payload(state=None, missing_information=["cannot tell"])
        provider = StubProvider(answers=[payload(), abstain, payload()])
        assistant = JudgementAssistant(
            provider=provider,
            policy=AssistancePolicy(repetitions=3, require_unanimous=False),
        )
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert outcome.state == "same"

    def test_stability_is_recorded_even_where_nothing_is_admitted(self, model) -> None:
        provider = StubProvider(answers=[payload(state="invented")])
        assistant = JudgementAssistant(provider=provider, policy=AssistancePolicy(repetitions=2))
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert outcome.stability.repetitions == 2
        assert outcome.stability.rejections == 2

    def test_the_default_policy_repeats(self) -> None:
        """1 repetition measures nothing about stability, so it is not the default."""
        assert AssistancePolicy().repetitions >= 3
        assert AssistancePolicy().require_unanimous is True


# ======================================================================================
# Caching and restart
# ======================================================================================


class TestJudgementsSurviveARestart:
    def test_a_second_run_over_the_same_cache_issues_no_calls(self, model, tmp_path) -> None:
        request = a_request(model)
        first = StubProvider()
        JudgementAssistant(
            provider=first,
            cache=JudgementCache(tmp_path / "j"),
            policy=AssistancePolicy(repetitions=3),
        ).assist(request, deterministic_state=None)
        assert first.calls == 3

        # A fresh provider, a fresh cache object and a fresh assistant over the same
        # directory: nothing is shared in memory, which is what makes this a restart.
        second = StubProvider()
        outcome = JudgementAssistant(
            provider=second,
            cache=JudgementCache(tmp_path / "j"),
            policy=AssistancePolicy(repetitions=3),
        ).assist(request, deterministic_state=None)
        assert second.calls == 0
        assert outcome.state == "same"
        assert outcome.stability.cached == 3

    def test_repetitions_are_cached_apart(self, model, tmp_path) -> None:
        """Otherwise one answer would be served three times and stability manufactured."""
        provider = StubProvider(
            answers=[payload(state="same"), payload(state="different"), payload(state="same")]
        )
        assistant = JudgementAssistant(
            provider=provider,
            cache=JudgementCache(tmp_path / "j"),
            policy=AssistancePolicy(repetitions=3),
        )
        outcome = assistant.assist(a_request(model), deterministic_state=None)
        assert provider.calls == 3
        assert outcome.stability.disagreements == 1

    def test_a_rejected_answer_is_cached_too(self, model, tmp_path) -> None:
        request = a_request(model)
        first = StubProvider(answers=[payload(state="invented")])
        JudgementAssistant(
            provider=first,
            cache=JudgementCache(tmp_path / "j"),
            policy=AssistancePolicy(repetitions=1),
        ).assist(request, deterministic_state=None)
        second = StubProvider(answers=[payload(state="invented")])
        JudgementAssistant(
            provider=second,
            cache=JudgementCache(tmp_path / "j"),
            policy=AssistancePolicy(repetitions=1),
        ).assist(request, deterministic_state=None)
        assert second.calls == 0

    @pytest.mark.parametrize(
        "field", ["source_digest", "reference_digest", "scientific_policy_hash"]
    )
    def test_changing_a_request_component_invalidates(self, field: str, model, tmp_path) -> None:
        cache = JudgementCache(tmp_path / "j")
        first = StubProvider()
        JudgementAssistant(
            provider=first, cache=cache, policy=AssistancePolicy(repetitions=1)
        ).assist(a_request(model), deterministic_state=None)

        second = StubProvider()
        JudgementAssistant(
            provider=second,
            cache=JudgementCache(tmp_path / "j"),
            policy=AssistancePolicy(repetitions=1),
        ).assist(a_request(model, **{field: "changed"}), deterministic_state=None)
        assert second.calls == 1

    def test_a_different_provider_identity_invalidates(self, model, tmp_path) -> None:
        """A decision by another model, or at another temperature, is another decision."""
        key = JudgementCacheKey(request_digest="r", provider_digest=IDENTITY.digest(), repetition=0)
        other = IDENTITY.model_copy(update={"temperature": 0.7})
        assert other.digest() != IDENTITY.digest()
        assert (
            key.digest()
            != JudgementCacheKey(
                request_digest="r", provider_digest=other.digest(), repetition=0
            ).digest()
        )

    def test_the_provider_identity_covers_every_sampling_parameter(self) -> None:
        base = ProviderIdentity(provider="p", model_identifier="m", model_version="1")
        for update in (
            {"temperature": 0.5},
            {"top_p": 0.9},
            {"seed": 7},
            {"max_output_tokens": 64},
            {"sampling_parameters": {"repeat_penalty": "1.1"}},
            {"model_version": "2"},
            {"prompt_version": "other"},
            {"schema_version": "other"},
        ):
            assert base.model_copy(update=update).digest() != base.digest(), update


# ======================================================================================
# Configuration and versioning
# ======================================================================================


class TestConfiguration:
    def test_assistance_is_disabled_by_default(self) -> None:
        assert Settings().judgement.enabled is False
        assert Settings().judgement.allow_remote is False

    def test_remote_cannot_be_allowed_while_disabled(self) -> None:
        with pytest.raises(ValueError, match="allow_remote"):
            JudgementPolicy(allow_remote=True)

    def test_no_provider_is_named_by_default(self) -> None:
        assert Settings().judgement.provider is None
        assert Settings().judgement.endpoint is None

    @pytest.mark.parametrize("key", ["judgement_router", "judgement_prompts", "judgement_schema"])
    def test_the_scientific_policy_covers_the_judgement_layer(self, key: str) -> None:
        """A prompt change that did not invalidate a batch would reuse answers to another
        question."""
        assert scientific_policy_versions()[key]
