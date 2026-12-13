"""The shared adapter interface and finding helpers.

An adapter converts one platform's native CRF metadata into the canonical structures. It
makes no semantic judgement: no classification, no retrieval, no comparison, no relation.
Deciding whether a descriptive row is a heading or an instruction is Stage 5's job; Stage 3
preserves the evidence that decision will need.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

from ovg_crf_mapper.contracts.base import SourceImportWarning
from ovg_crf_mapper.contracts.enums import ImportFindingKind, ImportWarningSeverity
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult, SourceArtefact
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.provenance.hashing import hash_file
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "FindingCollector",
    "PlatformAdapter",
    "SourceImportError",
    "describe_artefact",
]


class SourceImportError(Exception):
    """A fatal import error.

    An exception rather than a finding, because there is no import result to attach a
    finding to. Reserved for a source that cannot be read at all, or that is missing
    metadata without which no occurrence can be constructed.
    """


class FindingCollector:
    """Accumulates import findings.

    Findings are appended in the order they occur, which keeps a run reproducible and makes
    the sequence itself readable evidence.
    """

    def __init__(self) -> None:
        self._findings: list[SourceImportWarning] = []

    def add(
        self,
        kind: ImportFindingKind,
        severity: ImportWarningSeverity,
        code: str,
        message: str,
        *,
        locator: str | None = None,
        original_value: str | None = None,
        interpreted_value: str | None = None,
    ) -> None:
        self._findings.append(
            SourceImportWarning(
                kind=kind,
                severity=severity,
                code=code,
                message=message,
                locator=locator,
                original_value=original_value,
                interpreted_value=interpreted_value,
            )
        )

    def interpreted(
        self,
        code: str,
        message: str,
        *,
        original: str,
        interpreted: str,
        locator: str | None = None,
        kind: ImportFindingKind = ImportFindingKind.RECOVERABLE_SOURCE_FORMAT,
    ) -> None:
        """Record a safe interpretation, keeping the original beside it.

        The error policy forbids silently repairing source metadata. Where an interpretation
        is unavoidable to parse a source, both values are retained and a finding is emitted
        so a reviewer can see what changed and judge whether meaning could have.
        """
        self.add(
            kind,
            ImportWarningSeverity.WARNING,
            code,
            message,
            locator=locator,
            original_value=original,
            interpreted_value=interpreted,
        )

    @property
    def findings(self) -> tuple[SourceImportWarning, ...]:
        return tuple(self._findings)

    def __len__(self) -> int:
        return len(self._findings)


def describe_artefact(
    path: Path, role: str, *, declared_encoding: str | None = None, parsed: bool = True
) -> SourceArtefact:
    """Record one file's identity for provenance."""
    return SourceArtefact(
        path=path.name,
        role=role,
        checksum=hash_file(path),
        byte_size=path.stat().st_size,
        declared_encoding=declared_encoding,
        parsed=parsed,
    )


@runtime_checkable
class PlatformAdapter(Protocol):
    """Converts one platform's CRF metadata into the canonical structures."""

    @property
    def platform(self) -> object:
        """The :class:`SourcePlatform` this adapter handles."""
        ...

    def can_handle(self, package: SourcePackage) -> bool:
        """Whether this adapter can import the supplied package."""
        ...

    def validate_package(self, package: SourcePackage) -> Sequence[SourceImportWarning]:
        """Check the package before importing. Returns findings, raises nothing."""
        ...

    def import_package(
        self, package: SourcePackage, *, model: LoadedReferenceModel
    ) -> CanonicalImportResult:
        """Import the package into canonical form.

        Raises:
            SourceImportError: the source could not be read at all.
        """
        ...
