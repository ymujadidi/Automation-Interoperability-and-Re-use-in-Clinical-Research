"""Stage 4 over the real Stage 3 imports."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.expressions.semantics import ApplicabilityPolicy, SemanticRole
from ovg_crf_mapper.normalisation.datatypes import CanonicalDatatype, ResponseInteraction
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
DIAG_CRF = ROOT / "openclinica_crf_a.xls"


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def redcap(model):
    with use_reference_model(model):
        imported = import_source_package(
            SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
            model=model,
        )
        return normalise_import(imported)


@pytest.fixture(scope="module")
def openclinica(model):
    with use_reference_model(model):
        imported = import_source_package(
            SourcePackage(source_platform=SourcePlatform.OPENCLINICA3, primary_crf_file=DIAG_CRF),
            model=model,
        )
        return normalise_import(imported)


class TestCoverage:
    def test_every_occurrence_is_normalised(self, redcap, openclinica) -> None:
        assert len(redcap.occurrences) == 198
        assert len(openclinica.occurrences) == 71

    def test_order_is_preserved(self, redcap) -> None:
        assert [o.source_order for o in redcap.occurrences] == list(range(1, 199))

    def test_normalisation_is_deterministic(self, model) -> None:
        with use_reference_model(model):
            package = SourcePackage(
                source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT
            )
            first = normalise_import(import_source_package(package, model=model))
            second = normalise_import(import_source_package(package, model=model))
        assert first.canonical_digest() == second.canonical_digest()


class TestRealDatatypes:
    def test_the_calc_fields_are_calculated(self, redcap) -> None:
        calculated = [
            o
            for o in redcap.occurrences
            if o.datatype.interaction is ResponseInteraction.CALCULATED
        ]
        assert len(calculated) == 7

    def test_descriptive_rows_are_display_only_with_unknown_type(self, redcap) -> None:
        display = [
            o
            for o in redcap.occurrences
            if o.datatype.interaction is ResponseInteraction.DISPLAY_ONLY
        ]
        assert len(display) == 44
        assert all(o.datatype.datatype is CanonicalDatatype.UNKNOWN for o in display)

    def test_openclinica_selects_are_coded(self, openclinica) -> None:
        coded = [
            o for o in openclinica.occurrences if o.datatype.datatype is CanonicalDatatype.CODED
        ]
        assert len(coded) == 53

    def test_date_fields_are_recognised_on_both_platforms(self, redcap, openclinica) -> None:
        assert any(o.datatype.datatype is CanonicalDatatype.DATE for o in redcap.occurrences)
        assert any(o.datatype.datatype is CanonicalDatatype.DATE for o in openclinica.occurrences)


class TestRealExpressions:
    def test_branching_logic_is_parsed(self, redcap) -> None:
        parsed = [o for o in redcap.occurrences if o.applicability is not None]
        assert len(parsed) == 195

    def test_every_parsed_branching_expression_is_usable(self, redcap) -> None:
        """The REDCap parser handles this corpus without partial parses."""
        unusable = [
            o
            for o in redcap.occurrences
            if o.applicability is not None and not o.applicability.expression.is_usable
        ]
        assert unusable == []

    def test_calculations_keep_their_field_references(self, redcap) -> None:
        derivations = [o for o in redcap.occurrences if o.derivation is not None]
        assert len(derivations) == 7
        assert all(d.derivation.referenced_fields for d in derivations)

    def test_inline_conditions_are_parsed(self, openclinica) -> None:
        parsed = [o for o in openclinica.occurrences if o.applicability is not None]
        assert len(parsed) == 27


class TestApplicabilitySemantics:
    """DL-023: no gating expression becomes a semantic constraint by default."""

    def test_gating_expressions_are_semantic_applicability(self, redcap, openclinica) -> None:
        """DL-048: specification section 2.1 settles the source-side reading."""
        for result in (redcap, openclinica):
            assert any(o.applicability_is_semantic for o in result.occurrences)

    def test_no_deferral_notice_is_raised(self, redcap) -> None:
        codes = [f.code for f in redcap.findings]
        assert codes.count("applicability_semantics_deferred") == 0

    def test_every_interpretation_is_settled(self, redcap) -> None:
        interpretations = [o.applicability for o in redcap.occurrences if o.applicability]
        assert interpretations
        assert not any(i.requires_specification_confirmation for i in interpretations)
        assert all(
            i.semantic_role is SemanticRole.APPLICABILITY_CONSTRAINT for i in interpretations
        )

    def test_a_component_with_no_expression_gains_no_constraint(self, redcap) -> None:
        """Specification section 6, D6: a blank expression is not evidence of unconditionality."""
        without = [o for o in redcap.occurrences if o.applicability is None]
        assert without
        assert not any(o.applicability_is_semantic for o in without)

    def test_returning_to_the_deferred_reading_is_still_possible(self, model) -> None:
        """The reading remains a recorded configuration decision, not an assumption."""
        policy = ApplicabilityPolicy(
            branching_logic_role=SemanticRole.REQUIRES_SPECIFICATION,
            conditional_display_role=SemanticRole.REQUIRES_SPECIFICATION,
            external_rule_role=SemanticRole.REQUIRES_SPECIFICATION,
            specification_source=None,
            version="test-deferred-1",
        )
        with use_reference_model(model):
            imported = import_source_package(
                SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
                model=model,
            )
            result = normalise_import(imported, policy=policy)
        assert not any(o.applicability_is_semantic for o in result.occurrences)
        assert result.applicability_policy_version == "test-deferred-1"
        assert "applicability_semantics_deferred" in {f.code for f in result.findings}


class TestFindings:
    def test_dynamic_bounds_are_reported_as_such(self, redcap) -> None:
        codes = Counter(f.code for o in redcap.occurrences for f in o.findings)
        assert codes["dynamic_constraint_bound"] > 0
        assert codes["unparsed_constraint"] == 0

    def test_unrecognised_units_are_reported(self, openclinica) -> None:
        codes = {f.code for o in openclinica.occurrences for f in o.findings}
        assert "unrecognised_unit" in codes

    def test_nothing_is_silently_dropped(self, redcap) -> None:
        """Every occurrence that had a raw expression still has one after normalisation."""
        assert all(
            o.applicability.expression.original_expression
            for o in redcap.occurrences
            if o.applicability is not None
        )
