"""Source-to-source ``derivedFrom`` provenance for calculated fields (DL-086).

The rule under test is negative as much as positive: a dependency the parser could not
resolve is **listed**, never dropped and never guessed at. Fixtures are constructed REDCap
rows rather than a study's, so nothing depends on a particular variable name.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import (
    DerivationProvenanceStatus,
    ExpressionParseStatus,
    SourcePlatform,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.provenance.derived_from import build_derived_from_links
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

HEADER = (
    "Variable / Field Name,Form Name,Section Header,Field Type,Field Label,"
    '"Choices, Calculations, OR Slider Labels",Field Note,'
    "Text Validation Type OR Show Slider Number,Text Validation Min,Text Validation Max,"
    "Identifier?,Branching Logic (Show field only if...),Required Field?,"
    "Custom Alignment,Question Number (surveys only),Matrix Group Name,Matrix Ranking?,"
    "Field Annotation"
)


def row(name: str, ftype: str, label: str, choices: str = "") -> str:
    return f'{name},vitals,,{ftype},{label},"{choices}",,,,,,,,,,,,'


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


def imported_from(rows: list[str], tmp_path: Path, model):
    """Import a constructed REDCap data dictionary."""
    target = tmp_path / "constructed.csv"
    target.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=target,
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )
    with use_reference_model(model):
        result = import_source_package(package, model=model)
        return result, normalise_import(result)


@pytest.fixture(scope="module")
def links(model, tmp_path_factory):
    rows = [
        row("height_m", "text", "Height in metres"),
        row("weight_kg", "text", "Weight in kilograms"),
        row("bmi", "calc", "Body mass index", "[weight_kg]/([height_m]*[height_m])"),
    ]
    imported, normalised = imported_from(rows, tmp_path_factory.mktemp("resolved"), model)
    return build_derived_from_links(imported.occurrences, normalised.occurrences)


@pytest.fixture(scope="module")
def partial_links(model, tmp_path_factory):
    rows = [
        row("weight_kg", "text", "Weight in kilograms"),
        # `height_m` is never defined: the formula names a field this package has not got.
        row("bmi", "calc", "Body mass index", "[weight_kg]/([height_m]*[height_m])"),
    ]
    imported, normalised = imported_from(rows, tmp_path_factory.mktemp("partial"), model)
    return build_derived_from_links(imported.occurrences, normalised.occurrences)


@pytest.fixture(scope="module")
def unresolved_links(model, tmp_path_factory):
    rows = [
        row("weight_kg", "text", "Weight in kilograms"),
        row("mystery", "calc", "Something", "[not_here] + [also_not_here]"),
    ]
    imported, normalised = imported_from(rows, tmp_path_factory.mktemp("unresolved"), model)
    return build_derived_from_links(imported.occurrences, normalised.occurrences)


class TestAResolvableCalculation:
    def test_only_the_calculated_field_gets_a_link(self, links) -> None:
        """A field stating no formula produces no link: there is nothing to record."""
        assert len(links) == 1
        assert links[0].derived_component_id == "bmi"

    def test_the_dependencies_are_named(self, links) -> None:
        assert set(links[0].source_component_ids) == {"height_m", "weight_kg"}
        assert len(links[0].source_occurrence_ids) == 2
        assert links[0].unresolved_references == ()

    def test_the_expression_is_retained_in_both_forms(self, links) -> None:
        assert links[0].original_expression == "[weight_kg]/([height_m]*[height_m])"
        assert links[0].normalised_expression
        assert "weight_kg" in links[0].normalised_expression

    def test_the_parser_version_and_status_travel_with_it(self, links) -> None:
        assert links[0].parser_version
        assert links[0].parse_status is ExpressionParseStatus.PARSED

    def test_the_evidence_status_is_resolved(self, links) -> None:
        assert links[0].evidence_status is DerivationProvenanceStatus.RESOLVED

    def test_occurrence_ids_and_component_ids_line_up(self, links) -> None:
        assert len(links[0].source_occurrence_ids) == len(links[0].source_component_ids)


class TestAnUnresolvableReferenceIsRecordedNotInvented:
    def test_the_resolvable_half_is_kept(self, partial_links) -> None:
        assert partial_links[0].source_component_ids == ("weight_kg",)

    def test_the_unresolvable_half_is_listed(self, partial_links) -> None:
        assert "height_m" in partial_links[0].unresolved_references

    def test_the_status_says_partially_resolved(self, partial_links) -> None:
        assert partial_links[0].evidence_status is DerivationProvenanceStatus.PARTIALLY_RESOLVED

    def test_no_dependency_was_invented(self, partial_links) -> None:
        """The unresolvable name appears in `unresolved_references` and nowhere else."""
        assert "height_m" not in partial_links[0].source_component_ids
        assert len(partial_links[0].source_occurrence_ids) == 1


class TestAnExpressionThatResolvesNothing:
    def test_a_link_is_still_produced(self, unresolved_links) -> None:
        """ "We looked and found no dependencies" and "we could not tell" differ (DL-086)."""
        assert len(unresolved_links) == 1

    def test_the_status_says_unresolved(self, unresolved_links) -> None:
        assert unresolved_links[0].evidence_status is DerivationProvenanceStatus.UNRESOLVED
        assert unresolved_links[0].source_occurrence_ids == ()

    def test_the_names_it_could_not_resolve_are_kept(self, unresolved_links) -> None:
        assert set(unresolved_links[0].unresolved_references) == {"not_here", "also_not_here"}

    def test_the_original_expression_survives(self, unresolved_links) -> None:
        assert unresolved_links[0].original_expression == "[not_here] + [also_not_here]"


class TestTheAssembledAssertionCarriesIt:
    def test_the_summary_and_the_link_agree(self, model, tmp_path) -> None:
        """`derived_from` is the link's resolved ids, not a second independent claim."""
        from ovg_crf_mapper.contracts.governance import SourceProvenance

        rows = [
            row("weight_kg", "text", "Weight in kilograms"),
            row("bmi", "calc", "Body mass index", "[weight_kg]*2"),
        ]
        imported, normalised = imported_from(rows, tmp_path, model)
        link = build_derived_from_links(imported.occurrences, normalised.occurrences)[0]

        provenance = SourceProvenance(
            derived_from=link.source_occurrence_ids, derived_from_link=link
        )
        assert provenance.derived_from == link.source_occurrence_ids

        with pytest.raises(ValueError, match="must equal derived_from_link"):
            SourceProvenance(derived_from=("OCC-something-else",), derived_from_link=link)
