"""Export every project's data dictionary into one spreadsheet.

Produces a single sheet with one row per field across all projects, prefixed by a
``Study Name`` column. This combined file is the corpus-level view: it is what
makes it possible to ask how often the same question is asked across a research
unit's studies, which is the question the rest of this work addresses.

Field labels are stripped of HTML. REDCap stores rich text in some labels, and a
label carrying markup would otherwise be compared against one that does not.

Read-only. Connection settings come from the environment; see
``configuration/redcap_export.env.example``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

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
    strip_illegal_spreadsheet_characters,
)


def clean_cell(value: Any) -> Any:
    """Strip control characters and HTML markup from a cell."""
    value = strip_illegal_spreadsheet_characters(value)
    if isinstance(value, str) and "<" in value:
        from bs4 import BeautifulSoup

        return BeautifulSoup(value, "html.parser").get_text(" ", strip=True)
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=Path("All_Studies_Metadata.xlsx"))
    parser.add_argument(
        "--include-status",
        action="store_true",
        help="Include auto-generated <form>_complete fields (excluded by default).",
    )
    arguments = parser.parse_args(argv)

    try:
        import pandas

        collected: list[dict[str, Any]] = []
        with open_connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                projects = fetch_projects(cursor)
            finally:
                cursor.close()

            for project in projects:
                identifier = project["project_id"]
                name = project["project_name"] or ""
                try:
                    cursor = connection.cursor(dictionary=True)
                    try:
                        rows = fetch_metadata(cursor, identifier)
                    finally:
                        cursor.close()
                except Exception as error:
                    print(f"project {identifier} failed: {error}", file=sys.stderr)
                    continue

                for row in rows:
                    if not arguments.include_status and is_form_status_field(row):
                        continue
                    collected.append(
                        {"Study Name": name, **row_to_dictionary_entry(row)}
                    )

        if not collected:
            print("No metadata rows exported.", file=sys.stderr)
            return 1

        frame = pandas.DataFrame(collected)[["Study Name", *DICTIONARY_HEADERS]]
        frame = frame.map(clean_cell)
        frame.to_excel(arguments.output, index=False)
        print(f"{len(collected)} fields from {len(projects)} projects -> {arguments.output}")
        return 0
    except ConfigurationError as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
