"""Review export/import. Does not annotate real cases or use an LLM judge."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ch5_llm_semantics.schemas import (
    ClassificationReferenceRecord,
    InferenceBundle,
    ReferenceRecord,
    ReviewerStream,
)
from ovg_crf_mapper.provenance.hashing import hash_file

__all__ = [
    "export_review",
    "import_classification_reference",
    "import_reference",
    "load_restricted_pair_annotations",
    "load_selection_manifest",
]


def export_review(
    bundles: list[InferenceBundle],
    *,
    scope: str,
    out_dir: Path,
    instrument: dict[str, Any],
) -> Path:
    """Write blinded CSV plus a local HTML evidence view. Judgement cells are blank."""
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"review_{scope}.csv"
    html_path = out_dir / f"review_{scope}.html"
    fieldnames = [
        "blind_pair_id",
        "evidence_scope",
        "source_version",
        "reference_version",
        "D1",
        "D2",
        "D3",
        "D4",
        "D4q_invocation",
        "D4q",
        "D5",
        "D6",
        "justification",
        "reviewer_id",
        "reviewed_at",
        "instrument_version",
    ]
    rows = []
    html_blocks = []
    for index, bundle in enumerate(sorted(bundles, key=lambda item: item.pair_id), start=1):
        blind = f"P{index:03d}"
        rendering = bundle.renderings["W" if scope == "wording" else "F"]
        rows.append(
            {
                "blind_pair_id": blind,
                "evidence_scope": scope,
                "source_version": bundle.source_version or "",
                "reference_version": bundle.reference_version or "",
                "D1": "",
                "D2": "",
                "D3": "",
                "D4": "",
                "D4q_invocation": "",
                "D4q": "",
                "D5": "",
                "D6": "",
                "justification": "",
                "reviewer_id": "",
                "reviewed_at": "",
                "instrument_version": instrument.get("framework_version", ""),
            }
        )
        html_blocks.append(
            f"<section data-blind='{blind}'><h2>{blind}</h2>"
            f"<pre>{_escape(rendering.text)}</pre>"
            f"<h3>candidate</h3><pre>{_escape(json.dumps(bundle.candidate, indent=2))}</pre>"
            "</section>"
        )
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    html_path.write_text(
        "<!DOCTYPE html><html><body>"
        + "<p>Local evidence view. Not a web application.</p>"
        + "".join(html_blocks)
        + "</body></html>",
        encoding="utf-8",
    )
    mapping = out_dir / f"blind_map_{scope}.json"
    mapping.write_text(
        json.dumps(
            {
                "note": "Keep this mapping restricted. It is not a model input.",
                "pairs": [
                    {"blind_pair_id": f"P{i:03d}", "pair_id": bundle.pair_id}
                    for i, bundle in enumerate(sorted(bundles, key=lambda item: item.pair_id), start=1)
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return csv_path


def import_reference(path: Path, *, mapping_path: Path, evidence_scope: str) -> list[ReferenceRecord]:
    mapping = {row["blind_pair_id"]: row["pair_id"] for row in json.loads(mapping_path.read_text())["pairs"]}
    freeze = hash_file(path)
    records: list[ReferenceRecord] = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            pair_id = mapping[row["blind_pair_id"]]
            dimensions = {key: (row.get(key) or None) for key in ("D1", "D2", "D3", "D4", "D5", "D6")}
            records.append(
                ReferenceRecord(
                    pair_id=pair_id,
                    evidence_scope=evidence_scope,
                    source_version=row.get("source_version") or None,
                    reference_version=row.get("reference_version") or None,
                    dimensions=dimensions,
                    d4q_invocation=row.get("D4q_invocation") or "not_invoked",
                    d4q_state=row.get("D4q") or None,
                    derived_outcome=row.get("derived_outcome") or None,
                    decision_outcome=row.get("decision_outcome") or "abstain",
                    reviewer_provenance={
                        "reviewer_id": row.get("reviewer_id"),
                        "reviewed_at": row.get("reviewed_at"),
                        "instrument_version": row.get("instrument_version"),
                    },
                    freeze_hash=freeze,
                )
            )
    return records


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def load_selection_manifest(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("mode") not in {None, "legacy_reviewed_reanalysis"}:
        raise ValueError(
            "selection manifest mode must be legacy_reviewed_reanalysis; "
            "selected cases are not the original Stage D cohort"
        )
    return payload


def load_restricted_pair_annotations(path: Path) -> list[dict[str, Any]]:
    """Load the supplied restricted JSONL. Does not derive outcomes."""
    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in {path.name}:{line_number}") from exc
            if not isinstance(record, dict):
                raise ValueError(f"{path.name}:{line_number} is not an object")
            records.append(record)
    streams = {str(row.get("reviewer_stream")) for row in records}
    if streams - {"A", "B"}:
        raise ValueError("restricted pair annotations must use reviewer_stream A or B only")
    return records


def import_classification_reference(
    path: Path, *, selected_ids: set[str] | None = None
) -> list[ClassificationReferenceRecord]:
    freeze = hash_file(path)
    records: list[ClassificationReferenceRecord] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            raw = json.loads(line)
            analysis_id = str(raw.get("analysis_id") or "")
            if selected_ids is not None and analysis_id not in selected_ids:
                continue
            stream = ReviewerStream(str(raw["reviewer_stream"]))
            if stream not in {ReviewerStream.A, ReviewerStream.B}:
                raise ValueError("classification reference streams must stay A or B")
            records.append(
                ClassificationReferenceRecord(
                    analysis_id=analysis_id,
                    reviewer_stream=stream,
                    role=_axis(raw, "role", "Role"),
                    domain_primary=_axis(raw, "domain_primary", "Domain_Primary"),
                    intent=_axis(raw, "intent", "Intent"),
                    role_decision_basis=_axis(
                        raw, "role_decision_basis", "Role_Decision_Basis", "decision_basis"
                    ),
                    domain_decision_basis=_axis(
                        raw, "domain_decision_basis", "Domain_Decision_Basis"
                    ),
                    intent_decision_basis=_axis(
                        raw, "intent_decision_basis", "Intent_Decision_Basis"
                    ),
                    reference_decision=_axis(raw, "reference_decision", "Reference_Decision"),
                    freeze_hash=freeze,
                    reviewer_provenance={"reviewer_stream": stream.value},
                )
            )
    return records


def _axis(raw: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        if raw.get(key) not in {None, ""}:
            return str(raw[key])
        classifications = raw.get("classifications")
        if isinstance(classifications, Mapping) and classifications.get(key) not in {None, ""}:
            return str(classifications[key])
    return None
