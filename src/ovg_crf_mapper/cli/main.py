"""``ovg-crf`` — the pipeline as reproducible commands.

Built on :mod:`argparse` rather than a CLI framework. The command surface is small and fixed
by the implementation plan, and a dependency added for ergonomics would have to be justified
in every environment this runs in.

Every command that produces output writes a machine-readable artefact and prints a concise
summary. Exit codes are meaningful:

``0`` success; ``1`` a usage or input error; ``2`` argparse's own usage error;
``3`` the requested capability is not implemented in this version.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from ovg_crf_mapper.adapters.base import SourceImportError
from ovg_crf_mapper.config.settings import Settings, get_settings, use_settings
from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import ActorKind, ExternalRulesExpected, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import (
    ReferenceModelNotLoadedError,
    use_reference_model,
)
from ovg_crf_mapper.evaluation.datasets import Split
from ovg_crf_mapper.governance.review import (
    assertions_needing_rereview,
    build_review_queue,
)
from ovg_crf_mapper.persistence.repository import SqliteAssertionRepository
from ovg_crf_mapper.pipeline.orchestrator import (
    PipelineRun,
    RunStore,
    StageExecutionError,
    derive_run_id,
    run_request,
)
from ovg_crf_mapper.pipeline.review_package import export_review_package, load_review_decisions
from ovg_crf_mapper.pipeline.run_manifest import RunRequest, load_run_request
from ovg_crf_mapper.pipeline.stages import StageId
from ovg_crf_mapper.reference_model.exceptions import ReferenceModelLoadError
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

__all__ = ["build_parser", "main"]

EXIT_OK = 0
EXIT_INPUT_ERROR = 1
EXIT_NOT_IMPLEMENTED = 3

_DEFAULT_WORK_DIR = Path(".ovg-runs")


def _resolve_settings(args: argparse.Namespace) -> Settings:
    return Settings.from_yaml(args.settings) if getattr(args, "settings", None) else get_settings()


def _resolve_workbook(args: argparse.Namespace, settings: Settings) -> Path:
    """The workbook to load: the flag, then the configured path.

    Refuses to guess. A pipeline whose reference model was picked by a search of the working
    directory could not say what it validated against.
    """
    candidate = getattr(args, "workbook", None) or settings.reference_model.workbook_path
    if candidate is None:
        raise ValueError(
            "no reference workbook. Pass --workbook, or set reference_model.workbook_path "
            "in the settings file."
        )
    path = Path(candidate)
    if not path.is_file():
        raise ValueError(f"reference workbook not found: {path}")
    return path


def _load_model(args: argparse.Namespace, settings: Settings) -> LoadedReferenceModel:
    model = load_reference_model(_resolve_workbook(args, settings))
    with use_reference_model(model):
        settings.validate_against_reference_model(model)
    return model


def _work_dir(args: argparse.Namespace, settings: Settings) -> Path:
    return Path(getattr(args, "work_dir", None) or settings.work_dir or _DEFAULT_WORK_DIR)


def _package_from_args(args: argparse.Namespace, platform: SourcePlatform) -> SourcePackage:
    return SourcePackage(
        source_platform=platform,
        study_id=args.study_id,
        primary_crf_file=Path(args.crf),
        optional_rule_files=tuple(Path(p) for p in (getattr(args, "rules", None) or ())),
        external_rules_expected=ExternalRulesExpected(args.external_rules_expected),
        subject_scope=SubjectScope(getattr(args, "subject_scope", None) or "unknown"),
        form_version=getattr(args, "form_version", None),
    )


def _run_for(
    package: SourcePackage,
    args: argparse.Namespace,
    settings: Settings,
    model: LoadedReferenceModel,
) -> PipelineRun:
    run_id = derive_run_id((package,), settings.config_hash(), model.binding.workbook_checksum)
    return PipelineRun(
        package,
        model=model,
        settings=settings,
        store=RunStore(_work_dir(args, settings), run_id),
        top_k=getattr(args, "top_k", 5),
        resume=not getattr(args, "no_resume", False),
        code_version=getattr(args, "code_version", None),
    )


def _package_for_run_id(run_id: str, work_dir: Path) -> SourcePackage:
    """Recover the source package a run was started from.

    A stage command names a run rather than a file, so the package has to come from the run's
    own manifest. Reconstructing it from the command line instead would let a resumed run
    silently point at different inputs.
    """
    manifest = RunStore(work_dir, run_id).read_manifest()
    if manifest is None:
        raise ValueError(
            f"no manifest for run {run_id!r} under {work_dir}. Run `ovg-crf import` first."
        )
    if not manifest.source_packages:
        raise ValueError(f"run {run_id!r} records no source package.")
    return manifest.source_packages[0]


# ---------------------------------------------------------------- commands


def _cmd_reference_validate(args: argparse.Namespace, out: TextIO) -> int:
    settings = _resolve_settings(args)
    model = load_reference_model(_resolve_workbook(args, settings))
    with use_reference_model(model):
        settings.validate_against_reference_model(model)
    binding = model.binding
    print(f"workbook:  {binding.workbook_path}", file=out)
    print(f"version:   {binding.framework_version}", file=out)
    print(f"checksum:  {binding.workbook_checksum}", file=out)
    print(f"loader:    {binding.loader_version}", file=out)
    print(f"items:     {len(model.items)}", file=out)
    print(f"modules:   {len(model.modules)}", file=out)
    print(f"findings:  {model.report.summary()}", file=out)
    for finding in model.report.findings:
        print(f"  - {finding.severity.value}: {finding.message}", file=out)
    return EXIT_OK


def _cmd_import(args: argparse.Namespace, out: TextIO) -> int:
    settings = _resolve_settings(args)
    model = _load_model(args, settings)
    package = _package_from_args(args, SourcePlatform(args.platform))
    run = _run_for(package, args, settings, model)
    manifest = run.execute(stop_after=StageId.IMPORT)
    print(f"run id: {manifest.run_id}", file=out)
    print("\n".join(manifest.summary_lines()), file=out)
    for finding in manifest.findings:
        print(f"  finding: {finding}", file=out)
    return EXIT_OK


def _cmd_stage(args: argparse.Namespace, out: TextIO, stage_id: StageId) -> int:
    settings = _resolve_settings(args)
    model = _load_model(args, settings)
    package = _package_for_run_id(args.run_id, _work_dir(args, settings))
    run = _run_for(package, args, settings, model)
    manifest = run.execute(stop_after=stage_id)
    print("\n".join(manifest.summary_lines()), file=out)
    return EXIT_OK


def _cmd_run(args: argparse.Namespace, out: TextIO) -> int:
    settings = _resolve_settings(args)
    request = (
        load_run_request(args.manifest)
        if args.manifest
        else RunRequest(
            packages=(_package_from_args(args, SourcePlatform(args.platform)),),
            top_k=args.top_k,
            resume=not args.no_resume,
        )
    )
    if request.settings_file is not None and not getattr(args, "settings", None):
        settings = Settings.from_yaml(request.settings_file)
    if request.workbook is not None:
        args.workbook = request.workbook

    model = _load_model(args, settings)
    repository = (
        SqliteAssertionRepository(args.database) if getattr(args, "database", None) else None
    )
    with use_settings(settings):
        manifests, assertions = run_request(
            request,
            model=model,
            settings=settings,
            code_version=args.code_version,
            repository=repository,
            work_dir=_work_dir(args, settings),
        )

    for manifest in manifests:
        print("\n".join(manifest.summary_lines()), file=out)
    queue = build_review_queue(assertions)
    print(f"\ntotal assertions: {len(assertions)}", file=out)
    print(f"awaiting review:  {queue.total}", file=out)
    for reason, ids in sorted(queue.by_reason.items()):
        print(f"  {reason}: {len(ids)}", file=out)
    failed = [m for m in manifests if any(s.outcome.value == "failed" for s in m.stages)]
    if failed:
        print(f"\n{len(failed)} package(s) failed; see their manifests.", file=out)
        return EXIT_INPUT_ERROR
    return EXIT_OK


def _cmd_export_review(args: argparse.Namespace, out: TextIO) -> int:
    settings = _resolve_settings(args)
    model = _load_model(args, settings)
    package = _package_for_run_id(args.run_id, _work_dir(args, settings))
    run = _run_for(package, args, settings, model)
    run.execute()
    occurrences = {occurrence.occurrence_id: occurrence for occurrence in run.imported.occurrences}
    target = Path(args.output or f"review-{args.run_id}.{args.format}")
    written = export_review_package(
        run.assertions, target, occurrences=occurrences, fmt=args.format
    )
    print(f"{len(run.assertions)} assertions -> {written}", file=out)
    return EXIT_OK


def _cmd_import_review(args: argparse.Namespace, out: TextIO) -> int:
    settings = _resolve_settings(args)
    model = _load_model(args, settings)
    package = _package_for_run_id(args.run_id, _work_dir(args, settings))
    run = _run_for(package, args, settings, model)
    with use_reference_model(model):
        run.execute()
        result = load_review_decisions(
            args.file,
            run.assertions,
            reviewer=Actor(kind=ActorKind.HUMAN, identifier=args.reviewer),
            reviewed_at=datetime.now(UTC),
        )
        if args.database and result.applied:
            SqliteAssertionRepository(args.database).save(result.applied)

    print(result.summary, file=out)
    for assertion_id, reason in result.rejected:
        print(f"  refused {assertion_id}: {reason}", file=out)
    return EXIT_INPUT_ERROR if result.rejected else EXIT_OK


def _cmd_queue(args: argparse.Namespace, out: TextIO) -> int:
    """Show the review queue, and anything whose basis has moved since it was reviewed.

    The workbook is required rather than optional: a stored assertion carries workbook-owned
    vocabulary, so reading one back means validating it against a bound reference model. The
    store cannot be inspected in isolation, and that is the fail-closed rule working.
    """
    settings = _resolve_settings(args)
    model = _load_model(args, settings)
    with use_reference_model(model):
        assertions = SqliteAssertionRepository(args.database).all_current()
        queue = build_review_queue(assertions)
        stale = assertions_needing_rereview(
            assertions, model=model, config_hash=settings.config_hash()
        )

    if args.json:
        print(
            json.dumps(
                {
                    "queue": queue.model_dump(mode="json"),
                    "needs_rereview": [
                        {"assertion_id": a.assertion_id, "trigger": trigger.value}
                        for a, trigger in stale
                    ],
                },
                indent=2,
            ),
            file=out,
        )
        return EXIT_OK

    print(f"awaiting review: {queue.total}", file=out)
    for reason, ids in sorted(queue.by_reason.items()):
        print(f"  {reason}: {len(ids)}", file=out)
    if stale:
        print(f"needs re-review: {len(stale)}", file=out)
        for _, trigger in stale[:5]:
            print(f"  {trigger.value}", file=out)
    return EXIT_OK


def _cmd_evaluate(args: argparse.Namespace, out: TextIO) -> int:
    """Evaluate the pipeline stage by stage.

    Produces a report whether or not gold data exists. Without it, the reproducibility
    figures are still real and every correctness figure states why it could not be computed;
    nothing is scored as zero for want of an answer to compare against.
    """
    from ovg_crf_mapper.evaluation.cli_entry import evaluate as run_evaluation

    settings = _resolve_settings(args)
    model = _load_model(args, settings)
    return run_evaluation(args, out, model=model)


def _blind_run(args: argparse.Namespace) -> tuple[PipelineRun, LoadedReferenceModel]:
    """A completed run for a blind-review command.

    The pipeline runs so that *selection* has something to work from. Its conclusions never
    reach the packet; that is enforced in `review.blind`, not here.
    """
    settings = _resolve_settings(args)
    model = _load_model(args, settings)
    package = _package_for_run_id(args.run_id, _work_dir(args, settings))
    run = _run_for(package, args, settings, model)
    run.execute()
    return run, model


def _cmd_export_blind_target(args: argparse.Namespace, out: TextIO) -> int:
    from ovg_crf_mapper.review.blind_cli import run_export_blind_target

    run, model = _blind_run(args)
    with use_reference_model(model):
        return run_export_blind_target(run, args, out)


def _cmd_export_blind_pair(args: argparse.Namespace, out: TextIO) -> int:
    from ovg_crf_mapper.review.blind_cli import run_export_blind_pair

    run, model = _blind_run(args)
    with use_reference_model(model):
        return run_export_blind_pair(run, model, args, out)


def _cmd_import_blind_review(args: argparse.Namespace, out: TextIO) -> int:
    """Commit an adjudication. Deliberately does not load the pipeline at all."""
    from ovg_crf_mapper.review.blind_cli import run_import_blind_review

    return run_import_blind_review(args, out)


def _cmd_compare_review(args: argparse.Namespace, out: TextIO) -> int:
    from ovg_crf_mapper.review.blind_cli import run_compare_review

    run, model = _blind_run(args)
    with use_reference_model(model):
        return run_compare_review(run, args, out)


def _large_command(args: argparse.Namespace, out: TextIO, handler: str) -> int:
    """Shared setup for the five production-scale commands.

    All of them work from a source package and a bound reference model; which one runs is the
    only difference, so the wiring lives in one place.
    """
    from ovg_crf_mapper.pipeline import large_cli

    settings = _resolve_settings(args)
    model = _load_model(args, settings)
    package = _package_from_args(args, SourcePlatform(args.platform))
    with use_reference_model(model):
        run: int = getattr(large_cli, handler)(package, args, out, model=model, settings=settings)
    return run


def _cmd_run_large(args: argparse.Namespace, out: TextIO) -> int:
    return _large_command(args, out, "run_run_large")


def _cmd_resume(args: argparse.Namespace, out: TextIO) -> int:
    """Resume is `run-large` again.

    Not a separate path: a recovery route that differs from the ordinary one is a second
    implementation to keep correct, and it is exercised far less often.
    """
    return _large_command(args, out, "run_run_large")


def _cmd_status(args: argparse.Namespace, out: TextIO) -> int:
    return _large_command(args, out, "run_status")


def _cmd_retry_failed(args: argparse.Namespace, out: TextIO) -> int:
    return _large_command(args, out, "run_retry_failed")


def _cmd_merge_results(args: argparse.Namespace, out: TextIO) -> int:
    return _large_command(args, out, "run_merge_results")


# ---------------------------------------------------------------- parser


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workbook", type=Path, help="Reference workbook (.xlsx).")
    parser.add_argument("--settings", type=Path, help="Settings YAML.")
    parser.add_argument("--work-dir", type=Path, help="Where run artefacts are written.")
    parser.add_argument("--code-version", help="Commit or release identifier, recorded in output.")


def _add_source(parser: argparse.ArgumentParser, *, rules: bool) -> None:
    parser.add_argument("--crf", required=True, type=Path, help="Primary CRF file.")
    parser.add_argument("--study-id", help="Study identifier, recorded in provenance.")
    parser.add_argument("--form-version", help="Source form version, recorded in provenance.")
    parser.add_argument(
        "--external-rules-expected",
        choices=[value.value for value in ExternalRulesExpected],
        default=ExternalRulesExpected.UNKNOWN.value,
        help="Whether external rules exist. 'unknown' is the honest default.",
    )
    parser.add_argument(
        "--subject-scope",
        choices=[value.value for value in SubjectScope],
        default=SubjectScope.UNKNOWN.value,
        help=(
            "The source owner's statement about whose data this form records. "
            "'single_participant' permits D2 resolution from usage context (DL-054). "
            "Never inferred; 'unknown' is the default."
        ),
    )
    if rules:
        parser.add_argument(
            "--rules",
            type=Path,
            action="append",
            help="Optional OpenClinica Rule/RuleAssignment XML. Repeatable.",
        )


def build_parser() -> argparse.ArgumentParser:
    """The full command surface."""
    parser = argparse.ArgumentParser(
        prog="ovg-crf",
        description="Governed CRF-to-reference-model mapping pipeline.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    reference = subcommands.add_parser("reference", help="Reference model operations.")
    reference_sub = reference.add_subparsers(dest="reference_command", required=True)
    validate = reference_sub.add_parser("validate", help="Load and report the workbook.")
    _add_common(validate)
    validate.set_defaults(handler=_cmd_reference_validate)

    importer = subcommands.add_parser("import", help="Import a source package.")
    import_sub = importer.add_subparsers(dest="platform", required=True)
    redcap = import_sub.add_parser("redcap", help="REDCap data dictionary CSV.")
    _add_common(redcap)
    _add_source(redcap, rules=False)
    redcap.add_argument("--no-resume", action="store_true", help="Recompute rather than reuse.")
    redcap.set_defaults(handler=_cmd_import, platform=SourcePlatform.REDCAP.value)
    openclinica = import_sub.add_parser("openclinica", help="OpenClinica 3 CRF template.")
    _add_common(openclinica)
    _add_source(openclinica, rules=True)
    openclinica.add_argument("--no-resume", action="store_true")
    openclinica.set_defaults(handler=_cmd_import, platform=SourcePlatform.OPENCLINICA3.value)

    for name, stage_id, helptext in (
        ("type", StageId.TYPE, "Type components and decide eligibility."),
        ("classify", StageId.CLASSIFY, "Assign role, domain, and intent."),
        ("retrieve", StageId.RETRIEVE, "Retrieve reference-item candidates."),
        ("assess", StageId.ASSESS, "Assess semantic dimensions and derive relations."),
        ("transform", StageId.TRANSFORM, "Assess transformation."),
    ):
        stage_parser = subcommands.add_parser(name, help=helptext)
        _add_common(stage_parser)
        stage_parser.add_argument("--run-id", required=True, help="Run to continue.")
        stage_parser.add_argument("--top-k", type=int, default=5, help="Candidates per component.")
        stage_parser.add_argument("--no-resume", action="store_true")
        target = StageId.DERIVE if stage_id is StageId.ASSESS else stage_id
        stage_parser.set_defaults(
            handler=lambda a, o, _stage=target: _cmd_stage(a, o, _stage),
        )

    runner = subcommands.add_parser("run", help="Run the full pipeline.")
    _add_common(runner)
    runner.add_argument("--manifest", type=Path, help="Run manifest YAML.")
    runner.add_argument("--crf", type=Path, help="Primary CRF file, for a single-package run.")
    runner.add_argument(
        "--platform", choices=[p.value for p in SourcePlatform], help="Source platform."
    )
    runner.add_argument("--study-id")
    runner.add_argument("--form-version")
    runner.add_argument(
        "--external-rules-expected",
        choices=[value.value for value in ExternalRulesExpected],
        default=ExternalRulesExpected.UNKNOWN.value,
    )
    runner.add_argument("--rules", type=Path, action="append")
    runner.add_argument(
        "--subject-scope",
        choices=[value.value for value in SubjectScope],
        default=SubjectScope.UNKNOWN.value,
    )
    runner.add_argument("--top-k", type=int, default=5)
    runner.add_argument("--no-resume", action="store_true")
    runner.add_argument("--database", type=Path, help="SQLite assertion store to write to.")
    runner.set_defaults(handler=_cmd_run)

    export = subcommands.add_parser("export-review", help="Write a review package.")
    _add_common(export)
    export.add_argument("--run-id", required=True)
    export.add_argument("--format", choices=("xlsx", "csv", "json"), default="xlsx")
    export.add_argument("--output", type=Path)
    export.add_argument("--top-k", type=int, default=5)
    export.set_defaults(handler=_cmd_export_review)

    import_review = subcommands.add_parser("import-review", help="Apply reviewer decisions.")
    _add_common(import_review)
    import_review.add_argument("--run-id", required=True)
    import_review.add_argument("--file", required=True, type=Path)
    import_review.add_argument(
        "--reviewer", required=True, help="Who reviewed. Recorded in the audit trail."
    )
    import_review.add_argument("--database", type=Path)
    import_review.add_argument("--top-k", type=int, default=5)
    import_review.set_defaults(handler=_cmd_import_review)

    for name, handler, helptext in (
        (
            "export-blind-target-review",
            _cmd_export_blind_target,
            "Blind packet: which reference item, if any? Withholds every pipeline candidate.",
        ),
        (
            "export-blind-pair-review",
            _cmd_export_blind_pair,
            "Blind packet: for this pair, what are D1-D7? Withholds every pipeline state.",
        ),
    ):
        blind = subcommands.add_parser(name, help=helptext)
        _add_common(blind)
        blind.add_argument("--run-id", required=True)
        blind.add_argument("--output", type=Path, help="Directory for the packet files.")
        blind.add_argument(
            "--salt",
            help="Salt for the opaque case ids. Defaults to the run id; vary it per round.",
        )
        blind.add_argument(
            "--cases", type=Path, help="Optional file of occurrence ids, one per line."
        )
        blind.add_argument("--top-k", type=int, default=5)
        blind.set_defaults(handler=handler)

    import_blind = subcommands.add_parser(
        "import-blind-review", help="Commit a returned blind adjudication. Reveals nothing."
    )
    import_blind.add_argument("--packet", required=True, type=Path, help="The packet manifest.")
    import_blind.add_argument("--file", required=True, type=Path, help="The returned CSV.")
    import_blind.add_argument("--reviewer", required=True)
    import_blind.add_argument("--pass-number", type=int, default=1, dest="pass_number")
    import_blind.add_argument("--output", type=Path)
    import_blind.set_defaults(handler=_cmd_import_blind_review)

    compare = subcommands.add_parser(
        "compare-review",
        help="Reveal: set a committed blind adjudication beside the pipeline.",
    )
    _add_common(compare)
    compare.add_argument("--run-id", required=True)
    compare.add_argument("--packet", required=True, type=Path)
    compare.add_argument("--adjudication", required=True, type=Path)
    compare.add_argument(
        "--key",
        required=True,
        type=Path,
        help="The withheld KEY-do-not-share file. Needed only to reveal.",
    )
    compare.add_argument("--output", type=Path)
    compare.add_argument("--top-k", type=int, default=5)
    compare.set_defaults(handler=_cmd_compare_review)

    from ovg_crf_mapper.pipeline.batching import DEFAULT_BATCH_SIZE

    for name, handler, helptext in (
        ("run-large", _cmd_run_large, "Run a large corpus in checkpointed batches."),
        ("resume", _cmd_resume, "Resume a large run. Completed batches are reused."),
        ("status", _cmd_status, "Report a large run's progress. Computes nothing."),
        ("retry-failed", _cmd_retry_failed, "Rerun only the batches that failed."),
        ("merge-results", _cmd_merge_results, "Merge batch outputs into JSON Lines."),
    ):
        large = subcommands.add_parser(name, help=helptext)
        _add_common(large)
        large.add_argument("--crf", required=True, type=Path, help="Primary CRF file.")
        large.add_argument("--platform", required=True, choices=[p.value for p in SourcePlatform])
        large.add_argument("--study-id")
        large.add_argument("--form-version")
        large.add_argument(
            "--external-rules-expected",
            choices=[value.value for value in ExternalRulesExpected],
            default=ExternalRulesExpected.UNKNOWN.value,
        )
        large.add_argument("--rules", type=Path, action="append")
        large.add_argument(
            "--subject-scope",
            choices=[value.value for value in SubjectScope],
            default=SubjectScope.UNKNOWN.value,
        )
        large.add_argument(
            "--batch-size",
            type=int,
            default=DEFAULT_BATCH_SIZE,
            dest="batch_size",
            help=(
                f"Occurrences per batch. Default {DEFAULT_BATCH_SIZE}, chosen to stay within "
                "a small machine rather than to be fast on a large one."
            ),
        )
        large.add_argument(
            "--progress-every",
            type=int,
            default=0,
            dest="progress_every",
            help="Report after every N batch-stages. 0 is silent until the end.",
        )
        if name == "merge-results":
            large.add_argument("--output", type=Path, help="Directory for the merged files.")
            large.add_argument("--stage", help="Merge only this stage.")
        large.set_defaults(handler=handler)

    queue = subcommands.add_parser("queue", help="Show the review queue from a store.")
    _add_common(queue)
    queue.add_argument("--database", required=True, type=Path)
    queue.add_argument("--json", action="store_true")
    queue.set_defaults(handler=_cmd_queue)

    evaluate = subcommands.add_parser("evaluate", help="Evaluate the pipeline, stage by stage.")
    _add_common(evaluate)
    evaluate.add_argument("--crf", required=True, type=Path, help="Primary CRF file.")
    evaluate.add_argument("--platform", required=True, choices=[p.value for p in SourcePlatform])
    evaluate.add_argument("--study-id")
    evaluate.add_argument(
        "--subject-scope",
        choices=[value.value for value in SubjectScope],
        default=SubjectScope.UNKNOWN.value,
    )
    evaluate.add_argument(
        "--gold", type=Path, help="Gold dataset (JSON or YAML). Absent is a valid state."
    )
    evaluate.add_argument(
        "--occurrence-gold",
        type=Path,
        help="OVG occurrence reference table (CSV). Use with --pair-gold.",
    )
    evaluate.add_argument(
        "--pair-gold",
        type=Path,
        help="OVG semantic-pair reference table (CSV). Use with --occurrence-gold.",
    )
    evaluate.add_argument(
        "--split",
        choices=[s.value for s in Split],
        help="Restrict evaluation to one split. Omit to evaluate every labelled case.",
    )
    evaluate.add_argument(
        "--rq1",
        action="store_true",
        help="Also run the three input-representation modes and compare them.",
    )
    evaluate.add_argument("--output", type=Path, help="Write the report as JSON.")
    evaluate.set_defaults(handler=_cmd_evaluate)

    return parser


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    """Entry point. Returns an exit code rather than raising."""
    stream = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        handler = args.handler
        result: int = handler(args, stream)
        return result
    except (
        ReferenceModelLoadError,
        ReferenceModelNotLoadedError,
        SourceImportError,
        StageExecutionError,
        # A committed adjudication is never overwritten (DL-052). That refusal is a normal
        # outcome for a user who ran the command twice, not an internal fault.
        FileExistsError,
        ValueError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_INPUT_ERROR


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
