"""Adapter lookup by source platform."""

from __future__ import annotations

from ovg_crf_mapper.adapters.base import PlatformAdapter, SourceImportError
from ovg_crf_mapper.adapters.openclinica3.adapter import OpenClinica3Adapter
from ovg_crf_mapper.adapters.redcap.adapter import RedcapAdapter
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = ["ADAPTERS", "adapter_for", "import_source_package"]

#: Every registered adapter, keyed by the platform it handles.
ADAPTERS: dict[SourcePlatform, PlatformAdapter] = {
    SourcePlatform.REDCAP: RedcapAdapter(),
    SourcePlatform.OPENCLINICA3: OpenClinica3Adapter(),
}


def adapter_for(package: SourcePackage) -> PlatformAdapter:
    """Return the adapter that handles ``package``.

    Raises:
        SourceImportError: no registered adapter handles the package's platform.
    """
    adapter = ADAPTERS.get(package.source_platform)
    if adapter is None or not adapter.can_handle(package):
        raise SourceImportError(
            f"no adapter handles source platform {package.source_platform.value!r}. "
            f"Registered: {sorted(p.value for p in ADAPTERS)}."
        )
    return adapter


def import_source_package(
    package: SourcePackage, *, model: LoadedReferenceModel
) -> CanonicalImportResult:
    """Import one source package through the adapter for its platform.

    Both platforms produce the same canonical structure, so a caller never needs to know
    which adapter ran.
    """
    return adapter_for(package).import_package(package, model=model)
