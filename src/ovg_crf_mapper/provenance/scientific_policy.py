"""The scientific-policy hash: every accepted reading that could change a result.

A configuration hash covers thresholds and file paths. It does not cover the *scientific*
readings — how a gating expression is interpreted, when a subject may be resolved from usage
context, which sentence counts as a generic scope. Those live in versioned policy constants
scattered across the stages that own them, and every one of them can change an answer.

A batch may only be reused when this hash is unchanged, alongside the input checksum, the
reference-model checksum, the stage version and the config hash. Without it, changing DL-049a's
markers would silently reuse D6 assessments made under the previous reading — the one failure
mode that would be invisible in a run manifest and fatal to an audit.

The constants are imported from the modules that own them rather than restated here. A copy
would drift, and a drifted policy hash is worse than none: it would certify staleness.
"""

from __future__ import annotations

from ovg_crf_mapper.classification.occurrence_context import CONTEXT_POLICY_VERSION
from ovg_crf_mapper.correspondence.flags import FLAG_POLICY_VERSION
from ovg_crf_mapper.expressions.semantics import APPLICABILITY_POLICY_VERSION
from ovg_crf_mapper.provenance.derived_from import DERIVED_FROM_VERSION
from ovg_crf_mapper.provenance.hashing import hash_mapping
from ovg_crf_mapper.scope.clinical_routing import SCOPE_ROUTING_VERSION
from ovg_crf_mapper.semantic_comparison.d1_service import d1_component_versions
from ovg_crf_mapper.semantic_comparison.d3_observation import D3_COMPARATOR_VERSION
from ovg_crf_mapper.semantic_comparison.d4_value_domains import D4_VALUE_DOMAIN_VERSION
from ovg_crf_mapper.semantic_comparison.d4q_decisive import D4Q_COMPARATOR_VERSION
from ovg_crf_mapper.semantic_comparison.d5_temporal import D5_COMPARATOR_VERSION
from ovg_crf_mapper.semantic_comparison.d6_constraints import D6_CONSTRAINT_VERSION
from ovg_crf_mapper.semantic_comparison.judgement import (
    JUDGEMENT_PROMPT_VERSION,
    JUDGEMENT_SCHEMA_VERSION,
)
from ovg_crf_mapper.semantic_comparison.judgement_router import ASSISTANCE_ROUTER_VERSION
from ovg_crf_mapper.semantic_comparison.reference_applicability import (
    REFERENCE_APPLICABILITY_POLICY_VERSION,
)
from ovg_crf_mapper.semantic_comparison.subject_resolution import SUBJECT_POLICY_VERSION
from ovg_crf_mapper.transformations.outcomes import TRANSFORMATION_POLICY_VERSION

__all__ = [
    "SCIENTIFIC_POLICY_SET_VERSION",
    "STAGE_POLICY_SCOPE",
    "scientific_policy_hash",
    "scientific_policy_hash_for",
    "scientific_policy_versions",
]

#: Bumped when a policy joins or leaves the set below — not when one of them changes value.
#: Distinguishing the two matters: a new policy appearing is a change to what is *governed*,
#: and a reader comparing two hashes should be able to tell which kind of change happened.
SCIENTIFIC_POLICY_SET_VERSION = "scientific-policy-set-1.6.0"


def scientific_policy_versions() -> dict[str, str]:
    """Every accepted scientific reading in force, by name.

    Recorded in the run manifest in full, not only as a hash: a curator comparing two runs
    needs to see *which* reading differed, and a hash alone cannot tell them.
    """
    return {
        "set_version": SCIENTIFIC_POLICY_SET_VERSION,
        # DL-048: how a platform gating expression is read.
        "applicability": APPLICABILITY_POLICY_VERSION,
        # DL-049a: how the reference model's applicability prose is classified.
        "reference_applicability": REFERENCE_APPLICABILITY_POLICY_VERSION,
        # DL-054: when a subject may be resolved from usage context.
        "subject_resolution": SUBJECT_POLICY_VERSION,
        # DL-051 and DL-053: role precedence and the prior-vaccination suppression.
        "occurrence_context": CONTEXT_POLICY_VERSION,
        # DL-001: the derived correspondence flags.
        "correspondence_flags": FLAG_POLICY_VERSION,
        # DL-083 and DL-084: whether the clinical catalogue is searched for a field at all.
        "clinical_scope_routing": SCOPE_ROUTING_VERSION,
        # DL-085: which of the workbook's five transformation outcomes a candidate rule and
        # its preconditions have earned.
        "transformation_outcomes": TRANSFORMATION_POLICY_VERSION,
        # DL-086: how a calculated field's dependencies are resolved into derivedFrom links.
        "derived_from_provenance": DERIVED_FROM_VERSION,
        # DL-063 to DL-066: the D1 concept comparator and the rules it applies. Both are
        # listed: the layering and the rules can change independently, and a curator
        # comparing two runs needs to see which one did.
        **{f"d1_{name}": version for name, version in d1_component_versions().items()},
        # DL-068 to DL-071: the Stage 17 dimension comparators. Each is listed separately
        # because each can change on its own, and a curator comparing two runs needs to see
        # which reading moved rather than only that something did.
        "d3_observation_mode": D3_COMPARATOR_VERSION,
        "d5_temporal_frame": D5_COMPARATOR_VERSION,
        "d6_constraint_logic": D6_CONSTRAINT_VERSION,
        "d4q_decisive_mismatch": D4Q_COMPARATOR_VERSION,
        # DL-078: enumerated value domains. Bumping this invalidates the batches assessed
        # under the previous reading, and only those.
        "d4_value_domains": D4_VALUE_DOMAIN_VERSION,
        # DL-074 to DL-076: model-assisted judgement. The prompt and schema versions are here
        # as well as in each cache key, because a change to either changes what the pipeline
        # asked and therefore what its answers mean.
        "judgement_router": ASSISTANCE_ROUTER_VERSION,
        "judgement_prompts": JUDGEMENT_PROMPT_VERSION,
        "judgement_schema": JUDGEMENT_SCHEMA_VERSION,
    }


def scientific_policy_hash() -> str:
    """One hash over every accepted reading. Part of a batch's reuse key."""
    return hash_mapping(scientific_policy_versions())


#: Which accepted readings each batched stage actually depends on.
#:
#: **Cumulative along the chain.** A stage's scope includes every reading its own work uses
#: *and* every reading its upstream stages use, because a batch is computed from the committed
#: outputs of the stages before it. Scoping `derive` to `correspondence_flags` alone would let
#: it keep an output derived from an assessment that has since been recomputed — a stale result
#: wearing a fresh key, which is worse than recomputing too much.
#:
#: The point of the scoping is the other direction: a change to a **comparator** reading now
#: invalidates `assess` and what follows it, and leaves `normalise`, `type`, `classify`,
#: `retrieve` and `coverage` untouched. Before Stage 19 every policy change invalidated every
#: stage, so correcting D4 would have meant re-importing and re-retrieving a whole corpus to
#: change one dimension.
_UPSTREAM: tuple[str, ...] = ("applicability",)
_CLASSIFICATION: tuple[str, ...] = (*_UPSTREAM, "occurrence_context")
#: Scope routing runs after classification and before retrieval, so it invalidates retrieval
#: and everything downstream of it while leaving normalisation, typing and classification
#: reusable (DL-084).
_RETRIEVAL: tuple[str, ...] = (*_CLASSIFICATION, "clinical_scope_routing")
_COMPARISON: tuple[str, ...] = (
    *_RETRIEVAL,
    "reference_applicability",
    "subject_resolution",
    "d1_comparator",
    "d1_rules",
    "d1_evidence_view",
    "d1_learned_interface",
    "d1_features",
    "d1_prompt_schema",
    "d3_observation_mode",
    "d5_temporal_frame",
    "d6_constraint_logic",
    "d4q_decisive_mismatch",
    "d4_value_domains",
    "judgement_router",
    "judgement_prompts",
    "judgement_schema",
)
_CORRESPONDENCE: tuple[str, ...] = (
    *_COMPARISON,
    "correspondence_flags",
    "transformation_outcomes",
    "derived_from_provenance",
)

STAGE_POLICY_SCOPE: dict[str, tuple[str, ...]] = {
    "normalise": _UPSTREAM,
    "type": _UPSTREAM,
    "classify": _CLASSIFICATION,
    "retrieve": _RETRIEVAL,
    "coverage": _RETRIEVAL,
    "assess": _COMPARISON,
    "derive": _CORRESPONDENCE,
    "transform": _CORRESPONDENCE,
}


def scientific_policy_hash_for(stage: str, versions: dict[str, str] | None = None) -> str:
    """The policy hash a given batched stage's reuse key should carry.

    A stage this module has no scope for gets the **whole** policy, which is the conservative
    answer: an unrecognised stage is one whose dependencies nobody has thought about, and
    recomputing it unnecessarily costs time where reusing it wrongly costs correctness.

    ``set_version`` is deliberately not hashed. It changes only when a reading joins or leaves
    the set, and both of those already change the scope of every stage that uses the reading —
    so including it would invalidate every stage for a change that affects one.
    """
    in_force = versions if versions is not None else scientific_policy_versions()
    scope = STAGE_POLICY_SCOPE.get(stage)
    if scope is None:
        return hash_mapping({k: v for k, v in in_force.items() if k != "set_version"})
    return hash_mapping({name: in_force[name] for name in sorted(scope) if name in in_force})
