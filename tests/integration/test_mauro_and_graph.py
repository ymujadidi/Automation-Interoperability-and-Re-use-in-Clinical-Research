"""Mauro serialisation and graph projection.

Mauro is exercised through test doubles: no credentials exist for this project and the REST
client has never run against a live server. What *is* verified is the interface, the
serialisation round trip, and that an unconfigured client fails rather than writing somewhere
else.

The graph tests are mostly about what the graph refuses to conclude.
"""

from __future__ import annotations

import json
import urllib.error
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import ActorKind, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.governance.review import ReviewAction, ReviewDecision, apply_review
from ovg_crf_mapper.graph.consistency import (
    NEVER_TRANSITIVE,
    TransitivityPolicy,
    check_graph,
    transitive_closure,
)
from ovg_crf_mapper.graph.projection import Edge, EdgeKind, NodeKind, project
from ovg_crf_mapper.graph.queries import (
    components_by_classification,
    prior_links_for_reference_item,
    reference_items_for_component,
    similar_by_prior_links,
    transformation_rules_in_use,
)
from ovg_crf_mapper.graph.rdf import to_ntriples, to_turtle, triple_count
from ovg_crf_mapper.persistence.mauro_client import (
    ENV_API_KEY,
    ENV_BASE_URL,
    InMemoryMauroClient,
    MauroClient,
    MauroConfig,
    MauroError,
    MauroNotConfiguredError,
    RestMauroClient,
    UnavailableMauroClient,
    client_from_config,
)
from ovg_crf_mapper.persistence.mauro_mapping import (
    PAYLOAD_KEY,
    assertion_to_mauro,
    mauro_to_assertion,
    round_trips,
)
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun, RunStore
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
CURATOR = Actor(kind=ActorKind.HUMAN, identifier="curator@ovg")
NOW = datetime(2026, 8, 21, 9, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bind(model):
    with use_reference_model(model):
        yield


@pytest.fixture(scope="module")
def assertions(model, tmp_path_factory):
    with use_reference_model(model):
        run = PipelineRun(
            SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
            model=model,
            store=RunStore(tmp_path_factory.mktemp("graph"), "RUN-graph"),
        )
        run.execute()
        return run.assertions


@pytest.fixture(scope="module")
def approved(model, assertions):
    """A handful of assertions moved to `approved`, so there is something to project."""
    with use_reference_model(model):
        return tuple(
            apply_review(
                assertion,
                ReviewDecision(
                    assertion_id=assertion.assertion_id,
                    action=ReviewAction.ACCEPT,
                    target_status="approved",
                    rationale="checked against the source",
                    reviewer=CURATOR,
                    reviewed_at=NOW,
                ),
            )
            for assertion in assertions[:20]
        )


@pytest.fixture(scope="module")
def suggested(model, assertions):
    """Assertions with classification and a target, held at `suggested`.

    The run's own suggested assertions are the 44 ineligible components, which carry nothing
    to project. These exercise the provisional path.
    """
    with use_reference_model(model):
        return tuple(
            assertion.model_copy(update={"link_status": "suggested"})
            for assertion in assertions
            if assertion.target_standard_id and assertion.classification
        )[:10]


class TestMauroConfig:
    def test_an_unconfigured_environment_is_not_an_error(self, monkeypatch) -> None:
        monkeypatch.delenv(ENV_BASE_URL, raising=False)
        monkeypatch.delenv(ENV_API_KEY, raising=False)
        assert MauroConfig.from_environment().configured is False

    def test_credentials_come_from_the_environment(self, monkeypatch) -> None:
        monkeypatch.setenv(ENV_BASE_URL, "https://mauro.example/api")
        monkeypatch.setenv(ENV_API_KEY, "s3cret")
        config = MauroConfig.from_environment()
        assert config.configured
        assert config.api_key is not None
        assert config.api_key.get_secret_value() == "s3cret"

    def test_the_key_never_appears_in_a_repr(self, monkeypatch) -> None:
        """It would otherwise reach a traceback, a log, and eventually a ticket."""
        monkeypatch.setenv(ENV_BASE_URL, "https://mauro.example/api")
        monkeypatch.setenv(ENV_API_KEY, "s3cret")
        config = MauroConfig.from_environment()
        assert "s3cret" not in repr(config)
        assert "s3cret" not in str(config)
        assert "s3cret" not in config.model_dump_json()

    def test_require_names_what_is_missing(self) -> None:
        with pytest.raises(MauroNotConfiguredError, match=ENV_API_KEY):
            MauroConfig(base_url="https://mauro.example").require()


class TestUnconfiguredClient:
    def test_an_unconfigured_client_refuses_rather_than_writing_locally(
        self, monkeypatch, approved
    ) -> None:
        """A silent local write would let a caller believe Mauro has the assertions."""
        monkeypatch.delenv(ENV_BASE_URL, raising=False)
        monkeypatch.delenv(ENV_API_KEY, raising=False)
        client = client_from_config()
        assert isinstance(client, UnavailableMauroClient)
        assert client.available() is False
        with pytest.raises(MauroNotConfiguredError):
            client.publish(approved)

    def test_the_refusal_says_which_variables_to_set(self, monkeypatch) -> None:
        monkeypatch.delenv(ENV_BASE_URL, raising=False)
        monkeypatch.delenv(ENV_API_KEY, raising=False)
        client = client_from_config()
        assert ENV_BASE_URL in getattr(client, "reason", "")


class TestMauroMapping:
    def test_an_assertion_round_trips_unchanged(self, approved) -> None:
        assert all(round_trips(assertion) for assertion in approved)

    def test_the_record_carries_the_full_payload(self, approved) -> None:
        record = assertion_to_mauro(approved[0])
        assert PAYLOAD_KEY in record
        assert record[PAYLOAD_KEY]["assertion_id"] == approved[0].assertion_id

    def test_the_searchable_projection_is_flat_strings(self, approved) -> None:
        record = assertion_to_mauro(approved[0])
        assert all(isinstance(entry["value"], str) for entry in record["metadata"])

    def test_the_projection_carries_the_binding(self, approved) -> None:
        record = assertion_to_mauro(approved[0])
        keys = {entry["key"] for entry in record["metadata"]}
        assert {"referenceModelChecksum", "configHash", "linkStatus"} <= keys

    def test_the_predicate_trace_survives(self, approved) -> None:
        """The part a field-by-field mapping would silently drop."""
        restored = mauro_to_assertion(assertion_to_mauro(approved[0]))
        assert restored.audit_events == approved[0].audit_events

    def test_a_record_without_the_payload_is_refused(self) -> None:
        with pytest.raises(ValueError, match="carries no"):
            mauro_to_assertion({"label": "ASSERT-x", "metadata": []})

    def test_the_description_is_human_readable(self, approved) -> None:
        record = assertion_to_mauro(approved[0])
        assert approved[0].source_occurrence_id in record["description"]
        assert "approved" in record["description"]


class TestMauroClientInterface:
    def test_the_stub_satisfies_the_protocol(self) -> None:
        assert isinstance(InMemoryMauroClient(), MauroClient)

    def test_the_rest_client_satisfies_the_protocol(self) -> None:
        assert isinstance(RestMauroClient(MauroConfig()), MauroClient)

    def test_the_rest_client_is_marked_unverified(self) -> None:
        """No credentials exist, so nothing here may claim to be tested against Mauro."""
        assert RestMauroClient.verified_against_a_live_server is False

    def test_publish_and_fetch_round_trip_through_the_stub(self, approved) -> None:
        client = InMemoryMauroClient()
        assert len(client.publish(approved)) == len(approved)
        assert client.fetch(approved[0].assertion_id) is not None
        assert len(client.fetch_all()) == len(approved)

    def test_an_unreachable_repository_raises(self, approved) -> None:
        client = InMemoryMauroClient(reachable=False)
        assert client.available() is False
        with pytest.raises(MauroError):
            client.publish(approved)

    def test_verify_only_serialises_without_publishing(self, approved) -> None:
        """The only way to exercise the mapping end to end without credentials."""
        client = RestMauroClient(MauroConfig(verify_only=True))
        assert client.publish(approved) == ()

    def test_a_transport_failure_becomes_a_mauro_error(self, approved) -> None:
        def failing(request, timeout):
            raise urllib.error.URLError("no route to host")

        client = RestMauroClient(
            MauroConfig(base_url="https://mauro.example", api_key="k"),  # type: ignore[arg-type]
            opener=failing,
        )
        with pytest.raises(MauroError, match="no route to host"):
            client.publish(approved[:1])

    def test_a_non_http_url_is_refused(self, approved) -> None:
        client = RestMauroClient(
            MauroConfig(base_url="file:///etc", api_key="k"),  # type: ignore[arg-type]
        )
        with pytest.raises(MauroError, match="non-HTTP"):
            client.publish(approved[:1])


class TestProjection:
    def test_unreviewed_assertions_are_not_projected(self, assertions) -> None:
        """`needs_review` in the graph could influence a later decision unapproved."""
        graph = project(assertions)
        assert graph.excluded.get("needs_review") == 154
        assert all(edge.link_status != "needs_review" for edge in graph.edges)

    def test_approved_assertions_are_projected(self, approved) -> None:
        graph = project(approved)
        assert graph.nodes
        assert graph.edges

    def test_the_run_projects_nothing_until_someone_reviews_it(self, assertions) -> None:
        """154 are needs_review; the 44 suggested are ineligible components with nothing
        to say. Nodes but no edges is the correct projection of that."""
        graph = project(assertions)
        assert graph.nodes
        assert graph.edges == ()

    def test_suggested_edges_are_provisional(self, suggested) -> None:
        graph = project(suggested)
        assert graph.edges
        assert all(edge.provisional for edge in graph.edges)
        assert all(edge.link_status == "suggested" for edge in graph.edges)

    def test_approved_edges_are_not_provisional(self, approved) -> None:
        graph = project(approved)
        assert all(not edge.provisional for edge in graph.edges)

    def test_every_edge_names_the_assertion_that_produced_it(self, approved) -> None:
        graph = project(approved)
        assert all(edge.assertion_id for edge in graph.edges)

    def test_the_projection_is_deterministic(self, approved) -> None:
        """Deleting the graph loses nothing, so it must rebuild identically."""
        assert project(approved) == project(approved)

    def test_an_abstention_produces_no_semantic_edge(self, assertions) -> None:
        """The absence of an edge is the right representation of "no relation"."""
        graph = project(assertions)
        assert graph.edges_of_kind(EdgeKind.SEMANTIC_RELATION) == ()

    def test_candidacy_is_a_different_edge_from_correspondence(self, approved) -> None:
        """A component was considered against an item; that is not a relation."""
        graph = project(approved)
        assert graph.edges_of_kind(EdgeKind.CANDIDATE_FOR)
        assert graph.edges_of_kind(EdgeKind.SEMANTIC_RELATION) == ()

    def test_an_unclassified_axis_projects_as_nothing(self, approved) -> None:
        """Two abstentions must not become a shared property."""
        graph = project(approved)
        assert graph.node("role:None") is None
        assert all(node.label for node in graph.nodes if node.kind is NodeKind.CLASSIFICATION_VALUE)

    def test_a_semantic_edge_must_name_its_relation(self) -> None:
        with pytest.raises(ValueError, match="must name the relation"):
            Edge(
                source="a",
                target="b",
                kind=EdgeKind.SEMANTIC_RELATION,
                assertion_id="ASSERT-x",
                link_status="approved",
            )

    def test_a_reviewer_becomes_a_node(self, approved) -> None:
        graph = project(approved)
        assert graph.node("reviewer:curator@ovg") is not None

    def test_the_summary_reports_what_was_left_out(self, assertions) -> None:
        assert "not projected" in project(assertions).summary()


class TestGraphRefusals:
    def test_close_match_is_never_transitive(self, approved) -> None:
        """closeMatch(A,B) and closeMatch(B,C) say nothing about A and C."""
        graph = project(approved)
        with pytest.raises(ValueError, match="never transitive"):
            transitive_closure(graph, "closeMatch")

    def test_does_not_match_is_never_transitive(self, approved) -> None:
        graph = project(approved)
        with pytest.raises(ValueError, match="never transitive"):
            transitive_closure(graph, "doesNotMatch")

    def test_the_prohibition_is_not_configurable(self) -> None:
        """Making it a setting would make it a preference."""
        assert frozenset({"closeMatch", "doesNotMatch"}) == NEVER_TRANSITIVE

    def test_refines_transitivity_is_off_by_default(self, approved) -> None:
        graph = project(approved)
        assert transitive_closure(graph, "refines") == ()

    def test_enabling_transitivity_requires_a_rationale(self, approved) -> None:
        graph = project(approved)
        policy = TransitivityPolicy(refines_is_transitive=True, max_hops=3)
        with pytest.raises(ValueError, match="without a rationale"):
            transitive_closure(graph, "refines", policy=policy)

    def test_an_enabled_policy_carries_its_version(self) -> None:
        policy = TransitivityPolicy(
            refines_is_transitive=True, max_hops=2, rationale="approved 2026-08-21 by YFM"
        )
        assert policy.policy_version
        assert policy.enabled()

    def test_max_hops_of_one_composes_nothing(self, approved) -> None:
        graph = project(approved)
        policy = TransitivityPolicy(refines_is_transitive=True, max_hops=1, rationale="stated")
        assert transitive_closure(graph, "refines", policy=policy) == ()


class TestConsistency:
    def test_a_projected_graph_is_consistent(self, approved) -> None:
        graph = project(approved)
        report = check_graph(graph, [a.assertion_id for a in approved])
        assert report.clean
        assert "consistent" in report.summary()

    def test_an_edge_with_no_matching_assertion_is_flagged(self, approved) -> None:
        """Either stale or invented; either way the record does not support it."""
        graph = project(approved)
        report = check_graph(graph, ["ASSERT-something-else"])
        assert not report.clean
        assert report.edges_without_an_assertion

    def test_provisional_edges_are_counted(self, suggested) -> None:
        report = check_graph(project(suggested))
        assert report.provisional_edges > 0


class TestQueries:
    def test_candidates_for_a_component_are_listed(self, approved) -> None:
        graph = project(approved)
        occurrence = approved[0].source_occurrence_id
        items = reference_items_for_component(graph, occurrence)
        assert isinstance(items, tuple)

    def test_a_graph_candidate_still_requires_adjudication(self, approved) -> None:
        """Plan graph rule 6, as a field that cannot be set to False."""
        from ovg_crf_mapper.graph.queries import GraphCandidate

        candidate = GraphCandidate(standard_id="OVG-VS-001")
        assert candidate.requires_full_adjudication is True
        with pytest.raises(ValueError, match="frozen"):
            candidate.requires_full_adjudication = False

    def test_prior_links_come_only_from_derived_relations(self, approved) -> None:
        """Every pair on this form abstained, so there are no prior links to find -- even
        though the same components carry approved candidate and classification edges."""
        graph = project(approved)
        assert graph.edges
        assert prior_links_for_reference_item(graph, "OVG-DMG-004") == ()

    def test_similarity_by_prior_links_returns_candidates_not_relations(self, approved) -> None:
        graph = project(approved)
        occurrence = next(
            edge.source for edge in graph.edges if edge.kind is EdgeKind.CLASSIFIED_AS_DOMAIN
        )
        candidates = similar_by_prior_links(graph, occurrence)
        # No relation was ever derived here, so sharing a classification puts nothing
        # forward. Shared classification alone is not evidence of a link.
        assert candidates == ()
        assert all(candidate.requires_full_adjudication for candidate in candidates)

    def test_components_can_be_found_by_classification(self, approved) -> None:
        graph = project(approved)
        edge = next(e for e in graph.edges if e.kind is EdgeKind.CLASSIFIED_AS_DOMAIN)
        assert edge.source in components_by_classification(graph, edge.target)

    def test_transformation_rules_in_use_are_counted(self, approved) -> None:
        graph = project(approved)
        counts = transformation_rules_in_use(graph)
        assert all(count > 0 for count in counts.values())


class TestRdf:
    def test_turtle_declares_its_prefixes(self, approved) -> None:
        turtle = to_turtle(project(approved))
        assert "@prefix ovg:" in turtle
        assert "@prefix rdf:" in turtle

    def test_turtle_says_the_graph_is_not_authoritative(self, approved) -> None:
        turtle = to_turtle(project(approved))
        assert "non-authoritative" in turtle

    def test_every_edge_is_reified_with_its_assertion(self, approved) -> None:
        """An exported relation without provenance is an unattributed claim."""
        graph = project(approved)
        triples = to_ntriples(graph)
        assert triples.count("rdf:type rdf:Statement") == len(graph.edges)
        assert "ovgt:assertionId" in triples

    def test_identifiers_with_awkward_characters_survive(self, approved) -> None:
        """`reviewer:curator@ovg` would otherwise silently mangle in subject position."""
        triples = to_ntriples(project(approved))
        assert "ovg:reviewer%3Acurator%40ovg" in triples
        # The literal keeps the original text; only IRIs are encoded. That is the point:
        # an encoded label would be unreadable and an unencoded IRI would be invalid.
        assert 'rdfs:label "curator@ovg"' in triples

    def test_expanded_output_carries_full_iris(self, approved) -> None:
        expanded = to_ntriples(project(approved), expand=True)
        assert "<https://ovg.ox.ac.uk/crf-mapper/" in expanded
        assert "ovg:" not in expanded

    def test_the_triple_count_is_stable(self, approved) -> None:
        graph = project(approved)
        assert triple_count(graph) == triple_count(graph)

    def test_an_empty_graph_serialises_to_nothing(self) -> None:
        assert to_ntriples(project([])) == ""


class TestGraphIsSecondary:
    def test_deleting_the_graph_loses_nothing(self, approved, tmp_path) -> None:
        """Plan acceptance: the assertion history survives without the graph."""
        from ovg_crf_mapper.persistence.repository import SqliteAssertionRepository

        repository = SqliteAssertionRepository(tmp_path / "store.db")
        repository.save(approved)
        graph = project(approved)
        del graph
        assert len(repository.all_current()) == len(approved)
        assert project(repository.all_current()).edges

    def test_the_projection_is_reproducible_from_the_store(self, approved, tmp_path) -> None:
        from ovg_crf_mapper.persistence.repository import SqliteAssertionRepository

        repository = SqliteAssertionRepository(tmp_path / "store.db")
        repository.save(approved)
        assert project(repository.all_current()) == project(approved)

    def test_graph_output_is_json_serialisable(self, approved) -> None:
        payload = json.loads(project(approved).model_dump_json())
        assert payload["projection_version"] == "graph-projection-1.0.0"
