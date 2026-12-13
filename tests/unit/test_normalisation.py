"""Normalisation of datatypes, response domains, units, and constraints."""

from __future__ import annotations

import pytest

from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_occurrence import ResponseOption, ValueDomain
from ovg_crf_mapper.normalisation.constraints import ConstraintOrigin, normalise_constraints
from ovg_crf_mapper.normalisation.datatypes import (
    CanonicalDatatype,
    DatePrecision,
    ResponseInteraction,
    normalise_datatype,
)
from ovg_crf_mapper.normalisation.response_domains import (
    DomainPattern,
    normalise_response_domain,
)
from ovg_crf_mapper.normalisation.text import normalise_text
from ovg_crf_mapper.normalisation.units import UnitDimension, normalise_unit, same_dimension


class TestDatatypes:
    def test_presentation_and_storage_are_separate(self) -> None:
        """A radio and a dropdown present differently and store identically."""
        radio = normalise_datatype(platform=SourcePlatform.REDCAP, native_field_type="radio")
        dropdown = normalise_datatype(platform=SourcePlatform.REDCAP, native_field_type="dropdown")
        assert radio.datatype is dropdown.datatype is CanonicalDatatype.CODED
        assert radio.interaction is dropdown.interaction is ResponseInteraction.SINGLE_SELECT

    def test_a_checkbox_is_multi_select(self) -> None:
        result = normalise_datatype(platform=SourcePlatform.REDCAP, native_field_type="checkbox")
        assert result.interaction is ResponseInteraction.MULTI_SELECT

    def test_validation_refines_a_text_field(self) -> None:
        result = normalise_datatype(
            platform=SourcePlatform.REDCAP,
            native_field_type="text",
            validation_type="integer",
        )
        assert result.datatype is CanonicalDatatype.INTEGER
        assert result.interaction is ResponseInteraction.FREE_TEXT

    def test_date_precision_is_preserved(self) -> None:
        result = normalise_datatype(
            platform=SourcePlatform.REDCAP,
            native_field_type="text",
            validation_type="date_dmy",
        )
        assert result.datatype is CanonicalDatatype.DATE
        assert result.date_precision is DatePrecision.FULL

    def test_a_partial_date_is_not_flattened_to_a_full_date(self) -> None:
        result = normalise_datatype(
            platform=SourcePlatform.OPENCLINICA3,
            native_field_type="text",
            native_datatype="PDATE",
        )
        assert result.datatype is CanonicalDatatype.DATE
        assert result.date_precision is DatePrecision.UNKNOWN

    def test_an_openclinica_coded_int_is_coded_not_integer(self) -> None:
        """An INT storing an option code is coded data; reading it as a number invites
        numeric comparison of codes."""
        result = normalise_datatype(
            platform=SourcePlatform.OPENCLINICA3,
            native_field_type="radio",
            native_datatype="INT",
        )
        assert result.datatype is CanonicalDatatype.CODED

    def test_an_unrecognised_type_is_unknown_not_guessed(self) -> None:
        result = normalise_datatype(
            platform=SourcePlatform.REDCAP, native_field_type="not_a_real_type"
        )
        assert result.datatype is CanonicalDatatype.UNKNOWN
        assert result.recognised is False

    def test_the_native_type_is_always_retained(self) -> None:
        result = normalise_datatype(platform=SourcePlatform.REDCAP, native_field_type="radio")
        assert result.native_field_type == "radio"


class TestResponseDomains:
    def test_yes_no_is_recognised(self) -> None:
        domain = ValueDomain(
            options=(
                ResponseOption(code="1", label="Yes", order=1),
                ResponseOption(code="0", label="No", order=2),
            )
        )
        assert normalise_response_domain(domain).pattern is DomainPattern.YES_NO

    def test_yes_no_unknown_is_recognised(self) -> None:
        domain = ValueDomain(
            options=(
                ResponseOption(code="1", label="Yes"),
                ResponseOption(code="0", label="No"),
                ResponseOption(code="9", label="Unknown"),
            )
        )
        assert normalise_response_domain(domain).pattern is DomainPattern.YES_NO_UNKNOWN

    def test_recognition_is_conservative(self) -> None:
        """Present/Absent may well be a yes/no, but saying so is a semantic claim."""
        domain = ValueDomain(
            options=(
                ResponseOption(code="1", label="Present"),
                ResponseOption(code="0", label="Absent"),
            )
        )
        assert normalise_response_domain(domain).pattern is DomainPattern.ENUMERATED

    def test_codes_and_labels_stay_separate(self) -> None:
        domain = ValueDomain(options=(ResponseOption(code="1", label="Yes"),))
        normalised = normalise_response_domain(domain)
        assert normalised.codes == ("1",)
        assert normalised.labels == ("yes",)

    def test_duplicate_codes_are_flagged_not_collapsed(self) -> None:
        domain = ValueDomain(
            options=(
                ResponseOption(code="1", label="One"),
                ResponseOption(code="1", label="Also one"),
            )
        )
        normalised = normalise_response_domain(domain)
        assert normalised.has_duplicate_codes is True
        assert normalised.cardinality == 2

    def test_multi_select_is_carried_through(self) -> None:
        domain = ValueDomain(options=(ResponseOption(code="1", label="A"),), multi_select=True)
        assert normalise_response_domain(domain).multi_select is True

    def test_absence_yields_none(self) -> None:
        assert normalise_response_domain(None) is None


class TestUnits:
    @pytest.mark.parametrize(
        ("text", "canonical", "dimension"),
        [
            ("mm", "mm", UnitDimension.LENGTH),
            ("cm", "cm", UnitDimension.LENGTH),
            ("kg", "kg", UnitDimension.MASS),
            ("°C", "degC", UnitDimension.TEMPERATURE),
            ("mmHg", "mmHg", UnitDimension.PRESSURE),
            ("bpm", "bpm", UnitDimension.FREQUENCY),
        ],
    )
    def test_recognised_aliases(self, text: str, canonical: str, dimension: UnitDimension) -> None:
        unit = normalise_unit(text)
        assert unit.canonical == canonical
        assert unit.dimension is dimension
        assert unit.recognised is True

    def test_the_original_spelling_is_retained(self) -> None:
        assert normalise_unit("°C").original == "°C"

    def test_an_unrecognised_unit_is_not_guessed(self) -> None:
        unit = normalise_unit("furlongs per fortnight")
        assert unit.recognised is False
        assert unit.canonical is None
        assert unit.note

    def test_a_display_format_is_not_treated_as_a_unit(self) -> None:
        unit = normalise_unit("HH:MM 24h clock")
        assert unit.recognised is False
        assert "format" in unit.note

    def test_absence_is_not_an_unrecognised_unit(self) -> None:
        assert normalise_unit(None) is None
        assert normalise_unit("  ") is None

    def test_dimension_comparison(self) -> None:
        assert same_dimension(normalise_unit("mm"), normalise_unit("cm")) is True
        assert same_dimension(normalise_unit("mm"), normalise_unit("kg")) is False

    def test_an_unrecognised_unit_makes_comparison_unknown(self) -> None:
        """Unknown must not be reported as difference."""
        assert same_dimension(normalise_unit("mm"), normalise_unit("zzz")) is None
        assert same_dimension(normalise_unit("mm"), None) is None


class TestConstraints:
    def test_numeric_bounds_are_parsed(self) -> None:
        constraints = normalise_constraints(
            validation={"minimum": "18", "maximum": "55"}, required=True
        )
        assert constraints.numeric_range.minimum == 18.0
        assert constraints.numeric_range.maximum == 55.0
        assert ConstraintOrigin.PLATFORM_VALIDATION in constraints.origins

    def test_a_dynamic_bound_is_not_reported_as_unreadable(self) -> None:
        """'today' is a well-formed bound; it is simply not a constant."""
        constraints = normalise_constraints(validation={"minimum": "[sc_date]", "maximum": "today"})
        assert set(constraints.dynamic_bounds) == {"[sc_date]", "today"}
        assert constraints.unparsed == ()
        assert ConstraintOrigin.DYNAMIC in constraints.origins

    def test_a_genuinely_unreadable_bound_is_marked_unparsed(self) -> None:
        constraints = normalise_constraints(validation={"minimum": "about twenty"})
        assert constraints.unparsed == ("about twenty",)
        assert ConstraintOrigin.UNPARSED in constraints.origins

    def test_date_bounds_are_recognised_and_kept_as_text(self) -> None:
        constraints = normalise_constraints(
            validation={"minimum": "1971-06-01", "maximum": "2009-06-01"}
        )
        assert constraints.date_range_raw == ("1971-06-01", "2009-06-01")
        assert constraints.numeric_range is None

    def test_openclinica_width_decimal(self) -> None:
        constraints = normalise_constraints(validation={}, width_decimal="5(2)")
        assert constraints.max_length == 5
        assert constraints.decimal_places == 2

    def test_the_raw_cells_are_always_kept(self) -> None:
        constraints = normalise_constraints(validation={"minimum": "18"})
        assert constraints.raw == {"minimum": "18"}

    def test_range_containment(self) -> None:
        inner = normalise_constraints(validation={"minimum": "20", "maximum": "30"}).numeric_range
        outer = normalise_constraints(validation={"minimum": "10", "maximum": "40"}).numeric_range
        assert inner.is_within(outer) is True
        assert outer.is_within(inner) is False

    def test_an_undecidable_containment_is_unknown_not_false(self) -> None:
        half = normalise_constraints(validation={"minimum": "20"}).numeric_range
        bounded = normalise_constraints(validation={"minimum": "10", "maximum": "40"}).numeric_range
        assert half.is_within(bounded) is None


class TestText:
    def test_markup_is_removed_and_the_original_is_the_caller_s_to_keep(self) -> None:
        assert normalise_text("<h4>Heading</h4>") == "Heading"

    def test_punctuation_and_units_survive(self) -> None:
        assert normalise_text("<p>Temp &gt;=38.0 °C</p>") == "Temp >=38.0 °C"
