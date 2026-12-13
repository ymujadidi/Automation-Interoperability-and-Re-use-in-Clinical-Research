"""Stable identifiers for source occurrences.

An occurrence id must be identical every time the same component is imported from the same
source package, and different whenever any part of its identity differs. It is derived, not
random, so a re-import produces the same ids and downstream assertions stay attached.

Identity components follow the implementation plan: source package, form version,
section/group, and native component id.
"""

from __future__ import annotations

from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.provenance.hashing import canonical_json, hash_text

__all__ = ["OCCURRENCE_ID_PREFIX", "occurrence_id", "occurrence_identity"]

OCCURRENCE_ID_PREFIX = "OCC"

#: Hex characters retained from the digest. 20 hex characters is 80 bits, which keeps a
#: collision negligible for corpora of this size while staying readable in a review file.
_DIGEST_LENGTH = 20


def occurrence_identity(
    *,
    source_platform: SourcePlatform,
    study_id: str | None,
    source_form: str,
    source_form_version: str | None,
    source_section: str | None,
    source_group: str | None,
    source_component_id: str,
    repeat_key: str | None = None,
) -> dict[str, str | None]:
    """Return the identity tuple an occurrence id is derived from.

    Exposed separately so an audit record can show *why* two occurrences differ, not only
    that their hashes differ.

    ``repeat_key`` distinguishes occurrences of the same item within a repeating group. It
    participates only when supplied, so non-repeating imports are unaffected.
    """
    return {
        "source_platform": source_platform.value,
        "study_id": study_id,
        "source_form": source_form,
        "source_form_version": source_form_version,
        "source_section": source_section,
        "source_group": source_group,
        "source_component_id": source_component_id,
        "repeat_key": repeat_key,
    }


def occurrence_id(
    *,
    source_platform: SourcePlatform,
    study_id: str | None,
    source_form: str,
    source_form_version: str | None,
    source_section: str | None,
    source_group: str | None,
    source_component_id: str,
    repeat_key: str | None = None,
) -> str:
    """Derive a stable occurrence id.

    ``None`` and the empty string are deliberately distinguished: a component with no
    section is not the same as a component whose section is blank, and collapsing them
    would merge two occurrences that the source keeps apart.
    """
    identity = occurrence_identity(
        source_platform=source_platform,
        study_id=study_id,
        source_form=source_form,
        source_form_version=source_form_version,
        source_section=source_section,
        source_group=source_group,
        source_component_id=source_component_id,
        repeat_key=repeat_key,
    )
    digest = hash_text(canonical_json(identity))[:_DIGEST_LENGTH]
    return f"{OCCURRENCE_ID_PREFIX}-{source_platform.value}-{digest}"
