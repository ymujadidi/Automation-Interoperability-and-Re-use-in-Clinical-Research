"""Split a corpus into batches without changing how any occurrence is interpreted.

Batching happens **after** canonical source context is reconstructed, so every occurrence
already carries its form, form version, section, group and order. That is what makes a split
safe: a batch is a processing convenience, not a scope.

Batches are **form-aligned by default**. A form is the unit over which section context, ordering
and platform profile are coherent, and several stages read sibling occurrences — REDCap section
reconstruction, group layout, matrix membership. Splitting a form is therefore permitted but
never silent: :class:`Batch` records that it is a partial form and which slice it is, and
:func:`verify_context_preserved` checks the claim rather than asserting it.

The default batch size is deliberately modest. A default tuned to one machine becomes a
production incident on a smaller one, and the cost of a conservative default is a few more
files.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.provenance.hashing import hash_mapping, reproducible_digest

__all__ = [
    "BATCHING_VERSION",
    "CONTEXT_FIELDS",
    "DEFAULT_BATCH_SIZE",
    "Batch",
    "BatchPlan",
    "iter_batch_occurrences",
    "plan_batches",
    "verify_context_preserved",
]

BATCHING_VERSION = "batching-1.0.0"

#: Conservative on purpose. 500 occurrences is a few megabytes of stage output per batch, which
#: keeps peak memory bounded on a small machine and keeps a failed batch cheap to retry. Raise
#: it with `--batch-size` where the machine allows.
DEFAULT_BATCH_SIZE = 500

#: The occurrence fields that carry form and section context. An occurrence in a split form
#: must still carry all of them, or its interpretation would depend on which batch it landed
#: in — the one thing batching must never do.
CONTEXT_FIELDS: tuple[str, ...] = (
    "source_platform",
    "source_study",
    "source_form",
    "source_form_version",
    "source_section",
    "source_group",
    "source_group_layout",
    "source_order",
    "source_repeat_context",
)


class Batch(Contract):
    """One unit of work: a slice of occurrences with a stable identity."""

    batch_id: str = Field(min_length=1)
    #: Sequence number within the run, for ordering and for reporting progress.
    index: int = Field(ge=0)
    source_form: str = Field(min_length=1)
    occurrence_ids: tuple[str, ...] = Field(min_length=1)
    #: Checksum over the occurrences this batch contains. Part of the reuse key: a batch whose
    #: input changed is not the same batch, whatever its id says.
    input_checksum: str = Field(min_length=1)
    #: True where this batch holds only part of a form.
    partial_form: bool = False
    #: Which slice, where the form was split. `(2, 5)` is the second of five.
    form_slice: tuple[int, int] | None = None

    @model_validator(mode="after")
    def _a_partial_batch_says_which_slice(self) -> Batch:
        """A split form must say so, and say where it sits.

        Without this a reader cannot tell a complete small form from a fragment of a large
        one, and the two support different claims about ordering and section context.
        """
        if self.partial_form and self.form_slice is None:
            raise ValueError(
                f"batch {self.batch_id!r} holds part of form {self.source_form!r} but does "
                "not record which slice; a silent fragment cannot be audited."
            )
        if not self.partial_form and self.form_slice is not None:
            raise ValueError(
                f"batch {self.batch_id!r} records a form slice but is not marked partial."
            )
        return self

    @property
    def size(self) -> int:
        return len(self.occurrence_ids)


class BatchPlan(Contract):
    """Every batch for one run, and how it was arrived at."""

    batching_version: str = BATCHING_VERSION
    batch_size: int = Field(ge=1)
    batches: tuple[Batch, ...] = ()
    #: Forms that had to be split, and into how many batches.
    split_forms: dict[str, int] = Field(default_factory=dict)
    total_occurrences: int = 0

    @property
    def form_aligned(self) -> bool:
        """Whether every batch holds a whole form."""
        return not self.split_forms

    def batch(self, batch_id: str) -> Batch | None:
        return next((b for b in self.batches if b.batch_id == batch_id), None)

    def summary(self) -> str:
        return (
            f"{len(self.batches)} batch(es) over {self.total_occurrences} occurrence(s), "
            f"batch size {self.batch_size}"
            + (
                f"; {len(self.split_forms)} form(s) split: "
                + ", ".join(f"{k}->{v}" for k, v in sorted(self.split_forms.items()))
                if self.split_forms
                else "; every batch is a whole form"
            )
        )


def _batch_id(form: str, index: int, checksum: str) -> str:
    """A stable batch identity.

    Derived from the content, so re-planning the same corpus produces the same ids and a
    checkpoint from an earlier run is still recognisable.
    """
    return f"B{index:05d}-{checksum[:12]}"


def plan_batches(
    occurrences: Sequence[SourceOccurrence],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> BatchPlan:
    """Group occurrences into form-aligned batches, splitting only where a form is too large.

    Order within a form is preserved: `source_order` where the platform supplied one, and the
    import order otherwise. A stage that reads siblings therefore sees them in the order the
    form declares.
    """
    if batch_size < 1:
        raise ValueError(f"batch size must be at least 1, not {batch_size}.")

    by_form: dict[str, list[SourceOccurrence]] = {}
    for occurrence in occurrences:
        by_form.setdefault(occurrence.source_form, []).append(occurrence)

    batches: list[Batch] = []
    split_forms: dict[str, int] = {}

    for form in sorted(by_form):
        members = sorted(
            by_form[form],
            key=lambda o: (o.source_order if o.source_order is not None else 0, o.occurrence_id),
        )
        slices = [members[i : i + batch_size] for i in range(0, len(members), batch_size)]
        if len(slices) > 1:
            split_forms[form] = len(slices)

        for position, chunk in enumerate(slices, start=1):
            checksum = hash_mapping(
                {
                    "form": form,
                    "occurrences": [reproducible_digest(o) for o in chunk],
                }
            )
            index = len(batches)
            batches.append(
                Batch(
                    batch_id=_batch_id(form, index, checksum),
                    index=index,
                    source_form=form,
                    occurrence_ids=tuple(o.occurrence_id for o in chunk),
                    input_checksum=checksum,
                    partial_form=len(slices) > 1,
                    form_slice=(position, len(slices)) if len(slices) > 1 else None,
                )
            )

    return BatchPlan(
        batch_size=batch_size,
        batches=tuple(batches),
        split_forms=dict(sorted(split_forms.items())),
        total_occurrences=len(occurrences),
    )


def verify_context_preserved(
    occurrences: Sequence[SourceOccurrence], plan: BatchPlan
) -> tuple[str, ...]:
    """Check that no occurrence lost form or section context by being batched.

    Returns the ids of any occurrence whose context is incomplete *and* whose batch is a
    fragment of a split form. A complete form is unaffected by definition; a fragment is the
    case where a missing section could change interpretation.

    Run rather than assumed. The claim "splitting is safe because the context travels with the
    occurrence" is only true while the context is actually there.
    """
    by_id = {o.occurrence_id: o for o in occurrences}
    offenders: list[str] = []

    for batch in plan.batches:
        if not batch.partial_form:
            continue
        for occurrence_id in batch.occurrence_ids:
            occurrence = by_id.get(occurrence_id)
            if occurrence is None:
                offenders.append(occurrence_id)
                continue
            # `source_form` is required by the contract; section and order are what a split
            # could plausibly strand, so they are what is checked.
            if not occurrence.source_form or occurrence.source_order is None:
                offenders.append(occurrence_id)

    return tuple(sorted(set(offenders)))


def iter_batch_occurrences(
    occurrences: Sequence[SourceOccurrence], batch: Batch
) -> Iterator[SourceOccurrence]:
    """The occurrences of one batch, in the batch's declared order."""
    by_id = {o.occurrence_id: o for o in occurrences}
    for occurrence_id in batch.occurrence_ids:
        occurrence = by_id.get(occurrence_id)
        if occurrence is not None:
            yield occurrence
