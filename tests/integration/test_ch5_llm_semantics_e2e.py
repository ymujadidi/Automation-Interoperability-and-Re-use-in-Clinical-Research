"""Offline end-to-end: prepare, review import, freeze, mock run, score, report."""

from __future__ import annotations

import json
from pathlib import Path

from ch5_llm_semantics import PACKAGE_VERSION
from ch5_llm_semantics.config import Condition, ExperimentConfig
from ch5_llm_semantics.fixtures import make_occurrence, synthetic_bundle
from ch5_llm_semantics.freeze import load_approval, write_freeze
from ch5_llm_semantics.instrument import load_instrument
from ch5_llm_semantics.ledger import RunLedger
from ch5_llm_semantics.metrics import analyse_run
from ch5_llm_semantics.prompts import build_request
from ch5_llm_semantics.providers import MockProvider
from ch5_llm_semantics.reference import export_review, import_reference
from ch5_llm_semantics.reports import write_reports
from ch5_llm_semantics.runner import execute_schedule, write_run_only_bundle
from ch5_llm_semantics.schedule import build_schedule
from ch5_llm_semantics.schemas import ReferenceRecord, RunState
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH


def test_offline_e2e_is_labelled_synthetic(tmp_path: Path) -> None:
    model = load_reference_model(WORKBOOK_PATH)
    instrument = load_instrument(WORKBOOK_PATH, d4q_trigger_state="incompatible")
    with use_reference_model(model):
        bundle, _ = synthetic_bundle(make_occurrence(), pair_id="e2e-1")
        bundles = [bundle]
        write_run_only_bundle(tmp_path, bundles)
        review_dir = tmp_path / "review"
        export_review(bundles, scope="full", out_dir=review_dir, instrument=instrument.prompt_instrument())
        csv_path = review_dir / "review_full.csv"
        text = csv_path.read_text(encoding="utf-8")
        assert "D1" in text
        # judgement cells start blank
        assert ",conformsTo" not in text
        imported = import_reference(
            csv_path,
            mapping_path=review_dir / "blind_map_full.json",
            evidence_scope="full",
        )
        assert imported[0].derived_outcome is None

        config = ExperimentConfig.model_validate(
            {
                "dataset_mode": "new_challenge",
                "experiment_id": "ch5_llm_semantics_new_challenge_v1",
                "models": [{"provider": "mock", "requested_id": "mock", "display_name": "mock"}],
                "reference_version": "e2e",
                "framework_version": model.binding.framework_version,
                "software_version": PACKAGE_VERSION,
                "pair_manifest_path": tmp_path / "inference_bundles.json",
            }
        )
        approval_path = tmp_path / "approval.json"
        approval_path.write_text(
            json.dumps(
                {
                    "identity": "e2e@local",
                    "timestamp": "2026-09-09T00:00:00Z",
                    "scope": ["freeze"],
                    "live_execution": False,
                }
            ),
            encoding="utf-8",
        )
        freeze_path = tmp_path / "frozen.json"
        write_freeze(
            freeze_path,
            config=config,
            contents={"n_pairs": 1, "synthetic": True},
            approval=load_approval(approval_path),
        )
        units = build_schedule(config, bundles, run_id="e2e", model_revisions=["mock"])
        requests = {
            unit.unit_id: build_request(
                pair_id=unit.pair_id,
                condition=Condition(unit.condition),
                model_revision=unit.model_revision,
                repetition=unit.repetition,
                rendering=bundle.renderings[unit.condition],
                candidate=bundle.candidate,
                instrument=instrument,
                source_hash=bundle.inventory_hash,
                reference_hash="r",
            )
            for unit in units
        }
        ledger = RunLedger(tmp_path / "ledger.sqlite3")
        execute_schedule(
            config=config,
            run_id="e2e",
            units=units,
            requests=requests,
            bundles={"e2e-1": bundle},
            ledger=ledger,
            provider=MockProvider(),
            execute=False,
            approval=None,
            model=model,
            live=False,
        )
        ledger.set_state("e2e", RunState.PREDICTIONS_LOCKED.value)
        refs = [
            ReferenceRecord(
                pair_id="e2e-1",
                evidence_scope="full",
                dimensions={},
                d4q_invocation="not_invoked",
                derived_outcome="doesNotMatch",
                decision_outcome="assert",
                freeze_hash="e2e",
            )
        ]
        metrics = analyse_run(
            ledger.load_predictions("e2e"),
            refs,
            model="mock",
            condition="W",
            repetition=0,
            scheduled_pair_ids=["e2e-1"],
            reference_scope="full",
            w_relative_available=False,
        )
        write_reports(
            tmp_path / "report",
            run_id="e2e",
            executed=True,
            synthetic=True,
            metrics=metrics,
            extras={},
        )
        report = (tmp_path / "report" / "report.md").read_text(encoding="utf-8")
        assert "SYNTHETIC DEMONSTRATION" in report
        assert "not empirical" in report.lower() or "SYNTHETIC" in report


def test_report_before_execution_is_not_run(tmp_path: Path) -> None:
    from ch5_llm_semantics.reports import write_reports

    write_reports(tmp_path / "out", run_id="none", executed=False, synthetic=False, metrics=[], extras={})
    text = (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    assert "NOT RUN" in text
