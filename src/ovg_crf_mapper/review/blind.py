"""Blind adjudication packets: what the reviewer sees, and what is withheld.

An adjudicator shown the pipeline's answer first is measuring their agreement with an anchor.
DL-052 makes blinding policy; this module makes it structural, so that a packet cannot leak the
answer by omission of care.

Two packet kinds, because they are two different questions and leak differently:

**Target adjudication** — *which reference item, if any, does this occurrence correspond to?*
The reviewer gets the occurrence, its metadata, and the reference catalogue to search. They do
not get the pipeline's ranking, its candidate ids, its scores, or the classification that
would steer them toward a family of items.

**Pair adjudication** — *for this occurrence and this named reference item, what are D1–D7?*
The reviewer gets both sides and the represented evidence. They do not get the pipeline's
dimension states, relation, transformation outcome, confidence or explanation.

Three mechanics enforce it:

* **Opaque case ids.** `BR-…` hashes. `OCC-redcap-1b77…|OVG-DMG-004` would tell a reviewer
  which reference item the pipeline paired, which is the answer to a target adjudication.
* **An allowlist, not a denylist.** A packet row is built by naming the fields that go in.
  A denylist leaks the next field somebody adds.
* **A packet checksum, retained.** The reveal step refuses to operate on a packet whose
  content does not match the adjudication that claims to answer it.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.provenance.hashing import hash_mapping, hash_text

__all__ = [
    "BLIND_PACKET_VERSION",
    "BlindCase",
    "BlindPacket",
    "PacketKind",
    "opaque_case_id",
    "pair_packet",
    "target_packet",
    "write_packet",
]

#: Bumped when the packet shape changes. Stored in the packet and checked at reveal.
BLIND_PACKET_VERSION = "blind-packet-1.0.0"


class PacketKind(StrEnum):
    """Which adjudication a packet supports. Pipeline-owned."""

    TARGET = "target"
    PAIR = "pair"


#: Exactly what a target-adjudication row may contain. Anything not named here is withheld,
#: including everything the pipeline concluded.
TARGET_FIELDS: tuple[str, ...] = (
    "case_id",
    "source_form",
    "source_section",
    "source_field",
    "source_text",
    "source_instruction",
    "source_datatype",
    "source_response_options",
    "source_units",
    "source_constraints",
    "source_applicability",
    "source_derivation",
)

#: Exactly what a pair-adjudication row may contain. The reference item is supplied because
#: the question is about *this* pair; the pipeline's reading of it is not.
PAIR_FIELDS: tuple[str, ...] = (
    "case_id",
    "source_form",
    "source_section",
    "source_field",
    "source_text",
    "source_datatype",
    "source_response_options",
    "source_units",
    "source_constraints",
    "source_applicability",
    "source_derivation",
    "reference_id",
    "reference_label",
    "reference_definition",
    "reference_datatype",
    "reference_value_set",
    "reference_units",
    "reference_subject",
    "reference_observation_mode",
    "reference_temporal_frame",
    "reference_applicability",
)

#: The columns the adjudicator fills in. Empty is not an answer.
TARGET_ANSWER_FIELDS: tuple[str, ...] = (
    "adjudicated_reference_id",
    "adjudicated_coverage_outcome",
    "adjudicator_rationale",
)

PAIR_ANSWER_FIELDS: tuple[str, ...] = (
    "D1_concept",
    "D2_subject",
    "D3_observation_mode",
    "D4_value_domain",
    "D4q_decisive_mismatch",
    "D5_temporal",
    "D6_applicability",
    "D7_usage_context",
    "adjudicator_rationale",
)

#: Substrings that must never appear in a packet column name. A cheap, blunt guard that has
#: caught more leaks in practice than careful intentions do.
_FORBIDDEN_COLUMN_MARKERS: tuple[str, ...] = (
    "pipeline",
    "predicted",
    "proposed",
    "score",
    "rank",
    "confidence",
    "relation",
    "candidate",
    "transformation",
    "classification",
    "explanation",
)


def opaque_case_id(*parts: str, salt: str) -> str:
    """A case identifier that carries no information about the case.

    Salted per packet, so two packets over the same occurrences do not share ids and a
    reviewer cannot carry an answer across from a revealed packet.
    """
    return f"BR-{hash_text(salt + '|' + '|'.join(parts))[:16]}"


class BlindCase(Contract):
    """One row of a blind packet.

    The real identifiers are `None` on a packet loaded from a shared manifest: they live in
    the withheld key file, which is what makes the manifest safe to circulate for audit while
    the key stays with whoever runs the reveal.
    """

    case_id: str = Field(min_length=1)
    fields: dict[str, str] = Field(default_factory=dict)
    #: Present when the packet was just built; stripped from the shared manifest.
    occurrence_id: str | None = None
    reference_id: str | None = None


class BlindPacket(Contract):
    """A blind packet: the rows a reviewer sees, plus the key that is withheld from them."""

    packet_version: str = BLIND_PACKET_VERSION
    kind: PacketKind
    packet_id: str = Field(min_length=1)
    created_at: datetime
    salt: str = Field(min_length=1)
    columns: tuple[str, ...] = ()
    answer_columns: tuple[str, ...] = ()
    cases: tuple[BlindCase, ...] = ()
    #: Immutable content checksum. Recomputed at reveal; a mismatch refuses the comparison.
    checksum: str = Field(min_length=1)

    def visible_rows(self) -> tuple[dict[str, str], ...]:
        """Exactly what is written to the reviewer's file. No identifiers, no conclusions."""
        return tuple(
            {
                **{column: case.fields.get(column, "") for column in self.columns},
                **dict.fromkeys(self.answer_columns, ""),
            }
            for case in self.cases
        )

    def key(self) -> dict[str, dict[str, str | None]]:
        """Opaque id back to the real case. Written separately, never given to the reviewer.

        Raises:
            ValueError: this packet came from a shared manifest and no longer carries the
                identifiers. Load the key file instead of reconstructing it.
        """
        if any(case.occurrence_id is None for case in self.cases):
            raise ValueError(
                "this packet carries no identifiers: it was loaded from a shared manifest. "
                "The key lives in the withheld KEY-do-not-share file."
            )
        return {
            case.case_id: {
                "occurrence_id": case.occurrence_id,
                "reference_id": case.reference_id,
            }
            for case in self.cases
        }


def _check_columns(columns: Sequence[str]) -> None:
    """Refuse a packet whose columns could carry the pipeline's answer."""
    offenders = [
        column
        for column in columns
        if any(marker in column.casefold() for marker in _FORBIDDEN_COLUMN_MARKERS)
    ]
    if offenders:
        raise ValueError(
            f"blind packet columns must not name pipeline output: {sorted(offenders)}. "
            "A blind adjudication that shows the proposal measures anchoring (DL-052)."
        )


def _packet(
    kind: PacketKind,
    rows: Sequence[Mapping[str, str]],
    keys: Sequence[tuple[str, str | None]],
    columns: tuple[str, ...],
    answer_columns: tuple[str, ...],
    *,
    salt: str,
) -> BlindPacket:
    _check_columns([*columns, *answer_columns])
    cases = tuple(
        BlindCase(
            case_id=opaque_case_id(occurrence_id, reference_id or "", salt=salt),
            fields={column: str(row.get(column, "") or "") for column in columns},
            occurrence_id=occurrence_id,
            reference_id=reference_id,
        )
        for row, (occurrence_id, reference_id) in zip(rows, keys, strict=True)
    )
    # The id is part of the row for the reviewer, and is derived rather than supplied.
    cases = tuple(
        case.model_copy(update={"fields": {**case.fields, "case_id": case.case_id}})
        for case in cases
    )
    checksum = hash_mapping(
        {
            "kind": kind.value,
            "version": BLIND_PACKET_VERSION,
            "columns": list(columns),
            "rows": [case.fields for case in cases],
        }
    )
    return BlindPacket(
        kind=kind,
        packet_id=f"PKT-{checksum[:16]}",
        created_at=datetime.now(UTC),
        salt=salt,
        columns=columns,
        answer_columns=answer_columns,
        cases=cases,
        checksum=checksum,
    )


def target_packet(rows: Sequence[Mapping[str, str]], *, salt: str) -> BlindPacket:
    """A packet for "which reference item, if any?".

    Each row must carry an ``occurrence_id``, which goes into the key rather than the packet.
    """
    keys = [(str(row["occurrence_id"]), None) for row in rows]
    return _packet(PacketKind.TARGET, rows, keys, TARGET_FIELDS, TARGET_ANSWER_FIELDS, salt=salt)


def pair_packet(rows: Sequence[Mapping[str, str]], *, salt: str) -> BlindPacket:
    """A packet for "for this pair, what are D1-D7?"."""
    keys = [(str(row["occurrence_id"]), str(row["reference_id"])) for row in rows]
    return _packet(PacketKind.PAIR, rows, keys, PAIR_FIELDS, PAIR_ANSWER_FIELDS, salt=salt)


def write_packet(packet: BlindPacket, directory: str | Path) -> dict[str, Path]:
    """Write the reviewer's file, the withheld key, and the packet manifest.

    Three files, deliberately separate. The reviewer is given the first and nothing else; a
    key sitting in the same workbook is not a withheld key.
    """
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    stem = f"{packet.kind.value}-{packet.packet_id}"

    review = root / f"blind-{stem}.csv"
    columns = [*packet.columns, *packet.answer_columns]
    with review.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(packet.visible_rows())

    key = root / f"KEY-do-not-share-{stem}.json"
    key.write_text(json.dumps(packet.key(), indent=2), encoding="utf-8")

    # The manifest carries the cases so a returned file can be checked against them, but not
    # the identifiers: those are the answer to a target adjudication and live in the key.
    manifest = root / f"manifest-{stem}.json"
    manifest.write_text(
        packet.model_dump_json(
            indent=2,
            exclude={"cases": {"__all__": {"occurrence_id", "reference_id"}}},
        ),
        encoding="utf-8",
    )
    return {"review": review, "key": key, "manifest": manifest}
