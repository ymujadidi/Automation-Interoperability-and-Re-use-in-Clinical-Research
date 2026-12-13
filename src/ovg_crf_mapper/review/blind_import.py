"""Commit a blind adjudication, then compare it with the pipeline.

The order is the point. `import_blind_review` records what the adjudicator decided and seals
it; `compare_review` is the only thing that reveals the pipeline's answer, and it refuses to
run against an adjudication that has not been committed.

Two rules, both from DL-052 and the post-overnight instructions:

* **Commit before reveal.** A first-pass adjudication is sealed with its own checksum. Nothing
  reveals pipeline output for a packet with no committed adjudication.
* **Never overwrite after reveal.** A committed adjudication file is immutable. A reviewer who
  changes their mind after seeing the pipeline writes a *second* adjudication, and the
  comparison shows both — a revision made with the answer in view is a different kind of
  evidence from a blind one, and collapsing them would destroy exactly the distinction the
  blinding was for.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Actor, Contract
from ovg_crf_mapper.provenance.hashing import hash_mapping
from ovg_crf_mapper.review.blind import BlindPacket, PacketKind

__all__ = [
    "ADJUDICATION_VERSION",
    "AdjudicationRecord",
    "CommittedAdjudication",
    "ReviewComparison",
    "ReviewComparisonRow",
    "commit_adjudication",
    "compare_with_pipeline",
    "read_adjudication_file",
]

ADJUDICATION_VERSION = "blind-adjudication-1.0.0"


class AdjudicationRecord(Contract):
    """One adjudicated case, as the reviewer left it."""

    case_id: str = Field(min_length=1)
    answers: dict[str, str] = Field(default_factory=dict)

    @property
    def answered(self) -> bool:
        """Whether the reviewer supplied anything at all.

        An unanswered row is not a judgement of "no target"; that judgement has its own value.
        """
        return any(value.strip() for value in self.answers.values())


class CommittedAdjudication(Contract):
    """A sealed first-pass adjudication.

    Sealed means: its content is fixed, its checksum is recorded, and the packet it answers is
    named. Nothing here can be edited into agreement with the pipeline afterwards, because the
    comparison rechecks the checksum.
    """

    adjudication_version: str = ADJUDICATION_VERSION
    packet_id: str = Field(min_length=1)
    packet_checksum: str = Field(min_length=1)
    kind: PacketKind
    adjudicator: Actor
    committed_at: datetime
    #: Which pass this is. 1 is blind; a later pass was made with the pipeline in view.
    pass_number: int = Field(default=1, ge=1)
    records: tuple[AdjudicationRecord, ...] = ()
    checksum: str = Field(min_length=1)

    @model_validator(mode="after")
    def _a_first_pass_is_blind(self) -> CommittedAdjudication:
        """Pass 1 is the blind one by definition; later passes must say they are not."""
        if self.pass_number == 1 and not self.records:
            raise ValueError(
                "a committed adjudication must contain records; an empty first pass is not a "
                "blind adjudication, it is an unreviewed packet."
            )
        return self

    def answered(self) -> tuple[AdjudicationRecord, ...]:
        return tuple(record for record in self.records if record.answered)

    def verify(self) -> bool:
        return self.checksum == _adjudication_checksum(self.packet_id, self.records)


def _adjudication_checksum(packet_id: str, records: Sequence[AdjudicationRecord]) -> str:
    return hash_mapping(
        {
            "packet": packet_id,
            "records": [
                {"case_id": r.case_id, "answers": dict(sorted(r.answers.items()))}
                for r in sorted(records, key=lambda r: r.case_id)
            ],
        }
    )


def read_adjudication_file(path: str | Path, packet: BlindPacket) -> tuple[AdjudicationRecord, ...]:
    """Read a returned review file, keeping only the answer columns.

    Only the packet's declared answer columns are read. Anything else a reviewer added is
    ignored rather than absorbed: a returned file is an answer sheet, not a data source.
    """
    target = Path(path)
    with target.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    known = {case.case_id for case in packet.cases}
    records: list[AdjudicationRecord] = []
    unknown: list[str] = []
    for row in rows:
        case_id = (row.get("case_id") or "").strip()
        if not case_id:
            continue
        if case_id not in known:
            unknown.append(case_id)
            continue
        records.append(
            AdjudicationRecord(
                case_id=case_id,
                answers={
                    column: (row.get(column) or "").strip() for column in packet.answer_columns
                },
            )
        )
    if unknown:
        raise ValueError(
            f"{target.name} contains {len(unknown)} case id(s) not in packet "
            f"{packet.packet_id}: {sorted(unknown)[:5]}. The file does not answer this packet."
        )
    return tuple(records)


def commit_adjudication(
    packet: BlindPacket,
    records: Sequence[AdjudicationRecord],
    *,
    adjudicator: Actor,
    pass_number: int = 1,
    committed_at: datetime | None = None,
) -> CommittedAdjudication:
    """Seal a first-pass adjudication against the packet it answers."""
    return CommittedAdjudication(
        packet_id=packet.packet_id,
        packet_checksum=packet.checksum,
        kind=packet.kind,
        adjudicator=adjudicator,
        committed_at=committed_at or datetime.now(UTC),
        pass_number=pass_number,
        records=tuple(records),
        checksum=_adjudication_checksum(packet.packet_id, records),
    )


def write_adjudication(adjudication: CommittedAdjudication, directory: str | Path) -> Path:
    """Write a committed adjudication, refusing to overwrite one that already exists.

    Immutability is enforced by the filesystem rather than by convention: the file name carries
    the pass number, and a second commit of the same pass fails.
    """
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    path = root / (
        f"adjudication-{adjudication.kind.value}-{adjudication.packet_id}"
        f"-pass{adjudication.pass_number}.json"
    )
    if path.exists():
        raise FileExistsError(
            f"{path.name} already exists. A committed adjudication is never overwritten; "
            "a revision made after seeing the pipeline is a new pass (DL-052)."
        )
    path.write_text(adjudication.model_dump_json(indent=2), encoding="utf-8")
    return path


class ReviewComparisonRow(Contract):
    """One case: what the blind adjudicator said, and what the pipeline said."""

    case_id: str = Field(min_length=1)
    occurrence_id: str = Field(min_length=1)
    reference_id: str | None = None
    field: str = Field(min_length=1)
    adjudicated: str | None = None
    pipeline: str | None = None

    @property
    def agrees(self) -> bool:
        return (self.adjudicated or None) == (self.pipeline or None)

    @property
    def adjudicator_declined(self) -> bool:
        return not (self.adjudicated or "").strip()


class ReviewComparison(Contract):
    """The reveal: a blind adjudication set beside the pipeline's answer."""

    packet_id: str = Field(min_length=1)
    kind: PacketKind
    revealed_at: datetime
    rows: tuple[ReviewComparisonRow, ...] = ()

    def agreements(self) -> tuple[ReviewComparisonRow, ...]:
        return tuple(r for r in self.rows if r.agrees and not r.adjudicator_declined)

    def disagreements(self) -> tuple[ReviewComparisonRow, ...]:
        return tuple(r for r in self.rows if not r.agrees and not r.adjudicator_declined)

    def summary(self) -> str:
        scored = [r for r in self.rows if not r.adjudicator_declined]
        if not scored:
            return "no case was adjudicated, so there is nothing to compare"
        agreed = len(self.agreements())
        return (
            f"{agreed}/{len(scored)} agree; {len(self.disagreements())} disagree; "
            f"{len(self.rows) - len(scored)} not adjudicated"
        )


def compare_with_pipeline(
    adjudication: CommittedAdjudication,
    packet: BlindPacket,
    pipeline_answers: Mapping[str, Mapping[str, str | None]],
    key: Mapping[str, Mapping[str, str | None]] | None = None,
) -> ReviewComparison:
    """Reveal the pipeline's answer beside a committed blind adjudication.

    Raises:
        ValueError: the adjudication does not answer this packet, or either side has been
            edited since it was sealed.
    """
    if adjudication.packet_id != packet.packet_id:
        raise ValueError(
            f"adjudication answers packet {adjudication.packet_id!r}, not "
            f"{packet.packet_id!r}. Refusing to compare across packets."
        )
    if adjudication.packet_checksum != packet.checksum:
        raise ValueError(
            "the packet has changed since the adjudication was committed. Comparing a "
            "blind judgement against different questions would be meaningless."
        )
    if not adjudication.verify():
        raise ValueError(
            "the committed adjudication does not match its own checksum: it has been edited "
            "since it was sealed. A blind adjudication edited after the fact is not blind."
        )

    # The key comes from the withheld file where one is supplied; a freshly built packet
    # still carries its own.
    identities = dict(key) if key is not None else packet.key()
    rows: list[ReviewComparisonRow] = []
    for record in adjudication.records:
        identity = identities.get(record.case_id, {})
        occurrence_id = identity.get("occurrence_id")
        if occurrence_id is None:
            continue
        answers = pipeline_answers.get(record.case_id, {})
        for column in packet.answer_columns:
            if column == "adjudicator_rationale":
                continue
            rows.append(
                ReviewComparisonRow(
                    case_id=record.case_id,
                    occurrence_id=occurrence_id,
                    reference_id=identity.get("reference_id"),
                    field=column,
                    adjudicated=record.answers.get(column) or None,
                    pipeline=answers.get(column),
                )
            )

    return ReviewComparison(
        packet_id=packet.packet_id,
        kind=adjudication.kind,
        revealed_at=datetime.now(UTC),
        rows=tuple(rows),
    )


def load_packet(path: str | Path) -> BlindPacket:
    """Read a packet manifest back.

    The manifest carries every case and no identifier, so it is enough to check a returned
    adjudication and safe to circulate. Revealing additionally needs the withheld key.
    """
    return BlindPacket.model_validate_json(Path(path).read_text(encoding="utf-8"))
