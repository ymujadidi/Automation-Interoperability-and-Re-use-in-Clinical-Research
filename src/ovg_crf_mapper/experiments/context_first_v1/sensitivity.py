"""Context-bound sensitivity, and the blind adjudication packet.

Two things that must happen before any held-out claim: the descriptive-row bound is chosen on
development material (never on held-out performance), and a blind packet is generated where no
lineage-separated human labels exist.
"""

from __future__ import annotations

import csv
import hashlib
import json
import time
from collections.abc import Sequence
from pathlib import Path

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.eligibility.engine import EligibilityResult
from ovg_crf_mapper.experiments.context_first_v1.classification import (
    ClassificationPolicy,
    classify_contexts,
)
from ovg_crf_mapper.experiments.context_first_v1.context import (
    ContextBounds,
    OccurrenceContext,
    build_contexts,
)
from ovg_crf_mapper.experiments.context_first_v1.scopes import ArmId, arm_name
from ovg_crf_mapper.experiments.context_first_v1.serialisation import serialise_view
from ovg_crf_mapper.experiments.context_first_v1.targets import classification_targets
from ovg_crf_mapper.experiments.context_first_v1.terminology import ClassificationAxis
from ovg_crf_mapper.experiments.context_first_v1.views import (
    procedural_role_view,
    semantic_intent_view,
    standards_domain_view,
)
from ovg_crf_mapper.normalisation.service import NormalisationResult
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "SENSITIVITY_VERSION",
    "BlindPacket",
    "BoundMeasurement",
    "build_blind_packet",
    "sweep_descriptive_rows",
]

SENSITIVITY_VERSION = "context-first-v1-sensitivity-1.0.0"


class BoundMeasurement(Contract):
    """What one value of `preceding_descriptive_rows` costs and covers."""

    preceding_descriptive_rows: int = Field(ge=0)
    targets: int = Field(ge=0)

    contexts_truncated: int = Field(ge=0)
    proportion_truncated: float = Field(ge=0.0, le=1.0)
    truncation_events: int = Field(ge=0)

    mean_components_read: float = Field(ge=0.0)
    max_components_read: int = Field(ge=0)
    mean_serialised_chars: float = Field(ge=0.0)
    max_serialised_chars: int = Field(ge=0)

    build_seconds: float = Field(ge=0.0)
    coverage_by_axis: dict[str, int] = Field(default_factory=dict)
    sensitivity_version: str = SENSITIVITY_VERSION


def sweep_descriptive_rows(
    imported: CanonicalImportResult,
    normalised: NormalisationResult,
    eligibility: EligibilityResult,
    *,
    model: LoadedReferenceModel,
    values: Sequence[int] = (1, 3, 5),
    policy: ClassificationPolicy | None = None,
) -> tuple[BoundMeasurement, ...]:
    """Measure each candidate bound on development material.

    Every other bound is held fixed, so a difference between rows is attributable to the one
    parameter under test. The bound is chosen from these figures; **never** from held-out
    performance, which would use the test set to tune.
    """
    measurements: list[BoundMeasurement] = []
    for value in values:
        bounds = ContextBounds(
            preceding_descriptive_rows=value,
            neighbour_questions=1,
            parent_fields=4,
            descriptive_text_chars=400,
        )
        started = time.perf_counter()
        contexts = build_contexts(imported, normalised, eligibility, bounds=bounds)
        elapsed = time.perf_counter() - started

        targets = classification_targets(contexts)
        classifications = classify_contexts(targets, model=model, policy=policy)
        sizes = [_serialised_size(context, policy) for context in targets]
        read = [len(context.provenance.read_component_ids) for context in targets]
        truncated = [context for context in targets if context.provenance.truncated]

        measurements.append(
            BoundMeasurement(
                preceding_descriptive_rows=value,
                targets=len(targets),
                contexts_truncated=len(truncated),
                proportion_truncated=(round(len(truncated) / len(targets), 4) if targets else 0.0),
                truncation_events=sum(len(c.provenance.truncated) for c in targets),
                mean_components_read=round(sum(read) / len(read), 3) if read else 0.0,
                max_components_read=max(read, default=0),
                mean_serialised_chars=round(sum(sizes) / len(sizes), 1) if sizes else 0.0,
                max_serialised_chars=max(sizes, default=0),
                build_seconds=round(elapsed, 3),
                coverage_by_axis={
                    axis.value: sum(
                        1
                        for result in classifications
                        if getattr(result, axis.value).label is not None
                    )
                    for axis in ClassificationAxis
                },
            )
        )
    return tuple(measurements)


def _serialised_size(context: OccurrenceContext, policy: ClassificationPolicy | None) -> int:
    """Total serialised characters across the three axis views, as a model would see them."""
    active = policy or ClassificationPolicy()
    return sum(
        len(serialise_view(builder(context, active.context_scope, active.structure_scope)))
        for builder in (procedural_role_view, standards_domain_view, semantic_intent_view)
    )


# ======================================================================================
# Blind adjudication packet
# ======================================================================================


class BlindPacket(Contract):
    """A packet an adjudicator can label without seeing any system's answer."""

    packet_id: str = Field(min_length=1)
    arm: str
    corpus: str
    cases: int = Field(ge=0)
    strata: dict[str, int] = Field(default_factory=dict)
    csv_path: str
    checksum: str
    sensitivity_version: str = SENSITIVITY_VERSION


_COLUMNS = (
    "case_id",
    "context_scope",
    "structure_scope",
    "role_evidence",
    "domain_evidence",
    "intent_evidence",
    "adjudicated_role",
    "adjudicated_domain",
    "adjudicated_intent",
    "adjudicator",
    "adjudicated_at",
    "confidence",
    "notes",
)


def build_blind_packet(
    targets: Sequence[OccurrenceContext],
    *,
    arm: ArmId,
    corpus: str,
    output: Path,
    salt: str,
) -> BlindPacket:
    """Write a blind packet: the occurrence, its permitted context, and empty label columns.

    **No production prediction and no experimental prediction appears**, which is the whole
    point — an adjudicator who can see either is no longer independent of it. Case identifiers
    are opaque, derived from a salted digest of the occurrence id, so a labeller cannot look
    the case up in a run artefact.
    """
    context_scope, structure_scope = arm
    strata: dict[str, int] = {}
    rows: list[dict[str, str]] = []

    for context in targets:
        stratum = context.form_name
        strata[stratum] = strata.get(stratum, 0) + 1
        case_id = hashlib.sha256(f"{salt}|{context.occurrence_id}".encode()).hexdigest()[:16]
        rows.append(
            {
                "case_id": f"CASE-{case_id}",
                "context_scope": context_scope.value,
                "structure_scope": structure_scope.value,
                "role_evidence": serialise_view(
                    procedural_role_view(context, context_scope, structure_scope)
                ),
                "domain_evidence": serialise_view(
                    standards_domain_view(context, context_scope, structure_scope)
                ),
                "intent_evidence": serialise_view(
                    semantic_intent_view(context, context_scope, structure_scope)
                ),
                "adjudicated_role": "",
                "adjudicated_domain": "",
                "adjudicated_intent": "",
                "adjudicator": "",
                "adjudicated_at": "",
                "confidence": "",
                "notes": "",
            }
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    checksum = hashlib.sha256(output.read_bytes()).hexdigest()
    return BlindPacket(
        packet_id=f"PKT-{checksum[:16]}",
        arm=arm_name(arm),
        corpus=corpus,
        cases=len(rows),
        strata=dict(sorted(strata.items())),
        csv_path=str(output).replace("\\", "/"),
        checksum=checksum,
    )


def write_packet_manifest(packet: BlindPacket, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(packet.model_dump_json(indent=2), encoding="utf-8")


def load_packet_manifest(path: Path) -> BlindPacket:
    return BlindPacket(**json.loads(path.read_text(encoding="utf-8")))
