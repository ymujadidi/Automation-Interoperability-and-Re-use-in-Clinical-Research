"""Stage A source adapter. Reconstructs occurrences from authorised import artefacts."""

from __future__ import annotations

from pathlib import Path

from ch5_llm_semantics.errors import UnavailableAdapterError
from ch5_llm_semantics.persist import load_persisted_import
from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "SOURCE_ADAPTER_VERSION",
    "import_authorised_package",
    "import_authorised_result",
    "is_authorised_source_path",
    "load_persisted_import",
]

SOURCE_ADAPTER_VERSION = "ch5-source-adapter-1.0.0"


def is_authorised_source_path(
    crf_path: Path,
    *,
    authorised_roots: tuple[Path, ...] = (),
    allowed_files: tuple[Path, ...] = (),
) -> bool:
    """True only for an exact allowlisted file or a path under an authorised root.

    An authorised root may be a file. That authorises that file only, not its siblings.
    """
    resolved = crf_path.resolve()
    if allowed_files:
        return resolved in {path.resolve() for path in allowed_files}
    if not authorised_roots:
        return False
    return any(_is_relative_to(resolved, root.resolve()) for root in authorised_roots)


def import_authorised_result(
    *,
    platform: str,
    crf_path: Path,
    authorised_roots: tuple[Path, ...],
    model: LoadedReferenceModel,
    allowed_files: tuple[Path, ...] = (),
    study_id: str | None = None,
    import_notes: str | None = None,
) -> CanonicalImportResult:
    resolved = crf_path.resolve()
    if not is_authorised_source_path(
        resolved, authorised_roots=authorised_roots, allowed_files=allowed_files
    ):
        raise UnavailableAdapterError(
            str(crf_path),
            "source import",
            "The path is outside the authorised source-file allowlist.",
        )
    with use_reference_model(model):
        return import_source_package(
            SourcePackage(
                source_platform=SourcePlatform(platform),
                primary_crf_file=resolved,
                study_id=study_id,
                import_notes=import_notes,
            ),
            model=model,
        )


def import_authorised_package(
    *,
    platform: str,
    crf_path: Path,
    authorised_roots: tuple[Path, ...],
    model: LoadedReferenceModel,
    allowed_files: tuple[Path, ...] = (),
) -> tuple[SourceOccurrence, ...]:
    return import_authorised_result(
        platform=platform,
        crf_path=crf_path,
        authorised_roots=authorised_roots,
        model=model,
        allowed_files=allowed_files,
    ).occurrences


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False
