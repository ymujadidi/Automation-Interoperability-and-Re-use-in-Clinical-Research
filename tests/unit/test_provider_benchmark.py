"""Stage 20: adapters, candidate declaration, and the pre-specified selection rule.

The adapter tests drive a **stub transport** rather than a running runtime, so they check the
contract — what is sent, what is recorded, what happens when a model is absent — without
depending on any model being installed. The ranking tests are pure arithmetic over constructed
results.

Nothing here contacts a provider, and no figure in any report comes from this file.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from ovg_crf_mapper.contracts.enums import DimensionId
from ovg_crf_mapper.evaluation.provider_benchmark import (
    SELECTION_RULE,
    CandidateResult,
    DimensionResult,
    ProviderBenchmark,
    RelationCounterfactual,
    StabilityBreakdown,
    TimedProvider,
    build_freeze_record,
    rank_candidates,
    select,
)
from ovg_crf_mapper.infrastructure.ollama_provider import (
    OLLAMA_ADAPTER_VERSION,
    OllamaProvider,
    response_json_schema,
)
from ovg_crf_mapper.infrastructure.provider_config import (
    CandidateProvider,
    CandidateSet,
    load_candidates,
)
from ovg_crf_mapper.infrastructure.registry import UnknownProviderTypeError, build_provider
from ovg_crf_mapper.semantic_comparison.judgement import (
    ASSISTED_DIMENSIONS,
    JUDGEMENT_PROMPT_VERSION,
    JUDGEMENT_SCHEMA_VERSION,
    JudgementRequest,
    JudgementResponse,
    validate_response,
)

SHOW = {
    "digest": "sha256:abc123",
    "details": {
        "family": "testfamily",
        "parameter_size": "8.2B",
        "quantization_level": "Q4_K_M",
    },
    "model_info": {"testfamily.context_length": 40960},
}


def config(**overrides: Any) -> CandidateProvider:
    base = {
        "provider_type": "ollama",
        "name": "candidate-a",
        "model_identifier": "some-model:8b",
        "endpoint": "http://localhost:11434",
        "local": True,
        "temperature": 0.0,
        "max_output_tokens": 600,
        "context_length": 8192,
    }
    return CandidateProvider(**{**base, **overrides})


class StubTransport:
    """Records what was sent and returns a scripted reply. Never touches the network."""

    def __init__(self, *, content: str = '{"state":"same"}', fail_show: bool = False) -> None:
        self.content = content
        self.fail_show = fail_show
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.calls.append((url, body))
        if url.endswith("/api/show"):
            if self.fail_show:
                raise ConnectionError("model not found")
            return SHOW
        return {"message": {"content": self.content}}


def _pair_for(reference_model, item):
    """A minimal assessed pair, built through the real contracts so validators apply."""
    from ovg_crf_mapper.contracts.dimensions import DimensionAssessment, DimensionAssessmentSet
    from ovg_crf_mapper.contracts.enums import AssessmentMethod, EvidenceSource
    from ovg_crf_mapper.contracts.validation import use_reference_model
    from ovg_crf_mapper.semantic_comparison.orchestrator import PairAssessment

    with use_reference_model(reference_model):
        return PairAssessment(
            occurrence_id="OCC-1",
            target_standard_id=item.standard_id,
            candidate_rank=1,
            dimensions=DimensionAssessmentSet(
                occurrence_id="OCC-1",
                target_standard_id=item.standard_id,
                assessments=(
                    DimensionAssessment(
                        dimension=DimensionId.D1,
                        state="unknown",
                        evidence_source=EvidenceSource.NOT_REPRESENTED,
                        method=AssessmentMethod.RULE,
                        missing_information=("the deterministic comparator abstained",),
                    ),
                ),
                d4q_trigger_state="incompatible",
            ),
            state_policy_version="dimension-state-policy-1",
        )


def a_request(dimension: DimensionId = DimensionId.D1) -> JudgementRequest:
    return JudgementRequest(
        dimension=dimension,
        permitted_states=("different", "same", "unknown"),
        evidence={"source_question_text": "Fever?"},
        question="a narrow question",
        occurrence_id="OCC-1",
        standard_id="OVG-TST-001",
        source_digest="src",
        reference_digest="ref",
        scientific_policy_hash="policy",
    )


# ======================================================================================
# Candidates are declared, never discovered
# ======================================================================================


class TestCandidateDeclaration:
    def test_a_missing_configuration_is_an_error_not_an_empty_set(self, tmp_path) -> None:
        """Silently benchmarking nothing because a path was wrong reports as a result."""
        with pytest.raises(FileNotFoundError, match="declared, never"):
            load_candidates(tmp_path / "absent.yaml")

    def test_a_remote_endpoint_cannot_be_declared_local(self) -> None:
        """Study metadata leaving the deployment must be a deliberate declaration."""
        with pytest.raises(ValueError, match="declared local"):
            config(endpoint="https://api.example.com", local=True)

    def test_a_remote_endpoint_declared_remote_is_accepted(self) -> None:
        assert config(endpoint="https://api.example.com", local=False).local is False

    def test_duplicate_candidate_names_are_refused(self) -> None:
        with pytest.raises(ValueError, match="unique"):
            CandidateSet(
                benchmark_dataset_id="d",
                candidates=(config(name="x"), config(name="x", model_identifier="other")),
            )

    def test_no_seed_is_configured_by_default(self) -> None:
        """Fixing a seed would make three calls identical by construction and turn the
        stability figure into an artefact of the configuration."""
        assert config().seed is None

    def test_the_declaration_carries_everything_a_run_must_record(self) -> None:
        fields = set(CandidateProvider.model_fields)
        for required in (
            "provider_type",
            "model_identifier",
            "model_version",
            "model_digest",
            "quantisation",
            "endpoint",
            "context_length",
            "temperature",
            "local",
        ):
            assert required in fields


class TestTheRegistryNeverSubstitutes:
    def test_an_unknown_provider_type_raises(self) -> None:
        with pytest.raises(UnknownProviderTypeError, match="Nothing will be substituted"):
            build_provider(config(provider_type="something-else"))

    def test_a_known_type_resolves_to_its_adapter(self) -> None:
        provider = build_provider(config(endpoint="http://localhost:1"))
        assert provider.available is False  # nothing is listening; reported, not substituted


# ======================================================================================
# The adapter
# ======================================================================================


class TestTheAdapterRecordsWhatActuallyRan:
    def test_it_reads_the_runtime_rather_than_trusting_the_configuration(self) -> None:
        provider = OllamaProvider(config(), transport=StubTransport())
        assert provider.available
        identity = provider.identity
        assert identity.sampling_parameters["quantisation"] == "Q4_K_M"
        assert identity.sampling_parameters["parameter_size"] == "8.2B"
        assert identity.sampling_parameters["adapter"] == OLLAMA_ADAPTER_VERSION
        assert identity.model_version == "sha256:abc123"

    def test_temperature_zero_is_not_claimed_as_determinism(self) -> None:
        """The stage is explicit: a temperature of 0 must not be described as proving it."""
        provider = OllamaProvider(config(temperature=0.0), transport=StubTransport())
        assert provider.identity.temperature == 0.0
        assert provider.identity.deterministic_claimed is False

    def test_an_unreachable_model_is_reported_not_replaced(self) -> None:
        provider = OllamaProvider(config(), transport=StubTransport(fail_show=True))
        assert not provider.available
        assert "No substitute will be used" in (provider.unavailable_reason or "")
        with pytest.raises(RuntimeError, match="No substitute"):
            provider.judge(a_request())

    def test_it_serves_every_dimension_the_pipeline_may_ask_about(self) -> None:
        """Which are *enabled* is the pipeline's routing decision, not an adapter's."""
        provider = OllamaProvider(config(), transport=StubTransport())
        for dimension in ASSISTED_DIMENSIONS:
            assert provider.supports(dimension)
        assert not provider.supports(DimensionId.D4)


class TestTheAdapterSendsTheSchemaAndRepairsNothing:
    def test_the_request_carries_the_response_schema_and_the_sampling_settings(self) -> None:
        transport = StubTransport()
        OllamaProvider(config(), transport=transport).judge(a_request())
        _, body = transport.calls[-1]
        assert body["format"] == response_json_schema()
        assert body["options"]["temperature"] == 0.0
        assert body["options"]["num_predict"] == 600
        assert body["options"]["num_ctx"] == 8192
        assert body["stream"] is False
        assert "seed" not in body["options"]

    def test_the_schema_omits_the_dimension_the_pipeline_supplies(self) -> None:
        """`Contract` forbids extra fields, so a payload carrying `dimension` is rejected."""
        assert "dimension" not in response_json_schema()["properties"]

    def test_the_schema_requires_evidence_from_both_sides(self) -> None:
        required = set(response_json_schema()["required"])
        assert {"source_evidence", "reference_evidence"} <= required

    def test_malformed_output_is_returned_as_it_came(self) -> None:
        """The adapter validates nothing. An invalid response is a property of the candidate."""
        transport = StubTransport(content='<think>hmm</think>{"state":"same"}')
        raw = OllamaProvider(config(), transport=transport).judge(a_request())
        assert raw.startswith("<think>")

    def test_a_wrapper_object_is_not_unwrapped(self) -> None:
        transport = StubTransport(content='{"answer":"same"}')
        raw = OllamaProvider(config(), transport=transport).judge(a_request())
        assert json.loads(raw) == {"answer": "same"}
        outcome = validate_response(
            raw,
            request=a_request(),
            identity=OllamaProvider(config(), transport=StubTransport()).identity,
        )
        assert not isinstance(outcome, JudgementResponse)

    def test_thinking_is_disabled_when_configured(self) -> None:
        transport = StubTransport()
        OllamaProvider(config(disable_thinking=True), transport=transport).judge(a_request())
        assert transport.calls[-1][1]["think"] is False


class TestTimingIsMeasuredWithoutTouchingTheAdapter:
    def test_every_call_is_timed(self) -> None:
        provider = TimedProvider(OllamaProvider(config(), transport=StubTransport()))
        provider.judge(a_request())
        provider.judge(a_request())
        assert len(provider.latencies) == 2
        assert all(value >= 0 for value in provider.latencies)

    def test_a_failing_call_is_still_timed(self) -> None:
        provider = TimedProvider(OllamaProvider(config(), transport=StubTransport(fail_show=True)))
        with pytest.raises(RuntimeError):
            provider.judge(a_request())
        assert len(provider.latencies) == 1


# ======================================================================================
# The pre-specified selection rule
# ======================================================================================


def result(
    name: str,
    *,
    incorrect_relations: int = 0,
    wrong_positive: int = 0,
    resolved: int = 10,
    eligible: int = 20,
    agreed: int = 10,
    stability_questions: int = 20,
    stability_agree: int = 20,
    latency: float = 1.0,
    available: bool = True,
) -> CandidateResult:
    return CandidateResult(
        name=name,
        available=available,
        dimensions=(
            DimensionResult(
                dimension="D1",
                eligible=eligible,
                resolved=resolved,
                agreed=agreed,
                wrong_positive_states=wrong_positive,
                stability=StabilityBreakdown(
                    questions=stability_questions, all_three_agree=stability_agree
                ),
            ),
        ),
        relations=RelationCounterfactual(newly_enabled_incorrect=incorrect_relations),
        median_latency_seconds=latency,
    )


class TestTheRankingIsLexicographicAndSafetyFirst:
    def test_incorrect_relations_outrank_everything(self) -> None:
        risky = result("risky", incorrect_relations=1, resolved=20, agreed=20)
        careful = result("careful", resolved=1, agreed=1, latency=99.0)
        assert rank_candidates([risky, careful])[0].name == "careful"

    def test_wrong_positive_states_outrank_coverage(self) -> None:
        risky = result("risky", wrong_positive=1, resolved=20, agreed=19)
        careful = result("careful", resolved=2, agreed=2)
        assert rank_candidates([risky, careful])[0].name == "careful"

    def test_agreement_outranks_stability_and_coverage(self) -> None:
        accurate = result("accurate", resolved=4, agreed=4, stability_agree=10)
        stable = result("stable", resolved=20, agreed=10, stability_agree=20)
        assert rank_candidates([accurate, stable])[0].name == "accurate"

    def test_coverage_breaks_a_tie_only_after_the_safety_and_accuracy_terms(self) -> None:
        small = result("small", resolved=4, agreed=4, eligible=20)
        large = result("large", resolved=8, agreed=8, eligible=20)
        assert rank_candidates([small, large])[0].name == "large"

    def test_latency_is_the_last_word(self) -> None:
        slow = result("slow", latency=10.0)
        fast = result("fast", latency=1.0)
        assert rank_candidates([slow, fast])[0].name == "fast"

    def test_an_unavailable_candidate_sorts_last(self) -> None:
        available = result("available", resolved=1, agreed=1)
        missing = result("missing", available=False)
        assert rank_candidates([missing, available])[0].name == "available"

    def test_the_rule_is_recorded_in_the_order_it_is_applied(self) -> None:
        assert SELECTION_RULE[0].startswith("1. incorrect final relations")
        assert SELECTION_RULE[1].startswith("2. wrong-positive")
        assert SELECTION_RULE[4].startswith("5. incremental coverage")


class TestSelectionRefusesAnUnsafeWinner:
    def test_a_candidate_enabling_an_incorrect_relation_is_not_selected(self) -> None:
        winner, reason = select([result("risky", incorrect_relations=1)])
        assert winner is None
        assert "defensible safety/coverage trade-off" in reason

    def test_a_candidate_producing_a_wrong_positive_state_is_not_selected(self) -> None:
        winner, reason = select([result("risky", wrong_positive=2)])
        assert winner is None
        assert "wrong-positive" in reason

    def test_a_candidate_resolving_nothing_is_not_selected(self) -> None:
        """A provider that adds no coverage is not a provider worth freezing."""
        winner, _reason = select([result("silent", resolved=0, agreed=0)])
        assert winner is None

    def test_no_available_candidate_is_recorded_as_such(self) -> None:
        winner, reason = select([result("missing", available=False)])
        assert winner is None
        assert "no configured candidate was available" in reason

    def test_a_safe_candidate_is_selected_and_the_reason_quotes_the_figures(self) -> None:
        winner, reason = select([result("safe", resolved=5, agreed=5)])
        assert winner is not None
        assert winner.name == "safe"
        assert "0 incorrect relations" in reason

    def test_the_safe_candidate_is_chosen_over_a_higher_coverage_unsafe_one(self) -> None:
        risky = result("risky", incorrect_relations=2, resolved=20, agreed=20)
        safe = result("safe", resolved=3, agreed=3)
        winner, _ = select([risky, safe])
        assert winner is not None
        assert winner.name == "safe"


# ======================================================================================
# The freeze record
# ======================================================================================


def a_benchmark(selected: str | None, reason: str) -> ProviderBenchmark:
    return ProviderBenchmark(
        benchmark_dataset_id="dataset/development",
        generated_at=datetime.now(UTC),
        scientific_policy_hash="policy-hash",
        assisted_dimensions=("D1", "D3"),
        selected=selected,
        selection_reason=reason,
    )


class TestTheFreezeRecord:
    def test_it_is_written_even_when_nothing_is_selected(self) -> None:
        """A decision with no record is a decision nobody can audit later."""
        record = build_freeze_record(
            a_benchmark(None, "no candidate was safe"),
            None,
            adapter_version=OLLAMA_ADAPTER_VERSION,
            d1_prompt_version=JUDGEMENT_PROMPT_VERSION,
            d3_prompt_version=JUDGEMENT_PROMPT_VERSION,
            schema_version=JUDGEMENT_SCHEMA_VERSION,
        )
        assert record["selection_result"] == "no accepted provider"
        assert record["selection_reason"] == "no candidate was safe"
        assert record["model_identifier"] is None

    def test_it_carries_every_field_the_stage_requires(self) -> None:
        winner = result("safe")
        winner = winner.model_copy(
            update={"identity": OllamaProvider(config(), transport=StubTransport()).identity}
        )
        record = build_freeze_record(
            a_benchmark("safe", "safe ranks first"),
            winner,
            adapter_version=OLLAMA_ADAPTER_VERSION,
            d1_prompt_version=JUDGEMENT_PROMPT_VERSION,
            d3_prompt_version=JUDGEMENT_PROMPT_VERSION,
            schema_version=JUDGEMENT_SCHEMA_VERSION,
        )
        for required in (
            "provider",
            "model_identifier",
            "model_version_or_digest",
            "quantisation",
            "d1_prompt_version",
            "d3_prompt_version",
            "schema_version",
            "repetition_policy",
            "sampling_parameters",
            "provider_adapter_version",
            "scientific_policy_hash",
            "benchmark_dataset_id",
            "selection_rule",
            "selection_result",
        ):
            assert required in record, required
        assert record["repetition_policy"] == {"repetitions": 3, "require_unanimous": True}

    def test_it_does_not_claim_to_be_the_final_release(self) -> None:
        record = build_freeze_record(
            a_benchmark("safe", "r"),
            result("safe"),
            adapter_version=OLLAMA_ADAPTER_VERSION,
            d1_prompt_version=JUDGEMENT_PROMPT_VERSION,
            d3_prompt_version=JUDGEMENT_PROMPT_VERSION,
            schema_version=JUDGEMENT_SCHEMA_VERSION,
        )
        assert record["is_final_system_release"] is False


# ======================================================================================
# DL-082: a provider answering `unknown` has added no coverage
# ======================================================================================


class TestAReturnedUnknownIsNotCoverage:
    """The harness must score an assisted `unknown` the way the pipeline treats it.

    `compare_dimension` maps an assisted state back through the versioned state policy and
    leaves the deterministic outcome untouched when it resolves to `unknown`. A benchmark that
    counted the same answer as a resolution — and, since the reference labels never say
    `unknown`, as a wrong-positive — would be out of step with the pipeline it measures.
    """

    @staticmethod
    def _run(state: str, gold: str) -> DimensionResult:
        from ovg_crf_mapper.evaluation.provider_benchmark import BenchmarkCase, run_candidate
        from ovg_crf_mapper.reference_model.loader import load_reference_model
        from ovg_crf_mapper.semantic_comparison.judgement_router import AssistancePolicy
        from ovg_crf_mapper.semantic_comparison.states import DimensionStatePolicy
        from tests.support.workbook import WORKBOOK_PATH

        reference_model = load_reference_model(WORKBOOK_PATH)
        item = next(iter(reference_model.items))
        pair = _pair_for(reference_model, item)
        answer = json.dumps(
            {
                "state": state,
                "concise_reason": "test double",
                "source_evidence": [{"side": "source", "attribute": "a", "quote": "q"}],
                "reference_evidence": [{"side": "reference", "attribute": "b", "quote": "q"}],
                "missing_information": [],
                "model_identifier": "some-model:8b",
                "prompt_version": JUDGEMENT_PROMPT_VERSION,
                "schema_version": JUDGEMENT_SCHEMA_VERSION,
                "referenced_standard_id": item.standard_id,
            }
        )
        provider = OllamaProvider(config(), transport=StubTransport(content=answer))
        request = JudgementRequest(
            dimension=DimensionId.D1,
            permitted_states=("different", "overlapping", "same", "source_narrower", "unknown"),
            evidence={"source_question_text": "Fever?"},
            question="q",
            occurrence_id=pair.occurrence_id,
            standard_id=item.standard_id,
            source_digest="src",
            reference_digest="ref",
            scientific_policy_hash="policy",
        )
        case = BenchmarkCase(
            case_id=f"{pair.occurrence_id}|{item.standard_id}",
            dimension=DimensionId.D1,
            request=request,
            gold_state=gold,
            pair=pair,
            baseline_relation=None,
            gold_relation=None,
        )
        from ovg_crf_mapper.contracts.validation import use_reference_model

        # The counterfactual rebuilds contracts, which need the model bound.
        with use_reference_model(reference_model):
            result = run_candidate(
                "c",
                provider,
                [case],
                model=reference_model,
                policy=AssistancePolicy(repetitions=1),
                state_policy=DimensionStatePolicy(),
            )
        return result.dimensions[0]

    def test_a_returned_unknown_is_not_counted_as_resolved(self) -> None:
        entry = self._run("unknown", gold="same")
        assert entry.resolved == 0
        assert entry.model_returned_unknown == 1
        assert entry.unknowns == 1

    def test_a_returned_unknown_is_not_a_wrong_positive(self) -> None:
        """It agreed with the deterministic comparator. Disagreeing with the reference about a
        case nobody resolved is not a positive claim."""
        entry = self._run("unknown", gold="same")
        assert entry.wrong_positive_states == 0
        assert entry.confusion == {}

    def test_a_real_state_is_still_counted(self) -> None:
        entry = self._run("same", gold="same")
        assert entry.resolved == 1
        assert entry.agreed == 1
        assert entry.model_returned_unknown == 0

    def test_a_wrong_real_state_is_still_a_wrong_positive(self) -> None:
        entry = self._run("different", gold="same")
        assert entry.resolved == 1
        assert entry.wrong_positive_states == 1
        assert entry.confusion == {"different->same": 1}
