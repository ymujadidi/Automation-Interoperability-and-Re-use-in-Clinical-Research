"""Resolve reusable ``RESPONSE_LABEL`` definitions.

A response label names a **reusable response definition**, not a property of one item. An
item may name a label without carrying the options inline, and rely on a definition sitting
on another item's row. Building value domains without resolving the reuse would lose the
response domain of every such item.

So a label is never assumed unique to one item, and a reference that cannot be resolved is
reported rather than filled in with an invented domain.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.source_occurrence import ResponseOption, ValueDomain

__all__ = ["ResponseLabelDefinition", "ResponseLabelRegistry", "build_response_label_registry"]

#: OpenClinica separates option text and coded values with commas.
_SEPARATOR = ","


class ResponseLabelDefinition(BaseModel):
    """One reusable response definition, and every item that uses it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str = Field(min_length=1)
    options_text: str | None = None
    values_text: str | None = None
    defined_by_items: tuple[str, ...] = Field(
        default=(), description="Items whose row carried the definition inline."
    )
    referenced_by_items: tuple[str, ...] = Field(
        default=(), description="Items that name the label without defining it."
    )
    conflicting_definitions: tuple[str, ...] = Field(
        default=(),
        description="Distinct option strings found for this label. More than one is a conflict.",
    )

    @property
    def is_reused(self) -> bool:
        return len(self.defined_by_items) + len(self.referenced_by_items) > 1

    @property
    def has_conflict(self) -> bool:
        return len(self.conflicting_definitions) > 1

    def to_value_domain(self) -> ValueDomain | None:
        """Build the value domain, pairing option labels with their coded values.

        Where the two lists differ in length the shorter governs and the surplus is retained
        without a partner, rather than pairing by position past the point where the pairing
        is known to be sound.
        """
        if not self.options_text:
            return None
        labels = [part.strip() for part in self.options_text.split(_SEPARATOR)]
        codes = (
            [part.strip() for part in self.values_text.split(_SEPARATOR)]
            if self.values_text
            else []
        )
        options = [
            ResponseOption(
                code=codes[index] if index < len(codes) else None,
                label=labels[index] or None,
                order=index + 1,
            )
            for index in range(len(labels))
            if labels[index] or index < len(codes)
        ]
        if not options:
            return None
        return ValueDomain(options=tuple(options), ordered=True, response_label_ref=self.label)


class ResponseLabelRegistry(BaseModel):
    """Every response label in one CRF."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    definitions: tuple[ResponseLabelDefinition, ...] = ()

    def get(self, label: str | None) -> ResponseLabelDefinition | None:
        if not label:
            return None
        for definition in self.definitions:
            if definition.label == label:
                return definition
        return None

    @property
    def unresolved(self) -> tuple[ResponseLabelDefinition, ...]:
        """Labels referenced by an item but defined nowhere."""
        return tuple(d for d in self.definitions if d.options_text is None)

    @property
    def conflicts(self) -> tuple[ResponseLabelDefinition, ...]:
        return tuple(d for d in self.definitions if d.has_conflict)

    @property
    def reused(self) -> tuple[ResponseLabelDefinition, ...]:
        return tuple(d for d in self.definitions if d.is_reused)


def build_response_label_registry(
    rows: Sequence[Mapping[str, str | None]],
) -> ResponseLabelRegistry:
    """Collect response-label definitions and references across every item row."""
    collected: dict[str, dict[str, object]] = {}

    for row in rows:
        label = row.get("RESPONSE_LABEL")
        if not label:
            continue
        item = row.get("ITEM_NAME") or "<unnamed>"
        options = row.get("RESPONSE_OPTIONS_TEXT")
        values = row.get("RESPONSE_VALUES_OR_CALCULATIONS")

        entry = collected.setdefault(
            label,
            {
                "options_text": None,
                "values_text": None,
                "defined_by": [],
                "referenced_by": [],
                "variants": [],
            },
        )

        if options:
            variants: list[str] = entry["variants"]  # type: ignore[assignment]
            if options not in variants:
                variants.append(options)
            if entry["options_text"] is None:
                entry["options_text"] = options
                entry["values_text"] = values
            defined: list[str] = entry["defined_by"]  # type: ignore[assignment]
            defined.append(item)
        else:
            referenced: list[str] = entry["referenced_by"]  # type: ignore[assignment]
            referenced.append(item)

    return ResponseLabelRegistry(
        definitions=tuple(
            ResponseLabelDefinition(
                label=label,
                options_text=entry["options_text"],
                values_text=entry["values_text"],
                defined_by_items=tuple(entry["defined_by"]),  # type: ignore[arg-type]
                referenced_by_items=tuple(entry["referenced_by"]),  # type: ignore[arg-type]
                conflicting_definitions=tuple(entry["variants"]),  # type: ignore[arg-type]
            )
            for label, entry in collected.items()
        )
    )
