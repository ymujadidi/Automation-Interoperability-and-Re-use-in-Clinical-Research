"""Platform import adapters.

An adapter converts one platform's native CRF metadata into the canonical structures. It
makes no semantic judgement: classification, retrieval, comparison and correspondence are
later stages. Platform expressions are preserved as raw evidence for Stage 4 to parse.
"""

from ovg_crf_mapper.adapters.base import (
    FindingCollector,
    PlatformAdapter,
    SourceImportError,
)
from ovg_crf_mapper.adapters.openclinica3.adapter import OpenClinica3Adapter
from ovg_crf_mapper.adapters.profile_mapping import (
    ProfileMappingResolution,
    resolve_profile_mapping,
)
from ovg_crf_mapper.adapters.redcap.adapter import RedcapAdapter
from ovg_crf_mapper.adapters.registry import ADAPTERS, adapter_for, import_source_package

__all__ = [
    "ADAPTERS",
    "FindingCollector",
    "OpenClinica3Adapter",
    "PlatformAdapter",
    "ProfileMappingResolution",
    "RedcapAdapter",
    "SourceImportError",
    "adapter_for",
    "import_source_package",
    "resolve_profile_mapping",
]
