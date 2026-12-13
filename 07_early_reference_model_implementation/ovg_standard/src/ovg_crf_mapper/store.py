from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class Store:
    """SQLite persistence for runs, suggestions, and curation decisions."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS run (
                run_id TEXT PRIMARY KEY,
                standard_version TEXT NOT NULL,
                provider TEXT NOT NULL,
                model_id TEXT NOT NULL,
                params_json TEXT NOT NULL,
                prompt_hash TEXT NOT NULL,
                libs_json TEXT NOT NULL,
                started_utc TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS suggestion (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                variable TEXT NOT NULL,
                form TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                link_status TEXT NOT NULL,
                errors_json TEXT,
                created_utc TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES run(run_id)
            );
            CREATE TABLE IF NOT EXISTS curation (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                suggestion_id INTEGER NOT NULL,
                decision TEXT NOT NULL,
                edited_payload_json TEXT,
                curator TEXT NOT NULL,
                decided_utc TEXT NOT NULL,
                FOREIGN KEY (suggestion_id) REFERENCES suggestion(id)
            );
            """
        )
        self._conn.commit()
        self._migrate_schema()

    def _migrate_schema(self) -> None:
        cols = {
            row[1]
            for row in self._conn.execute("PRAGMA table_info(suggestion)").fetchall()
        }
        if "provenance_json" not in cols:
            self._conn.execute(
                "ALTER TABLE suggestion ADD COLUMN provenance_json TEXT"
            )
            self._conn.commit()

    def insert_run(
        self,
        run_id: str,
        *,
        standard_version: str,
        provider: str,
        model_id: str,
        params: dict[str, Any],
        prompt_hash: str,
        libraries: dict[str, Any],
        started_utc: str | None = None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO run (
                run_id, standard_version, provider, model_id,
                params_json, prompt_hash, libs_json, started_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                standard_version,
                provider,
                model_id,
                json.dumps(params),
                prompt_hash,
                json.dumps(libraries),
                started_utc or datetime.now(timezone.utc).isoformat(),
            ),
        )
        self._conn.commit()

    def insert_suggestion(
        self,
        run_id: str,
        *,
        variable: str,
        form: str,
        payload: dict[str, Any],
        link_status: str,
        errors: list[str] | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO suggestion (
                run_id, variable, form, payload_json, link_status,
                errors_json, provenance_json, created_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                variable,
                form,
                json.dumps(payload),
                link_status,
                json.dumps(errors or []),
                json.dumps(provenance or {}),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def list_suggestions(self, run_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT id, run_id, variable, form, payload_json, link_status,
                   errors_json, provenance_json, created_utc
            FROM suggestion WHERE run_id = ?
            ORDER BY id
            """,
            (run_id,),
        ).fetchall()
        return [_row_to_suggestion(r) for r in rows]

    def get_suggestion(self, suggestion_id: int) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM suggestion WHERE id = ?", (suggestion_id,)
        ).fetchone()
        return _row_to_suggestion(row) if row else None

    def insert_curation(
        self,
        suggestion_id: int,
        *,
        decision: str,
        curator: str,
        edited_payload: dict[str, Any] | None = None,
    ) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO curation (
                suggestion_id, decision, edited_payload_json,
                curator, decided_utc
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                suggestion_id,
                decision,
                json.dumps(edited_payload) if edited_payload else None,
                curator,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def list_gold_curations(self, run_id: str | None = None) -> list[dict[str, Any]]:
        query = """
            SELECT c.id AS curation_id, c.decision, c.edited_payload_json,
                   c.curator, c.decided_utc,
                   s.id AS suggestion_id, s.run_id, s.variable, s.form,
                   s.payload_json, s.link_status
            FROM curation c
            JOIN suggestion s ON s.id = c.suggestion_id
            WHERE c.decision IN ('curated', 'approved', 'rejected')
        """
        params: tuple[Any, ...] = ()
        if run_id:
            query += " AND s.run_id = ?"
            params = (run_id,)
        rows = self._conn.execute(query, params).fetchall()
        return [_row_to_gold(r) for r in rows]

    def curation_decisions_for_run(self, run_id: str) -> dict[int, str]:
        """Latest human decision per suggestion id (no row fan-out)."""
        rows = self._conn.execute(
            """
            SELECT c.suggestion_id, c.decision
            FROM curation c
            JOIN suggestion s ON s.id = c.suggestion_id
            WHERE s.run_id = ?
              AND c.decision IN ('curated', 'approved', 'rejected')
            ORDER BY c.id
            """,
            (run_id,),
        ).fetchall()
        return {int(row["suggestion_id"]): row["decision"] for row in rows}


def _row_to_suggestion(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    provenance_raw = row["provenance_json"] if "provenance_json" in keys else "{}"
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "variable": row["variable"],
        "form": row["form"],
        "payload": json.loads(row["payload_json"]),
        "link_status": row["link_status"],
        "errors": json.loads(row["errors_json"] or "[]"),
        "provenance": json.loads(provenance_raw or "{}"),
        "created_utc": row["created_utc"],
    }


def _row_to_gold(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "curation_id": row["curation_id"],
        "decision": row["decision"],
        "edited_payload": (
            json.loads(row["edited_payload_json"])
            if row["edited_payload_json"]
            else None
        ),
        "curator": row["curator"],
        "decided_utc": row["decided_utc"],
        "suggestion_id": row["suggestion_id"],
        "run_id": row["run_id"],
        "variable": row["variable"],
        "form": row["form"],
        "payload": json.loads(row["payload_json"]),
        "link_status": row["link_status"],
    }
