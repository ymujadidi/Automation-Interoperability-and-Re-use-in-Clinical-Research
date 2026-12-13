"""The proposed held-out review set: stratified, deterministic, and not adjudicated."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.evaluation.held_out import SemanticCaseType, propose_held_out
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun, RunStore
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ("openclinica_crf_a.xls", "openclinica_crf_b.xls")
PROPOSAL = ROOT / "data" / "held_out" / "proposal_v0_1" / "proposal.json"


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def runs(model):
    built = []
    with use_reference_model(model):
        for source in SOURCES:
            run = PipelineRun(
                SourcePackage(
                    source_platform=SourcePlatform.OPENCLINICA3,
                    primary_crf_file=ROOT / source,
                ),
                model=model,
                store=RunStore(tempfile.mkdtemp(), f"RUN-ho-{source[:8]}"),
            )
            run.execute()
            built.append((source, run))
    return built


class TestSelection:
    def test_it_is_deterministic(self, runs) -> None:
        """Regenerable and checkable, rather than taken on trust."""
        first = propose_held_out(runs, salt="s")
        second = propose_held_out(runs, salt="s")
        assert [c.occurrence_id for c in first.cases] == [c.occurrence_id for c in second.cases]

    def test_a_different_salt_selects_differently(self, runs) -> None:
        a = {c.occurrence_id for c in propose_held_out(runs, salt="one").cases}
        b = {c.occurrence_id for c in propose_held_out(runs, salt="two").cases}
        assert a != b

    def test_it_spans_several_semantic_case_types(self, runs) -> None:
        proposal = propose_held_out(runs, salt="s")
        assert len(proposal.strata) >= 4

    def test_no_stratum_is_dominated_by_one_source(self, runs) -> None:
        proposal = propose_held_out(runs, salt="s", per_stratum_per_source=4)
        for source in SOURCES:
            per_type: dict[str, int] = {}
            for case in proposal.cases:
                if case.source_file == source:
                    per_type[case.case_type.value] = per_type.get(case.case_type.value, 0) + 1
            assert all(count <= 4 for count in per_type.values())

    def test_the_development_form_is_excluded_with_a_reason(self, runs) -> None:
        proposal = propose_held_out(
            runs, salt="s", excluded_sources={"instrument.csv": "used to derive DL-051"}
        )
        assert "instrument.csv" in proposal.excluded_sources
        assert proposal.excluded_sources["instrument.csv"]
        assert not any(case.source_file == "instrument.csv" for case in proposal.cases)

    def test_a_single_platform_set_reports_itself_as_one(self, runs) -> None:
        """Both remaining sources are OpenClinica. The limitation is visible, not implied."""
        proposal = propose_held_out(runs, salt="s")
        assert proposal.platforms == ("openclinica3",)
        assert proposal.is_stratified_across_platforms() is False

    def test_ineligible_components_are_their_own_stratum(self, runs) -> None:
        """Typing errors and pair errors are different failures and need separate cases."""
        proposal = propose_held_out(runs, salt="s")
        kinds = {case.case_type for case in proposal.cases}
        assert SemanticCaseType.NOT_ELIGIBLE in kinds or SemanticCaseType.FREE_TEXT in kinds


@pytest.fixture(scope="module")
def proposal():
    """The committed proposal, as generated."""
    if not PROPOSAL.is_file():
        pytest.skip("the proposal has not been generated in this working tree")
    return json.loads(PROPOSAL.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def packets():
    directory = PROPOSAL.parent / "packets"
    if not directory.is_dir():
        pytest.skip("the packets have not been generated in this working tree")
    return sorted(directory.glob("blind-*.csv"))


class TestGeneratedProposal:
    """The committed proposal, as generated."""

    def test_it_excludes_the_development_form(self, proposal) -> None:
        assert "instrument.csv" in proposal["excluded_sources"]
        assert not any(c["source_file"] == "instrument.csv" for c in proposal["cases"])

    def test_it_records_which_sources_it_drew_from(self, proposal) -> None:
        assert set(proposal["sources"]) == set(SOURCES)

    def test_it_is_not_adjudicated(self, proposal) -> None:
        """A proposal carries no labels. Nothing here is gold."""
        for case in proposal["cases"]:
            assert set(case) <= {
                "occurrence_id",
                "source_file",
                "source_form",
                "source_field",
                "case_type",
                "proposed_reference_id",
            }


class TestGeneratedPackets:
    def test_both_packet_kinds_were_written(self, packets) -> None:
        names = " ".join(p.name for p in packets)
        assert "blind-target-" in names
        assert "blind-pair-" in names

    def test_no_packet_shows_a_pipeline_answer(self, packets) -> None:
        for path in packets:
            text = path.read_text(encoding="utf-8")
            for leak in ("OCC-openclinica", "conformsTo", "refines", "doesNotMatch"):
                assert leak not in text, f"{path.name} leaks {leak}"

    def test_a_target_packet_supplies_no_reference_item(self, packets) -> None:
        """Which item it is would be the answer.

        `adjudicated_reference_id` is the column the reviewer fills in, so it is checked for
        emptiness rather than absence: the question may be asked, the answer may not be given.
        """
        import csv

        for path in packets:
            if "blind-target-" not in path.name:
                continue
            with path.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            supplied = [c for c in rows[0] if not c.startswith("adjudicat")]
            assert not any("reference" in column for column in supplied)
            assert all(not row["adjudicated_reference_id"] for row in rows)

    def test_every_key_is_a_separate_withheld_file(self, packets) -> None:
        directory = PROPOSAL.parent / "packets"
        keys = list(directory.glob("KEY-do-not-share-*.json"))
        assert len(keys) == len(packets)
