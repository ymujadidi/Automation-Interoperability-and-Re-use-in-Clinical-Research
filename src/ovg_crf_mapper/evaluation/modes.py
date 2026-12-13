"""RQ1: the same pairs under three controlled input representations.

The question is what structured CRF metadata buys over question wording alone. Answering it
requires running the *same* pipeline over the *same* pairs while varying only what the pipeline
is allowed to see, so the modes are implemented as restrictions on the canonical occurrence
rather than as three separate pipelines.

- ``wording_only`` — the question text, plus an identifier stripped of semantic hints. The
  identifier is replaced with an opaque token because ``sc_temp_degc`` is structured metadata
  wearing a variable name, and leaving it in would leak the very thing being ablated.
- ``wording_plus_context`` — adds form, section, and group.
- ``full_structured_representation`` — adds datatype, response domain, units, constraints,
  applicability, observation mode, and platform-profile evidence.

Evaluation is **paired**: each case is compared across modes, so a difference is attributable
to the representation rather than to which cases happened to land in which run.

Without gold targets, the comparison across modes is *sensitivity*, not performance. Knowing
that the full representation ranks a different item first than wording alone says the extra
metadata changed the answer; it does not say it improved it. Every function here labels its
output accordingly.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.evaluation.metrics import MetricResult, not_evaluable, recall_at_k
from ovg_crf_mapper.provenance.hashing import hash_text
from ovg_crf_mapper.retrieval.service import RetrievalRun

__all__ = [
    "EvaluationMode",
    "ModeComparison",
    "apply_mode",
    "compare_modes",
    "opaque_identifier",
    "restrict_import",
]


class EvaluationMode(StrEnum):
    """The three RQ1 input conditions. Pipeline-owned."""

    WORDING_ONLY = "wording_only"
    WORDING_PLUS_CONTEXT = "wording_plus_context"
    FULL_STRUCTURED_REPRESENTATION = "full_structured_representation"


#: Fields carrying structured metadata beyond wording and context. Cleared in the two
#: restricted modes. Listed explicitly so an ablation cannot silently stop ablating when a
#: new field is added to the occurrence contract — a test asserts this list stays complete.
STRUCTURED_FIELDS: tuple[str, ...] = (
    "source_datatype",
    "source_response_type",
    "source_native_field_type",
    "source_response_domain",
    "source_unit_original",
    "source_unit_normalised",
    "source_validation",
    "source_applicability_raw",
    "source_derivation_raw",
    "source_requiredness",
    "source_repeat_context",
    "source_display_status",
    "platform_profile",
    "raw_platform_metadata",
    "source_platform_codes",
)

#: Fields carrying form and section context. Cleared in wording_only only.
CONTEXT_FIELDS: tuple[str, ...] = (
    "source_section",
    "source_group",
    "source_group_layout",
    "source_description",
    "source_instruction",
)

#: A placeholder for the form name, which the contract requires but which is itself context.
_ANONYMOUS_FORM = "form"


def opaque_identifier(component_id: str) -> str:
    """A stable identifier with the semantics hashed out of it.

    ``sc_temp_degc`` tells a retriever the datatype and the unit. Replacing it with a hash
    keeps the identifier's *function* — distinguishing one component from another — while
    removing the metadata smuggled into its name.
    """
    return f"ID-{hash_text(component_id)[:12]}"


def apply_mode(occurrence: SourceOccurrence, mode: EvaluationMode) -> SourceOccurrence:
    """Return the occurrence as it appears under one evaluation mode.

    Restriction is by clearing fields on a copy, never by rebuilding the occurrence, so the
    identifiers and provenance stay intact and the pairing across modes holds.
    """
    if mode is EvaluationMode.FULL_STRUCTURED_REPRESENTATION:
        return occurrence

    empty = _empty_values(occurrence, STRUCTURED_FIELDS)
    if mode is EvaluationMode.WORDING_ONLY:
        empty.update(_empty_values(occurrence, CONTEXT_FIELDS))
        empty["source_component_id"] = opaque_identifier(occurrence.source_component_id)
        empty["source_form"] = _ANONYMOUS_FORM
        empty["native_identifier"] = None

    return occurrence.model_copy(update=empty)


def _empty_values(occurrence: SourceOccurrence, fields: tuple[str, ...]) -> dict[str, object]:
    """The empty value appropriate to each field's current type.

    A tuple field becomes an empty tuple and a mapping an empty dict; setting either to None
    would fail the contract, and the point is to remove the evidence, not the field.
    """
    empty: dict[str, object] = {}
    for field in fields:
        current = getattr(occurrence, field, None)
        if isinstance(current, tuple):
            empty[field] = ()
        elif isinstance(current, dict):
            empty[field] = {}
        else:
            empty[field] = None
    return empty


def restrict_import(imported: CanonicalImportResult, mode: EvaluationMode) -> CanonicalImportResult:
    """The whole import as it appears under one mode."""
    return imported.model_copy(
        update={
            "occurrences": tuple(apply_mode(o, mode) for o in imported.occurrences),
        }
    )


class ModeComparison(Contract):
    """How two modes differed on the same cases."""

    mode_a: EvaluationMode
    mode_b: EvaluationMode
    paired_cases: int = Field(ge=0)
    same_top_candidate: int = Field(ge=0)
    different_top_candidate: int = Field(ge=0)
    only_a_retrieved_anything: int = Field(ge=0)
    only_b_retrieved_anything: int = Field(ge=0)
    neither_retrieved_anything: int = Field(
        default=0,
        ge=0,
        description=(
            "Cases where both modes returned nothing. Counted explicitly: without it the "
            "buckets do not sum to paired_cases and an empty comparison reads as agreement."
        ),
    )
    #: Filled only where gold targets exist. Without them these stay None, because
    #: "which mode was right" is not answerable from a difference.
    a_hit_b_missed: int | None = None
    b_hit_a_missed: int | None = None

    @property
    def agreement(self) -> float | None:
        """Agreement over cases where *both* modes retrieved something.

        Dividing by every paired case would let two modes that both retrieved nothing look
        like disagreement, and one mode retrieving nothing look like the other being wrong.
        """
        compared = self.same_top_candidate + self.different_top_candidate
        if compared == 0:
            return None
        return self.same_top_candidate / compared

    def summary(self) -> str:
        if self.paired_cases == 0:
            return f"{self.mode_a.value} vs {self.mode_b.value}: no paired case"
        note = (
            "sensitivity only; no gold targets, so a difference is not an improvement"
            if self.a_hit_b_missed is None
            else f"a-only hits {self.a_hit_b_missed}, b-only hits {self.b_hit_a_missed}"
        )
        compared = self.same_top_candidate + self.different_top_candidate
        return (
            f"{self.mode_a.value} vs {self.mode_b.value}: "
            f"{self.same_top_candidate}/{compared} same top candidate where both retrieved; "
            f"{self.only_a_retrieved_anything} a-only, {self.only_b_retrieved_anything} b-only, "
            f"{self.neither_retrieved_anything} neither — {note}"
        )


def compare_modes(
    runs: dict[EvaluationMode, RetrievalRun],
    mode_a: EvaluationMode,
    mode_b: EvaluationMode,
    gold_targets: dict[str, str] | None = None,
) -> ModeComparison:
    """Compare two modes case by case."""
    a_top = _top_candidates(runs[mode_a])
    b_top = _top_candidates(runs[mode_b])
    shared = sorted(set(a_top) & set(b_top))

    same = sum(1 for case in shared if a_top[case] == b_top[case] and a_top[case] is not None)
    different = sum(
        1
        for case in shared
        if a_top[case] != b_top[case] and a_top[case] is not None and b_top[case] is not None
    )
    only_a = sum(1 for case in shared if a_top[case] is not None and b_top[case] is None)
    only_b = sum(1 for case in shared if b_top[case] is not None and a_top[case] is None)
    neither = sum(1 for case in shared if a_top[case] is None and b_top[case] is None)

    a_hit = b_hit = None
    if gold_targets:
        a_hit = sum(
            1
            for case in shared
            if gold_targets.get(case)
            and a_top[case] == gold_targets[case]
            and b_top[case] != gold_targets[case]
        )
        b_hit = sum(
            1
            for case in shared
            if gold_targets.get(case)
            and b_top[case] == gold_targets[case]
            and a_top[case] != gold_targets[case]
        )

    return ModeComparison(
        mode_a=mode_a,
        mode_b=mode_b,
        paired_cases=len(shared),
        same_top_candidate=same,
        different_top_candidate=different,
        only_a_retrieved_anything=only_a,
        only_b_retrieved_anything=only_b,
        neither_retrieved_anything=neither,
        a_hit_b_missed=a_hit,
        b_hit_a_missed=b_hit,
    )


def _top_candidates(run: RetrievalRun) -> dict[str, str | None]:
    return {
        result.occurrence_id: (
            min(result.candidates, key=lambda c: c.rank).standard_id if result.candidates else None
        )
        for result in run.results
    }


def mode_recall(
    runs: dict[EvaluationMode, RetrievalRun],
    gold_targets: dict[str, str],
    *,
    k: int = 5,
) -> tuple[MetricResult, ...]:
    """Recall@k per mode, over the cases that have a gold target.

    Not evaluable without gold, and it says so rather than falling back to the sensitivity
    figures: the two answer different questions and must not be read as one.
    """
    if not gold_targets:
        return (
            not_evaluable(
                f"rq1/recall_at_{k}",
                "no adjudicated reference targets are available; the mode comparison can "
                "report sensitivity but not performance",
            ),
        )
    return tuple(
        recall_at_k(
            [
                (
                    result.occurrence_id,
                    tuple(c.standard_id for c in sorted(result.candidates, key=lambda c: c.rank)),
                )
                for result in run.results
            ],
            gold_targets,
            k,
            name=f"rq1/{mode.value}/recall_at_{k}",
        )
        for mode, run in sorted(runs.items(), key=lambda item: item[0].value)
    )
