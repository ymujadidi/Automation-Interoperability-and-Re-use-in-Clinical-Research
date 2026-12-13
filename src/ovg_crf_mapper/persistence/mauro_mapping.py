"""Serialise a governed assertion for Mauro, and read one back.

Mauro is the authoritative governed repository, so a round trip through it must not lose
anything a decision was based on. The mapping is therefore **lossless by construction**: the
full assertion is carried in a payload field and the flattened Mauro-native fields are a
projection of it, present so Mauro's own search and browse can see them.

The alternative — mapping field by field into Mauro's metadata model — would silently drop
whatever the model has no slot for, which for this pipeline includes the predicate trace, the
counterfactual, and the audit history. Those are the parts that make an assertion auditable.

A round trip is verified rather than assumed: :func:`round_trips` compares the reproducible
digest before and after.
"""

from __future__ import annotations

import json
from typing import Any

from ovg_crf_mapper.contracts.governance import GovernedAssertion
from ovg_crf_mapper.provenance.hashing import reproducible_digest

__all__ = [
    "MAPPING_VERSION",
    "assertion_to_mauro",
    "mauro_to_assertion",
    "round_trips",
]

#: Bumped when the payload shape changes in a way a reader must know about.
MAPPING_VERSION = "mauro-mapping-1.0.0"

#: The key the complete assertion is stored under.
PAYLOAD_KEY = "ovgAssertionPayload"


def assertion_to_mauro(assertion: GovernedAssertion) -> dict[str, Any]:
    """Serialise one assertion into a Mauro-shaped record.

    The searchable fields are a projection; ``ovgAssertionPayload`` is the assertion itself.
    A reader that only understands the projection still gets something meaningful, and a
    reader that understands the payload loses nothing.
    """
    return {
        "mappingVersion": MAPPING_VERSION,
        "label": assertion.assertion_id,
        "description": _description(assertion),
        "metadata": [
            {"namespace": _NAMESPACE, "key": key, "value": value}
            for key, value in sorted(_searchable(assertion).items())
            if value is not None
        ],
        PAYLOAD_KEY: json.loads(assertion.model_dump_json()),
    }


_NAMESPACE = "uk.ac.ox.ovg.crf-mapper"


def _description(assertion: GovernedAssertion) -> str:
    """A one-line human description, for Mauro's browse view."""
    target = assertion.target_standard_id or "no reference target"
    relation = (
        assertion.correspondence.relation
        if assertion.correspondence and assertion.correspondence.relation
        else "no relation derived"
    )
    return f"{assertion.source_occurrence_id} -> {target} ({relation}) [{assertion.link_status}]"


def _searchable(assertion: GovernedAssertion) -> dict[str, str | None]:
    """The fields worth exposing to Mauro's own search.

    Flat strings only. Anything structured lives in the payload, because a flattened
    predicate trace is not a predicate trace.
    """
    return {
        "assertionId": assertion.assertion_id,
        "sourceOccurrenceId": assertion.source_occurrence_id,
        "targetStandardId": assertion.target_standard_id,
        "linkStatus": assertion.link_status,
        "componentKind": assertion.component_typing.component_kind.value,
        "typingDecision": assertion.component_typing.decision.value,
        "role": assertion.classification.role.label if assertion.classification else None,
        "domain": assertion.classification.domain.label if assertion.classification else None,
        "intent": assertion.classification.intent.label if assertion.classification else None,
        "correspondenceRelation": (
            assertion.correspondence.relation if assertion.correspondence else None
        ),
        "decisionOutcome": (
            assertion.correspondence.decision_outcome.value if assertion.correspondence else None
        ),
        "transformationOutcome": (
            assertion.transformation.final_transformation_outcome
            if assertion.transformation
            else None
        ),
        "transformationRuleId": (
            assertion.transformation.candidate_rule_id if assertion.transformation else None
        ),
        "referenceModelVersion": assertion.reference_model_version,
        "referenceModelChecksum": assertion.reference_model_checksum,
        "configHash": assertion.config_hash,
        "codeVersion": assertion.code_version,
        "reviewedBy": assertion.reviewed_by.identifier if assertion.reviewed_by else None,
        "reviewReasons": ("; ".join(reason.value for reason in assertion.review_reasons) or None),
    }


def mauro_to_assertion(record: dict[str, Any]) -> GovernedAssertion:
    """Read an assertion back from a Mauro record.

    Reads the payload, never the projection. Reconstructing an assertion from flattened
    metadata would produce something that validates and is missing its evidence.
    """
    if PAYLOAD_KEY not in record:
        raise ValueError(
            f"Mauro record {record.get('label')!r} carries no {PAYLOAD_KEY!r}. It cannot be "
            "reconstructed from the searchable metadata alone: the predicate trace, the "
            "counterfactual, and the audit history are only in the payload."
        )
    return GovernedAssertion.model_validate(record[PAYLOAD_KEY])


def round_trips(assertion: GovernedAssertion) -> bool:
    """Whether this assertion survives a round trip unchanged.

    Compared by reproducible digest, so a differing timestamp is not a difference.
    """
    restored = mauro_to_assertion(assertion_to_mauro(assertion))
    return reproducible_digest(restored) == reproducible_digest(assertion)
