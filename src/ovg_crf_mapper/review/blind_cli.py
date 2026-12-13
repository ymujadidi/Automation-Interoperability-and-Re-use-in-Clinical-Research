"""The four blind-review commands.

`export-blind-target-review`, `export-blind-pair-review`, `import-blind-review` and
`compare-review`. The pipeline runs to *select* which cases are worth adjudicating, and then
its conclusions are withheld from the packet — selection is not an answer, but it is the one
place pipeline influence enters, and the manifest records it.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import TextIO

from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import ActorKind
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.models import StandardItem
from ovg_crf_mapper.review.blind import BlindPacket, pair_packet, target_packet, write_packet
from ovg_crf_mapper.review.blind_import import (
    commit_adjudication,
    compare_with_pipeline,
    read_adjudication_file,
    write_adjudication,
)

__all__ = [
    "build_pair_rows",
    "build_target_rows",
    "pipeline_pair_answers",
    "run_compare_review",
    "run_export_blind_pair",
    "run_export_blind_target",
    "run_import_blind_review",
]


def _plain(text: str | None) -> str:
    """Strip markup and collapse whitespace. A reviewer reads prose, not HTML."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


def _options(occurrence: SourceOccurrence) -> str:
    domain = occurrence.source_response_domain
    if domain is None or not domain.options:
        return ""
    return "; ".join(
        f"{option.code}={option.label}" if option.code else (option.label or "")
        for option in domain.options[:40]
    )


def _constraints(normalised: NormalisedOccurrence | None) -> str:
    if normalised is None:
        return ""
    parts: list[str] = []
    constraints = normalised.constraints
    for name in ("minimum", "maximum", "pattern", "max_length"):
        value = getattr(constraints, name, None)
        if value not in (None, ""):
            parts.append(f"{name}={value}")
    return "; ".join(parts)


def build_target_rows(
    run: PipelineRun, *, occurrence_ids: list[str] | None = None
) -> list[dict[str, str]]:
    """Rows for "which reference item, if any?".

    Carries the source and nothing the pipeline concluded — no candidates, no scores, no
    classification. The reviewer searches the catalogue themselves.
    """
    normalised = {o.occurrence_id: o for o in run._normalised().occurrences}
    wanted = set(occurrence_ids) if occurrence_ids else None
    rows: list[dict[str, str]] = []
    for occurrence in run.imported.occurrences:
        if wanted is not None and occurrence.occurrence_id not in wanted:
            continue
        rows.append(
            {
                "occurrence_id": occurrence.occurrence_id,
                "source_form": occurrence.source_form,
                "source_section": occurrence.source_section or "",
                "source_field": occurrence.source_component_id,
                "source_text": _plain(
                    occurrence.source_text_original or occurrence.source_text_normalised
                ),
                "source_instruction": _plain(occurrence.source_instruction),
                "source_datatype": occurrence.source_datatype or "",
                "source_response_options": _options(occurrence),
                "source_units": occurrence.source_unit_original or "",
                "source_constraints": _constraints(normalised.get(occurrence.occurrence_id)),
                "source_applicability": occurrence.source_applicability_raw or "",
                "source_derivation": occurrence.source_derivation_raw or "",
            }
        )
    return rows


def build_pair_rows(
    run: PipelineRun,
    model: LoadedReferenceModel,
    pairs: list[tuple[str, str]],
) -> list[dict[str, str]]:
    """Rows for "for this pair, what are D1-D7?".

    The reference item is supplied in full, because the question is about this pair. What the
    pipeline made of it is not.
    """
    occurrences = {o.occurrence_id: o for o in run.imported.occurrences}
    normalised = {o.occurrence_id: o for o in run._normalised().occurrences}
    rows: list[dict[str, str]] = []
    for occurrence_id, reference_id in pairs:
        occurrence = occurrences.get(occurrence_id)
        item: StandardItem | None = model.item(reference_id)
        if occurrence is None or item is None:
            continue
        rows.append(
            {
                "occurrence_id": occurrence_id,
                "reference_id": reference_id,
                "source_form": occurrence.source_form,
                "source_section": occurrence.source_section or "",
                "source_field": occurrence.source_component_id,
                "source_text": _plain(
                    occurrence.source_text_original or occurrence.source_text_normalised
                ),
                "source_datatype": occurrence.source_datatype or "",
                "source_response_options": _options(occurrence),
                "source_units": occurrence.source_unit_original or "",
                "source_constraints": _constraints(normalised.get(occurrence_id)),
                "source_applicability": occurrence.source_applicability_raw or "",
                "source_derivation": occurrence.source_derivation_raw or "",
                "reference_label": item.preferred_label or "",
                "reference_definition": item.definition or "",
                "reference_datatype": item.datatype or "",
                "reference_value_set": item.value_set or "",
                "reference_units": item.unit or "",
                "reference_subject": item.subject or "",
                "reference_observation_mode": item.observation_mode or "",
                "reference_temporal_frame": item.temporal_frame or "",
                "reference_applicability": item.applicability or "",
            }
        )
    return rows


def pipeline_pair_answers(
    run: PipelineRun,
    packet: BlindPacket,
    key: dict[str, dict[str, str]] | None = None,
) -> dict[str, dict[str, str]]:
    """The pipeline's dimension states, keyed by opaque case id.

    Only ever called by the reveal step. Built from the packet key, so a case the packet does
    not contain cannot be answered.
    """
    states: dict[tuple[str, str], dict[str, str]] = {}
    for assessment in run._assessed().assessments:
        pair = (assessment.occurrence_id, assessment.target_standard_id)
        states[pair] = {
            f"{entry.dimension.value}_{_ANSWER_SUFFIX[entry.dimension.value]}": entry.state
            for entry in assessment.dimensions.assessments
            if entry.dimension.value in _ANSWER_SUFFIX
        }

    answers: dict[str, dict[str, str]] = {}
    identities = key if key is not None else packet.key()
    for case_id, identity in identities.items():
        occurrence_id = identity.get("occurrence_id")
        reference_id = identity.get("reference_id")
        if occurrence_id and reference_id:
            answers[case_id] = states.get((occurrence_id, reference_id), {})
    return answers


#: Maps a dimension id to the packet's answer-column suffix, so the reveal lines up with the
#: columns the reviewer filled in.
_ANSWER_SUFFIX = {
    "D1": "concept",
    "D2": "subject",
    "D3": "observation_mode",
    "D4": "value_domain",
    "D4q": "decisive_mismatch",
    "D5": "temporal",
    "D6": "applicability",
    "D7": "usage_context",
}


def run_export_blind_target(run: PipelineRun, args: argparse.Namespace, out: TextIO) -> int:
    """Write a blind target-adjudication packet."""
    rows = build_target_rows(run, occurrence_ids=_selected(args))
    packet = target_packet(rows, salt=args.salt or run.run_id)
    written = write_packet(packet, args.output or "blind-review")
    _report(packet, written, out)
    return 0


def run_export_blind_pair(
    run: PipelineRun, model: LoadedReferenceModel, args: argparse.Namespace, out: TextIO
) -> int:
    """Write a blind pair-adjudication packet for the pipeline's adjudicated pairs.

    Selection uses the pipeline's retrieval — that is what makes the packet worth
    adjudicating — and the manifest says so. Selection is not an answer, and no ranking,
    score or conclusion reaches the reviewer.
    """
    pairs = [
        (assessment.occurrence_id, assessment.target_standard_id)
        for assessment in run._assessed().assessments
    ]
    rows = build_pair_rows(run, model, pairs)
    packet = pair_packet(rows, salt=args.salt or run.run_id)
    written = write_packet(packet, args.output or "blind-review")
    _report(packet, written, out)
    print(
        "  selection note: pairs were chosen by pipeline retrieval; the packet withholds "
        "every ranking, score and conclusion",
        file=out,
    )
    return 0


def _selected(args: argparse.Namespace) -> list[str] | None:
    path = getattr(args, "cases", None)
    if not path:
        return None
    return [
        line.strip() for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _report(packet: BlindPacket, written: dict[str, Path], out: TextIO) -> None:
    print(f"packet {packet.packet_id} ({packet.kind.value}), {len(packet.cases)} case(s)", file=out)
    print(f"  checksum : {packet.checksum}", file=out)
    print(f"  review   : {written['review']}", file=out)
    print(f"  key      : {written['key']}  <- withhold from the adjudicator", file=out)
    print(f"  manifest : {written['manifest']}", file=out)


def run_import_blind_review(args: argparse.Namespace, out: TextIO) -> int:
    """Commit a returned adjudication. Nothing is revealed here."""
    packet = BlindPacket.model_validate_json(Path(args.packet).read_text(encoding="utf-8"))
    records = read_adjudication_file(args.file, packet)
    adjudication = commit_adjudication(
        packet,
        records,
        adjudicator=Actor(kind=ActorKind.HUMAN, identifier=args.reviewer),
        pass_number=args.pass_number,
    )
    path = write_adjudication(adjudication, args.output or "blind-review")
    answered = len(adjudication.answered())
    print(
        f"committed pass {adjudication.pass_number}: {answered}/{len(records)} case(s) "
        f"answered -> {path}",
        file=out,
    )
    print("  the pipeline's answers were not read and are not shown by this command", file=out)
    return 0


def run_compare_review(run: PipelineRun, args: argparse.Namespace, out: TextIO) -> int:
    """Reveal: set a committed blind adjudication beside the pipeline."""
    from ovg_crf_mapper.review.blind_import import CommittedAdjudication

    packet = BlindPacket.model_validate_json(Path(args.packet).read_text(encoding="utf-8"))
    adjudication = CommittedAdjudication.model_validate_json(
        Path(args.adjudication).read_text(encoding="utf-8")
    )
    key = load_key(args.key)
    comparison = compare_with_pipeline(
        adjudication,
        packet,
        pipeline_pair_answers(run, packet, key),
        key=key,
    )
    print(f"packet {comparison.packet_id} ({comparison.kind.value})", file=out)
    print(f"  {comparison.summary()}", file=out)
    for row in comparison.disagreements()[:50]:
        print(
            f"    {row.case_id} {row.field:<22} adjudicated={row.adjudicated!r:<18} "
            f"pipeline={row.pipeline!r}",
            file=out,
        )
    if getattr(args, "output", None):
        Path(args.output).write_text(comparison.model_dump_json(indent=2), encoding="utf-8")
        print(f"  written to {args.output}", file=out)
    return 0


def load_key(path: str | Path) -> dict[str, dict[str, str]]:
    """Read a withheld key back. Needed only at reveal."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        str(case_id): {str(k): str(v) for k, v in (identity or {}).items() if v is not None}
        for case_id, identity in raw.items()
    }
