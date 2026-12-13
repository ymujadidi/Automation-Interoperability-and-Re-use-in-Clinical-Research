"""SQLite ledger plus append-only response files. Cache only the same scheduled unit."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ch5_llm_semantics.schedule import ScheduledUnit

__all__ = ["LEDGER_VERSION", "RunLedger"]

LEDGER_VERSION = "ch5-ledger-1.0.0"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS units (
    unit_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    model_revision TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    condition TEXT NOT NULL,
    repetition INTEGER NOT NULL,
    input_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    response_hash TEXT,
    started_at TEXT,
    ended_at TEXT,
    usage_json TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS run_state (
    run_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    freeze_hash TEXT,
    updated_at TEXT NOT NULL
);
"""


class RunLedger:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)
        self._db.commit()
        self.responses_path = path.with_suffix(".responses.jsonl")

    def set_state(self, run_id: str, state: str, freeze_hash: str | None = None) -> None:
        self._db.execute(
            """
            INSERT INTO run_state(run_id, state, freeze_hash, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                state=excluded.state,
                freeze_hash=COALESCE(excluded.freeze_hash, run_state.freeze_hash),
                updated_at=excluded.updated_at
            """,
            (run_id, state, freeze_hash, datetime.now(UTC).isoformat()),
        )
        self._db.commit()

    def get_state(self, run_id: str) -> str | None:
        row = self._db.execute(
            "SELECT state FROM run_state WHERE run_id = ?", (run_id,)
        ).fetchone()
        return None if row is None else str(row[0])

    def completed(self, unit: ScheduledUnit) -> bool:
        row = self._db.execute(
            "SELECT status FROM units WHERE unit_id = ?", (unit.unit_id,)
        ).fetchone()
        return bool(row and row[0] in {"completed", "failed_terminal"})

    def record_attempt(
        self,
        unit: ScheduledUnit,
        *,
        status: str,
        attempt: int,
        response_hash: str | None,
        usage: dict[str, Any] | None,
        error: str | None,
        started_at: datetime | None,
        ended_at: datetime | None,
        payload: dict[str, Any],
    ) -> None:
        self._db.execute(
            """
            INSERT INTO units(
                unit_id, run_id, model_revision, pair_id, condition, repetition,
                input_hash, status, attempt, response_hash, started_at, ended_at,
                usage_json, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(unit_id) DO UPDATE SET
                status=excluded.status,
                attempt=excluded.attempt,
                response_hash=excluded.response_hash,
                started_at=excluded.started_at,
                ended_at=excluded.ended_at,
                usage_json=excluded.usage_json,
                error=excluded.error
            """,
            (
                unit.unit_id,
                unit.run_id,
                unit.model_revision,
                unit.pair_id,
                unit.condition,
                unit.repetition,
                unit.input_hash,
                status,
                attempt,
                response_hash,
                started_at.isoformat() if started_at else None,
                ended_at.isoformat() if ended_at else None,
                json.dumps(usage or {}),
                error,
            ),
        )
        self._db.commit()
        line = json.dumps({"unit_id": unit.unit_id, **payload}, sort_keys=True)
        with self.responses_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def counts(self, run_id: str) -> dict[str, int]:
        rows = self._db.execute(
            "SELECT status, COUNT(*) FROM units WHERE run_id = ? GROUP BY status",
            (run_id,),
        ).fetchall()
        return {str(status): int(count) for status, count in rows}

    def load_predictions(self, run_id: str) -> list[dict[str, Any]]:
        if not self.responses_path.is_file():
            return []
        records = []
        for line in self.responses_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            if payload.get("run_id") == run_id:
                records.append(payload)
        return records
