from __future__ import annotations

import json
import logging
from pathlib import Path

import typer

from ovg_crf_mapper.config import create_provider, load_settings
from ovg_crf_mapper.curate import curate_cli
from ovg_crf_mapper.evaluate import evaluate_and_write
from ovg_crf_mapper.export_run import (
    build_suggestion_rows,
    write_gold_csv,
    write_suggestions_csv,
)
from ovg_crf_mapper.logging_config import configure_logging
from ovg_crf_mapper.redcap import parse_redcap_dictionary
from ovg_crf_mapper.standard import load_standard
from ovg_crf_mapper.store import Store
from ovg_crf_mapper.suggester import run_dictionary

logger = logging.getLogger(__name__)

app = typer.Typer(help="OVG CRF Standard Mapper CLI")


def _resolve_log_level(
    *,
    verbose: bool,
    quiet: bool,
    config_level: str,
) -> str:
    if quiet and verbose:
        raise typer.BadParameter("Use only one of --verbose or --quiet")
    if verbose:
        return "DEBUG"
    if quiet:
        return "WARNING"
    return config_level


def _run_id_from_dir(run_dir: Path) -> str:
    audit_path = run_dir / "audit.json"
    if audit_path.exists():
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        return audit["run_id"]
    return run_dir.name


@app.command("ingest")
def ingest(
    dict_path: Path = typer.Option(..., "--dict", help="REDCap dictionary CSV/XLSX"),
    out: Path = typer.Option(
        Path("data/inputs/parsed_fields.json"),
        "--out",
        help="Cached SourceFields JSON",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
    quiet: bool = typer.Option(False, "--quiet", "-q"),
    config: Path = typer.Option(Path("config.yaml"), "--config"),
) -> None:
    settings = load_settings(config)
    configure_logging(
        _resolve_log_level(verbose=verbose, quiet=quiet, config_level=settings.log_level)
    )
    logger.info("Parsing dictionary %s", dict_path)
    fields = parse_redcap_dictionary(dict_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps([f.model_dump() for f in fields], indent=2),
        encoding="utf-8",
    )
    logger.info("Parsed %d fields -> %s", len(fields), out)
    typer.echo(f"Parsed {len(fields)} fields -> {out}")


@app.command("suggest")
def suggest(
    dict_path: Path = typer.Option(..., "--dict", help="REDCap dictionary"),
    provider_name: str = typer.Option(None, "--provider", help="LLM provider name"),
    out: Path = typer.Option(Path("data/runs"), "--out", help="Runs output directory"),
    config: Path = typer.Option(Path("config.yaml"), "--config"),
    limit: int = typer.Option(None, "--limit", help="Max fields to process"),
    concurrency: int = typer.Option(
        None, "--concurrency", help="Parallel field workers (overrides config)"
    ),
    two_pass: bool = typer.Option(
        False,
        "--two-pass",
        help="After fast pass, re-run needs_review/low-confidence with thinking",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging"),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Warnings and errors only"),
) -> None:
    settings = load_settings(config)
    overrides: dict = {}
    if provider_name:
        overrides["provider"] = provider_name
    if concurrency is not None:
        overrides["concurrency"] = max(1, concurrency)
    if two_pass:
        overrides["two_pass"] = True
    if overrides:
        settings = settings.model_copy(update=overrides)

    log_level = _resolve_log_level(
        verbose=verbose, quiet=quiet, config_level=settings.log_level
    )
    configure_logging(log_level)

    logger.info("Loading standard from %s", settings.standard_dir)
    standard = load_standard(settings.standard_dir)
    logger.info(
        "Standard v%s loaded (%d items)",
        standard.standard_version,
        len(standard.items),
    )

    logger.info("Creating provider %s", settings.provider)
    provider = create_provider(settings)
    logger.info("Provider ready: %s / %s", provider.name, provider.model_id)

    logger.info("Parsing dictionary %s", dict_path)
    all_fields = parse_redcap_dictionary(dict_path)
    if limit:
        fields = all_fields[:limit]
        logger.info(
            "Processing %d of %d fields (--limit)",
            len(fields),
            len(all_fields),
        )
    else:
        fields = all_fields
        logger.info("Dictionary has %d fields to process", len(fields))

    result = run_dictionary(
        fields,
        settings=settings,
        provider=provider,
        standard=standard,
        run_dir=out,
    )

    run_path = Path(result["run_dir"])
    perf = result.get("performance", {})
    typer.echo(f"Run {result['run_id']} -> {run_path}")
    typer.echo(f"Report CSV -> {run_path / 'export.csv'} (one row per field)")
    if perf:
        typer.echo(
            f"Completed in {perf.get('elapsed_seconds', '?')}s — "
            f"skipped_llm={perf.get('skipped_llm', 0)}, "
            f"llm_calls={perf.get('llm_calls', 0)}, "
            f"cache_hits={perf.get('cache_hits', 0)}"
        )
        if settings.provider == "local" and settings.concurrency > 1:
            typer.echo(
                f"Tip: OLLAMA_NUM_PARALLEL={settings.concurrency} "
                f"OLLAMA_KEEP_ALIVE=30m for parallel local runs"
            )


@app.command("curate")
def curate(
    run: Path = typer.Option(..., "--run", help="Run directory"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
    quiet: bool = typer.Option(False, "--quiet", "-q"),
    config: Path = typer.Option(Path("config.yaml"), "--config"),
) -> None:
    settings = load_settings(config)
    configure_logging(
        _resolve_log_level(verbose=verbose, quiet=quiet, config_level=settings.log_level)
    )
    curate_cli(run)


@app.command("evaluate")
def evaluate(
    run: Path = typer.Option(..., "--run", help="Run directory"),
    gold: Path = typer.Option(None, "--gold", help="Gold SQLite DB (default: run/run.db)"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
    quiet: bool = typer.Option(False, "--quiet", "-q"),
    config: Path = typer.Option(Path("config.yaml"), "--config"),
) -> None:
    settings = load_settings(config)
    configure_logging(
        _resolve_log_level(verbose=verbose, quiet=quiet, config_level=settings.log_level)
    )
    db = gold or (run / "run.db")
    logger.info("Evaluating run %s against %s", run, db)
    metrics = evaluate_and_write(run, db_path=db)
    logger.info("Metrics written (gold_count=%d)", metrics["gold_count"])
    typer.echo(f"metrics.json written (gold_count={metrics['gold_count']})")


@app.command("export")
def export(
    run: Path = typer.Option(..., "--run"),
    fmt: str = typer.Option("csv", "--format", help="csv (suggestions), gold, or jsonld"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
    quiet: bool = typer.Option(False, "--quiet", "-q"),
    config: Path = typer.Option(Path("config.yaml"), "--config"),
) -> None:
    settings = load_settings(config)
    configure_logging(
        _resolve_log_level(verbose=verbose, quiet=quiet, config_level=settings.log_level)
    )

    store = Store(run / "run.db")
    run_id = _run_id_from_dir(run)
    rows = build_suggestion_rows(store, run_id)
    store.close()

    if fmt == "jsonld":
        out = run / "export.jsonld"
        out.write_text(
            json.dumps({"@graph": [r["source_field"] for r in rows]}, indent=2),
            encoding="utf-8",
        )
    elif fmt == "gold":
        out = run / "export_gold.csv"
        write_gold_csv(out, rows)
    else:
        out = run / "export.csv"
        write_suggestions_csv(out, rows)

    logger.info("Exported %d suggestion rows -> %s", len(rows), out)
    typer.echo(f"Exported {len(rows)} rows -> {out}")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
