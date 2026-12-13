"""Convert REDCap XML form definitions into data dictionary CSVs.

Reads every ``*.xml`` form definition in an input directory and writes one CSV per
form, plus a combined dictionary carrying a ``Source File`` column so each field
can be traced to the form it came from.

This path requires no database access. It exists for form definitions supplied as
XML exports rather than read from a live instance.
"""

from __future__ import annotations

import argparse
import csv
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from redcap_export.dictionary_schema import DICTIONARY_HEADERS

COMBINED_HEADERS: tuple[str, ...] = ("Source File", *DICTIONARY_HEADERS)


def _text(element: ElementTree.Element, tag: str) -> str:
    found = element.find(tag)
    return found.text.strip() if found is not None and found.text else ""


def _choices(element: ElementTree.Element) -> str:
    raw = element.find("ElementEnum/RawValue")
    if raw is None or not raw.text:
        return ""
    return "|".join(line.strip() for line in raw.text.strip().split("\n") if line.strip())


def parse_field(field: ElementTree.Element) -> dict[str, str]:
    """Map one XML ``Field`` element onto the dictionary columns."""
    return {
        "Variable / Field Name": _text(field, "FieldName"),
        "Form Name": _text(field, "FormName"),
        "Section Header": _text(field, "ElementPreceedingHeader"),
        "Field Type": _text(field, "ElementType").lower(),
        "Field Label": _text(field, "ElementLabel"),
        "Choices, Calculations, OR Slider Labels": _choices(field),
        "Field Note": _text(field, "ElementNote"),
        "Text Validation Type OR Show Slider Number": _text(field, "ElementValidationType"),
        "Text Validation Min": _text(field, "TextValidationMin"),
        "Text Validation Max": _text(field, "TextValidationMax"),
        "Identifier?": "y" if _text(field, "FieldPhi") == "1" else "",
        "Branching Logic (Show field only if...)": _text(field, "BranchingLogic"),
        "Required Field?": "y" if _text(field, "FieldReq") == "1" else "",
        "Custom Alignment": _text(field, "CustomAlignment"),
        "Question Number (surveys only)": _text(field, "QuestionNumber"),
        "Matrix Group Name": _text(field, "MatrixGroupName"),
        "Matrix Ranking?": "y" if _text(field, "MatrixRanking") == "1" else "",
        "Field Annotation": _text(field, "FieldAnnotation"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, default=Path("xml"))
    parser.add_argument("--output", type=Path, default=Path("csv"))
    parser.add_argument("--combined", type=Path, default=Path("DataDictionary.csv"))
    arguments = parser.parse_args(argv)

    if not arguments.input.is_dir():
        print(f"Input directory not found: {arguments.input}", file=sys.stderr)
        return 1
    arguments.output.mkdir(parents=True, exist_ok=True)

    combined: list[dict[str, str]] = []
    for source in sorted(arguments.input.glob("*.xml")):
        try:
            root = ElementTree.parse(source).getroot()
        except ElementTree.ParseError as error:
            print(f"{source.name}: not valid XML ({error})", file=sys.stderr)
            continue

        fields = [parse_field(field) for field in root.findall(".//Field")]
        if not fields:
            print(f"{source.name}: no fields found", file=sys.stderr)
            continue

        target = arguments.output / f"{source.stem}.csv"
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(DICTIONARY_HEADERS))
            writer.writeheader()
            writer.writerows(fields)
        print(f"{source.name}: {len(fields)} fields -> {target}")

        combined.extend({"Source File": source.name, **field} for field in fields)

    if not combined:
        print("No fields parsed from any file.", file=sys.stderr)
        return 1

    with arguments.combined.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(COMBINED_HEADERS))
        writer.writeheader()
        writer.writerows(combined)
    print(f"{len(combined)} fields -> {arguments.combined}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
