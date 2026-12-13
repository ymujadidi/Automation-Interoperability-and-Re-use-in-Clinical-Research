"""Human-readable summary of a loaded reference model.

Plan Stage 2 acceptance requires that a validated summary can be printed. This is that
summary and nothing more: the full CLI is Stage 12.

Run with ``python -m ovg_crf_mapper.reference_model <workbook>``.
"""

from __future__ import annotations

import sys
from pathlib import Path

from ovg_crf_mapper.reference_model.exceptions import ReferenceModelLoadError
from ovg_crf_mapper.reference_model.loader import build_manifest, load_reference_model
from ovg_crf_mapper.reference_model.models import ReferenceModelManifest

__all__ = ["format_summary", "main"]


def format_summary(manifest: ReferenceModelManifest) -> str:
    """Render a manifest as text.

    The freeze state and every finding are shown, because a summary that hid an
    unfrozen model or a warning would misrepresent what was loaded.
    """
    binding = manifest.binding
    freeze = "frozen" if binding.framework_frozen else "NOT FROZEN"
    lines = [
        f"OVG CRF Reference Model {binding.framework_version} ({freeze})",
        f"  status              {binding.framework_status}",
        f"  workbook            {binding.workbook_path}",
        f"  checksum            {binding.workbook_checksum}",
        f"  loaded at           {binding.loaded_at.isoformat()}",
        f"  loader version      {binding.loader_version}",
        "",
        f"  reference items     {manifest.item_count}",
        f"  modules             {manifest.module_count}",
        f"  value sets          {manifest.value_set_count}",
        f"  dimensions          {manifest.dimension_count}",
        f"  correspondence      {manifest.correspondence_rule_count} rules",
        f"  transformation      {manifest.transformation_rule_count} rules "
        f"({manifest.executable_transformation_rule_count} executable)",
        f"  classification      {manifest.role_count} roles, "
        f"{manifest.domain_count} domains, {manifest.intent_count} intents",
    ]

    if manifest.non_executable_transformation_rules:
        lines += [
            "",
            "  not executable      "
            + ", ".join(manifest.non_executable_transformation_rules)
            + "  (loaded and preserved, never applied)",
        ]

    compatibility = binding.compatibility
    lines += [
        "",
        f"  framework compat    {'ok' if compatibility.compatible else 'CONFLICT'}"
        f"  (dimensions {', '.join(compatibility.dimension_ids_in_workbook)})",
        f"  policy version      {compatibility.policy_version}",
        f"  policy references   {len(compatibility.policy_references_checked)} checked",
    ]

    lines += ["", f"  findings            {manifest.findings.summary()}"]
    for finding in manifest.findings.findings:
        lines.append(f"    [{finding.severity.value:7}] {finding.code} @ {finding.locator}")
        lines.append(f"              {finding.message}")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Load a workbook and print its summary. Returns a process exit code."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print(
            "usage: python -m ovg_crf_mapper.reference_model <workbook.xlsx>",
            file=sys.stderr,
        )
        return 2

    try:
        model = load_reference_model(Path(args[0]))
    except ReferenceModelLoadError as error:
        # The failure kind is part of the message: structure, content, framework, or policy.
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1

    print(format_summary(build_manifest(model)))
    return 0
