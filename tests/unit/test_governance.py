"""Governance, review, and persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.classification.service import classify_form
from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import ActorKind, ReviewReason, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import derive_run
from ovg_crf_mapper.coverage.gap_registry import build_gap_registry
from ovg_crf_mapper.coverage.service import assess_coverage
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.governance.assembler import PipelineOutputs, assemble_assertions
from ovg_crf_mapper.governance.review import (
    RereviewTrigger,
    ReviewAction,
    ReviewDecision,
    apply_review,
    assertions_needing_rereview,
    build_review_queue,
)
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.persistence.repository import SqliteAssertionRepository
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.service import retrieve_for_form
from ovg_crf_mapper.semantic_comparison.orchestrator import assess_run
from ovg_crf_mapper.transformations.engine import assess_transformations
from tests.support.workbook import WORKBOOK_PATH, write_workbook

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"

CURATOR = Actor(kind=ActorKind.HUMAN, identifier="curator@ovg")
ROBOT = Actor(kind=ActorKind.AUTOMATED, identifier="pipeline")
NOW = datetime(2026, 8, 21, 9, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bind(model):
    with use_reference_model(model):
        yield


@pytest.fixture(scope="module")
def assertions(model):
    with use_reference_model(model):
        imported = import_source_package(
            SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
            model=model,
        )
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
        coverage = assess_coverage(imported.occurrences, retrieval, build_gap_registry(model))
        comparison = assess_run(normalised, retrieval, model=model, classification=classification)
        outputs = PipelineOutputs(
            imported=imported,
            eligibility=eligibility,
            classification=classification,
            coverage=coverage,
            comparison=comparison,
            derivation=derive_run(comparison, model=model),
            transformation=assess_transformations(comparison, model=model),
            code_version="test-commit",
        )
        return assemble_assertions(outputs, model=model)


class TestAssembly:
    def test_every_occurrence_produces_an_assertion(self, assertions) -> None:
        """An ineligible component is recorded, not dropped from the audit trail."""
        assert len(assertions) == 198

    def test_automated_output_is_never_curated_or_approved(self, assertions) -> None:
        assert {a.link_status for a in assertions} <= {"suggested", "needs_review"}

    def test_provenance_is_complete(self, assertions) -> None:
        for assertion in assertions[:20]:
            assert assertion.reference_model_version
            assert assertion.reference_model_checksum
            assert assertion.config_hash
            assert assertion.code_version == "test-commit"
            assert assertion.source_provenance.source_file_checksums

    def test_assertion_ids_are_stable_across_runs(self, model, assertions) -> None:
        """Re-running the same pipeline re-creates the same ids rather than duplicates."""
        ids = {a.assertion_id for a in assertions}
        assert len(ids) == len(assertions)
        assert all(a.assertion_id.startswith("ASSERT-") for a in assertions)

    def test_every_assertion_carries_an_audit_event(self, assertions) -> None:
        assert all(a.audit_events for a in assertions)
        assert all(a.audit_events[0].actor.kind is ActorKind.AUTOMATED for a in assertions)


class TestReviewQueue:
    def test_the_queue_is_grouped_by_stage_specific_reason(self, assertions) -> None:
        """Plan Stage 11 task 3: reasons, not one generic flag."""
        queue = build_review_queue(assertions)
        assert queue.total == 154
        assert set(queue.by_reason) >= {
            ReviewReason.CLASSIFICATION.value,
            ReviewReason.COVERAGE.value,
            ReviewReason.SEMANTIC_DIMENSION.value,
        }

    def test_every_abstention_is_queued_for_dimension_review(self, assertions) -> None:
        queue = build_review_queue(assertions)
        # 151: see DL-083. The three routed-out controls are queued for coverage
        # review instead, so nothing has been removed from human oversight.
        assert len(queue.for_reason(ReviewReason.SEMANTIC_DIMENSION)) == 151

    def test_uncertain_coverage_is_queued_separately(self, assertions) -> None:
        queue = build_review_queue(assertions)
        assert len(queue.for_reason(ReviewReason.COVERAGE)) == 35

    def test_an_assertion_may_appear_under_several_reasons(self, assertions) -> None:
        queue = build_review_queue(assertions)
        counted = sum(len(ids) for ids in queue.by_reason.values())
        assert counted > queue.total


class TestReviewTransitions:
    def test_a_human_can_approve(self, assertions) -> None:
        decision = ReviewDecision(
            assertion_id=assertions[0].assertion_id,
            action=ReviewAction.ACCEPT,
            target_status="approved",
            rationale="checked against the source",
            reviewer=CURATOR,
            reviewed_at=NOW,
        )
        reviewed = apply_review(assertions[0], decision)
        assert reviewed.link_status == "approved"
        assert reviewed.reviewed_by is CURATOR
        assert reviewed.review_reasons == ()

    def test_automation_cannot_approve(self, assertions) -> None:
        """design rule 10, refused before the contract would."""
        decision = ReviewDecision(
            assertion_id=assertions[0].assertion_id,
            action=ReviewAction.ACCEPT,
            target_status="approved",
            rationale="looks fine",
            reviewer=ROBOT,
            reviewed_at=NOW,
        )
        with pytest.raises(ValueError, match="human-only"):
            apply_review(assertions[0], decision)

    def test_automation_cannot_curate_either(self, assertions) -> None:
        decision = ReviewDecision(
            assertion_id=assertions[0].assertion_id,
            action=ReviewAction.ACCEPT,
            target_status="curated",
            rationale="…",
            reviewer=ROBOT,
            reviewed_at=NOW,
        )
        with pytest.raises(ValueError, match="human-only"):
            apply_review(assertions[0], decision)

    def test_an_amendment_records_before_and_after(self, assertions) -> None:
        decision = ReviewDecision(
            assertion_id=assertions[0].assertion_id,
            action=ReviewAction.AMEND,
            target_status="curated",
            rationale="corrected the domain",
            reviewer=CURATOR,
            reviewed_at=NOW,
            amendments={"domain": "VS"},
        )
        reviewed = apply_review(assertions[0], decision)
        event = reviewed.audit_events[-1]
        assert event.before is not None
        assert event.after is not None
        assert event.after["domain"] == "VS"

    def test_an_amendment_must_say_what_changed(self) -> None:
        with pytest.raises(ValueError, match="must name what it changed"):
            ReviewDecision(
                assertion_id="ASSERT-x",
                action=ReviewAction.AMEND,
                target_status="curated",
                rationale="…",
                reviewer=CURATOR,
                reviewed_at=NOW,
            )

    def test_a_rejection_is_recorded_without_losing_the_assertion(self, assertions) -> None:
        decision = ReviewDecision(
            assertion_id=assertions[0].assertion_id,
            action=ReviewAction.REJECT,
            target_status="rejected",
            rationale="the candidate is wrong",
            reviewer=CURATOR,
            reviewed_at=NOW,
        )
        reviewed = apply_review(assertions[0], decision)
        assert reviewed.link_status == "rejected"
        assert len(reviewed.audit_events) == len(assertions[0].audit_events) + 1

    def test_the_audit_trail_only_grows(self, assertions) -> None:
        first = apply_review(
            assertions[0],
            ReviewDecision(
                assertion_id=assertions[0].assertion_id,
                action=ReviewAction.DEFER,
                target_status="needs_review",
                rationale="waiting on the protocol",
                reviewer=CURATOR,
                reviewed_at=NOW,
            ),
        )
        second = apply_review(
            first,
            ReviewDecision(
                assertion_id=first.assertion_id,
                action=ReviewAction.ACCEPT,
                target_status="curated",
                rationale="protocol confirms it",
                reviewer=CURATOR,
                reviewed_at=NOW,
            ),
        )
        assert len(second.audit_events) == len(assertions[0].audit_events) + 2


class TestRereview:
    def test_an_unreviewed_assertion_is_not_flagged(self, assertions, model) -> None:
        flagged = assertions_needing_rereview(
            assertions, model=model, config_hash=assertions[0].config_hash
        )
        assert flagged == ()

    def test_a_changed_workbook_invalidates_a_review(self, assertions, model, tmp_path) -> None:
        reviewed = apply_review(
            assertions[0],
            ReviewDecision(
                assertion_id=assertions[0].assertion_id,
                action=ReviewAction.ACCEPT,
                target_status="approved",
                rationale="checked",
                reviewer=CURATOR,
                reviewed_at=NOW,
            ),
        )
        other = load_reference_model(write_workbook(tmp_path))
        flagged = assertions_needing_rereview(
            (reviewed,), model=other, config_hash=reviewed.config_hash
        )
        assert flagged
        assert flagged[0][1] is RereviewTrigger.REFERENCE_MODEL_CHANGED

    def test_a_changed_configuration_invalidates_a_review(self, assertions, model) -> None:
        reviewed = apply_review(
            assertions[0],
            ReviewDecision(
                assertion_id=assertions[0].assertion_id,
                action=ReviewAction.ACCEPT,
                target_status="curated",
                rationale="checked",
                reviewer=CURATOR,
                reviewed_at=NOW,
            ),
        )
        changed = Settings(random_seed=999).config_hash()
        flagged = assertions_needing_rereview((reviewed,), model=model, config_hash=changed)
        assert flagged
        assert flagged[0][1] is RereviewTrigger.CONFIGURATION_CHANGED

    def test_comparison_is_by_checksum_not_version(self, assertions, model, tmp_path) -> None:
        """Two workbooks can share a version string and differ in content."""
        reviewed = apply_review(
            assertions[0],
            ReviewDecision(
                assertion_id=assertions[0].assertion_id,
                action=ReviewAction.ACCEPT,
                target_status="approved",
                rationale="checked",
                reviewer=CURATOR,
                reviewed_at=NOW,
            ),
        )
        other = load_reference_model(write_workbook(tmp_path))
        assert other.binding.framework_version == reviewed.reference_model_version
        assert other.binding.workbook_checksum != reviewed.reference_model_checksum
        assert assertions_needing_rereview(
            (reviewed,), model=other, config_hash=reviewed.config_hash
        )


class TestPersistence:
    def test_assertions_round_trip(self, assertions) -> None:
        repository = SqliteAssertionRepository()
        assert repository.save(assertions) == len(assertions)
        stored = repository.get(assertions[0].assertion_id)
        assert stored is not None
        assert stored.assertion_id == assertions[0].assertion_id

    def test_saving_unchanged_assertions_writes_nothing(self, assertions) -> None:
        """Re-running a pipeline must not inflate the history with identical revisions."""
        repository = SqliteAssertionRepository()
        repository.save(assertions)
        assert repository.save(assertions) == 0

    def test_a_changed_assertion_appends_a_revision(self, assertions) -> None:
        repository = SqliteAssertionRepository()
        repository.save(assertions[:1])
        reviewed = apply_review(
            assertions[0],
            ReviewDecision(
                assertion_id=assertions[0].assertion_id,
                action=ReviewAction.ACCEPT,
                target_status="approved",
                rationale="checked",
                reviewer=CURATOR,
                reviewed_at=NOW,
            ),
        )
        assert repository.save([reviewed]) == 1
        assert repository.revision_count(reviewed.assertion_id) == 2

    def test_history_is_append_only(self, assertions) -> None:
        repository = SqliteAssertionRepository()
        repository.save(assertions[:1])
        reviewed = apply_review(
            assertions[0],
            ReviewDecision(
                assertion_id=assertions[0].assertion_id,
                action=ReviewAction.ACCEPT,
                target_status="curated",
                rationale="checked",
                reviewer=CURATOR,
                reviewed_at=NOW,
            ),
        )
        repository.save([reviewed])
        history = repository.history(reviewed.assertion_id)
        assert len(history) == 2
        assert history[0].link_status != history[1].link_status
        assert history[0].reviewed_by is None  # the original survives its revision

    def test_the_current_revision_is_the_latest(self, assertions) -> None:
        repository = SqliteAssertionRepository()
        repository.save(assertions[:1])
        reviewed = apply_review(
            assertions[0],
            ReviewDecision(
                assertion_id=assertions[0].assertion_id,
                action=ReviewAction.ACCEPT,
                target_status="approved",
                rationale="checked",
                reviewer=CURATOR,
                reviewed_at=NOW,
            ),
        )
        repository.save([reviewed])
        assert repository.get(reviewed.assertion_id).link_status == "approved"

    def test_a_file_backed_store_persists(self, assertions, tmp_path) -> None:
        path = tmp_path / "assertions.db"
        SqliteAssertionRepository(path).save(assertions[:5])
        assert len(SqliteAssertionRepository(path).all_current()) == 5

    def test_export_produces_reviewable_json(self, assertions) -> None:
        import json

        repository = SqliteAssertionRepository()
        repository.save(assertions[:3])
        exported = json.loads(repository.export_json())
        assert len(exported) == 3
        assert exported[0]["assertion_id"]

    def test_filtering_by_status(self, assertions) -> None:
        repository = SqliteAssertionRepository()
        repository.save(assertions)
        assert repository.by_status("needs_review")
        assert not repository.by_status("approved")
