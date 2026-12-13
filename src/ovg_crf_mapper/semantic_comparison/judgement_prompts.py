"""One narrow question per dimension, built from that dimension's own evidence view.

There is deliberately **no generic adjudication prompt**. Each builder here starts from the
evidence view the deterministic comparator uses — :class:`ConceptEvidence` for D1,
:class:`ObservationSourceView` for D3, :class:`TemporalSourceView` for D5 — so the firewall
that keeps D4's value domain out of D1 and D7's axes out of D3 is the same firewall in both
layers. A provider cannot be shown something the rules were not allowed to look at.

**When assistance may be asked at all** is as important as what it is asked. Two gates:

* **D5 and D6 keep deterministic parsing as primary**, and assistance is invoked only where
  human-readable evidence *exists* and the parser could not interpret it. A source with no
  temporal wording is not an opportunity for a model — it is a source with no temporal
  wording.
* **Absent evidence is never reconstructed.** An OpenClinica package supplied without its
  Rule/RuleAssignment files leaves ``applicability_evidence_status = not_available``, and
  :func:`d6_assistance_eligible` returns False for it. Missing rule material stays missing.
"""

from __future__ import annotations

from ovg_crf_mapper.contracts.enums import ApplicabilityEvidenceStatus, DimensionId
from ovg_crf_mapper.provenance.hashing import hash_mapping
from ovg_crf_mapper.reference_model.models import StandardItem
from ovg_crf_mapper.semantic_comparison.d1_cache import reference_digest, source_digest
from ovg_crf_mapper.semantic_comparison.d1_evidence import ConceptEvidence
from ovg_crf_mapper.semantic_comparison.d3_observation import ObservationSourceView
from ovg_crf_mapper.semantic_comparison.d5_temporal import TemporalSourceView
from ovg_crf_mapper.semantic_comparison.judgement import JudgementRequest

__all__ = [
    "build_d1_request",
    "build_d3_request",
    "build_d5_request",
    "build_d6_request",
    "d5_assistance_eligible",
    "d6_assistance_eligible",
]

_D1_QUESTION = (
    "Do the source field and the reference item record the same proposition? Answer only "
    "about the concept. Do not consider value domains, timing, applicability, subject or "
    "usage context: other dimensions compare those, and repeating one here counts the same "
    "difference twice. If concept identity is not established by the text you are given, "
    "answer 'unknown'."
)

_D3_QUESTION = (
    "Do the source field and the reference item establish the value in a compatible "
    "observation mode — that is, is the value produced the same way (measured, "
    "self-reported, clinician-assessed, calculated, administrative)? Answer only about how "
    "the value comes to be recorded. The field's clinical role, subject-matter domain, "
    "purpose, timing and applicability are other dimensions' questions and must not affect "
    "this one. If the method of observation is not established by the text you are given, "
    "answer 'unknown'."
)

_D5_QUESTION = (
    "Does the source field describe the same temporal frame as the reference item — the same "
    "period or point in time, measured from the same event? Answer only about time. If the "
    "period, or the event it is measured from, is not established by the text you are given, "
    "answer 'unknown'."
)

_D6_QUESTION = (
    "Does the source field apply in the same circumstances as the reference item, more "
    "narrowly, or differently? Answer only about when the field is collected. Do not treat "
    "absence of a stated condition as evidence that there is none. If the circumstances are "
    "not established by the text you are given, answer 'unknown'."
)


def _base(
    dimension: DimensionId,
    *,
    question: str,
    evidence: dict[str, str],
    permitted: frozenset[str],
    occurrence_id: str,
    item: StandardItem,
    source_key: str,
    scientific_policy_hash: str,
) -> JudgementRequest:
    return JudgementRequest(
        dimension=dimension,
        permitted_states=tuple(sorted(permitted)),
        evidence={name: value for name, value in evidence.items() if value},
        question=question,
        occurrence_id=occurrence_id,
        standard_id=item.standard_id,
        source_digest=source_key,
        reference_digest=reference_digest(item),
        scientific_policy_hash=scientific_policy_hash or "policy-hash-not-supplied",
    )


def build_d1_request(
    evidence: ConceptEvidence,
    *,
    permitted: frozenset[str],
    item: StandardItem,
    scientific_policy_hash: str,
) -> JudgementRequest:
    """The D1 question, over the Stage 16 concept view and nothing else."""
    return _base(
        DimensionId.D1,
        question=_D1_QUESTION,
        evidence={
            "source_question_text": evidence.source.question_text or "",
            "source_description": evidence.source.description or "",
            "source_instruction": evidence.source.instruction or "",
            "reference_preferred_label": evidence.preferred_label,
            "reference_canonical_name": evidence.canonical_name,
            "reference_definition": evidence.definition,
            "reference_item_kind": evidence.item_kind,
        },
        permitted=permitted,
        occurrence_id=evidence.source.occurrence_id,
        item=item,
        source_key=source_digest(evidence.source),
        scientific_policy_hash=scientific_policy_hash,
    )


def build_d3_request(
    view: ObservationSourceView,
    *,
    permitted: frozenset[str],
    item: StandardItem,
    scientific_policy_hash: str,
) -> JudgementRequest:
    """The D3 question: production evidence on the source, observation mode on the reference.

    The reference item's *definition* is included because it is how the workbook describes
    what the item records, and a mode is not interpretable without it. Its role, domain,
    intent, value set, temporal frame and applicability are not included, because those are
    the inputs that must never decide D3.
    """
    return _base(
        DimensionId.D3,
        question=_D3_QUESTION,
        evidence={
            "source_question_text": view.question_text or "",
            "source_description": view.description or "",
            "source_instruction": view.instruction or "",
            "source_platform_field_type": view.native_field_type or "",
            "source_is_calculated_field": str(view.interaction.value),
            "source_derivation_expression": view.derivation_quote or "",
            "source_unit": view.unit_quote or "",
            "reference_observation_mode": item.observation_mode or "",
            "reference_preferred_label": item.preferred_label,
            "reference_definition": item.definition,
        },
        permitted=permitted,
        occurrence_id=view.occurrence_id,
        item=item,
        source_key=hash_mapping(
            {
                "question_text": view.question_text,
                "description": view.description,
                "instruction": view.instruction,
                "native_field_type": view.native_field_type,
                "interaction": view.interaction.value,
                "derivation": view.derivation_quote,
                "unit": view.unit_quote,
            }
        ),
        scientific_policy_hash=scientific_policy_hash,
    )


def build_d5_request(
    view: TemporalSourceView,
    *,
    permitted: frozenset[str],
    item: StandardItem,
    scientific_policy_hash: str,
) -> JudgementRequest:
    """The D5 question, over temporal wording and the reference item's declared frame."""
    return _base(
        DimensionId.D5,
        question=_D5_QUESTION,
        evidence={
            "source_question_text": view.question_text or "",
            "source_description": view.description or "",
            "source_instruction": view.instruction or "",
            "source_section_heading": view.section or "",
            "source_repeat_context": view.repeat_context or "",
            "reference_temporal_frame": item.temporal_frame or "",
            "reference_temporal_reference": item.temporal_reference or "",
            "reference_preferred_label": item.preferred_label,
        },
        permitted=permitted,
        occurrence_id=view.occurrence_id,
        item=item,
        source_key=hash_mapping(
            {
                "question_text": view.question_text,
                "description": view.description,
                "instruction": view.instruction,
                "section": view.section,
                "repeat_context": view.repeat_context,
            }
        ),
        scientific_policy_hash=scientific_policy_hash,
    )


def build_d6_request(
    *,
    occurrence_id: str,
    source_expression: str | None,
    evidence_status: ApplicabilityEvidenceStatus,
    permitted: frozenset[str],
    item: StandardItem,
    scientific_policy_hash: str,
) -> JudgementRequest:
    """The D6 question, over two *represented* condition statements.

    The source's gating expression verbatim and the reference item's applicability sentence.
    The evidence status travels with them so the answer is given in the light of what was
    actually looked at.
    """
    return _base(
        DimensionId.D6,
        question=_D6_QUESTION,
        evidence={
            "source_applicability_expression": source_expression or "",
            "source_applicability_evidence_status": evidence_status.value,
            "reference_applicability": item.applicability or "",
            "reference_preferred_label": item.preferred_label,
        },
        permitted=permitted,
        occurrence_id=occurrence_id,
        item=item,
        source_key=hash_mapping(
            {"expression": source_expression, "evidence_status": evidence_status.value}
        ),
        scientific_policy_hash=scientific_policy_hash,
    )


#: The shortest run of temporal-looking text worth asking about. Below this there is nothing
#: for a reader to interpret, so there is nothing for a model to interpret either.
_MINIMUM_INTERPRETABLE = 12


def d5_assistance_eligible(view: TemporalSourceView | None, item: StandardItem) -> tuple[bool, str]:
    """Whether a D5 question may be asked, and why not where it may not.

    Assistance is for evidence that **exists and was not interpretable**, never for evidence
    that is absent. A field with no text carries no temporal statement, and asking a model
    about it would be asking it to invent one.
    """
    if view is None:
        return False, "no temporal view was supplied for this occurrence"
    if not (item.temporal_frame or "").strip():
        return False, "the reference item declares no temporal frame to compare against"
    represented = " ".join(
        part
        for part in (view.question_text, view.description, view.instruction, view.section)
        if part
    ).strip()
    if len(represented) < _MINIMUM_INTERPRETABLE:
        return False, (
            "the source carries no human-readable text from which a temporal frame could be "
            "read; assistance is for evidence that exists and was not interpretable"
        )
    return True, ""


def d6_assistance_eligible(
    *,
    source_expression: str | None,
    evidence_status: ApplicabilityEvidenceStatus,
    item: StandardItem,
) -> tuple[bool, str]:
    """Whether a D6 question may be asked, and why not where it may not.

    The rule that matters: ``not_available`` means the rule artefacts were never supplied.
    That is missing evidence, and missing evidence is not an inference opportunity — asking a
    model to guess whether an unseen OpenClinica RuleAssignment gates a field is exactly the
    reconstruction this stage forbids.
    """
    if evidence_status is ApplicabilityEvidenceStatus.NOT_AVAILABLE:
        return False, (
            "the source's applicability rule material was not supplied "
            f"({evidence_status.value}); missing evidence stays missing and is never "
            "reconstructed by a model"
        )
    represented_source = bool((source_expression or "").strip())
    represented_reference = bool((item.applicability or "").strip())
    if not (represented_source or represented_reference):
        return False, "neither side states a condition, so there is nothing to interpret"
    return True, ""
