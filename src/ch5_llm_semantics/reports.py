"""Deterministic reports. Synthetic demonstrations are labelled as such."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_llm_semantics import PACKAGE_VERSION
from ch5_llm_semantics.metrics import Metric

__all__ = ["write_reports"]


def write_reports(
    out_dir: Path,
    *,
    run_id: str,
    executed: bool,
    synthetic: bool,
    metrics: list[Metric],
    extras: dict[str, Any],
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    banner = []
    if not executed:
        banner.append("NOT RUN")
    if synthetic:
        banner.append("SYNTHETIC DEMONSTRATION — not empirical CRF evidence")
    header = {
        "run_id": run_id,
        "package_version": PACKAGE_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "labels": banner,
        "executed": executed,
        "synthetic": synthetic,
    }
    rows = [metric.as_dict() for metric in metrics]
    (out_dir / "metrics.json").write_text(
        json.dumps({"header": header, "metrics": rows, **extras}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    lines = ["# ch5_llm_semantics report", ""]
    if banner:
        lines.append("**" + " — ".join(banner) + "**")
        lines.append("")
    lines.append(f"run_id: `{run_id}`")
    lines.append("")
    lines.append("| metric | value | numerator | denominator | estimable | reason |")
    lines.append("|---|---|---|---|---|---|")
    for metric in metrics:
        value = "null" if metric.value is None else f"{metric.value:.3f}"
        lines.append(
            f"| {metric.name} | {value} | {metric.numerator} | {metric.denominator} | "
            f"{metric.estimable} | {metric.reason or ''} |"
        )
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Templates go to the caller's output directory. They must never be written
    # back into the experiments tree: running a report or the offline demo has to
    # leave tracked research artefacts untouched.
    methods = out_dir / "thesis_methods.md"
    results = out_dir / "thesis_results.md"
    if out_dir.is_dir():
        methods.write_text(
            "\n".join(
                [
                    "# Methods template (not a completed human review)",
                    "",
                    f"Package version: {PACKAGE_VERSION}",
                    f"Run: {run_id}",
                    "Populated only from verified configuration.",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        status = "not run" if not executed else ("synthetic demonstration" if synthetic else "executed")
        results.write_text(
            "\n".join(
                [
                    "# Results template",
                    "",
                    f"Status: **{status}**",
                    "Do not treat this file as empirical Chapter 5 evidence unless executed "
                    "against an adjudicated authorised set.",
                    "",
                ]
            ),
            encoding="utf-8",
        )
