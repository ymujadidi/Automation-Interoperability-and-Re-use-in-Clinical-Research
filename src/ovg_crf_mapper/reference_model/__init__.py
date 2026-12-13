"""Loading and validating the OVG CRF Reference Model workbook.

The workbook is authority 1. It is read, never written, and its vocabularies are served to
the contract layer rather than copied into code.
"""

from ovg_crf_mapper.reference_model.exceptions import (
    FrameworkCompatibilityError,
    PolicyReferenceError,
    ReferenceModelLoadError,
    WorkbookStructureError,
    WorkbookValidationError,
)
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.reference_model.loader import (
    LOADER_VERSION,
    build_manifest,
    load_reference_model,
)
from ovg_crf_mapper.reference_model.models import (
    ReferenceModelBinding,
    ReferenceModelManifest,
    Severity,
    ValidationFinding,
    ValidationReport,
)

__all__ = [
    "LOADER_VERSION",
    "FrameworkCompatibilityError",
    "LoadedReferenceModel",
    "PolicyReferenceError",
    "ReferenceModelBinding",
    "ReferenceModelLoadError",
    "ReferenceModelManifest",
    "Severity",
    "ValidationFinding",
    "ValidationReport",
    "WorkbookStructureError",
    "WorkbookValidationError",
    "build_manifest",
    "load_reference_model",
]
