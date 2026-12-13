"""Retrieval signals, each computed and reported separately.

Plan Stage 7 is explicit that a combined score must retain its components. So every signal
returns its own value and its own evidence, and fusion happens once, at the end, over
values that remain individually inspectable.

Nothing here asserts a semantic relationship. A signal says "these look alike in this
specific way"; that is all it is entitled to say.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from ovg_crf_mapper.contracts.classification import ClassificationResult
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.normalisation.datatypes import CanonicalDatatype
from ovg_crf_mapper.normalisation.service import NormalisedOccurrence
from ovg_crf_mapper.retrieval.documents import ReferenceDocument, tokenise

__all__ = [
    "BM25_B",
    "BM25_K1",
    "SignalResult",
    "classification_compatibility",
    "datatype_compatibility",
    "exact_name_match",
    "lexical_scores",
    "pattern_match",
    "value_domain_compatibility",
]

#: Standard BM25 parameters. Widely used defaults, not tuned against this corpus.
BM25_K1 = 1.5
BM25_B = 0.75

_NORMALISE = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class SignalResult:
    """One signal's verdict for one source-candidate pair."""

    name: str
    score: float | None
    detail: str | None = None
    matched_terms: tuple[str, ...] = ()

    @property
    def contributed(self) -> bool:
        return self.score is not None and self.score > 0.0


def _source_text(occurrence: SourceOccurrence) -> str:
    parts = [
        occurrence.source_text_normalised or "",
        occurrence.source_description or "",
        (occurrence.source_component_id or "").replace("_", " "),
    ]
    return " ".join(part for part in parts if part)


def exact_name_match(occurrence: SourceOccurrence, document: ReferenceDocument) -> SignalResult:
    """Whether the source's own name or label equals a reference item's.

    Exact equality after normalisation only. A near miss is the lexical signal's business,
    and calling it exact would overstate it.
    """
    candidates = {
        _NORMALISE.sub(" ", (text or "").casefold()).strip()
        for text in (
            occurrence.source_text_normalised,
            (occurrence.source_component_id or "").replace("_", " "),
        )
    }
    hit = candidates & document.exact_names
    if not hit:
        return SignalResult(name="exact_name", score=0.0)
    return SignalResult(
        name="exact_name",
        score=1.0,
        detail="the source name or label equals the reference item's",
        matched_terms=tuple(sorted(hit)),
    )


def pattern_match(occurrence: SourceOccurrence, document: ReferenceDocument) -> SignalResult:
    """Whether a workbook match pattern fires on the source text.

    ``match_pattern_use`` is ``evidence_only`` throughout 1.7-RC1, so this is retrieval
    evidence and never a curated link. It can be excluded entirely by building documents
    without patterns.
    """
    if not document.patterns:
        return SignalResult(name="match_pattern", score=None, detail="no pattern authored")

    text = _source_text(occurrence)
    matched = [p.pattern for p in document.patterns if p.search(text)]
    if not matched:
        return SignalResult(name="match_pattern", score=0.0)
    return SignalResult(
        name="match_pattern",
        score=1.0,
        detail="a workbook match pattern fired; authoring evidence only",
        matched_terms=tuple(matched),
    )


def lexical_scores(
    occurrence: SourceOccurrence, documents: tuple[ReferenceDocument, ...]
) -> dict[str, SignalResult]:
    """Score every document against the source with field-weighted BM25.

    BM25 needs corpus statistics, so this scores all documents at once rather than one pair
    at a time. With 140 items that is cheap and avoids an index.
    """
    query = tokenise(_source_text(occurrence))
    if not query:
        return {
            document.standard_id: SignalResult(name="lexical", score=0.0) for document in documents
        }

    from ovg_crf_mapper.retrieval.documents import DOCUMENT_FIELDS

    lengths = [len(document.all_tokens) for document in documents]
    average_length = sum(lengths) / len(lengths) if lengths else 1.0
    total_documents = len(documents)

    frequency: Counter[str] = Counter()
    for document in documents:
        frequency.update(set(document.all_tokens))

    results: dict[str, SignalResult] = {}
    raw: dict[str, float] = {}
    matched_by_document: dict[str, list[str]] = {}

    for document in documents:
        score = 0.0
        matched: list[str] = []
        length = len(document.all_tokens) or 1
        for term in set(query):
            documents_with_term = frequency.get(term, 0)
            if documents_with_term == 0:
                continue
            idf = math.log(
                1 + (total_documents - documents_with_term + 0.5) / (documents_with_term + 0.5)
            )
            weighted_tf = sum(
                document.field_tokens.get(field_name, []).count(term) * weight
                for field_name, weight in DOCUMENT_FIELDS.items()
            )
            if weighted_tf <= 0:
                continue
            matched.append(term)
            denominator = weighted_tf + BM25_K1 * (
                1 - BM25_B + BM25_B * length / (average_length or 1)
            )
            score += idf * (weighted_tf * (BM25_K1 + 1)) / denominator
        raw[document.standard_id] = score
        matched_by_document[document.standard_id] = matched

    # Normalise to [0, 1] against the best score in this query, so the signal is comparable
    # across occurrences. The raw score is kept in the detail for audit.
    best = max(raw.values(), default=0.0)
    for standard_id, score in raw.items():
        results[standard_id] = SignalResult(
            name="lexical",
            score=(score / best) if best > 0 else 0.0,
            detail=f"bm25 raw {score:.4f}",
            matched_terms=tuple(sorted(matched_by_document[standard_id])),
        )
    return results


def datatype_compatibility(
    normalised: NormalisedOccurrence, document: ReferenceDocument
) -> SignalResult:
    """Whether the source's canonical datatype is compatible with the item's.

    Returns ``None`` — not zero — where either side is unknown. An unknown datatype is not
    an incompatible one, and scoring it zero would penalise a candidate for missing evidence.
    """
    reference = (document.item.datatype or "").strip().casefold()
    source = normalised.datatype.datatype

    if not reference or source is CanonicalDatatype.UNKNOWN:
        return SignalResult(
            name="datatype_compatibility",
            score=None,
            detail="datatype unknown on one side; not scored",
        )

    families: dict[str, set[CanonicalDatatype]] = {
        "string": {CanonicalDatatype.STRING, CanonicalDatatype.TEXT},
        "text": {CanonicalDatatype.STRING, CanonicalDatatype.TEXT},
        "integer": {CanonicalDatatype.INTEGER, CanonicalDatatype.DECIMAL},
        "decimal": {CanonicalDatatype.DECIMAL, CanonicalDatatype.INTEGER},
        "date": {CanonicalDatatype.DATE},
        "datetime": {CanonicalDatatype.DATETIME, CanonicalDatatype.DATE},
        "time": {CanonicalDatatype.TIME},
        "boolean": {CanonicalDatatype.BOOLEAN, CanonicalDatatype.CODED},
        "coded": {CanonicalDatatype.CODED, CanonicalDatatype.BOOLEAN},
    }
    permitted = families.get(reference)
    if permitted is None:
        return SignalResult(
            name="datatype_compatibility",
            score=None,
            detail=f"reference datatype {reference!r} is not in the compatibility table",
        )

    compatible = source in permitted
    return SignalResult(
        name="datatype_compatibility",
        score=1.0 if compatible else 0.0,
        detail=f"source {source.value} vs reference {reference}",
    )


def value_domain_compatibility(
    normalised: NormalisedOccurrence, document: ReferenceDocument
) -> SignalResult:
    """Whether the source's value domain looks compatible with the item's value set.

    Deliberately shallow. This is a retrieval feature; the real value-domain comparison is
    D4 at Stage 9, and anticipating it here would let a retrieval score do semantic work.
    """
    domain = normalised.response_domain
    value_set = (document.item.value_set or "").strip()
    if domain is None or not value_set:
        return SignalResult(
            name="value_domain_compatibility",
            score=None,
            detail="no value domain on one side; not scored",
        )

    # Only a cardinality signal: an enumerated source against an enumerated reference set.
    open_sets = {"OVG-VS-FREETEXT", "OVG-VS-NUMERIC", "OVG-VS-DATE", "OVG-VS-DATETIME"}
    enumerated_source = domain.cardinality > 0
    enumerated_reference = value_set not in open_sets
    return SignalResult(
        name="value_domain_compatibility",
        score=1.0 if enumerated_source == enumerated_reference else 0.0,
        detail=f"source cardinality {domain.cardinality} vs reference value set {value_set}",
    )


def classification_compatibility(
    classification: ClassificationResult | None, document: ReferenceDocument
) -> SignalResult:
    """How far the occurrence's axes agree with the reference item's.

    Only assigned axes count. An unclassified axis contributes nothing rather than counting
    as disagreement, and where no axis is assigned the signal is ``None``.
    """
    if classification is None:
        return SignalResult(
            name="classification_compatibility", score=None, detail="not classified"
        )

    comparisons = [
        (classification.role.label, document.item.role),
        (classification.domain.label, document.item.domain),
        (classification.intent.label, document.item.intent),
    ]
    assigned = [(source, reference) for source, reference in comparisons if source]
    if not assigned:
        return SignalResult(
            name="classification_compatibility", score=None, detail="no axis assigned"
        )

    agreements = sum(1 for source, reference in assigned if source == reference)
    return SignalResult(
        name="classification_compatibility",
        score=agreements / len(assigned),
        detail=f"{agreements}/{len(assigned)} assigned axes agree",
    )
