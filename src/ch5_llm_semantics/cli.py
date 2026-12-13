"""Command-line interface. All documented commands are real."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from ch5_llm_semantics import PACKAGE_VERSION
from ch5_llm_semantics.audit import run_audit
from ch5_llm_semantics.config import (
    Condition,
    DatasetMode,
    ExperimentConfig,
    ProviderKind,
    load_config,
)
from ch5_llm_semantics.errors import ExperimentError, UnavailableAdapterError
from ch5_llm_semantics.execution_environment import (
    EDITOR_LIVE_RUN_REFUSAL,
    inspect_execution_environment,
)
from ch5_llm_semantics.fidelity import (
    DIAGNOSTIC_CASE_IDS,
    FidelityStatus,
    audit_input_fidelity,
    load_historical_evidence_packets,
    load_source_join_map,
    write_fidelity_audit,
    write_fidelity_value_trace,
)
from ch5_llm_semantics.fixtures import make_occurrence, synthetic_bundle
from ch5_llm_semantics.freeze import (
    current_code_snapshot,
    evaluate_freeze_prerequisites,
    load_approval,
    write_freeze,
)
from ch5_llm_semantics.instrument import load_instrument
from ch5_llm_semantics.ledger import RunLedger
from ch5_llm_semantics.metrics import analyse_retrospective_run, analyse_run
from ch5_llm_semantics.projections import parity_report
from ch5_llm_semantics.prompts import SCHEMA_VERSION, build_request
from ch5_llm_semantics.providers import MockProvider
from ch5_llm_semantics.reference import (
    export_review,
    import_classification_reference,
    import_reference,
    load_restricted_pair_annotations,
    load_selection_manifest,
)
from ch5_llm_semantics.reports import write_reports
from ch5_llm_semantics.reviewer_outcomes import (
    derive_joint_outcomes,
    derive_reviewer_streams,
    write_reviewer_outcomes,
)
from ch5_llm_semantics.runner import execute_schedule, write_run_only_bundle
from ch5_llm_semantics.schedule import build_schedule
from ch5_llm_semantics.schemas import InferenceBundle, ReferenceRecord, RunState
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.provenance.hashing import hash_mapping

EXIT_OK = 0
EXIT_INPUT = 1
EXIT_NOT_IMPLEMENTED = 3

#: The workbook the offline demonstration reads unless another is given. The reference
#: model is an external input and is not distributed with this repository, so running the
#: demonstration means supplying either the authorised workbook or a synthetic stand-in
#: from ``scripts/make_synthetic_workbook.py``. See DATA_AVAILABILITY.md.
DEMO_WORKBOOK = Path("OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx")

_RESTRICTED_NOTE = (
    "Run this command locally, in an environment authorised for restricted files. "
    "Ignore files are not a security boundary."
)


def build_parser() -> argparse.ArgumentParser:
    config_parent = argparse.ArgumentParser(add_help=False)
    config_parent.add_argument("--config", dest="config_path")
    parser = argparse.ArgumentParser(prog="ch5_llm_semantics")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("audit", parents=[config_parent])
    sub.add_parser("prepare", parents=[config_parent])
    export = sub.add_parser("export-review", parents=[config_parent])
    export.add_argument("--scope", choices=("wording", "full"), required=True)
    export.add_argument("--out", required=True)
    imported = sub.add_parser("import-reference", parents=[config_parent])
    imported.add_argument("--manifest")
    imported.add_argument("--restricted-dir")
    imported.add_argument(
        "--format",
        choices=("blinded-csv", "restricted-reviewer-jsonl"),
        default=None,
    )
    prepare_ref = sub.add_parser("prepare-reviewer-outcomes", parents=[config_parent])
    prepare_ref.add_argument("--restricted-dir", required=True)
    prepare_ref.add_argument("--out")
    fidelity = sub.add_parser("check-input-fidelity", parents=[config_parent])
    fidelity.add_argument("--join-map", required=True)
    fidelity.add_argument("--review-packets", required=True)
    fidelity.add_argument("--occurrences-json", required=True)
    fidelity.add_argument("--out", required=True)
    trace = sub.add_parser("trace-input-fidelity", parents=[config_parent])
    trace.add_argument("--restricted-dir", required=True)
    trace.add_argument("--work-dir")
    trace.add_argument("--join-map")
    trace.add_argument("--out")
    trace.add_argument(
        "--analysis-id",
        action="append",
        dest="analysis_ids",
        help="Repeatable. Defaults to the four representative diagnostic IDs.",
    )
    sub.add_parser("prepare-authorised-sources", parents=[config_parent])
    verify_provider = sub.add_parser("verify-provider", parents=[config_parent])
    verify_provider.add_argument("--provider", default="ollama")
    verify_provider.add_argument(
        "--synthetic-only",
        action="store_true",
        help="Required. Forbids research payloads.",
    )
    verify_provider.add_argument(
        "--synthetic-inference",
        action="store_true",
        help="Run one synthetic /api/chat assessment. Does not enable research inference.",
    )
    sub.add_parser("validate", parents=[config_parent])
    sub.add_parser("plan", parents=[config_parent])
    sub.add_parser("diagnose-run-guard", parents=[config_parent])
    pilot = sub.add_parser("pilot", parents=[config_parent])
    pilot.add_argument("--provider", default="mock")
    freeze = sub.add_parser("freeze", parents=[config_parent])
    freeze.add_argument("--approval", required=True)
    run = sub.add_parser("run", parents=[config_parent])
    run.add_argument("--manifest", required=True)
    run.add_argument("--execute", action="store_true")
    run.add_argument("--authorisation", required=True)
    run.add_argument(
        "--diagnose-guard",
        action="store_true",
        help="Print the live-run guard decision and booleans. Sends no experiment inputs.",
    )
    resume = sub.add_parser("resume", parents=[config_parent])
    resume.add_argument("--run", dest="run_id", required=True)
    resume.add_argument("--execute", action="store_true")
    resume.add_argument("--authorisation", required=True)
    lock = sub.add_parser("lock-predictions", parents=[config_parent])
    lock.add_argument("--run", dest="run_id", required=True)
    analyse = sub.add_parser("analyse", parents=[config_parent])
    analyse.add_argument("--run", dest="run_id", required=True)
    analyse.add_argument("--reference")
    analyse.add_argument("--reviewer-outcomes-dir")
    report = sub.add_parser("report", parents=[config_parent])
    report.add_argument("--run", dest="run_id", required=True)
    demo = sub.add_parser("demo", parents=[config_parent])
    # The reference model workbook is an external input and is not distributed, so the
    # offline demonstration takes the path to one. The default is unchanged from the
    # path this command has always read, so behaviour is identical when it is omitted.
    demo.add_argument("--workbook", dest="workbook", type=Path, default=DEMO_WORKBOOK)
    return parser


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    stream = out or sys.stdout
    try:
        return _dispatch(args, stream)
    except ExperimentError as error:
        print(str(error), file=sys.stderr)
        return EXIT_INPUT


def _config(args: argparse.Namespace) -> ExperimentConfig:
    path = getattr(args, "config_path", None) or "experiments/ch5_llm_semantics/experiment.yaml"
    return load_config(path)


def _root() -> Path:
    return Path.cwd()


def _dispatch(args: argparse.Namespace, stream: TextIO) -> int:
    command = args.command
    if command == "demo":
        return _demo(stream, workbook=getattr(args, "workbook", DEMO_WORKBOOK))
    config = _config(args)
    if command == "audit":
        report = run_audit(config, repo_root=_root())
        stream.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
        return EXIT_OK
    if command == "prepare":
        return _prepare(config, stream)
    if command == "export-review":
        print(_RESTRICTED_NOTE, file=sys.stderr)
        bundles = _load_bundles(config)
        instrument = _try_instrument(config)
        export_review(
            bundles,
            scope=args.scope,
            out_dir=Path(args.out),
            instrument=instrument.prompt_instrument() if instrument else {},
        )
        stream.write(f"wrote blinded review files under {args.out}\n")
        return EXIT_OK
    if command == "import-reference":
        print(_RESTRICTED_NOTE, file=sys.stderr)
        return _import_reference(config, args, stream)
    if command == "prepare-reviewer-outcomes":
        print(_RESTRICTED_NOTE, file=sys.stderr)
        return _prepare_reviewer_outcomes(config, Path(args.restricted_dir), args.out, stream)
    if command == "check-input-fidelity":
        print(_RESTRICTED_NOTE, file=sys.stderr)
        return _check_fidelity(args, stream)
    if command == "trace-input-fidelity":
        print(_RESTRICTED_NOTE, file=sys.stderr)
        return _trace_fidelity(config, args, stream)
    if command == "prepare-authorised-sources":
        return _prepare_authorised_sources(config, stream)
    if command == "verify-provider":
        return _verify_provider(config, args, stream)
    if command == "validate":
        return _validate(config, stream)
    if command == "plan":
        return _plan(config, stream)
    if command == "diagnose-run-guard":
        return _diagnose_run_guard(config, stream)
    if command == "pilot":
        if args.provider != "mock":
            print("pilot currently exercises the mock provider only", file=sys.stderr)
            return EXIT_INPUT
        return _demo(stream)
    if command == "freeze":
        approval = load_approval(Path(args.approval))
        bundles = _load_bundles(config)
        digest = write_freeze(
            config.work_dir / "frozen_manifest.json",
            config=config,
            contents=_freeze_contents(config, bundles),
            approval=approval,
        )
        stream.write(f"frozen hash={digest}\n")
        return EXIT_OK
    if command in {"run", "resume"}:
        return _run_or_resume(config, args, stream)
    if command == "lock-predictions":
        ledger = RunLedger(config.work_dir / "ledger.sqlite3")
        ledger.set_state(args.run_id, RunState.PREDICTIONS_LOCKED.value)
        stream.write(f"{args.run_id} -> predictions_locked\n")
        return EXIT_OK
    if command == "analyse":
        print(_RESTRICTED_NOTE, file=sys.stderr)
        return _analyse(config, args, stream)
    if command == "report":
        out = config.work_dir / args.run_id
        write_reports(
            out, run_id=args.run_id, executed=False, synthetic=False, metrics=[], extras={}
        )
        stream.write(f"wrote not-run report under {out}\n")
        return EXIT_OK
    return EXIT_NOT_IMPLEMENTED


def _import_reference(config: ExperimentConfig, args: argparse.Namespace, stream: TextIO) -> int:
    fmt = args.format
    if args.restricted_dir:
        fmt = fmt or "restricted-reviewer-jsonl"
        return _prepare_reviewer_outcomes(config, Path(args.restricted_dir), None, stream)
    if not args.manifest:
        stream.write("import-reference requires --manifest or --restricted-dir\n")
        return EXIT_INPUT
    fmt = fmt or "blinded-csv"
    if fmt != "blinded-csv":
        stream.write("blinded-csv import requires --manifest\n")
        return EXIT_INPUT
    manifest = Path(args.manifest)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    records = import_reference(
        Path(payload["csv"]),
        mapping_path=Path(payload["mapping"]),
        evidence_scope=payload["evidence_scope"],
    )
    dest = config.work_dir / "imported_reference.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        json.dumps([row.model_dump(mode="json") for row in records], indent=2) + "\n",
        encoding="utf-8",
    )
    stream.write(f"imported {len(records)} reference rows\n")
    return EXIT_OK


def _prepare_reviewer_outcomes(
    config: ExperimentConfig,
    restricted_dir: Path,
    out: str | None,
    stream: TextIO,
) -> int:
    if config.dataset_mode is not DatasetMode.LEGACY_REVIEWED_REANALYSIS:
        stream.write(
            "prepare-reviewer-outcomes is for legacy_reviewed_reanalysis only; "
            "it does not change new_challenge or Stage D\n"
        )
        return EXIT_INPUT
    pair_path = restricted_dir / "pair_annotations_by_reviewer.jsonl"
    selection_path = config.selection_manifest_path or (
        restricted_dir / "retrospective_selection_manifest.json"
    )
    records = load_restricted_pair_annotations(pair_path)
    selected = None
    if selection_path.is_file():
        selected = list(load_selection_manifest(selection_path)["core_pair_ids"])
    instrument = load_instrument(
        config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
    )
    from ovg_crf_mapper.provenance.hashing import hash_file

    with use_reference_model(instrument.model):
        streams = derive_reviewer_streams(
            records,
            model=instrument.model,
            d4q_trigger_state=config.d4q_trigger_state,
            freeze_hash=hash_file(pair_path),
            selected_ids=selected,
        )
    joint, disagreements = derive_joint_outcomes(streams["A"], streams["B"])
    dest = Path(out) if out else config.work_dir / "reviewer_outcomes"
    write_reviewer_outcomes(
        dest,
        streams=streams,
        joint=joint,
        disagreements=disagreements,
        selected_n=len(selected or []),
        prepared_n=len(streams["A"]),
    )
    occ_path = restricted_dir / "occurrence_annotations_by_reviewer.jsonl"
    if occ_path.is_file() and config.secondary_classification_requested:
        occ_selected = None
        if selection_path.is_file():
            occ_selected = set(
                load_selection_manifest(selection_path).get("secondary_occurrence_ids") or []
            )
        classification = import_classification_reference(occ_path, selected_ids=occ_selected)
        (dest / "classification_references.json").write_text(
            json.dumps([row.model_dump(mode="json") for row in classification], indent=2) + "\n",
            encoding="utf-8",
        )
    stream.write(
        json.dumps(
            {
                "reviewer_a": len(streams["A"]),
                "reviewer_b": len(streams["B"]),
                "joint_outcome_agreement": len(joint),
                "reference_disagreements": len(disagreements),
                "out": str(dest),
                "secondary_classification": "imported_not_executed"
                if config.secondary_classification_requested
                else "not_requested",
            },
            indent=2,
        )
        + "\n"
    )
    return EXIT_OK


def _prepare_authorised_sources(config: ExperimentConfig, stream: TextIO) -> int:
    from ch5_llm_semantics.prepare_sources import prepare_authorised_sources

    if config.dataset_mode is not DatasetMode.LEGACY_REVIEWED_REANALYSIS:
        stream.write(
            "prepare-authorised-sources is for legacy_reviewed_reanalysis only; "
            "it does not change new_challenge or Stage D\n"
        )
        return EXIT_INPUT
    if config.permissions.live_execution:
        stream.write("live model permissions must stay false during source preparation\n")
        return EXIT_INPUT
    report = prepare_authorised_sources(config, repo_root=_root())
    stream.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return EXIT_OK


def _check_fidelity(args: argparse.Namespace, stream: TextIO) -> int:
    from ch5_llm_semantics.persist import load_persisted_import

    config = _config(args)
    instrument = load_instrument(
        config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
    )
    join_rows = load_source_join_map(Path(args.join_map))
    with use_reference_model(instrument.model):
        imported = load_persisted_import(Path(args.occurrences_json))
    review_path = Path(args.review_packets)
    packets = load_historical_evidence_packets(review_path)
    findings = audit_input_fidelity(
        join_rows,
        occurrences=imported.occurrences,
        review_packets=packets,
        historical_packet_source=review_path.name,
    )
    write_fidelity_audit(Path(args.out), findings)
    stream.write(
        json.dumps(
            {
                "selected_n": len(findings),
                "prepared_n": sum(1 for item in findings if item.primary_eligible),
                "excluded_n": sum(1 for item in findings if not item.primary_eligible),
                "zero_check_n": sum(
                    1 for item in findings if item.status is FidelityStatus.NO_CHECKS_EXECUTED
                ),
                "packets_n": len(packets),
                "review_packets": str(review_path),
            },
            indent=2,
        )
        + "\n"
    )
    return EXIT_OK


def _trace_fidelity(config: ExperimentConfig, args: argparse.Namespace, stream: TextIO) -> int:
    """Restricted value-level diagnostic. Reuses Stage A; does not re-import sources."""
    from ch5_llm_semantics.persist import load_indexed_stage_a_packages

    work_dir = Path(args.work_dir) if args.work_dir else config.work_dir
    if not work_dir.is_absolute():
        work_dir = Path.cwd() / work_dir
    join_path = Path(args.join_map) if args.join_map else work_dir / "source_join_map.csv"
    out_path = (
        Path(args.out) if args.out else work_dir / "fidelity_value_trace.json"
    )
    restricted = Path(args.restricted_dir)
    packets_path = restricted / "pair_evidence_audit_only.jsonl"
    index_path = work_dir / "stage_a_index.json"
    if not join_path.is_file():
        stream.write(f"join map not found: {join_path}\n")
        return EXIT_INPUT
    if not packets_path.is_file():
        stream.write(f"historical evidence JSONL not found: {packets_path}\n")
        return EXIT_INPUT
    if not index_path.is_file():
        stream.write(f"stage_a_index.json is missing: {index_path}\n")
        return EXIT_INPUT
    analysis_ids = list(args.analysis_ids or DIAGNOSTIC_CASE_IDS)
    instrument = load_instrument(
        config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
    )
    packages = json.loads(index_path.read_text(encoding="utf-8"))["packages"]
    with use_reference_model(instrument.model):
        persisted = load_indexed_stage_a_packages(packages, work_dir=work_dir)
        occurrences = [
            occurrence
            for row in persisted
            if row.get("imported") is not None
            for occurrence in row["imported"].occurrences
        ]
        write_fidelity_value_trace(
            out_path,
            join_rows=load_source_join_map(join_path),
            occurrences=occurrences,
            review_packets=load_historical_evidence_packets(packets_path),
            analysis_ids=analysis_ids,
            historical_packet_source=packets_path.name,
        )
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    stream.write(
        json.dumps(
            {
                "trace": str(out_path),
                "fidelity_version": payload.get("fidelity_version"),
                "cases_n": len(payload.get("cases") or []),
                "analysis_ids": analysis_ids,
                "restricted": True,
            },
            indent=2,
        )
        + "\n"
    )
    return EXIT_OK


def _verify_provider(config: ExperimentConfig, args: argparse.Namespace, stream: TextIO) -> int:
    """Synthetic-only provider verification. Does not send research CRF payloads."""
    from ch5_llm_semantics.providers import (
        REQUIRED_OLLAMA_ID,
        probe_ollama_identity,
        verify_ollama_synthetic_inference,
    )

    if not args.synthetic_only:
        stream.write("verify-provider requires --synthetic-only\n")
        return EXIT_INPUT
    if args.provider == "openai":
        stream.write("hosted OpenAI verification remains disabled\n")
        return EXIT_INPUT
    if args.provider == "mock":
        with use_reference_model(
            load_instrument(
                config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
            ).model
        ):
            occurrence = make_occurrence()
            bundle, _ = synthetic_bundle(occurrence, pair_id="syn-verify-provider")
        dest = config.work_dir / "provider_probe.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "provider": "mock",
            "synthetic_only": True,
            "verification_status": "mock_offline",
            "research_payload_sent": False,
            "pair_id": bundle.pair_id,
            "inventory_hash": bundle.inventory_hash,
        }
        dest.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        stream.write(json.dumps({"probe": str(dest), "provider": "mock"}, indent=2) + "\n")
        return EXIT_OK
    if args.provider != "ollama":
        stream.write(f"unsupported provider {args.provider!r}\n")
        return EXIT_INPUT
    candidates = [
        model
        for model in config.models
        if model.provider is ProviderKind.OLLAMA and model.requested_id == REQUIRED_OLLAMA_ID
    ]
    if not candidates:
        stream.write(
            f"config does not list {REQUIRED_OLLAMA_ID}; no substitution will be used\n"
        )
        return EXIT_INPUT
    candidate = candidates[0]
    instrument = load_instrument(
        config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
    )
    with use_reference_model(instrument.model):
        occurrence = make_occurrence()
        bundle, inventory = synthetic_bundle(occurrence, pair_id="syn-verify-provider")
        request = build_request(
            pair_id=bundle.pair_id,
            condition=Condition.W,
            model_revision=candidate.requested_id,
            repetition=0,
            rendering=bundle.renderings["W"],
            candidate=bundle.candidate,
            instrument=instrument,
            source_hash=bundle.inventory_hash,
            reference_hash="synthetic",
        )
    dest_dir = config.work_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    metadata_dest = dest_dir / "provider_probe.json"
    if not getattr(args, "synthetic_inference", False):
        probe = probe_ollama_identity(candidate)
        payload = {
            "provider": "ollama",
            "synthetic_only": True,
            "verification_status": "metadata_only_incomplete",
            "metadata_only": True,
            "verified": False,
            "research_inference_enabled": False,
            "synthetic_pair_id": bundle.pair_id,
            "synthetic_inventory_hash": bundle.inventory_hash,
            "research_payload_sent": False,
            "probe": probe,
            "note": (
                "/api/show is metadata inspection, not synthetic inference. "
                "Pass --synthetic-inference for a real /api/chat assessment."
            ),
        }
        metadata_dest.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        stream.write(
            json.dumps(
                {
                    "probe": str(metadata_dest),
                    "verification_status": "metadata_only_incomplete",
                    "verified": False,
                    "requested_id": probe["requested_id"],
                    "digest": probe.get("digest"),
                    "chat_called": probe["chat_called"],
                },
                indent=2,
            )
            + "\n"
        )
        return EXIT_OK
    history = dest_dir / "provider_probe_metadata_only.json"
    if metadata_dest.is_file() and not history.is_file():
        history.write_text(metadata_dest.read_text(encoding="utf-8"), encoding="utf-8")
    result = verify_ollama_synthetic_inference(candidate, request)
    result["synthetic_inventory_hash"] = bundle.inventory_hash
    result["inventory_fact_n"] = len(inventory.facts)
    inference_dest = dest_dir / "provider_synthetic_inference.json"
    inference_dest.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    stream.write(
        json.dumps(
            {
                "probe": str(inference_dest),
                "metadata_history": str(history) if history.is_file() else None,
                "verification_status": result["verification_status"],
                "verified": result["verified"],
                "requested_id": result["requested_id"],
                "installed_digest": result.get("installed_digest"),
                "chat_called": result["chat_called"],
                "structured_output_valid": result["structured_output_valid"],
            },
            indent=2,
        )
        + "\n"
    )
    return EXIT_OK if result["verified"] else EXIT_INPUT


def _try_instrument(config: ExperimentConfig) -> Any:
    try:
        return load_instrument(
            config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
        )
    except UnavailableAdapterError:
        return None


def _load_bundles(config: ExperimentConfig) -> list[InferenceBundle]:
    path = config.work_dir / "inference_bundles.json"
    if not path.is_file():
        raise UnavailableAdapterError(
            str(path),
            "prepare",
            "Run `python -m ch5_llm_semantics prepare --config experiment.yaml` first.",
        )
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [InferenceBundle.model_validate(item) for item in raw]


def _research_models(config: ExperimentConfig):
    return tuple(
        model
        for model in config.models
        if model.provider is ProviderKind.OLLAMA and model.local and model.verified
    )


def _research_run_id(config: ExperimentConfig, requested_id: str) -> str:
    return f"{config.experiment_id}-ollama-{requested_id.replace(':', '-')}"


def _research_schedule_report(
    config: ExperimentConfig, bundles: list[InferenceBundle]
) -> dict[str, Any]:
    models = _research_models(config)
    revisions = [model.requested_id for model in models]
    units = build_schedule(
        config,
        bundles,
        run_id="diagnose-schedule",
        model_revisions=revisions,
    )
    return {
        "pairs": len(bundles),
        "conditions": [item.value for item in Condition],
        "repetitions": config.n_repetitions,
        "models": revisions,
        "provider": "ollama" if models else None,
        "logical_requests": len(units),
        "mock_excluded": True,
        "openai_excluded": True,
        "configured_non_research_providers": sorted(
            {
                model.provider.value
                for model in config.models
                if model.provider is not ProviderKind.OLLAMA
            }
        ),
    }


def _diagnose_run_guard(config: ExperimentConfig, stream: TextIO) -> int:
    environment = inspect_execution_environment()
    live_models = [model for model in config.models if model.provider is not ProviderKind.MOCK]
    in_editor = bool(environment["in_editor_session"])
    refuses = bool(live_models) and in_editor
    bundles_path = config.work_dir / "inference_bundles.json"
    schedule = None
    if bundles_path.is_file():
        schedule = _research_schedule_report(config, _load_bundles(config))
    report = {
        "guard_refuses_live_run": refuses,
        "reason": (
            "interactive editor session with non-mock models listed"
            if refuses
            else "standalone local process; live models are not refused by environment detection"
        ),
        "refusal_message": EDITOR_LIVE_RUN_REFUSAL if refuses else None,
        "components": {
            "config_has_non_mock_models": bool(live_models),
            "non_mock_providers": [model.provider.value for model in live_models],
            "in_editor_session": in_editor,
            "editor_env_vars_present": environment["editor_env_vars_present"],
            "editor_env_var_names": environment["editor_env_var_names"],
            "term_program": environment["term_program"],
            "editor_named_ancestor": environment["editor_named_ancestor"],
            "ancestor_process_names": environment["ancestor_process_names"],
            "cwd": environment["cwd"],
            "marker_file_present": environment["marker_file_present"],
            "marker_file": environment["marker_file"],
            "config_flag_in_editor": environment["config_flag_in_editor"],
            "import_time_editor_state": environment["import_time_editor_state"],
            "legacy_unconditional_if_live_models": True,
            "current_condition": "config_has_non_mock_models AND in_editor_session",
            "execute_flag_not_consulted": True,
        },
        "research_schedule": schedule,
        "permissions": {
            "live_execution": config.permissions.live_execution,
            "hosted_openai_approved": config.permissions.hosted_openai_approved,
            "budget_approved": config.permissions.budget_approved,
        },
    }
    stream.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return EXIT_OK


def _run_or_resume(config: ExperimentConfig, args: argparse.Namespace, stream: TextIO) -> int:
    """Mock execution is offline. Live Ollama is refused only inside an editor session."""
    from ch5_llm_semantics.freeze import load_approval, require_live_authorisation, verify_freeze
    from ch5_llm_semantics.providers import load_provider

    if getattr(args, "diagnose_guard", False):
        return _diagnose_run_guard(config, stream)

    live_models = [model for model in config.models if model.provider is not ProviderKind.MOCK]
    environment = inspect_execution_environment()
    if live_models and environment["in_editor_session"]:
        print(EDITOR_LIVE_RUN_REFUSAL, file=sys.stderr)
        return EXIT_INPUT

    research_models = _research_models(config)
    if live_models:
        if not research_models:
            stream.write("no verified local Ollama model is configured for the research run\n")
            return EXIT_INPUT
        if (
            any(model.provider is ProviderKind.OPENAI for model in live_models)
            and (
                config.permissions.hosted_openai_approved
                or config.permissions.send_research_metadata_to_hosted_model
            )
        ):
            stream.write("hosted OpenAI remains excluded from this research run\n")
            return EXIT_INPUT
        bundles = _load_bundles(config)
        schedule = _research_schedule_report(config, bundles)
        if not args.execute:
            stream.write(
                json.dumps(
                    {
                        "execute": False,
                        "network": False,
                        "in_editor_session": False,
                        "research_schedule": schedule,
                        "note": "pass --execute after freeze and local authorisation to send research requests",
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n"
            )
            return EXIT_INPUT
        approval = load_approval(Path(args.authorisation))
        manifest_path = Path(
            getattr(args, "manifest", "") or config.work_dir / "frozen_manifest.json"
        )
        if args.command == "run":
            verify_freeze(manifest_path)
        research_model = research_models[0]
        require_live_authorisation(
            config=config,
            approval=approval,
            execute=True,
            provider=research_model.provider.value,
        )
        instrument = load_instrument(
            config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
        )
        run_id = getattr(args, "run_id", None) or _research_run_id(
            config, research_model.requested_id
        )
        with use_reference_model(instrument.model):
            units = build_schedule(
                config,
                bundles,
                run_id=run_id,
                model_revisions=[research_model.requested_id],
            )
            requests_map = {}
            by_id = {item.pair_id: item for item in bundles}
            for unit in units:
                bundle = by_id[unit.pair_id]
                requests_map[unit.unit_id] = build_request(
                    pair_id=unit.pair_id,
                    condition=Condition(unit.condition),
                    model_revision=unit.model_revision,
                    repetition=unit.repetition,
                    rendering=bundle.renderings[unit.condition],
                    candidate=bundle.candidate,
                    instrument=instrument,
                    source_hash=bundle.inventory_hash,
                    reference_hash=hash_mapping(bundle.candidate),
                )
            ledger = RunLedger(config.work_dir / "ledger.sqlite3")
            ledger.set_state(run_id, RunState.EXECUTING.value)
            counts = execute_schedule(
                config=config,
                run_id=run_id,
                units=units,
                requests=requests_map,
                bundles=by_id,
                ledger=ledger,
                provider=load_provider(research_model, live=True),
                execute=True,
                approval=approval,
                model=instrument.model,
                live=True,
            )
        stream.write(
            json.dumps(
                {"run_id": run_id, "counts": counts, "network": True, "research_schedule": schedule},
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )
        return EXIT_OK

    if not args.execute:
        stream.write("pass --execute to run the mock schedule (still zero network)\n")
        return EXIT_INPUT
    manifest_path = Path(getattr(args, "manifest", "") or config.work_dir / "frozen_manifest.json")
    if args.command == "run":
        verify_freeze(manifest_path)
    bundles = _load_bundles(config)
    instrument = load_instrument(
        config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
    )
    run_id = getattr(args, "run_id", None) or "mock-run"
    with use_reference_model(instrument.model):
        units = build_schedule(config, bundles, run_id=run_id, model_revisions=["mock"])
        requests_map = {}
        by_id = {item.pair_id: item for item in bundles}
        for unit in units:
            bundle = by_id[unit.pair_id]
            requests_map[unit.unit_id] = build_request(
                pair_id=unit.pair_id,
                condition=Condition(unit.condition),
                model_revision=unit.model_revision,
                repetition=unit.repetition,
                rendering=bundle.renderings[unit.condition],
                candidate=bundle.candidate,
                instrument=instrument,
                source_hash=bundle.inventory_hash,
                reference_hash=hash_mapping(bundle.candidate),
            )
        ledger = RunLedger(config.work_dir / "ledger.sqlite3")
        ledger.set_state(run_id, RunState.EXECUTING.value)
        counts = execute_schedule(
            config=config,
            run_id=run_id,
            units=units,
            requests=requests_map,
            bundles=by_id,
            ledger=ledger,
            provider=load_provider(config.models[0]),
            execute=False,
            approval=None,
            model=instrument.model,
            live=False,
        )
    stream.write(json.dumps({"run_id": run_id, "counts": counts, "network": False}) + "\n")
    return EXIT_OK


def _prepare(config: ExperimentConfig, stream: TextIO) -> int:
    config.work_dir.mkdir(parents=True, exist_ok=True)
    instrument = load_instrument(
        config.reference_model_path, d4q_trigger_state=config.d4q_trigger_state
    )
    with use_reference_model(instrument.model):
        occurrence = make_occurrence()
        bundle, inventory = synthetic_bundle(
            occurrence,
            pair_id="syn-pair-001",
            parents={"fever": "Has the participant had fever?"},
            gold_notes={"stratum": "must-not-affect-hash", "gold": "conformsTo"},
        )
        other, _ = synthetic_bundle(
            make_occurrence(occurrence_id="syn-occ-2", wording="Date of birth", component_id="dob"),
            pair_id="syn-pair-002",
            gold_notes={"gold": "doesNotMatch"},
        )
    bundles = [bundle, other]
    write_run_only_bundle(config.work_dir, bundles)
    parity = parity_report(bundle.renderings["F"], bundle.renderings["S"])
    (config.work_dir / "arm_parity.json").write_text(
        json.dumps({"inventory_hash": inventory.hash(), "parity": parity}, indent=2) + "\n",
        encoding="utf-8",
    )
    stream.write(f"prepared {len(bundles)} synthetic inference bundles (not empirical)\n")
    stream.write(f"F/S parity equal={parity['equal']}\n")
    return EXIT_OK


def _validate(config: ExperimentConfig, stream: TextIO) -> int:
    problems = []
    if config.dataset_mode is DatasetMode.LEGACY_REVIEWED_REANALYSIS:
        if config.experiment_id != "ch5_llm_retrospective_reviewed_v1":
            problems.append("retrospective mode must keep ch5_llm_retrospective_reviewed_v1")
        if config.wording_relative_reference_available:
            problems.append("legacy_reviewed_reanalysis must not require a W-relative reference")
        if config.new_human_review_required:
            problems.append("legacy_reviewed_reanalysis must not require new human review")
        if config.inference_population_filter_by_reviewer_agreement:
            problems.append("do not filter inference to the agreement subset")
        if "stage_d" in config.experiment_id.casefold() or "context_first" in config.experiment_id:
            problems.append("selected cases are not the original Stage D cohort")
    elif config.dataset_mode is DatasetMode.NEW_CHALLENGE:
        if config.experiment_id != "ch5_llm_semantics_new_challenge_v1":
            problems.append("new_challenge must keep its own identifier")
        if config.score_reviewers_separately:
            problems.append(
                "new_challenge does not silently become dual-reviewer retrospective scoring"
            )
    bundle_path = config.work_dir / "inference_bundles.json"
    if bundle_path.is_file():
        bundles = _load_bundles(config)
        for bundle in bundles:
            dumped = json.dumps(bundle.model_dump(mode="json"))
            if "gold" in dumped.casefold():
                problems.append(f"{bundle.pair_id} inference bundle contains gold")
            if any(token in dumped for token in ("reviewer_a", "Y_full", "derived_outcome")):
                problems.append(f"{bundle.pair_id} inference payload contains reference labels")
            parity = parity_report(bundle.renderings["F"], bundle.renderings["S"])
            if not parity["equal"]:
                problems.append(f"{bundle.pair_id} F/S parity failed")
            w = bundle.renderings["W"].text
            for leak in ("source_form", "response_options", "datatype"):
                if leak in w:
                    problems.append(f"{bundle.pair_id} W leaked {leak}")
    elif config.dataset_mode is DatasetMode.NEW_CHALLENGE:
        problems.append("inference bundles are missing; run prepare")
    readiness = evaluate_freeze_prerequisites(config, repo_root=_root())
    if problems:
        stream.write("\n".join(problems) + "\n")
        return EXIT_INPUT
    stream.write(
        f"validated mode={config.dataset_mode.value} experiment_id={config.experiment_id}\n"
    )
    stream.write(json.dumps({"freeze_prerequisites": readiness}, indent=2, sort_keys=True) + "\n")
    return EXIT_OK


def _plan(config: ExperimentConfig, stream: TextIO) -> int:
    if config.dataset_mode is DatasetMode.LEGACY_REVIEWED_REANALYSIS:
        n_pairs = config.n_pairs_target or 50
    else:
        n_pairs = 2
    n_models = len(config.models)
    n_cond = 3
    n_rep = config.n_repetitions
    requests = n_pairs * n_models * n_cond * n_rep
    estimate = {
        "cases": n_pairs,
        "conditions": n_cond,
        "models": [model.requested_id for model in config.models],
        "repetitions": n_rep,
        "requests": requests,
        "token_estimates": "labelled estimate only; not a measurement",
        "assumptions": [
            "no cached-input discount",
            "reasoning tokens billed where the provider bills them",
            "local cost unavailable unless measured",
            "output allowance is the configured max_output_tokens",
        ],
        "hosted_request_limit": config.budget.hosted_request_limit,
        "cost_envelope": config.budget.hosted_cost_usd_limit,
        "placeholders_blocking_freeze": list(config.blocking_placeholders()),
        "dataset_mode": config.dataset_mode.value,
        "secondary_classification_logical_requests_per_provider": (
            150
            if config.dataset_mode is DatasetMode.LEGACY_REVIEWED_REANALYSIS
            and config.secondary_classification_requested
            else 0
        ),
        "secondary_classification_priority": "does_not_block_primary",
        "core_logical_requests_per_provider": n_pairs * n_cond * n_rep,
    }
    stream.write(json.dumps(estimate, indent=2) + "\n")
    return EXIT_OK


def _freeze_contents(config: ExperimentConfig, bundles: list[InferenceBundle]) -> dict[str, Any]:
    return {
        "package_version": PACKAGE_VERSION,
        "experiment_id": config.experiment_id,
        "n_pairs": len(bundles),
        "bundle_hashes": sorted(bundle.inventory_hash for bundle in bundles),
        "schema_version": SCHEMA_VERSION,
        "models": [model.model_dump(mode="json") for model in config.models],
        "n_repetitions": config.n_repetitions,
        "schedule_seed": config.schedule_seed,
        "d4q_trigger_state": config.d4q_trigger_state,
        "reference_version": config.reference_version,
        "framework_version": config.framework_version,
        "software_version": config.software_version,
        "pair_manifest_path": (
            str(config.pair_manifest_path) if config.pair_manifest_path is not None else None
        ),
        "code_snapshot": current_code_snapshot(_root()),
        "permissions": {
            "live_execution": config.permissions.live_execution,
            "hosted_openai_approved": config.permissions.hosted_openai_approved,
            "budget_approved": config.permissions.budget_approved,
            "send_research_metadata_to_hosted_model": (
                config.permissions.send_research_metadata_to_hosted_model
            ),
        },
    }


def _load_jsonl_references(path: Path) -> list[ReferenceRecord]:
    records: list[ReferenceRecord] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                records.append(ReferenceRecord.model_validate(json.loads(line)))
    return records


def _analyse(config: ExperimentConfig, args: argparse.Namespace, stream: TextIO) -> int:
    run_id = args.run_id
    ledger = RunLedger(config.work_dir / "ledger.sqlite3")
    if ledger.get_state(run_id) != RunState.PREDICTIONS_LOCKED.value:
        stream.write("analyse requires predictions_locked\n")
        return EXIT_INPUT
    predictions = ledger.load_predictions(run_id)
    pair_ids = sorted({row["pair_id"] for row in predictions})
    if config.dataset_mode is DatasetMode.LEGACY_REVIEWED_REANALYSIS:
        outcome_dir = Path(args.reviewer_outcomes_dir or config.work_dir / "reviewer_outcomes")
        records = []
        for name in (
            "reviewer_A_outcomes.jsonl",
            "reviewer_B_outcomes.jsonl",
            "reviewer_joint_outcomes.jsonl",
        ):
            path = outcome_dir / name
            if path.is_file():
                records.extend(_load_jsonl_references(path))
        if not records:
            stream.write("legacy_reviewed_reanalysis analyse requires reviewer_A/B outcome files\n")
            return EXIT_INPUT
        extras = {}
        metric_rows = []
        for model in sorted({row["model_revision"] for row in predictions}):
            for condition in ("W", "F", "S"):
                block = analyse_retrospective_run(
                    predictions,
                    records,
                    model=model,
                    condition=condition,
                    repetition=0,
                    scheduled_pair_ids=pair_ids,
                )
                extras[f"{model}:{condition}"] = block
                metric_rows.extend(
                    analyse_run(
                        predictions,
                        [
                            item
                            for item in records
                            if item.reviewer_stream and item.reviewer_stream.value == "A"
                        ],
                        model=model,
                        condition=condition,
                        repetition=0,
                        scheduled_pair_ids=pair_ids,
                        reference_scope="full",
                        w_relative_available=False,
                    )
                )
        write_reports(
            config.work_dir / run_id,
            run_id=run_id,
            executed=True,
            synthetic=True,
            metrics=metric_rows,
            extras=extras,
        )
        stream.write(f"analysed per-reviewer metrics for {len(pair_ids)} scheduled pairs\n")
        return EXIT_OK
    if not args.reference:
        stream.write("analyse requires --reference for new_challenge / legacy_development\n")
        return EXIT_INPUT
    raw = json.loads(Path(args.reference).read_text(encoding="utf-8"))
    records = [ReferenceRecord.model_validate(item) for item in raw]
    metrics = []
    for model in sorted({row["model_revision"] for row in predictions}):
        for condition in ("W", "F", "S"):
            metrics.extend(
                analyse_run(
                    predictions,
                    records,
                    model=model,
                    condition=condition,
                    repetition=0,
                    scheduled_pair_ids=pair_ids,
                    reference_scope="full" if condition != "W" else "wording",
                    w_relative_available=any(item.evidence_scope == "wording" for item in records),
                )
            )
    write_reports(
        config.work_dir / run_id,
        run_id=run_id,
        executed=True,
        synthetic=True,
        metrics=metrics,
        extras={},
    )
    stream.write(f"analysed {len(metrics)} metric rows\n")
    return EXIT_OK


def _demo(stream: TextIO, workbook: Path | None = None) -> int:
    """Offline end-to-end path with synthetic data and the mock provider."""
    workbook = Path(workbook) if workbook is not None else DEMO_WORKBOOK
    work = Path("experiments/ch5_llm_semantics/work/demo")
    work.mkdir(parents=True, exist_ok=True)
    instrument = load_instrument(workbook, d4q_trigger_state="incompatible")
    model = instrument.model
    with use_reference_model(model):
        occ = make_occurrence(applicability="[fever] = '1'")
        bundle, inventory = synthetic_bundle(
            occ,
            pair_id="demo-pair-1",
            parents={"fever": "Has the participant had fever?"},
            gold_notes={"gold": "must not enter the prompt"},
        )
        other, _ = synthetic_bundle(
            make_occurrence(wording="Comment", component_id="cmt", datatype=None),
            pair_id="demo-pair-2",
        )
        bundles = [bundle, other]
        write_run_only_bundle(work, bundles)
        parity = parity_report(bundle.renderings["F"], bundle.renderings["S"])
        _ = inventory
        requests_map: dict[str, Any] = {}
        by_id = {item.pair_id: item for item in bundles}
        units = build_schedule(
            ExperimentConfig.model_validate(
                {
                    "dataset_mode": "new_challenge",
                    "experiment_id": "ch5_llm_semantics_new_challenge_v1",
                    "models": [
                        {
                            "provider": "mock",
                            "requested_id": "mock",
                            "display_name": "mock",
                        }
                    ],
                    "reference_version": "demo",
                    "framework_version": instrument.model.binding.framework_version,
                    "software_version": PACKAGE_VERSION,
                    "pair_manifest_path": work / "inference_bundles.json",
                }
            ),
            bundles,
            run_id="demo-run",
            model_revisions=["mock"],
        )
        for unit in units:
            bundle = by_id[unit.pair_id]
            rendering = bundle.renderings[unit.condition]
            request = build_request(
                pair_id=unit.pair_id,
                condition=Condition(unit.condition),
                model_revision=unit.model_revision,
                repetition=unit.repetition,
                rendering=rendering,
                candidate=bundle.candidate,
                instrument=instrument,
                source_hash=bundle.inventory_hash,
                reference_hash=hash_mapping(bundle.candidate),
            )
            requests_map[unit.unit_id] = request
        ledger = RunLedger(work / "ledger.sqlite3")
        ledger.set_state("demo-run", RunState.EXECUTING.value)
        counts = execute_schedule(
            config=ExperimentConfig.model_validate(
                {
                    "dataset_mode": "new_challenge",
                    "experiment_id": "ch5_llm_semantics_new_challenge_v1",
                    "models": [
                        {"provider": "mock", "requested_id": "mock", "display_name": "mock"}
                    ],
                    "reference_version": "demo",
                    "framework_version": "demo",
                    "software_version": PACKAGE_VERSION,
                    "pair_manifest_path": work / "inference_bundles.json",
                }
            ),
            run_id="demo-run",
            units=units,
            requests=requests_map,
            bundles=by_id,
            ledger=ledger,
            provider=MockProvider(),
            execute=False,
            approval=None,
            model=model,
            live=False,
        )
        ledger.set_state("demo-run", RunState.PREDICTIONS_LOCKED.value)
        references = [
            ReferenceRecord(
                pair_id="demo-pair-1",
                evidence_scope="full",
                dimensions={"D1": "unknown"},
                d4q_invocation="not_invoked",
                derived_outcome="doesNotMatch",
                decision_outcome="assert",
                freeze_hash="demo",
            ),
            ReferenceRecord(
                pair_id="demo-pair-2",
                evidence_scope="full",
                dimensions={"D1": "unknown"},
                d4q_invocation="not_invoked",
                derived_outcome=None,
                decision_outcome="abstain",
                freeze_hash="demo",
            ),
        ]
        predictions = ledger.load_predictions("demo-run")
        metrics = analyse_run(
            predictions,
            references,
            model="mock",
            condition="W",
            repetition=0,
            scheduled_pair_ids=["demo-pair-1", "demo-pair-2"],
            reference_scope="full",
            w_relative_available=False,
        )
        write_reports(
            work,
            run_id="demo-run",
            executed=True,
            synthetic=True,
            metrics=metrics,
            extras={"parity": parity, "counts": counts},
        )
    stream.write("offline demo complete (synthetic, mock, zero network, not empirical)\n")
    stream.write(json.dumps({"counts": counts, "parity": parity["equal"]}, indent=2) + "\n")
    return EXIT_OK
