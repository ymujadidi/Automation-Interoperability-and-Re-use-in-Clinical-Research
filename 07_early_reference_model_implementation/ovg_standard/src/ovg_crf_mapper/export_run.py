from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from ovg_crf_mapper.payload_utils import enforce_schema_link_status
from ovg_crf_mapper.store import Store

FULL_DETAIL_COLUMNS = [
    "variable",
    "form",
    "field_type",
    "source_label",
    "label_raw",
    "operational_link_status",
    "source_field",
    "candidate_standard_items",
    "suggested_link_type",
    "link_status",
    "classification",
    "rationale",
    "value_set_mapping",
    "conversion",
    "missing_information",
    "confidence",
    "recommended_action",
    "disambiguation_checks",
    "errors",
    "human_decision",
]

SUMMARY_EXPORT_COLUMNS = [
    "variable",
    "form",
    "source_label",
    "field_type",
    "suggested_link_type",
    "operational_link_status",
    "link_status",
    "recommended_action",
    "confidence",
    "standard_id",
    "standard_name",
    "transform_rule_id",
    "rationale",
]


class ExportIntegrityError(Exception):
    """Export or coverage assertion failed."""


def _compact_json(value: Any) -> str:
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _chosen_standard_item(payload: dict[str, Any]) -> tuple[str, str]:
    items = payload.get("candidate_standard_items") or []
    if not items:
        return "", ""
    ranked = sorted(items, key=lambda x: x.get("rank", 999))
    top = ranked[0]
    sid = top.get("standard_id", "")
    name = top.get("canonical_name") or top.get("preferred_label") or ""
    return sid, name


def build_suggestion_rows(
    store: Store,
    run_id: str,
    *,
    fields_by_key: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """One export row per suggestion (variable, form). No curation join fan-out."""
    suggestions = store.list_suggestions(run_id)
    curation_by_suggestion = store.curation_decisions_for_run(run_id)
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for row in suggestions:
        key = (row["variable"], row["form"])
        if key in seen:
            raise ExportIntegrityError(
                f"Duplicate suggestion rows for {key[0]!r} on form {key[1]!r}"
            )
        seen.add(key)

        payload = enforce_schema_link_status(row["payload"])
        source = payload.get("source_field") or {}
        field_meta = (fields_by_key or {}).get(key, {})
        human = curation_by_suggestion.get(row["id"])

        rows.append(
            {
                "suggestion_id": row["id"],
                "variable": row["variable"],
                "form": row["form"],
                "field_type": field_meta.get("field_type", ""),
                "source_label": source.get("label", ""),
                "label_raw": field_meta.get("label_raw")
                or source.get("label_raw")
                or "",
                "operational_link_status": row["link_status"],
                "source_field": payload.get("source_field"),
                "candidate_standard_items": payload.get("candidate_standard_items"),
                "suggested_link_type": payload.get("suggested_link_type"),
                "link_status": payload.get("link_status"),
                "classification": payload.get("classification"),
                "rationale": payload.get("rationale"),
                "value_set_mapping": payload.get("value_set_mapping"),
                "conversion": payload.get("conversion"),
                "missing_information": payload.get("missing_information"),
                "confidence": payload.get("confidence"),
                "recommended_action": payload.get("recommended_action"),
                "disambiguation_checks": payload.get("disambiguation_checks"),
                "errors": row.get("errors") or [],
                "human_decision": human,
                "provenance": row.get("provenance") or {},
            }
        )
    return rows


def assert_coverage(input_count: int, output_count: int) -> None:
    if input_count != output_count:
        raise ExportIntegrityError(
            f"Coverage assertion failed: input_field_count={input_count} "
            f"output_field_count={output_count}"
        )


def assert_export_integrity(rows: list[dict[str, Any]]) -> None:
    """Enforce one row per field and no false human promotion in export."""
    keys: set[tuple[str, str]] = set()
    for row in rows:
        key = (row["variable"], row["form"])
        if key in keys:
            raise ExportIntegrityError(f"Duplicate export row for {key}")
        keys.add(key)

        payload_status = row.get("link_status")
        if payload_status != "suggested":
            raise ExportIntegrityError(
                f"Payload link_status must be 'suggested' for {key}, "
                f"got {payload_status!r}"
            )

        human = row.get("human_decision")
        if human and human not in {"curated", "approved", "rejected"}:
            raise ExportIntegrityError(
                f"Invalid human_decision {human!r} for {key}"
            )

        op_status = row.get("operational_link_status")
        if op_status not in {"suggested", "needs_review"}:
            raise ExportIntegrityError(
                f"Invalid operational_link_status {op_status!r} for {key}"
            )


def write_suggestions_csv(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FULL_DETAIL_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "variable": row["variable"],
                    "form": row["form"],
                    "field_type": row.get("field_type", ""),
                    "source_label": row.get("source_label", ""),
                    "label_raw": row.get("label_raw", ""),
                    "operational_link_status": row["operational_link_status"],
                    "source_field": _compact_json(row.get("source_field")),
                    "candidate_standard_items": _compact_json(
                        row.get("candidate_standard_items")
                    ),
                    "suggested_link_type": row.get("suggested_link_type", ""),
                    "link_status": row.get("link_status", ""),
                    "classification": _compact_json(row.get("classification")),
                    "rationale": row.get("rationale", ""),
                    "value_set_mapping": _compact_json(row.get("value_set_mapping")),
                    "conversion": _compact_json(row.get("conversion")),
                    "missing_information": _compact_json(row.get("missing_information")),
                    "confidence": row.get("confidence", ""),
                    "recommended_action": row.get("recommended_action", ""),
                    "disambiguation_checks": _compact_json(
                        row.get("disambiguation_checks")
                    ),
                    "errors": _compact_json(row.get("errors")),
                    "human_decision": row.get("human_decision") or "",
                }
            )
    return path


def write_gold_csv(path: Path, rows: list[dict[str, Any]]) -> Path:
    """Export human-curated rows only (zero rows when no curation exists)."""
    gold = [r for r in rows if r.get("human_decision") in {"curated", "approved", "rejected"}]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "variable",
                "form",
                "human_decision",
                "suggested_link_type",
                "standard_id",
                "recommended_action",
            ],
        )
        writer.writeheader()
        for row in gold:
            sid, _ = _chosen_standard_item(
                {
                    "candidate_standard_items": row.get("candidate_standard_items"),
                }
            )
            writer.writerow(
                {
                    "variable": row["variable"],
                    "form": row["form"],
                    "human_decision": row["human_decision"],
                    "suggested_link_type": row.get("suggested_link_type", ""),
                    "standard_id": sid,
                    "recommended_action": row.get("recommended_action", ""),
                }
            )
    return path
