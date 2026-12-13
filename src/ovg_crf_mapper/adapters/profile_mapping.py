"""Resolve source columns through ``Source_Profile_Mapping``.

The workbook is the authority for which native column carries which canonical attribute.
Its mapping cells are, however, **prose written for a reader**, not exact column names:

    source_component_id   REDCap source: "Field Name"
    source_form           REDCap source: "Form Name / instrument"
    source_validation     REDCap source: "Text Validation Type; min/max"

The actual REDCap column is ``Variable / Field Name``, not ``Field Name``. So exact matching
fails, and the mapping has to be resolved by extracting hints from the prose and matching
them against the columns the file actually has.

That resolution is a heuristic, and heuristics that decide meaning must be visible. Every
attribute records how it was resolved — from the workbook, from a declared fallback, or not
at all — and the whole resolution is retained as import provenance. Ambiguity is reported,
never quietly settled.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "AttributeResolution",
    "ProfileMappingResolution",
    "ResolutionSource",
    "resolve_profile_mapping",
]

#: Separators used inside a mapping cell to list alternatives or components.
_HINT_SPLIT = re.compile(r"\s*(?:;|\+|/|,| or | and )\s*", flags=re.IGNORECASE)

#: Prose that qualifies a hint rather than naming a column.
_NOISE = re.compile(
    r"\b(where available|where present|constant|min|max|etc|and|or|the|a|an|"
    r"resolved via|from|study data|export|context|metadata)\b",
    flags=re.IGNORECASE,
)


class ResolutionSource(str):
    """How a canonical attribute's column was determined."""

    WORKBOOK = "workbook_mapping"
    FALLBACK = "declared_fallback"
    UNRESOLVED = "unresolved"


class AttributeResolution(BaseModel):
    """How one canonical attribute was mapped onto this source's columns."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    canonical_attribute: str = Field(min_length=1)
    columns: tuple[str, ...] = Field(
        default=(), description="Source columns carrying this attribute, in workbook order."
    )
    resolved_from: str
    workbook_hint: str | None = Field(
        default=None, description="The mapping cell this resolution came from, verbatim."
    )
    matched_hints: tuple[str, ...] = Field(
        default=(), description="Hints extracted from the cell that matched a real column."
    )
    unmatched_hints: tuple[str, ...] = Field(
        default=(),
        description="Hints that matched no column. Often prose, sometimes a real gap.",
    )
    ambiguous_hints: tuple[str, ...] = Field(
        default=(),
        description="Hints matching more than one column. Never resolved by a tie-break.",
    )
    declared_columns: tuple[str, ...] = Field(
        default=(),
        description="Columns the platform profile declares for this attribute.",
    )
    agrees_with_declared: bool | None = Field(
        default=None,
        description=(
            "Whether the workbook resolution and the declared profile pick the same columns. "
            "None where the workbook resolved nothing to compare."
        ),
    )

    @property
    def column(self) -> str | None:
        """The single best column, or ``None`` when unresolved."""
        return self.columns[0] if self.columns else None


class ProfileMappingResolution(BaseModel):
    """The full mapping from canonical attributes to this source's columns."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: SourcePlatform
    reference_model_version: str
    attributes: tuple[AttributeResolution, ...]
    available_columns: tuple[str, ...]

    def by_attribute(self, name: str) -> AttributeResolution | None:
        for attribute in self.attributes:
            if attribute.canonical_attribute == name:
                return attribute
        return None

    def column_for(self, name: str) -> str | None:
        resolution = self.by_attribute(name)
        return resolution.column if resolution else None

    def columns_for(self, name: str) -> tuple[str, ...]:
        resolution = self.by_attribute(name)
        return resolution.columns if resolution else ()

    @property
    def unresolved(self) -> tuple[str, ...]:
        return tuple(
            a.canonical_attribute
            for a in self.attributes
            if a.resolved_from == ResolutionSource.UNRESOLVED
        )

    @property
    def fallbacks_used(self) -> tuple[str, ...]:
        return tuple(
            a.canonical_attribute
            for a in self.attributes
            if a.resolved_from == ResolutionSource.FALLBACK
        )

    @property
    def disagreements(self) -> tuple[AttributeResolution, ...]:
        """Attributes where the workbook prose and the declared profile differ."""
        return tuple(a for a in self.attributes if a.agrees_with_declared is False)

    @property
    def confirmed_by_workbook(self) -> tuple[str, ...]:
        """Attributes the workbook resolved and the declared profile corroborates."""
        return tuple(
            a.canonical_attribute for a in self.attributes if a.agrees_with_declared is True
        )


def _normalise(text: str) -> str:
    """Reduce a column name or hint to a comparable form."""
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _extract_hints(cell: str) -> list[str]:
    """Pull candidate column names out of a prose mapping cell."""
    hints: list[str] = []
    for part in _HINT_SPLIT.split(cell):
        cleaned = _NOISE.sub(" ", part)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" .()")
        if cleaned and len(cleaned) > 1:
            hints.append(cleaned)
    return hints


def _tokens(text: str) -> list[str]:
    return _normalise(text).split()


def _is_contiguous_subsequence(needle: Sequence[str], haystack: Sequence[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    return any(
        list(haystack[start : start + len(needle)]) == list(needle)
        for start in range(len(haystack) - len(needle) + 1)
    )


def _match_hint(hint: str, columns: Sequence[str]) -> tuple[str | None, list[str]]:
    """Find the column a hint refers to, or report that it is ambiguous.

    A hint resolves **only when it matches exactly one column**. Matching is by contiguous
    token subsequence in either direction, so ``Field Name`` finds ``Variable / Field Name``
    and ``Branching Logic`` finds ``Branching Logic (Show field only if...)``.

    Ambiguity is never broken by a tie-break rule. Preferring the shortest match made
    ``text`` resolve to ``Text Validation Min`` and ``matrix`` to ``Matrix Ranking?`` — both
    confidently wrong, and both invisible once chosen. A hint matching several columns is
    reported as ambiguous and contributes nothing.

    Returns the resolved column (or ``None``) and the list of candidates considered.
    """
    target = _tokens(hint)
    if not target:
        return None, []

    normalised = {column: _tokens(column) for column in columns}
    for column, value in normalised.items():
        if value == target:
            return column, [column]

    candidates = [
        column
        for column, value in normalised.items()
        if _is_contiguous_subsequence(target, value) or _is_contiguous_subsequence(value, target)
    ]
    if len(candidates) == 1:
        return candidates[0], candidates
    return None, candidates


def resolve_profile_mapping(
    *,
    model: LoadedReferenceModel,
    platform: SourcePlatform,
    available_columns: Sequence[str],
    fallbacks: Mapping[str, tuple[str, ...]] | None = None,
) -> ProfileMappingResolution:
    """Map canonical attributes onto the columns this source actually has.

    ``fallbacks`` is the platform's **declared column profile**: a documented, tested
    statement of which native column carries which canonical attribute. It is consulted for
    every attribute, not only unresolved ones, because the workbook's prose can resolve
    confidently to the wrong column.

    Resolution records three things per attribute — what the workbook yielded, what the
    profile declares, and whether they agree. Where they disagree the declared profile is
    used and ``agrees_with_declared`` is ``False``, so the divergence is visible in the
    import provenance rather than settled invisibly.
    """
    fallbacks = fallbacks or {}
    columns = list(available_columns)
    cell_attribute = "redcap_source" if platform is SourcePlatform.REDCAP else "openclinica3_source"

    resolutions: list[AttributeResolution] = []
    for entry in model.source_profile_mappings:
        cell = getattr(entry, cell_attribute)
        matched: list[str] = []
        unmatched: list[str] = []
        found: list[str] = []

        ambiguous: list[str] = []
        for hint in _extract_hints(cell or ""):
            column, candidates = _match_hint(hint, columns)
            if column is not None:
                matched.append(hint)
                if column not in found:
                    found.append(column)
            elif len(candidates) > 1:
                ambiguous.append(hint)
            else:
                unmatched.append(hint)

        declared = tuple(c for c in fallbacks.get(entry.canonical_attribute, ()) if c in columns)

        if found:
            agrees = set(found) == set(declared) if declared else None
            # The declared profile is the authority on which column carries what. A workbook
            # resolution that disagrees is reported, not silently preferred either way.
            columns_used = list(declared) if declared and not agrees else found
            resolved_from = ResolutionSource.WORKBOOK
        else:
            agrees = None
            columns_used = list(declared)
            resolved_from = ResolutionSource.FALLBACK if declared else ResolutionSource.UNRESOLVED

        resolutions.append(
            AttributeResolution(
                canonical_attribute=entry.canonical_attribute,
                columns=tuple(columns_used),
                resolved_from=resolved_from,
                workbook_hint=cell,
                matched_hints=tuple(matched),
                unmatched_hints=tuple(unmatched),
                ambiguous_hints=tuple(ambiguous),
                declared_columns=declared,
                agrees_with_declared=agrees,
            )
        )

    return ProfileMappingResolution(
        platform=platform,
        reference_model_version=model.binding.framework_version,
        attributes=tuple(resolutions),
        available_columns=tuple(columns),
    )
