"""Workbook checksum.

Thin wrapper over the Stage 1 provenance hashing so audit records use one scheme
throughout (DL-014). The workbook is opened in binary and never written.
"""

from __future__ import annotations

from pathlib import Path

from ovg_crf_mapper.provenance.hashing import ALGORITHM, hash_file

__all__ = ["CHECKSUM_ALGORITHM", "workbook_checksum"]

CHECKSUM_ALGORITHM = ALGORITHM


def workbook_checksum(path: str | Path) -> str:
    """SHA-256 of the workbook's exact bytes.

    Computed over the file, not over parsed content, so any change to the artefact —
    including one that does not alter the parsed tables — produces a different checksum.
    """
    return hash_file(path)
