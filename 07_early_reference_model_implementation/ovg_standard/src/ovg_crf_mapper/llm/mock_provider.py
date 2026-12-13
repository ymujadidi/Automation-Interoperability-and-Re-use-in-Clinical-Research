from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from ovg_crf_mapper.guards import run_disambiguation_guards
from ovg_crf_mapper.models import SourceField

EXAMPLES_FILENAME = "ovg_suggester_examples.json"


def _payload_source_field(user_payload: dict[str, Any]) -> dict[str, Any]:
    return user_payload.get("source_field") or {}


class MockLLMProvider:
    """Offline provider returning schema-valid canned suggestions."""

    name = "mock"
    model_id = "mock-v1"

    def __init__(self, examples_path: str | Path | None = None) -> None:
        path = Path(examples_path) if examples_path else None
        if path is None:
            path = Path(__file__).resolve().parents[3] / "standard" / EXAMPLES_FILENAME
        with path.open(encoding="utf-8") as fh:
            self._examples: dict[str, dict[str, Any]] = json.load(fh)

    def suggest(
        self,
        system_prompt: str,
        user_payload: dict[str, Any],
        json_schema: dict[str, Any],
    ) -> dict[str, Any]:
        del system_prompt, json_schema  # mock ignores prompt binding
        if user_payload.get("validation_errors"):
            return self._canned_for(user_payload, force_valid=True)

        return self._canned_for(user_payload, force_valid=False)

    def _canned_for(
        self, user_payload: dict[str, Any], *, force_valid: bool
    ) -> dict[str, Any]:
        sf = _payload_source_field(user_payload)
        label = (sf.get("label") or "").lower()
        variable = sf.get("variable") or ""

        if force_valid or "pyrexia" in label or variable == "c5_am_pyrexia":
            key = "pyrexia_conformsTo"
        elif force_valid or "excursion" in label or variable == "vaccprep_excursion":
            key = "coldchain_doesNotMatch"
        else:
            return self._generic_fallback(sf, user_payload)

        out = copy.deepcopy(self._examples[key])
        out["source_field"] = {
            "label": sf.get("label", ""),
            "variable": sf.get("variable", ""),
            "form": sf.get("form", ""),
            "section": sf.get("section"),
            "choices": sf.get("choices"),
            "branching_logic": sf.get("branching_logic"),
            "validation": sf.get("validation"),
        }
        candidates = user_payload.get("candidate_items") or []
        if candidates:
            out["candidate_standard_items"] = [
                {"standard_id": c["standard_id"], "rank": idx + 1}
                for idx, c in enumerate(candidates)
                if c.get("standard_id")
            ]
        out["link_status"] = "suggested"
        return out

    def _generic_fallback(
        self, sf: dict[str, Any], user_payload: dict[str, Any]
    ) -> dict[str, Any]:
        field = SourceField(
            variable=sf.get("variable") or "unknown",
            form=sf.get("form") or "",
            field_type="text",
            label=sf.get("label") or "",
            choices=sf.get("choices"),
            branching_logic=sf.get("branching_logic"),
            validation=sf.get("validation"),
            section=sf.get("section"),
        )
        candidates = user_payload.get("candidate_items") or []
        candidate_items = [
            {"standard_id": c["standard_id"], "rank": idx + 1}
            for idx, c in enumerate(candidates)
            if c.get("standard_id")
        ]
        return {
            "source_field": sf,
            "candidate_standard_items": candidate_items,
            "suggested_link_type": "doesNotMatch",
            "link_status": "suggested",
            "classification": {
                "role": "study_administration",
                "domain": "DM",
                "domain_secondary": None,
                "intent": "administrative",
            },
            "rationale": "Mock provider has no canned mapping for this field.",
            "value_set_mapping": {
                "value_set_id": None,
                "not_derivable": True,
            },
            "conversion": {
                "transform_rule_id": None,
                "formula": None,
                "conditions": None,
                "no_safe_conversion": True,
            },
            "missing_information": [],
            "confidence": "low",
            "recommended_action": "review",
            "disambiguation_checks": run_disambiguation_guards(field),
        }
