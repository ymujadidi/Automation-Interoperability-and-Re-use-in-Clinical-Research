"""Load instrument definitions from the authorised workbook. Do not invent D4q."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ch5_llm_semantics.errors import UnavailableAdapterError
from ovg_crf_mapper.config.settings import get_settings
from ovg_crf_mapper.contracts.enums import DimensionId
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.states import DimensionStatePolicy

__all__ = [
    "INSTRUMENT_ADAPTER_VERSION",
    "InstrumentSnapshot",
    "load_instrument",
]

INSTRUMENT_ADAPTER_VERSION = "ch5-instrument-adapter-1.0.0"

_CHAPTER_CROSSCHECK: dict[str, tuple[str, ...]] = {
    "D1": ("same", "source_narrower", "overlapping", "different", "unknown"),
    "D2": ("same", "different", "unknown"),
    "D3": ("compatible", "incompatible", "unknown"),
    "D4": ("equivalent", "source_more_granular", "source_restricted", "incompatible", "unknown"),
    "D4q": ("yes", "no", "not_applicable", "unknown"),
    "D5": ("same", "source_narrower", "different", "not_applicable", "unknown"),
    "D6": ("same", "source_narrower", "different", "unknown"),
}


class InstrumentSnapshot:
    def __init__(self, model: LoadedReferenceModel, d4q_trigger_state: str) -> None:
        self.model = model
        self.d4q_trigger_state = d4q_trigger_state
        self.adapter_version = INSTRUMENT_ADAPTER_VERSION
        self.conflicts: list[str] = []
        self.dimensions: dict[str, dict[str, Any]] = {}
        policy = DimensionStatePolicy()
        for dimension in model.dimensions:
            states = tuple(sorted(dimension.permitted_states))
            chapter = _CHAPTER_CROSSCHECK.get(dimension.dimension_id)
            if chapter is not None and set(chapter) != set(states):
                self.conflicts.append(
                    f"{dimension.dimension_id} workbook states {sorted(states)} differ from "
                    f"chapter cross-check {list(chapter)}"
                )
            self.dimensions[dimension.dimension_id] = {
                "dimension_id": dimension.dimension_id,
                "name": dimension.name,
                "reference_property": dimension.reference_property,
                "permitted_states": states,
                "verdicts_raw": dimension.verdicts_raw,
                "verdict_meaning": dimension.verdict_meaning,
                "role_in_correspondence": dimension.role_in_correspondence,
                "typical_evidence": dimension.typical_evidence,
            }
        for dim_id, expected in _CHAPTER_CROSSCHECK.items():
            if dim_id not in self.dimensions:
                self.conflicts.append(f"{dim_id} is absent from the loaded Dimensions sheet")
            mapped = policy.mapping.get(dim_id, {})
            if mapped and set(mapped.values()) != set(expected):
                self.conflicts.append(
                    f"{dim_id} DimensionStatePolicy values {sorted(set(mapped.values()))} "
                    f"differ from chapter cross-check {list(expected)}"
                )
        d4q = self.dimensions.get("D4q")
        if d4q is None or not d4q.get("name"):
            raise UnavailableAdapterError(
                "Dimensions.D4q",
                "real correspondence evaluation and prompt construction",
                "Supply the authorised workbook so the D4q question can be recovered. "
                "Do not invent the question.",
            )

    def prompt_instrument(self) -> dict[str, Any]:
        return {
            "adapter_version": self.adapter_version,
            "framework_version": self.model.binding.framework_version,
            "d4q_trigger_state": self.d4q_trigger_state,
            "d4q_question": self.d4q_question(),
            "dimensions": {
                key: {
                    "name": value["name"],
                    "question": value["name"],
                    "meaning": value["verdict_meaning"],
                    "states": value["permitted_states"],
                    "role": value["role_in_correspondence"],
                }
                for key, value in self.dimensions.items()
                if key != "D7"
            },
        }

    def d4q_question(self) -> str:
        d4q = self.dimensions["D4q"]
        meaning = (d4q.get("verdict_meaning") or "").strip()
        name = d4q["name"]
        if meaning and meaning not in {"…", "..."}:
            return f"{name}: {meaning}"
        return name

    def correspondence_rule_summaries(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            {
                "relation_or_outcome": rule.relation_or_outcome,
                "rule_type": rule.rule_type,
                "logic_expression": rule.logic_expression,
            }
            for rule in self.model.correspondence_rules
        )


def load_instrument(path: str | Path | None, *, d4q_trigger_state: str) -> InstrumentSnapshot:
    if path is None:
        raise UnavailableAdapterError(
            "reference workbook",
            "instrument load",
            "Set reference_model_path to the authorised OVG CRF Reference Model workbook.",
        )
    workbook = Path(path)
    if not workbook.is_file():
        raise UnavailableAdapterError(
            str(workbook),
            "instrument load",
            "Place the authorised workbook at the configured path and rerun audit locally.",
        )
    model = load_reference_model(workbook, settings=get_settings())
    if DimensionId.D4Q.value not in {d.dimension_id for d in model.dimensions}:
        raise UnavailableAdapterError(
            "D4q dimension",
            "correspondence evaluation",
            "The loaded workbook has no D4q row; recover the instrument before evaluating.",
        )
    return InstrumentSnapshot(model, d4q_trigger_state=d4q_trigger_state)
