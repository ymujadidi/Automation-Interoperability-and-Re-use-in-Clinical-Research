"""Source-to-source ``derivedFrom`` provenance for calculated fields (DL-086).

The workbook's provenance axis defines ``derivedFrom`` as *"source component > source
component(s): the source component is itself calculated/derived from named source fields.
This is provenance, not semantic correspondence."*

The import already parses each calculated field's formula into a typed AST, and normalisation
carries it as ``NormalisedOccurrence.derivation``. This module turns that into the link the
workbook describes, and does nothing else: it resolves the names the expression mentions
against the occurrences of the same source package, and records what it could not resolve.

Nothing here infers a dependency. A field name with no matching occurrence is listed as
unresolved.
"""

from __future__ import annotations

from ovg_crf_mapper.contracts.enums import DerivationProvenanceStatus, ExpressionParseStatus
from ovg_crf_mapper.contracts.governance import DerivedFromLink
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.expressions.ast import is_complete
from ovg_crf_mapper.expressions.serializer import serialise
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence

__all__ = ["DERIVED_FROM_VERSION", "build_derived_from_links"]

#: Bumped when the resolution behaviour below changes. Joins the correspondence tier of the
#: stage-scoped policy hash, alongside the other readings the assembled record depends on.
DERIVED_FROM_VERSION = "derived-from-provenance-1.0.0"


def _component_index(occurrences: tuple[SourceOccurrence, ...]) -> dict[str, SourceOccurrence]:
    """Occurrences by the platform identifier an expression would name them with.

    Case-folded, because platform expression syntax is not reliably case-consistent with the
    data dictionary. A duplicate identifier keeps the first occurrence: choosing between two
    components with the same name is not something this module can settle, and preferring one
    silently is better than resolving to an arbitrary later one.
    """
    index: dict[str, SourceOccurrence] = {}
    for occurrence in occurrences:
        key = occurrence.source_component_id.casefold()
        index.setdefault(key, occurrence)
    return index


def build_derived_from_links(
    occurrences: tuple[SourceOccurrence, ...],
    normalised: tuple[NormalisedOccurrence, ...],
) -> tuple[DerivedFromLink, ...]:
    """One link per occurrence carrying a parsed or attempted derivation expression.

    An occurrence with no derivation produces no link, which is the one case where silence is
    correct: the source states no formula, so there is nothing to record.
    """
    index = _component_index(occurrences)
    by_id = {occurrence.occurrence_id: occurrence for occurrence in occurrences}
    links: list[DerivedFromLink] = []

    for candidate in normalised:
        parsed = candidate.derivation
        if parsed is None:
            continue
        occurrence = by_id.get(candidate.occurrence_id)
        if occurrence is None:
            continue

        resolved_ids: list[str] = []
        resolved_components: list[str] = []
        unresolved: list[str] = []
        for name in parsed.referenced_fields:
            match = index.get(name.casefold())
            if match is None or match.occurrence_id == occurrence.occurrence_id:
                # A name matching nothing is unresolved. A name matching the derived field
                # itself is not a dependency, and recording it would make every self-
                # referencing formula look circular.
                unresolved.append(name)
                continue
            if match.occurrence_id not in resolved_ids:
                resolved_ids.append(match.occurrence_id)
                resolved_components.append(match.source_component_id)

        complete = (
            parsed.parse_status is ExpressionParseStatus.PARSED
            and parsed.parsed_ast is not None
            and is_complete(parsed.parsed_ast)
        )
        if resolved_ids and complete and not unresolved:
            status = DerivationProvenanceStatus.RESOLVED
        elif resolved_ids:
            status = DerivationProvenanceStatus.PARTIALLY_RESOLVED
        else:
            status = DerivationProvenanceStatus.UNRESOLVED

        links.append(
            DerivedFromLink(
                derived_occurrence_id=occurrence.occurrence_id,
                derived_component_id=occurrence.source_component_id,
                source_occurrence_ids=tuple(resolved_ids),
                source_component_ids=tuple(resolved_components),
                unresolved_references=tuple(unresolved),
                original_expression=parsed.original_expression,
                normalised_expression=(
                    serialise(parsed.parsed_ast) if parsed.parsed_ast is not None else None
                ),
                parse_status=parsed.parse_status,
                parser_version=parsed.parser_version,
                evidence_status=status,
                derived_from_version=DERIVED_FROM_VERSION,
            )
        )

    return tuple(links)
