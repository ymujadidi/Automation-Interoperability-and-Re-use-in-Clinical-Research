"""Unit tests for the supplementary Ch5 LLM experiment. Synthetic fixtures only."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from ch5_llm_semantics.config import Condition, ExperimentConfig
from ch5_llm_semantics.errors import AuthorisationError, FreezeError, UnavailableAdapterError
from ch5_llm_semantics.fixtures import make_occurrence, synthetic_bundle
from ch5_llm_semantics.freeze import load_approval, verify_freeze, write_freeze
from ch5_llm_semantics.instrument import load_instrument
from ch5_llm_semantics.ledger import RunLedger
from ch5_llm_semantics.metrics import analyse_run, bootstrap_lineages, paired_contrast
from ch5_llm_semantics.predicates import apply_predicates, validate_instrument_output
from ch5_llm_semantics.projections import (
    build_inventory,
    parity_report,
    render_arm,
    wording_from_occurrence,
)
from ch5_llm_semantics.prompts import build_request
from ch5_llm_semantics.providers import (
    MockProvider,
    OpenAIProvider,
    json_schema,
    parse_response_text,
)
from ch5_llm_semantics.runner import MAX_TRANSIENT_RETRIES, execute_schedule
from ch5_llm_semantics.schedule import ScheduledUnit, build_schedule
from ch5_llm_semantics.schemas import (
    AssessmentResponse,
    D4qWrapper,
    DimensionOutput,
    ExecutionStatus,
    ReferenceRecord,
    TransportStatus,
)
from ch5_llm_semantics.source_adapter import import_authorised_package
from ovg_crf_mapper.contracts.enums import ApplicabilityEvidenceStatus
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import DerivationStatus
from ovg_crf_mapper.provenance.hashing import hash_mapping
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def occ(bound_model):
    return make_occurrence(applicability="[fever] = '1'")


class TestJoins:
    def test_unique_pair_ids(self, bound_model):
        a, _ = synthetic_bundle(make_occurrence(occurrence_id="a"), pair_id="p1")
        b, _ = synthetic_bundle(make_occurrence(occurrence_id="b", component_id="x"), pair_id="p2")
        assert a.pair_id != b.pair_id
        assert a.candidate["standard_id"]

    def test_missing_version_is_recorded(self, bound_model):
        bundle, _ = synthetic_bundle(make_occurrence(), pair_id="p")
        assert bundle.source_version == "synthetic-1"

    def test_ambiguous_parent_names_are_listed_not_guessed(self, occ):
        facts = build_inventory(occ, parent_wording_by_component={})
        parents = [f for f in facts if f.property == "parent_wording"]
        assert parents[0].availability == "unavailable"


class TestProjections:
    def test_fs_parity_and_w_restriction(self, occ):
        inv_facts = build_inventory(
            occ, parent_wording_by_component={"fever": "Has the participant had fever?"}
        )
        from ch5_llm_semantics.projections import FactInventory

        inventory = FactInventory(inv_facts)
        w = render_arm(inventory, Condition.W)
        f = render_arm(inventory, Condition.F)
        s = render_arm(inventory, Condition.S)
        assert parity_report(f, s)["equal"]
        assert "source_form" not in w.text
        assert "response_options" not in w.text
        assert "synthetic_form" not in w.text
        assert "Vitals" not in w.text
        assert "source_locator" not in w.text
        assert json.loads(w.text)["wording"] == "Temperature"

    def test_wording_already_present_is_not_stripped(self, bound_model):
        occ = make_occurrence(wording="Temperature on Screening form")
        text, avail = wording_from_occurrence(occ)
        assert "Screening" in (text or "")
        assert avail == "present"

    def test_gold_notes_do_not_change_hashes(self, occ):
        a, ia = synthetic_bundle(occ, pair_id="p", gold_notes={"gold": "conformsTo", "stratum": "x"})
        b, ib = synthetic_bundle(occ, pair_id="p", gold_notes={"gold": "doesNotMatch"})
        assert ia.hash() == ib.hash()
        assert a.renderings["W"].rendering_hash == b.renderings["W"].rendering_hash
        assert a.renderings["F"].rendering_hash == b.renderings["F"].rendering_hash
        prompt_a = hash_mapping({"w": a.renderings["W"].text, "candidate": a.candidate})
        prompt_b = hash_mapping({"w": b.renderings["W"].text, "candidate": b.candidate})
        assert prompt_a == prompt_b

    def test_missing_evidence_is_not_none_encoded(self, bound_model):
        occ = make_occurrence(applicability=None)
        facts = {f.property: f for f in build_inventory(occ)}
        assert facts["applicability_evidence_status"].availability == "unavailable"
        assert facts["applicability_evidence_status"].value is None
        occ2 = make_occurrence(
            applicability=None,
            applicability_status=ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES,
        )
        facts2 = {f.property: f for f in build_inventory(occ2)}
        assert facts2["applicability_evidence_status"].availability == "examined_empty"
        assert facts2["applicability_evidence_status"].value == "none_encoded_in_supplied_sources"

    def test_platform_behaviour_is_not_a_constraint(self, bound_model):
        occ = make_occurrence(display_status="hidden")
        facts = [f for f in build_inventory(occ) if f.property == "platform_display_status"]
        assert facts[0].evidence_category == "platform_behaviour"
        assert facts[0].value == "hidden"


def _response(states: dict[str, str | None], *, invoke_d4q: bool | None = None) -> AssessmentResponse:
    d4 = states.get("D4", "unknown")
    if invoke_d4q is None:
        invoke_d4q = d4 == "incompatible"
    dims = []
    for name in ("D1", "D2", "D3", "D4", "D4q", "D5", "D6"):
        if name == "D4q":
            dims.append(
                DimensionOutput(
                    dimension="D4q",
                    invocation=D4qWrapper.INVOKED if invoke_d4q else D4qWrapper.NOT_INVOKED,
                    state=states.get("D4q") if invoke_d4q else None,
                    evidence_category="test",
                    fact_refs=("f_0001",),
                    justification="fixture",
                )
            )
        else:
            dims.append(
                DimensionOutput(
                    dimension=name,
                    state=str(states.get(name) or "unknown"),
                    evidence_category="test",
                    fact_refs=("f_0001",),
                    justification="fixture",
                )
            )
    return AssessmentResponse(dimensions=tuple(dims))


@pytest.fixture(scope="module")
def loaded_model():
    return load_reference_model(WORKBOOK_PATH)


class TestD4qAndPredicates:
    def test_invocation_mismatch_is_instrument_failure(self, loaded_model):
        response = _response({"D4": "incompatible", "D4q": "yes"}, invoke_d4q=False)
        assert (
            validate_instrument_output(
                response, d4q_trigger_state="incompatible", visible_fact_ids=("f_0001",)
            )
            is ExecutionStatus.INSTRUMENT_OUTPUT_FAILURE
        )

    def test_invalid_fact_pointer(self):
        response = _response({"D1": "same"})
        assert (
            validate_instrument_output(
                response, d4q_trigger_state="incompatible", visible_fact_ids=()
            )
            is ExecutionStatus.INVALID_EVIDENCE_POINTER
        )

    def test_all_unknown_is_valid_abstention(self, loaded_model):
        with use_reference_model(loaded_model):
            outcome = apply_predicates(
                _response({}),
                model=loaded_model,
                occurrence_id="o",
                target_standard_id=next(iter(loaded_model.items)).standard_id,
                d4q_trigger_state="incompatible",
                visible_fact_ids=("f_0001",),
            )
        assert outcome.status is ExecutionStatus.VALID
        assert outcome.derivation is not None
        assert outcome.derivation.derivation_status in {
            DerivationStatus.ABSTAINED,
            DerivationStatus.FRAMEWORK_GAP,
        }

    def test_decisive_mismatch_branch(self, loaded_model):
        states = {
            "D1": "different",
            "D2": "same",
            "D3": "compatible",
            "D4": "incompatible",
            "D4q": "yes",
            "D5": "same",
            "D6": "same",
        }
        with use_reference_model(loaded_model):
            outcome = apply_predicates(
                _response(states),
                model=loaded_model,
                occurrence_id="o",
                target_standard_id=next(iter(loaded_model.items)).standard_id,
                d4q_trigger_state="incompatible",
                visible_fact_ids=("f_0001",),
            )
        assert outcome.derivation is not None
        assert outcome.derivation.correspondence.relation == "doesNotMatch"

    def test_missing_model_blocks_real_derivation(self):
        with pytest.raises(UnavailableAdapterError):
            apply_predicates(
                _response({}),
                model=None,
                occurrence_id="o",
                target_standard_id="x",
                d4q_trigger_state="incompatible",
                visible_fact_ids=("f_0001",),
            )


class TestMetrics:
    def _pred(self, pair: str, relation: str | None, status: str = "valid") -> dict:
        return {
            "pair_id": pair,
            "condition": "W",
            "model_revision": "mock",
            "repetition": 0,
            "predicate": {"status": status, "relation": relation, "decision_outcome": "assert" if relation else "abstain"},
        }

    def test_zero_denominator_is_null_not_zero(self):
        refs = [
            ReferenceRecord(
                pair_id="a",
                evidence_scope="full",
                dimensions={},
                d4q_invocation="not_invoked",
                derived_outcome=None,
                decision_outcome="abstain",
                freeze_hash="x",
            )
        ]
        metrics = {m.name: m for m in analyse_run(
            [self._pred("a", None)],
            refs,
            model="mock",
            condition="W",
            repetition=0,
            scheduled_pair_ids=["a"],
            reference_scope="wording",
            w_relative_available=False,
        )}
        assert metrics["conformsTo_recall"].estimable is False
        assert metrics["conformsTo_recall"].value is None
        assert metrics["abstention_sensitivity"].estimable is False

    def test_w_guess_versus_justified_abstention(self):
        refs = [
            ReferenceRecord(
                pair_id="guess",
                evidence_scope="full",
                dimensions={},
                d4q_invocation="not_invoked",
                derived_outcome="doesNotMatch",
                decision_outcome="assert",
                freeze_hash="x",
            ),
            ReferenceRecord(
                pair_id="guess",
                evidence_scope="wording",
                dimensions={},
                d4q_invocation="not_invoked",
                derived_outcome=None,
                decision_outcome="abstain",
                freeze_hash="x",
            ),
        ]
        metrics = {m.name: m for m in analyse_run(
            [self._pred("guess", "doesNotMatch")],
            refs,
            model="mock",
            condition="W",
            repetition=0,
            scheduled_pair_ids=["guess"],
            reference_scope="wording",
            w_relative_available=True,
        )}
        assert metrics["primary_determinate_recovery_vs_Y_full"].numerator == 1
        assert metrics["full_correct_but_unsupported_by_arm_reference"].numerator == 1

    def test_paired_contrast_keeps_failures(self):
        refs = [
            ReferenceRecord(
                pair_id="p",
                evidence_scope="full",
                dimensions={},
                d4q_invocation="not_invoked",
                derived_outcome="doesNotMatch",
                decision_outcome="assert",
                freeze_hash="x",
            )
        ]
        preds = [
            {
                "pair_id": "p",
                "condition": "S",
                "model_revision": "m",
                "repetition": 0,
                "predicate": {"status": "valid", "relation": "doesNotMatch", "decision_outcome": "assert"},
            },
            {
                "pair_id": "p",
                "condition": "W",
                "model_revision": "m",
                "repetition": 0,
                "predicate": {"status": "schema_failure", "relation": None, "decision_outcome": None},
            },
        ]
        contrast = paired_contrast(
            preds, refs, model="m", left="S", right="W", repetition=0, scheduled_pair_ids=["p"]
        )
        assert contrast["improved"] == ["p"]

    def test_bootstrap_resamples_lineages(self):
        seen: list[tuple[str, ...]] = []

        def compute(members: tuple[str, ...]) -> int:
            seen.append(members)
            return len(members)

        result = bootstrap_lineages(
            {"L1": ("a", "b"), "L2": ("c",)},
            compute,
            seed=1,
            resamples=20,
        )
        assert result["n_groups"] == 2
        assert all(set(group) <= {"a", "b", "c"} for group in seen)
        assert any(group.count("a") + group.count("b") in {0, 2, 4} for group in seen)


class TestRunnerAndFreeze:
    def _config(self) -> ExperimentConfig:
        return ExperimentConfig.model_validate(
            {
                "dataset_mode": "new_challenge",
                "experiment_id": "ch5_llm_semantics_new_challenge_v1",
                "models": [{"provider": "mock", "requested_id": "mock", "display_name": "mock"}],
                "reference_version": "t",
                "framework_version": "t",
                "software_version": "t",
                "pair_manifest_path": Path("x"),
            }
        )

    def test_resume_does_not_duplicate(self, tmp_path: Path, bound_model):
        bundle, _ = synthetic_bundle(make_occurrence(), pair_id="p")
        config = self._config()
        units = build_schedule(config, [bundle], run_id="r1", model_revisions=["mock"])
        instrument = load_instrument(WORKBOOK_PATH, d4q_trigger_state="incompatible")
        with use_reference_model(instrument.model):
            requests = {}
            for unit in units:
                requests[unit.unit_id] = build_request(
                    pair_id=unit.pair_id,
                    condition=Condition(unit.condition),
                    model_revision=unit.model_revision,
                    repetition=unit.repetition,
                    rendering=bundle.renderings[unit.condition],
                    candidate=bundle.candidate,
                    instrument=instrument,
                    source_hash="s",
                    reference_hash="r",
                )
            ledger = RunLedger(tmp_path / "ledger.sqlite3")
            execute_schedule(
                config=config,
                run_id="r1",
                units=units,
                requests=requests,
                bundles={"p": bundle},
                ledger=ledger,
                provider=MockProvider(),
                execute=False,
                approval=None,
                model=instrument.model,
                live=False,
            )
            first = ledger.counts("r1")
            execute_schedule(
                config=config,
                run_id="r1",
                units=units,
                requests=requests,
                bundles={"p": bundle},
                ledger=ledger,
                provider=MockProvider(),
                execute=False,
                approval=None,
                model=instrument.model,
                live=False,
            )
            assert ledger.counts("r1") == first

    def test_cache_is_unit_specific(self, tmp_path: Path):
        ledger = RunLedger(tmp_path / "l.sqlite3")
        u0 = ScheduledUnit(
            run_id="r", model_revision="m", pair_id="p", condition="W", repetition=0, input_hash="h", lineage_id=None
        )
        u1 = ScheduledUnit(
            run_id="r", model_revision="m", pair_id="p", condition="W", repetition=1, input_hash="h", lineage_id=None
        )
        ledger.record_attempt(
            u0,
            status="completed",
            attempt=1,
            response_hash="a",
            usage={},
            error=None,
            started_at=None,
            ended_at=None,
            payload={"run_id": "r"},
        )
        assert ledger.completed(u0)
        assert not ledger.completed(u1)

    def test_freeze_tamper_detected(self, tmp_path: Path):
        approval_path = tmp_path / "a.json"
        approval_path.write_text(
            json.dumps(
                {
                    "identity": "tester@local",
                    "timestamp": "2026-09-09T00:00:00Z",
                    "scope": ["freeze"],
                    "live_execution": False,
                }
            ),
            encoding="utf-8",
        )
        config = self._config()
        path = tmp_path / "frozen.json"
        write_freeze(path, config=config, contents={"prompt": "v1"}, approval=load_approval(approval_path))
        tampered = json.loads(path.read_text(encoding="utf-8"))
        tampered["contents"]["prompt"] = "v2"
        path.write_text(json.dumps(tampered), encoding="utf-8")
        with pytest.raises(FreezeError, match="hash"):
            verify_freeze(path)

    def test_live_openai_refused_without_approval(self):
        from ch5_llm_semantics.config import ModelCandidate, ProviderKind
        from ch5_llm_semantics.schemas import ArmRendering, AssessmentRequest

        p = OpenAIProvider(
            ModelCandidate(
                provider=ProviderKind.OPENAI,
                requested_id="gpt-5.4-2026-03-05",
                display_name="x",
                local=False,
            ),
            live=False,
        )
        req = AssessmentRequest(
            pair_id="p",
            condition=Condition.W,
            model_revision="m",
            repetition=0,
            prompt_version="v",
            schema_version="v",
            source_projection=ArmRendering(
                condition=Condition.W,
                text="{}",
                fact_ids=(),
                field_manifest=(),
                character_count=2,
                token_count_estimate=1,
                rendering_hash="h",
            ),
            reference_candidate={},
            instrument={},
            visible_fact_ids=(),
            request_hash="h",
            source_hash="s",
            reference_hash="r",
        )
        with pytest.raises(AuthorisationError):
            p.assess(req)
        assert MAX_TRANSIENT_RETRIES == 2
        assert json_schema()["type"] == "object"
        assert TransportStatus.OK.value == "ok"


class TestMalformedDistinctFromAbstention:
    def test_relation_token_rejected(self):
        with pytest.raises(ValueError, match="correspondence relation"):
            parse_response_text(json.dumps({"dimensions": [], "note": "conformsTo"}))

    def test_duplicate_dimension_rejected(self):
        with pytest.raises(ValueError, match="required dimension"):
            AssessmentResponse(
                dimensions=(
                    DimensionOutput(dimension="D1", state="same", fact_refs=(), justification="x"),
                )
                * 7
            )


class TestIsolation:
    def test_production_does_not_import_the_experiment(self):
        source_root = ROOT / "src" / "ovg_crf_mapper"
        offenders = []
        for path in source_root.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            names: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names.add(node.module)
            if any(name == "ch5_llm_semantics" or name.startswith("ch5_llm_semantics.") for name in names):
                offenders.append(str(path.relative_to(source_root)))
        assert offenders == []

    def test_modes_do_not_fallback(self):
        with pytest.raises(ValueError, match="experiment_id"):
            ExperimentConfig.model_validate(
                {
                    "dataset_mode": "legacy_development",
                    "experiment_id": "ch5_llm_semantics_new_challenge_v1",
                    "models": [{"provider": "mock", "requested_id": "mock", "display_name": "m"}],
                    "reference_version": "t",
                    "framework_version": "t",
                    "software_version": "t",
                    "pair_manifest_path": Path("x"),
                }
            )
        with pytest.raises(ValueError, match="experiment_id"):
            ExperimentConfig.model_validate(
                {
                    "dataset_mode": "legacy_reviewed_reanalysis",
                    "experiment_id": "ch5_llm_semantics_legacy_development_v1",
                    "models": [{"provider": "mock", "requested_id": "mock", "display_name": "m"}],
                    "reference_version": "t",
                    "framework_version": "t",
                    "software_version": "t",
                    "pair_manifest_path": Path("x"),
                }
            )


class TestSourceAllowlist:
    def test_path_outside_allowlist_is_blocked(self, tmp_path: Path):
        from tests.support.fake_validator import FakeReferenceModelValidator

        with pytest.raises(UnavailableAdapterError):
            import_authorised_package(
                platform="redcap",
                crf_path=tmp_path / "nope.csv",
                authorised_roots=(tmp_path / "allowed",),
                model=FakeReferenceModelValidator(),  # type: ignore[arg-type]
            )
