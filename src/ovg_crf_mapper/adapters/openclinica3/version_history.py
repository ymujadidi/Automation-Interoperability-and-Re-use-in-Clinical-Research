"""Interpret the OpenClinica ``CRF`` sheet as a version-history block.

The sheet is not one row describing one CRF. It may hold
the current version, prior template versions with ``CRF_NAME`` left blank, and a further row
naming a *different* CRF that this one was copied from.

Reading row two and stopping would discard version provenance. Taking the last row would
pick up an unrelated CRF. So the rule is explicit, documented, and its evidence retained.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["CrfVersionHistory", "CrfVersionRow", "interpret_version_history"]


class CrfVersionRow(BaseModel):
    """One row of the ``CRF`` sheet, with how it was classified."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    row_number: int = Field(ge=1)
    crf_name: str | None = None
    version: str | None = None
    version_description: str | None = None
    revision_notes: str | None = None
    role: str = Field(description="'current', 'prior_version', or 'lineage' — see the rule below.")


class CrfVersionHistory(BaseModel):
    """The interpreted ``CRF`` sheet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    crf_name: str
    current_version: str | None = None
    current_version_description: str | None = None
    rows: tuple[CrfVersionRow, ...] = ()
    lineage_crf_names: tuple[str, ...] = Field(
        default=(),
        description="CRFs named in the block that are not this CRF. Copied-from provenance.",
    )
    rule: str = Field(
        default=(
            "The first data row carrying a CRF_NAME is the current CRF and version. "
            "Subsequent rows with an empty CRF_NAME are prior versions of that CRF. "
            "A row naming a different CRF is lineage, not a version of this CRF."
        )
    )

    @property
    def prior_versions(self) -> tuple[CrfVersionRow, ...]:
        return tuple(row for row in self.rows if row.role == "prior_version")


def interpret_version_history(
    rows: Sequence[Mapping[str, str | None]], *, fallback_name: str
) -> CrfVersionHistory:
    """Apply the version-history rule, retaining every row as evidence.

    ``fallback_name`` is used only when no row carries a ``CRF_NAME`` at all, so that an
    import still has a form identity rather than failing on a cosmetic gap.
    """
    classified: list[CrfVersionRow] = []
    crf_name: str | None = None
    current_version: str | None = None
    current_description: str | None = None
    lineage: list[str] = []

    for index, row in enumerate(rows, start=1):
        name = row.get("CRF_NAME")
        version = row.get("VERSION")

        if crf_name is None and name:
            crf_name = name
            current_version = version
            current_description = row.get("VERSION_DESCRIPTION")
            role = "current"
        elif not name or name == crf_name:
            # A blank name continues the current CRF's history; the same name restates it.
            role = "prior_version"
        else:
            role = "lineage"
            if name not in lineage:
                lineage.append(name)

        classified.append(
            CrfVersionRow(
                row_number=index,
                crf_name=name,
                version=version,
                version_description=row.get("VERSION_DESCRIPTION"),
                revision_notes=row.get("REVISION_NOTES"),
                role=role,
            )
        )

    return CrfVersionHistory(
        crf_name=crf_name or fallback_name,
        current_version=current_version,
        current_version_description=current_description,
        rows=tuple(classified),
        lineage_crf_names=tuple(lineage),
    )
