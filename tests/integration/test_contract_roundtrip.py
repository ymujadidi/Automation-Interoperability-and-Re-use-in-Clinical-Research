"""Every contract must survive a JSON round trip and expose a JSON schema.

Marked as integration because these exercise the whole contract layer together, including
the reference-model binding that several of them require.
"""

from __future__ import annotations

import json
from typing import ClassVar

import pytest
from pydantic import BaseModel

from ovg_crf_mapper.contracts import ALL_CONTRACTS
from tests.support import builders

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("bound_model")]

#: One minimal valid instance per top-level contract.
BUILDERS = {
    "SourcePackage": builders.source_package,
    "SourceOccurrence": builders.source_occurrence,
    "ComponentTyping": builders.component_typing,
    "ClassificationResult": builders.classification_result,
    "CandidateRetrievalResult": builders.retrieval_result,
    "CoverageDecision": builders.coverage_decision,
    "DimensionAssessmentSet": builders.dimension_set,
    "CorrespondenceDecision": builders.correspondence_decision,
    "TransformationDecision": builders.transformation_decision,
    "GovernedAssertion": builders.governed_assertion,
}


def test_every_contract_has_a_builder() -> None:
    """Adding a contract without a round-trip test should fail here, not go unnoticed."""
    assert {contract.__name__ for contract in ALL_CONTRACTS} == set(BUILDERS)


@pytest.mark.parametrize("name", sorted(BUILDERS))
class TestRoundTrip:
    def test_json_round_trip_preserves_the_instance(self, name: str) -> None:
        contract: type[BaseModel] = next(c for c in ALL_CONTRACTS if c.__name__ == name)
        original = BUILDERS[name]()

        payload = original.model_dump_json()
        restored = contract.model_validate_json(payload)

        assert restored == original
        assert restored.model_dump_json() == payload

    def test_python_round_trip_preserves_the_instance(self, name: str) -> None:
        contract: type[BaseModel] = next(c for c in ALL_CONTRACTS if c.__name__ == name)
        original = BUILDERS[name]()
        assert contract.model_validate(original.model_dump()) == original

    def test_serialised_form_is_json(self, name: str) -> None:
        payload = BUILDERS[name]().model_dump_json()
        assert isinstance(json.loads(payload), dict)

    def test_schema_can_be_generated(self, name: str) -> None:
        contract: type[BaseModel] = next(c for c in ALL_CONTRACTS if c.__name__ == name)
        schema = contract.model_json_schema()
        assert schema["title"] == name
        assert "properties" in schema


class TestNoWorkbookVocabularyLeaksIntoSchemas:
    """Workbook-owned values must not appear as a fixed enum in any generated schema.

    A schema carrying, say, the twelve role values would be a copy of authority 1 in
    everything but name, and would go stale the moment the workbook is revised.
    """

    FORBIDDEN: ClassVar[frozenset[str]] = frozenset(
        {
            "screening",
            "demographics",
            "conformsTo",
            "refines",
            "closeMatch",
            "source_narrower",
            "normalisesTo",
            "TR-013",
            "OVG-VS-AGE",
        }
    )

    @pytest.mark.parametrize("name", sorted(BUILDERS))
    def test_schema_enums_contain_no_workbook_values(self, name: str) -> None:
        contract: type[BaseModel] = next(c for c in ALL_CONTRACTS if c.__name__ == name)
        schema = contract.model_json_schema()

        found: set[str] = set()

        def walk(node: object) -> None:
            if isinstance(node, dict):
                if isinstance(node.get("enum"), list):
                    found.update(str(v) for v in node["enum"])
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(schema)
        assert not (found & self.FORBIDDEN), (
            f"{name} schema hard-codes workbook-owned values: {sorted(found & self.FORBIDDEN)}"
        )


class TestEndToEndAssertionShape:
    def test_a_full_assertion_carries_every_stage(self) -> None:
        assertion = builders.governed_assertion()
        assert assertion.component_typing.decision.value == "linkable"
        assert assertion.classification is not None
        assert assertion.coverage is not None
        assert assertion.dimensions is not None
        assert assertion.correspondence is not None
        assert assertion.transformation is not None

    def test_the_assertion_hashes_reproducibly(self) -> None:
        from ovg_crf_mapper.provenance.hashing import hash_mapping

        assert hash_mapping(builders.governed_assertion()) == hash_mapping(
            builders.governed_assertion()
        )

    def test_dimensions_and_correspondence_stay_separable(self) -> None:
        """Dimension states are inputs; the relation is derived. They are not the same field."""
        assertion = builders.governed_assertion()
        assert assertion.dimensions is not None
        assert assertion.correspondence is not None
        states = {a.dimension: a.state for a in assertion.dimensions.assessments}
        assert assertion.correspondence.relation not in set(states.values())
