"""Export one REDCap data dictionary per project, to a directory tree.

Each project is written to ``<output>/<project_id>/Variable_Dictionary.csv``
alongside a small ``project_info.txt`` recording the project's identifier and
title, so a dictionary can be traced back to its source without the database.

Read-only. Connection settings come from the environment; see
``configuration/redcap_export.env.example``.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from redcap_export.connection import (
    ConfigurationError,
    fetch_metadata,
    fetch_projects,
    open_connection,
)
from redcap_export.dictionary_schema import (
    DICTIONARY_HEADERS,
    is_form_status_field,
    row_to_dictionary_entry,
)


def export_project(
    connection, project_id: int, project_name: str, output_root: Path, *, include_status: bool
) -> int:
    """Write one project's dictionary. Returns the number of fields written."""
    project_directory = output_root / str(project_id)
    project_directory.mkdir(parents=True, exist_ok=True)
    (project_directory / "project_info.txt").write_text(
        f"project_id: {project_id}\nproject_name: {project_name}\n", encoding="utf-8"
    )

    cursor = connection.cursor(dictionary=True)
    try:
        rows = fetch_metadata(cursor, project_id)
    finally:
        cursor.close()

    written = 0
    target = project_directory / "Variable_Dictionary.csv"
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(DICTIONARY_HEADERS))
        writer.writeheader()
        for row in rows:
            if not include_status and is_form_status_field(row):
                continue
            writer.writerow(row_to_dictionary_entry(row))
            written += 1
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=Path("redcap_metadata_exports"))
    parser.add_argument("--only-projects", nargs="*", type=int, default=None)
    parser.add_argument(
        "--include-status",
        action="store_true",
        help="Include auto-generated <form>_complete fields (excluded by default).",
    )
    arguments = parser.parse_args(argv)

    try:
        with open_connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                projects = fetch_projects(cursor, arguments.only_projects)
            finally:
                cursor.close()

            if not projects:
                print("No projects with metadata found.", file=sys.stderr)
                return 1

            arguments.output.mkdir(parents=True, exist_ok=True)
            succeeded = failed = 0
            for project in projects:
                identifier = project["project_id"]
                try:
                    count = export_project(
                        connection,
                        identifier,
                        project["project_name"] or "",
                        arguments.output,
                        include_status=arguments.include_status,
                    )
                    succeeded += 1
                    print(f"project {identifier}: {count} fields")
                except Exception as error:
                    failed += 1
                    print(f"project {identifier} failed: {error}", file=sys.stderr)

            print(f"Exported {succeeded} of {len(projects)} projects; {failed} failed.")
            return 0 if failed == 0 else 1
    except ConfigurationError as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
