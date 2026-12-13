"""Which of the workbook's five link-type axes an ordinary run may generate (DL-086).

An ordinary source-to-reference run generates correspondence, transformation, and the
provenance axis's ``derivedFrom``. It must never generate ``generalises`` — reference-model
construction, authority *authored model* — or ``substitutes`` and ``deprecates``, which are
statements about the reference model's own version history between two of its items.

This is checked over a real run rather than left as a convention, because the failure it
guards against is a future stage quietly widening what it emits.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import classify_form
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import derive_run
from ovg_crf_mapper.coverage.gap_registry import GapRegistry
from ovg_crf_mapper.coverage.service import assess_coverage
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.governance.assembler import PipelineOutputs, assemble_assertions
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.service import retrieve_for_form
from ovg_crf_mapper.semantic_comparison.orchestrator import assess_run
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from ovg_crf_mapper.transformations.engine import assess_transformations
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

#: Reference-model construction and item versioning. Neither is a source-to-reference claim.
FORBIDDEN = ("generalises", "substitutes", "deprecates")


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def assertions(model):
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=INSTRUMENT,
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )
    with use_reference_model(model):
        imported = import_source_package(package, model=model)
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        classification = classify_form(imported.occurrences, eligibility, model=model)
        retrieval = retrieve_for_form(
            imported.occurrences,
            normalised,
            eligibility,
            model=model,
            classifications=classification.results,
        )
        coverage = assess_coverage(imported.occurrences, retrieval, GapRegistry())
        comparison = assess_run(
            normalised,
            retrieval,
            model=model,
            imported=imported,
            classification=classification,
        )
        derivation = derive_run(comparison, model=model)
        transformation = assess_transformations(
            comparison, model=model, normalised=normalised.occurrences
        )
        return assemble_assertions(
            PipelineOutputs(
                imported=imported,
                eligibility=eligibility,
                normalised=normalised,
                retrieval=retrieval,
                classification=classification,
                coverage=coverage,
                comparison=comparison,
                derivation=derivation,
                transformation=transformation,
            ),
            model=model,
        )


class TestTheProhibitedAxesAreNeverGenerated:
    def test_the_workbook_does_define_them(self, model) -> None:
        """The guard is meaningful only because these values exist and could be emitted."""
        defined = {link.value for link in model.semantic_link_types}
        assert set(FORBIDDEN) <= defined

    @pytest.mark.parametrize("forbidden", FORBIDDEN)
    def test_no_assertion_mentions_one_anywhere(self, assertions, forbidden) -> None:
        """Serialised in full, so a value in any nested field is caught, not only the ones
        this test happens to know the names of."""
        for assertion in assertions:
            payload = json.loads(assertion.model_dump_json())
            assert forbidden not in json.dumps(payload), (
                f"{assertion.assertion_id} carries {forbidden!r}, which belongs to reference-"
                "model construction or item version management (DL-086)"
            )

    def test_correspondence_relations_stay_within_their_axis(self, model, assertions) -> None:
        relations = {
            assertion.correspondence.relation
            for assertion in assertions
            if assertion.correspondence and assertion.correspondence.relation
        }
        assert relations <= model.correspondence_relations

    def test_transformation_outcomes_stay_within_their_axis(self, model, assertions) -> None:
        outcomes = {
            assertion.transformation.final_transformation_outcome
            for assertion in assertions
            if assertion.transformation
        }
        assert outcomes <= model.transformation_outcomes

    def test_the_two_axes_do_not_overlap(self, model) -> None:
        """A correspondence relation is not a transformation outcome and never becomes one."""
        assert not (model.correspondence_relations & model.transformation_outcomes)


class TestTheProvenanceAxisIsGenerated:
    def test_a_calculated_field_carries_its_derived_from_link(self, assertions) -> None:
        """DL-086: `derived_from` was declared and never populated before this correction."""
        linked = [
            assertion
            for assertion in assertions
            if assertion.source_provenance.derived_from_link is not None
        ]
        assert linked, "the development corpus contains calculated fields"

    def test_every_link_carries_its_expression_and_parser(self, assertions) -> None:
        for assertion in assertions:
            link = assertion.source_provenance.derived_from_link
            if link is not None:
                assert link.original_expression
                assert link.parser_version
                assert link.evidence_status
