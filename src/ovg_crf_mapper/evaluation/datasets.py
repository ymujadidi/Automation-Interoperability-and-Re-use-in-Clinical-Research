"""Gold data: what it must contain, how it is loaded, and what to do when it is absent.

**No gold dataset exists in this repository.** Everything here is the machinery for one, and
:func:`load_gold_dataset` reports its absence as a first-class state rather than returning an
empty set that downstream code would happily score as 0.0.

A gold label is not a pipeline output that a person clicked through. It carries who
adjudicated it, when, against which reference model, and how confident they were; and a label
derived from automated output is marked `weak` and is refused from a final evaluation set.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import datetime
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract

__all__ = [
    "DatasetAvailability",
    "GoldDataset",
    "GoldLabel",
    "LabelApproval",
    "LabelProvenance",
    "LabelStrength",
    "LabelledAxis",
    "Split",
    "load_gold_dataset",
    "no_gold_dataset",
]


class LabelStrength(StrEnum):
    """How the label was arrived at. Pipeline-owned."""

    #: Adjudicated by a person against the source and the reference model.
    ADJUDICATED = "adjudicated"
    #: Two or more adjudicators agreed independently.
    DOUBLE_ADJUDICATED = "double_adjudicated"
    #: Derived from automated output, or from a heuristic. Never valid in a final set.
    WEAK = "weak"


class LabelApproval(StrEnum):
    """Whether a curator has signed the label off. Pipeline-owned.

    Separate from :class:`LabelStrength`, which says how the label was arrived at. A
    considered single-adjudicator judgement is `adjudicated` and `provisional` at the same
    time; collapsing the two would either overstate its authority or understate its quality.
    """

    #: Adjudicated, not yet signed off. Results carry a "provisional" title.
    PROVISIONAL = "provisional"
    #: Signed off by a curator. Only then may results drop the qualifier.
    APPROVED_BY_CURATOR = "approved_by_curator"


class Split(StrEnum):
    """Which evaluation a case belongs to. Pipeline-owned."""

    DEVELOPMENT = "development"
    CALIBRATION = "calibration"
    FINAL = "final"


class LabelledAxis(StrEnum):
    """What a gold label is a label *of*."""

    COMPONENT_KIND = "component_kind"
    ELIGIBILITY = "eligibility"
    ROLE = "role"
    DOMAIN = "domain"
    INTENT = "intent"
    REFERENCE_TARGET = "reference_target"
    COVERAGE = "coverage"
    DIMENSION = "dimension"
    RELATION = "relation"
    TRANSFORMATION_RULE = "transformation_rule"
    TRANSFORMATION_OUTCOME = "transformation_outcome"


class LabelProvenance(Contract):
    """Who decided this label, and on what basis."""

    adjudicator: str = Field(min_length=1)
    adjudicated_at: datetime | None = None
    reference_model_checksum: str | None = Field(
        default=None,
        description="The model the adjudicator worked against. A label outlives its basis.",
    )
    independent_of_pipeline_output: bool = Field(
        default=False,
        description=(
            "True only where the adjudicator did not see the pipeline's proposal. Required "
            "for an independent dimension gold reference."
        ),
    )
    notes: str | None = None


class GoldLabel(Contract):
    """One adjudicated answer for one case."""

    #: For a component-level axis this is the occurrence id. For a pair-level axis
    #: (dimension, relation, transformation) it is the **pair key**,
    #: ``{occurrence_id}|{standard_id}`` — already complete, never to be joined with
    #: ``target_standard_id`` again.
    case_id: str = Field(min_length=1)
    axis: LabelledAxis
    #: The correct value, or None where the correct answer is genuinely "no value" — for a
    #: component with no defensible reference target, for instance. Distinguished from a
    #: missing label, which is simply absent from the dataset.
    value: str | None = None
    #: The pair this label is about, where the axis concerns a pair rather than a component.
    target_standard_id: str | None = None
    dimension_id: str | None = Field(default=None, description="Required when axis is 'dimension'.")
    strength: LabelStrength
    approval: LabelApproval = LabelApproval.PROVISIONAL
    split: Split
    #: Study and form lineage. Partitioning is by lineage, never by case.
    study_id: str | None = None
    form_lineage: str | None = Field(
        default=None,
        description="Forms that are versions of one another share a lineage identifier.",
    )
    provenance: LabelProvenance

    @model_validator(mode="after")
    def _a_dimension_label_names_its_dimension(self) -> GoldLabel:
        if self.axis is LabelledAxis.DIMENSION and not self.dimension_id:
            raise ValueError("a dimension label must say which dimension it labels.")
        return self

    @model_validator(mode="after")
    def _weak_labels_stay_out_of_the_final_set(self) -> GoldLabel:
        """Dataset discipline rule 5, enforced at the contract rather than at review time."""
        if self.strength is LabelStrength.WEAK and self.split is Split.FINAL:
            raise ValueError(
                f"case {self.case_id!r} carries a weak label in the final evaluation split. "
                "Weak labels are derived from automated output or heuristics; scoring the "
                "pipeline against them measures self-consistency, not correctness."
            )
        return self


class DatasetAvailability(StrEnum):
    """Whether there is anything to evaluate against."""

    AVAILABLE = "available"
    ABSENT = "absent"


class GoldDataset(Contract):
    """A set of gold labels, or an explicit statement that there are none."""

    availability: DatasetAvailability = DatasetAvailability.ABSENT
    absence_reason: str | None = Field(
        default=None, description="Required whenever availability is 'absent'."
    )
    source_path: str | None = None
    labels: tuple[GoldLabel, ...] = ()
    frozen_reference_model_checksum: str | None = Field(
        default=None,
        description=(
            "The model frozen for final evaluation. Dataset discipline rule 3: it is fixed "
            "before final evaluation and not revised in response to its failures."
        ),
    )

    @model_validator(mode="after")
    def _absence_is_explained_and_empty(self) -> GoldDataset:
        if self.availability is DatasetAvailability.ABSENT:
            if not self.absence_reason:
                raise ValueError("an absent dataset must say why it is absent.")
            if self.labels:
                raise ValueError("a dataset marked absent must not carry labels.")
        elif not self.labels:
            raise ValueError(
                "a dataset marked available must carry labels; an empty available dataset "
                "would be scored as though it had been evaluated."
            )
        return self

    @property
    def provisional(self) -> bool:
        """Whether any label is still awaiting curator sign-off.

        True for the supplied v0.1 reference tables. Every report built from a provisional
        dataset says so in its title; a number from unapproved labels that reads as a final
        result is worse than no number.
        """
        return any(label.approval is not LabelApproval.APPROVED_BY_CURATOR for label in self.labels)

    @property
    def approval_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for label in self.labels:
            counts[label.approval.value] = counts.get(label.approval.value, 0) + 1
        return dict(sorted(counts.items()))

    def for_axis(self, axis: LabelledAxis, split: Split | None = None) -> tuple[GoldLabel, ...]:
        """Labels for one axis, optionally restricted to one split."""
        return tuple(
            label
            for label in self.labels
            if label.axis is axis and (split is None or label.split is split)
        )

    def as_lookup(self, axis: LabelledAxis, split: Split | None = None) -> dict[str, str | None]:
        """Case id to gold value, for the metric functions."""
        return {label.case_id: label.value for label in self.for_axis(axis, split)}

    @property
    def lineages(self) -> tuple[str, ...]:
        """Every form lineage represented. Cases without one are counted separately."""
        return tuple(sorted({label.form_lineage for label in self.labels if label.form_lineage}))

    @property
    def unassigned_lineage_count(self) -> int:
        """Labels carrying no lineage. They cannot be partitioned safely."""
        return sum(1 for label in self.labels if not label.form_lineage)


def no_gold_dataset(reason: str) -> GoldDataset:
    """The dataset that says there is no dataset."""
    return GoldDataset(availability=DatasetAvailability.ABSENT, absence_reason=reason)


def load_gold_dataset(path: str | Path | None) -> GoldDataset:
    """Load gold labels from JSON or YAML.

    Returns an *absent* dataset rather than raising when no path is given or the file does not
    exist, because "there is no gold data" is the normal state of this repository and every
    caller has to handle it. A file that exists but cannot be read is a different matter and
    does raise: a silently skipped evaluation is worse than a failed one.
    """
    if path is None:
        return no_gold_dataset("no gold dataset was configured")
    target = Path(path)
    if not target.is_file():
        return no_gold_dataset(f"no gold dataset at {target}")

    text = target.read_text(encoding="utf-8")
    raw = json.loads(text) if target.suffix.lower() == ".json" else yaml.safe_load(text)
    if isinstance(raw, list):
        raw = {"labels": raw}
    if not isinstance(raw, dict):
        raise ValueError(f"{target}: a gold dataset must be a mapping or a list of labels.")

    labels = raw.get("labels") or []
    if not labels:
        return no_gold_dataset(f"{target} contains no labels")

    return GoldDataset(
        availability=DatasetAvailability.AVAILABLE,
        source_path=str(target),
        labels=tuple(GoldLabel(**entry) for entry in labels),
        frozen_reference_model_checksum=raw.get("frozen_reference_model_checksum"),
    )


def summarise(labels: Iterable[GoldLabel]) -> dict[str, int]:
    """Counts by axis, split, and strength. Used in the report header."""
    counts: dict[str, int] = {}
    for label in labels:
        for key in (
            f"axis/{label.axis.value}",
            f"split/{label.split.value}",
            f"strength/{label.strength.value}",
        ):
            counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def cases(labels: Sequence[GoldLabel]) -> tuple[str, ...]:
    """Distinct case ids, in a stable order."""
    return tuple(sorted({label.case_id for label in labels}))
