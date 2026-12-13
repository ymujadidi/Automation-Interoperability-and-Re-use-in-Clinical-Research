"""Stable occurrence identifiers.

An id must survive re-import unchanged and must separate components the source keeps apart.
"""

from __future__ import annotations

import itertools

import pytest

from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.provenance.identifiers import occurrence_id, occurrence_identity

BASE = {
    "source_platform": SourcePlatform.REDCAP,
    "study_id": "SCREEN-1",
    "source_form": "screening",
    "source_form_version": "v1",
    "source_section": "Demographics",
    "source_group": None,
    "source_component_id": "sc_age",
}


class TestStability:
    def test_repeated_import_yields_the_same_id(self) -> None:
        assert occurrence_id(**BASE) == occurrence_id(**BASE)

    def test_id_is_not_affected_by_keyword_order(self) -> None:
        reordered = dict(reversed(list(BASE.items())))
        assert occurrence_id(**reordered) == occurrence_id(**BASE)

    def test_id_carries_a_readable_prefix(self) -> None:
        generated = occurrence_id(**BASE)
        assert generated.startswith("OCC-redcap-")

    def test_id_is_a_known_fixed_value(self) -> None:
        """Pins the derivation.

        If this changes, every previously issued occurrence id has changed too, and every
        stored assertion has been detached from its occurrence. That must be a deliberate,
        versioned migration rather than an incidental edit.
        """
        assert occurrence_id(**BASE) == "OCC-redcap-1b77307b1e81238e381f"


class TestDiscrimination:
    @pytest.mark.parametrize(
        ("field", "changed"),
        [
            ("study_id", "SCREEN-2"),
            ("source_form", "baseline"),
            ("source_form_version", "v2"),
            ("source_section", "Vitals"),
            ("source_group", "GRID_1"),
            ("source_component_id", "sc_weight"),
            ("repeat_key", "2"),
        ],
    )
    def test_every_identity_component_changes_the_id(self, field: str, changed: str) -> None:
        assert occurrence_id(**{**BASE, field: changed}) != occurrence_id(**BASE)

    def test_platform_changes_the_id(self) -> None:
        assert occurrence_id(
            **{**BASE, "source_platform": SourcePlatform.OPENCLINICA3}
        ) != occurrence_id(**BASE)

    def test_none_and_empty_string_are_distinguished(self) -> None:
        """A component with no section is not one whose section is blank."""
        assert occurrence_id(**{**BASE, "source_section": None}) != occurrence_id(
            **{**BASE, "source_section": ""}
        )

    def test_all_single_field_variants_are_pairwise_distinct(self) -> None:
        variants = [
            occurrence_id(**BASE),
            occurrence_id(**{**BASE, "study_id": "SCREEN-2"}),
            occurrence_id(**{**BASE, "source_form": "baseline"}),
            occurrence_id(**{**BASE, "source_component_id": "sc_weight"}),
            occurrence_id(**{**BASE, "repeat_key": "2"}),
        ]
        for left, right in itertools.combinations(variants, 2):
            assert left != right


class TestIdentityIsInspectable:
    def test_identity_exposes_every_component(self) -> None:
        identity = occurrence_identity(**BASE)
        assert identity["source_component_id"] == "sc_age"
        assert identity["repeat_key"] is None
        assert set(identity) == {
            "source_platform",
            "study_id",
            "source_form",
            "source_form_version",
            "source_section",
            "source_group",
            "source_component_id",
            "repeat_key",
        }
