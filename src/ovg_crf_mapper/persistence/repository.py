"""Persist governed assertions.

A SQLite store for development, behind an interface so PostgreSQL or Mauro can replace it
without the pipeline noticing.

The audit trail is **append-only**. Updating an assertion writes a new revision rather than
overwriting the old one, so the history of a decision survives its revision — which is what
makes "every persisted assertion is auditable" true rather than aspirational.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from ovg_crf_mapper.contracts.governance import GovernedAssertion
from ovg_crf_mapper.provenance.hashing import reproducible_digest

__all__ = ["SCHEMA_VERSION", "AssertionRepository", "SqliteAssertionRepository"]

#: Bumped when the stored shape changes in a way that requires migration.
SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assertion_revision (
    assertion_id              TEXT    NOT NULL,
    revision                  INTEGER NOT NULL,
    source_occurrence_id      TEXT    NOT NULL,
    target_standard_id        TEXT,
    link_status               TEXT    NOT NULL,
    reference_model_version   TEXT,
    reference_model_checksum  TEXT,
    config_hash               TEXT,
    code_version              TEXT,
    content_digest            TEXT    NOT NULL,
    payload                   TEXT    NOT NULL,
    written_at                TEXT    NOT NULL,
    PRIMARY KEY (assertion_id, revision)
);

CREATE INDEX IF NOT EXISTS idx_assertion_current
    ON assertion_revision (assertion_id, revision DESC);
CREATE INDEX IF NOT EXISTS idx_assertion_occurrence
    ON assertion_revision (source_occurrence_id);
CREATE INDEX IF NOT EXISTS idx_assertion_status
    ON assertion_revision (link_status);
"""


@runtime_checkable
class AssertionRepository(Protocol):
    """Stores and retrieves governed assertions."""

    def save(self, assertions: Sequence[GovernedAssertion]) -> int:
        """Persist assertions, returning how many new revisions were written."""
        ...

    def get(self, assertion_id: str) -> GovernedAssertion | None:
        """The current revision of one assertion."""
        ...

    def history(self, assertion_id: str) -> tuple[GovernedAssertion, ...]:
        """Every revision, oldest first."""
        ...

    def all_current(self) -> tuple[GovernedAssertion, ...]:
        """The current revision of every assertion."""
        ...


class SqliteAssertionRepository:
    """SQLite-backed store. Development default; PostgreSQL-compatible schema."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._path = str(path)
        self._memory_connection: sqlite3.Connection | None = None
        if self._path == ":memory:":
            # An in-memory database vanishes when its connection closes, so one is held open.
            self._memory_connection = sqlite3.connect(self._path)
        with self._connect() as connection:
            connection.executescript(_SCHEMA)
            connection.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('version', ?)",
                (str(SCHEMA_VERSION),),
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self._memory_connection is not None:
            yield self._memory_connection
            self._memory_connection.commit()
            return
        connection = sqlite3.connect(self._path)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def save(self, assertions: Sequence[GovernedAssertion]) -> int:
        """Write a new revision for each assertion whose content has changed.

        An unchanged assertion writes nothing, so re-running a pipeline does not inflate the
        history with identical revisions. Content is compared by digest with runtime fields
        excluded, so a differing timestamp alone is not a change.
        """
        written = 0
        now = datetime.now(UTC).isoformat()

        with self._connect() as connection:
            for assertion in assertions:
                digest = reproducible_digest(assertion)
                row = connection.execute(
                    "SELECT revision, content_digest FROM assertion_revision "
                    "WHERE assertion_id = ? ORDER BY revision DESC LIMIT 1",
                    (assertion.assertion_id,),
                ).fetchone()

                if row is not None and row[1] == digest:
                    continue

                revision = (row[0] + 1) if row is not None else 1
                connection.execute(
                    "INSERT INTO assertion_revision ("
                    " assertion_id, revision, source_occurrence_id, target_standard_id,"
                    " link_status, reference_model_version, reference_model_checksum,"
                    " config_hash, code_version, content_digest, payload, written_at"
                    ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        assertion.assertion_id,
                        revision,
                        assertion.source_occurrence_id,
                        assertion.target_standard_id,
                        assertion.link_status,
                        assertion.reference_model_version,
                        assertion.reference_model_checksum,
                        assertion.config_hash,
                        assertion.code_version,
                        digest,
                        assertion.model_dump_json(),
                        now,
                    ),
                )
                written += 1
        return written

    def get(self, assertion_id: str) -> GovernedAssertion | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM assertion_revision WHERE assertion_id = ? "
                "ORDER BY revision DESC LIMIT 1",
                (assertion_id,),
            ).fetchone()
        return GovernedAssertion.model_validate_json(row[0]) if row else None

    def history(self, assertion_id: str) -> tuple[GovernedAssertion, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM assertion_revision WHERE assertion_id = ? "
                "ORDER BY revision ASC",
                (assertion_id,),
            ).fetchall()
        return tuple(GovernedAssertion.model_validate_json(row[0]) for row in rows)

    def all_current(self) -> tuple[GovernedAssertion, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM assertion_revision r WHERE revision = ("
                "  SELECT MAX(revision) FROM assertion_revision"
                "  WHERE assertion_id = r.assertion_id"
                ") ORDER BY assertion_id",
            ).fetchall()
        return tuple(GovernedAssertion.model_validate_json(row[0]) for row in rows)

    def by_status(self, status: str) -> tuple[GovernedAssertion, ...]:
        return tuple(a for a in self.all_current() if a.link_status == status)

    def revision_count(self, assertion_id: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) FROM assertion_revision WHERE assertion_id = ?",
                (assertion_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    def export_json(self) -> str:
        """Every current assertion as a JSON array, for a review package."""
        return json.dumps(
            [json.loads(a.model_dump_json()) for a in self.all_current()],
            indent=2,
            ensure_ascii=False,
        )
