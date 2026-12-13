"""Blind adjudication: what the packet withholds, and what the reveal refuses.

Most of these test a *negative* — that something is absent from a file, or that an operation
is refused. That is the shape of the requirement: a blind packet is defined by what a reviewer
cannot see, and a leak is silent by nature.
"""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import ActorKind, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun, RunStore
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.review.blind import (
    PAIR_ANSWER_FIELDS,
    TARGET_ANSWER_FIELDS,
    BlindPacket,
    PacketKind,
    opaque_case_id,
    pair_packet,
    target_packet,
    write_packet,
)
from ovg_crf_mapper.review.blind_cli import (
    build_pair_rows,
    build_target_rows,
    pipeline_pair_answers,
)
from ovg_crf_mapper.review.blind_import import (
    AdjudicationRecord,
    commit_adjudication,
    compare_with_pipeline,
    load_packet,
    read_adjudication_file,
    write_adjudication,
)
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
CURATOR = Actor(kind=ActorKind.HUMAN, identifier="curator@ovg")

#: Anything that would tell a reviewer what the pipeline concluded.
LEAKS = (
    "OCC-redcap",
    "conformsTo",
    "refines",
    "closeMatch",
    "doesNotMatch",
    "normalisesTo",
    "canDerive",
    "combined_score",
    "candidate_rank",
)


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def run(model, tmp_path_factory):
    with use_reference_model(model):
        pipeline = PipelineRun(
            SourcePackage(
                source_platform=SourcePlatform.REDCAP,
                primary_crf_file=INSTRUMENT,
                subject_scope=SubjectScope.SINGLE_PARTICIPANT,
            ),
            model=model,
            store=RunStore(tmp_path_factory.mktemp("blind"), "RUN-blind"),
        )
        pipeline.execute()
        return pipeline


@pytest.fixture(scope="module")
def pairs(run):
    return [(a.occurrence_id, a.target_standard_id) for a in run._assessed().assessments]


@pytest.fixture(scope="module")
def pair_pkt(model, run, pairs):
    with use_reference_model(model):
        return pair_packet(build_pair_rows(run, model, pairs), salt="test-salt")


@pytest.fixture(scope="module")
def target_pkt(run):
    return target_packet(build_target_rows(run), salt="test-salt")


class TestTargetPacketWithholds:
    def test_it_carries_the_source(self, target_pkt) -> None:
        row = target_pkt.cases[0].fields
        assert row["source_field"]
        assert row["source_form"]

    def test_it_names_no_reference_item(self, target_pkt) -> None:
        """The reference item *is* the answer to a target adjudication."""
        assert "reference_id" not in target_pkt.columns
        assert not any("reference" in column for column in target_pkt.columns)

    def test_it_carries_no_pipeline_conclusion(self, target_pkt, tmp_path) -> None:
        written = write_packet(target_pkt, tmp_path)
        text = written["review"].read_text(encoding="utf-8")
        for leak in LEAKS:
            assert leak not in text, leak

    def test_the_answer_columns_are_blank(self, target_pkt) -> None:
        for row in target_pkt.visible_rows():
            assert all(row[column] == "" for column in TARGET_ANSWER_FIELDS)


class TestPairPacketWithholds:
    def test_it_carries_both_sides(self, pair_pkt) -> None:
        row = pair_pkt.cases[0].fields
        assert row["source_field"]
        assert row["reference_id"]
        assert row["reference_definition"]

    def test_it_carries_the_evidence_the_dimensions_need(self, pair_pkt) -> None:
        for attribute in (
            "reference_subject",
            "reference_observation_mode",
            "reference_temporal_frame",
            "reference_applicability",
        ):
            assert attribute in pair_pkt.columns

    def test_it_carries_no_pipeline_state_or_relation(self, pair_pkt, tmp_path) -> None:
        written = write_packet(pair_pkt, tmp_path)
        text = written["review"].read_text(encoding="utf-8")
        for leak in LEAKS:
            assert leak not in text, leak

    def test_the_dimension_columns_are_blank(self, pair_pkt) -> None:
        for row in pair_pkt.visible_rows():
            assert all(row[column] == "" for column in PAIR_ANSWER_FIELDS)

    def test_a_column_naming_pipeline_output_is_refused(self) -> None:
        """An allowlist plus a blunt guard. Intentions do not survive later edits."""
        from ovg_crf_mapper.review.blind import _check_columns

        with pytest.raises(ValueError, match="must not name pipeline output"):
            _check_columns(["case_id", "pipeline_relation"])


class TestOpaqueIdentifiers:
    def test_the_case_id_reveals_nothing(self, pair_pkt) -> None:
        for case in pair_pkt.cases:
            assert case.case_id.startswith("BR-")
            assert case.occurrence_id not in case.case_id
            assert (case.reference_id or "") not in case.case_id

    def test_a_different_salt_gives_different_ids(self) -> None:
        """So a reviewer cannot carry an answer across from a revealed packet."""
        assert opaque_case_id("a", "b", salt="one") != opaque_case_id("a", "b", salt="two")

    def test_the_same_salt_is_stable(self) -> None:
        assert opaque_case_id("a", "b", salt="one") == opaque_case_id("a", "b", salt="one")


class TestPacketFiles:
    def test_three_files_are_written(self, pair_pkt, tmp_path) -> None:
        written = write_packet(pair_pkt, tmp_path)
        assert set(written) == {"review", "key", "manifest"}
        assert all(path.is_file() for path in written.values())

    def test_the_key_is_a_separate_file(self, pair_pkt, tmp_path) -> None:
        """A key in the same workbook is not a withheld key."""
        written = write_packet(pair_pkt, tmp_path)
        assert "do-not-share" in written["key"].name
        assert written["key"] != written["review"]

    def test_the_manifest_carries_cases_but_no_identifiers(self, pair_pkt, tmp_path) -> None:
        written = write_packet(pair_pkt, tmp_path)
        manifest = json.loads(written["manifest"].read_text(encoding="utf-8"))
        assert len(manifest["cases"]) == len(pair_pkt.cases)
        assert all(case.get("occurrence_id") is None for case in manifest["cases"])

    def test_a_manifest_packet_refuses_to_invent_the_key(self, pair_pkt, tmp_path) -> None:
        written = write_packet(pair_pkt, tmp_path)
        loaded = load_packet(written["manifest"])
        with pytest.raises(ValueError, match="withheld"):
            loaded.key()

    def test_the_checksum_covers_the_content(self, run, model, pairs, tmp_path) -> None:
        with use_reference_model(model):
            again = pair_packet(build_pair_rows(run, model, pairs), salt="test-salt")
        other = pair_packet(build_pair_rows(run, model, pairs[:5]), salt="test-salt")
        assert (
            again.checksum
            == pair_packet(build_pair_rows(run, model, pairs), salt="test-salt").checksum
        )
        assert other.checksum != again.checksum


def _fill(packet: BlindPacket, tmp_path: Path, count: int = 6) -> Path:
    """Write a returned review file with the first `count` cases answered."""
    written = write_packet(packet, tmp_path)
    with written["review"].open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    answers = {
        "D1_concept": "same",
        "D2_subject": "same",
        "D3_observation_mode": "compatible",
        "D4_value_domain": "equivalent",
        "D5_temporal": "same",
        "D6_applicability": "source_narrower",
        "D7_usage_context": "aligned",
        "adjudicator_rationale": "blind first pass",
    }
    for row in rows[:count]:
        row.update(answers)
    returned = tmp_path / "returned.csv"
    with returned.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return returned


class TestCommitBeforeReveal:
    def test_a_returned_file_is_read_into_records(self, pair_pkt, tmp_path) -> None:
        returned = _fill(pair_pkt, tmp_path)
        records = read_adjudication_file(returned, pair_pkt)
        assert len(records) == len(pair_pkt.cases)
        assert len([r for r in records if r.answered]) == 6

    def test_only_the_answer_columns_are_read(self, pair_pkt, tmp_path) -> None:
        """A returned file is an answer sheet, not a data source."""
        returned = _fill(pair_pkt, tmp_path)
        records = read_adjudication_file(returned, pair_pkt)
        assert set(records[0].answers) == set(pair_pkt.answer_columns)

    def test_a_file_answering_another_packet_is_refused(self, pair_pkt, run, model, tmp_path):
        returned = _fill(pair_pkt, tmp_path)
        other = pair_packet(build_pair_rows(run, model, []), salt="different")
        with pytest.raises(ValueError, match="does not answer this packet"):
            read_adjudication_file(returned, other)

    def test_a_commit_seals_the_adjudication(self, pair_pkt, tmp_path) -> None:
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        assert committed.verify()
        assert committed.packet_checksum == pair_pkt.checksum

    def test_a_committed_file_is_never_overwritten(self, pair_pkt, tmp_path) -> None:
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        write_adjudication(committed, tmp_path / "committed")
        with pytest.raises(FileExistsError, match="never overwritten"):
            write_adjudication(committed, tmp_path / "committed")

    def test_a_second_pass_writes_beside_the_first(self, pair_pkt, tmp_path) -> None:
        """A revision made with the pipeline in view is different evidence, kept separately."""
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        first = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        second = commit_adjudication(pair_pkt, records, adjudicator=CURATOR, pass_number=2)
        directory = tmp_path / "passes"
        assert write_adjudication(first, directory) != write_adjudication(second, directory)


class TestReveal:
    def test_the_comparison_reveals_both_sides(self, pair_pkt, run, tmp_path) -> None:
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        comparison = compare_with_pipeline(
            committed, pair_pkt, pipeline_pair_answers(run, pair_pkt)
        )
        assert comparison.rows
        assert comparison.agreements() or comparison.disagreements()

    def test_an_unanswered_case_is_not_a_disagreement(self, pair_pkt, run, tmp_path) -> None:
        records = read_adjudication_file(_fill(pair_pkt, tmp_path, count=3), pair_pkt)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        comparison = compare_with_pipeline(
            committed, pair_pkt, pipeline_pair_answers(run, pair_pkt)
        )
        declined = [row for row in comparison.rows if row.adjudicator_declined]
        assert declined
        assert all(row not in comparison.disagreements() for row in declined)

    def test_an_edited_adjudication_is_refused(self, pair_pkt, run, tmp_path) -> None:
        """Editing toward the pipeline after the fact is exactly what sealing prevents."""
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        tampered = committed.model_copy(
            update={
                "records": (
                    AdjudicationRecord(
                        case_id=records[0].case_id,
                        answers={**records[0].answers, "D1_concept": "unknown"},
                    ),
                    *committed.records[1:],
                )
            }
        )
        assert not tampered.verify()
        with pytest.raises(ValueError, match="edited since it was sealed"):
            compare_with_pipeline(tampered, pair_pkt, pipeline_pair_answers(run, pair_pkt))

    def test_a_changed_packet_is_refused(self, pair_pkt, run, model, tmp_path) -> None:
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        altered = pair_pkt.model_copy(update={"checksum": "0" * 64})
        with pytest.raises(ValueError, match="packet has changed"):
            compare_with_pipeline(committed, altered, pipeline_pair_answers(run, pair_pkt))

    def test_an_adjudication_for_another_packet_is_refused(self, pair_pkt, run, tmp_path) -> None:
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        other = pair_pkt.model_copy(update={"packet_id": "PKT-somethingelse"})
        with pytest.raises(ValueError, match="Refusing to compare across packets"):
            compare_with_pipeline(committed, other, pipeline_pair_answers(run, pair_pkt))

    def test_the_reveal_is_the_only_place_pipeline_answers_appear(self, pair_pkt, run) -> None:
        answers = pipeline_pair_answers(run, pair_pkt)
        assert answers
        # And they are keyed by opaque id, so they are useless without the key.
        assert all(case_id.startswith("BR-") for case_id in answers)


class TestPacketKinds:
    def test_a_target_packet_declares_its_kind(self, target_pkt) -> None:
        assert target_pkt.kind is PacketKind.TARGET

    def test_a_pair_packet_declares_its_kind(self, pair_pkt) -> None:
        assert pair_pkt.kind is PacketKind.PAIR

    def test_a_commit_carries_the_kind_forward(self, pair_pkt, tmp_path) -> None:
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR)
        assert committed.kind is PacketKind.PAIR

    def test_an_empty_first_pass_is_refused(self, pair_pkt) -> None:
        with pytest.raises(ValueError, match="not a blind adjudication"):
            commit_adjudication(pair_pkt, [], adjudicator=CURATOR)

    def test_the_commit_records_who_and_when(self, pair_pkt, tmp_path) -> None:
        records = read_adjudication_file(_fill(pair_pkt, tmp_path), pair_pkt)
        when = datetime(2026, 8, 21, 12, 0, tzinfo=UTC)
        committed = commit_adjudication(pair_pkt, records, adjudicator=CURATOR, committed_at=when)
        assert committed.adjudicator is CURATOR
        assert committed.committed_at == when
