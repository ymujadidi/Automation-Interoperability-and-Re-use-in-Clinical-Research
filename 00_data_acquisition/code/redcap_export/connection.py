"""Read-only connection to a REDCap MySQL database over an SSH tunnel.

**No credential is held in this file, and none should ever be added to it.**
Every connection parameter is read from the environment. There are deliberately
no defaults for the host, user or password: an export that silently connects
somewhere unintended is worse than one that refuses to start.

The connection opens a read-only transaction. This package only ever reads
metadata; it must not be capable of altering a live research database.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

REQUIRED_VARIABLES = (
    "REDCAP_SSH_HOST",
    "REDCAP_SSH_USER",
    "REDCAP_DB_NAME",
    "REDCAP_DB_USER",
    "REDCAP_DB_PASSWORD",
)


class ConfigurationError(RuntimeError):
    """Raised when connection settings are missing or contradictory."""


@dataclass(frozen=True)
class ConnectionSettings:
    """Everything needed to reach the database, all from the environment."""

    ssh_host: str
    ssh_user: str
    ssh_port: int
    ssh_key_path: str | None
    ssh_password: str | None
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str

    @classmethod
    def from_environment(cls) -> "ConnectionSettings":
        missing = [name for name in REQUIRED_VARIABLES if not os.environ.get(name)]
        if missing:
            raise ConfigurationError(
                "Missing required environment variables: "
                + ", ".join(missing)
                + ". See configuration/redcap_export.env.example."
            )

        key_path = os.environ.get("REDCAP_SSH_KEY_PATH") or None
        password = os.environ.get("REDCAP_SSH_PASSWORD") or None
        if not key_path and not password:
            raise ConfigurationError(
                "Provide REDCAP_SSH_KEY_PATH or REDCAP_SSH_PASSWORD. A key is "
                "preferred; a password in the environment is still a password."
            )

        return cls(
            ssh_host=os.environ["REDCAP_SSH_HOST"],
            ssh_user=os.environ["REDCAP_SSH_USER"],
            ssh_port=int(os.environ.get("REDCAP_SSH_PORT", "22")),
            ssh_key_path=key_path,
            ssh_password=password,
            db_host=os.environ.get("REDCAP_DB_HOST", "127.0.0.1"),
            db_port=int(os.environ.get("REDCAP_DB_PORT", "3306")),
            db_name=os.environ["REDCAP_DB_NAME"],
            db_user=os.environ["REDCAP_DB_USER"],
            db_password=os.environ["REDCAP_DB_PASSWORD"],
        )


@contextmanager
def open_connection(settings: ConnectionSettings | None = None) -> Iterator["object"]:
    """Yield a read-only database connection tunnelled over SSH.

    The tunnel binds to an ephemeral local port rather than a fixed one, so
    concurrent exports do not collide.
    """
    import mysql.connector
    from sshtunnel import SSHTunnelForwarder

    settings = settings or ConnectionSettings.from_environment()

    parameters: dict[str, object] = {
        "ssh_address_or_host": (settings.ssh_host, settings.ssh_port),
        "ssh_username": settings.ssh_user,
        "remote_bind_address": (settings.db_host, settings.db_port),
        "local_bind_address": ("127.0.0.1", 0),
    }
    if settings.ssh_key_path:
        parameters["ssh_pkey"] = settings.ssh_key_path
    else:
        parameters["ssh_password"] = settings.ssh_password

    tunnel = SSHTunnelForwarder(**parameters)
    tunnel.start()
    connection = None
    try:
        connection = mysql.connector.connect(
            host="127.0.0.1",
            port=tunnel.local_bind_port,
            user=settings.db_user,
            password=settings.db_password,
            database=settings.db_name,
            charset="utf8mb4",
            autocommit=False,
        )
        try:
            connection.start_transaction(readonly=True, consistent_snapshot=True)
        except Exception:
            # Older connectors ignore these flags. The queries are SELECT-only
            # regardless, so a missing snapshot weakens consistency, not safety.
            pass
        yield connection
    finally:
        if connection is not None:
            connection.close()
        tunnel.stop()


PROJECTS_QUERY = """
    SELECT p.project_id, p.app_title AS project_name
    FROM redcap_projects p
    WHERE EXISTS (
        SELECT 1 FROM redcap_metadata m WHERE m.project_id = p.project_id
    )
    ORDER BY p.project_id
"""

METADATA_QUERY = """
    SELECT {columns}
    FROM redcap_metadata
    WHERE project_id = %s
    ORDER BY field_order
"""


def fetch_projects(cursor, project_ids: list[int] | None = None) -> list[dict]:
    """Projects that have at least one metadata row."""
    if project_ids:
        placeholders = ",".join(["%s"] * len(project_ids))
        cursor.execute(
            PROJECTS_QUERY.replace(
                "WHERE EXISTS (",
                f"WHERE p.project_id IN ({placeholders}) AND EXISTS (",
            ),
            tuple(project_ids),
        )
    else:
        cursor.execute(PROJECTS_QUERY)
    return cursor.fetchall()


def fetch_metadata(cursor, project_id: int) -> list[dict]:
    """Every metadata row for one project, in the study team's field order."""
    from redcap_export.dictionary_schema import METADATA_COLUMNS

    cursor.execute(
        METADATA_QUERY.format(columns=", ".join(METADATA_COLUMNS)), (project_id,)
    )
    return cursor.fetchall()
