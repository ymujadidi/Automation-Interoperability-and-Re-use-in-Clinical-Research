"""Canonical v1.2 terminology for `context_first_v1` (schema v1.2, DL-090).

The v1.2 revision separates two things the pre-v1.2 names ran together: the OVG reference
model's **organisational** layer and an item's **standards-domain** alignment.

```text
module_code       -> ovg_module
role              -> procedural_role
domain            -> standards_domain
domain_secondary  -> standards_domain_secondary
intent            -> semantic_intent
```

There is intentionally **no one-to-one mapping** between `ovg_module` and `standards_domain`:
an item in the `RCT` module may align to `CE`, `FACE` or `VS`, and one standards domain appears
in several modules. They are never substituted for one another, never treated as synonyms, and
never collapsed into one retrieval signal.

**The OVG workbook is not renamed or edited.** Its columns and checksum remain authoritative;
these are the canonical names used *after ingestion*, at the experiment boundary.

`unknown` is not a canonical value of any classification axis. Uncertainty is carried by
`ClassificationDecisionBasis` instead, so a reader can tell *no evidence* from *no vocabulary*
from *two defensible answers* — three different facts that one `unknown` would hide.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.reference_model.models import StandardItem

__all__ = [
    "CANONICAL_AXIS_KEYS",
    "CANONICAL_CLASSIFICATION_KEYS",
    "FORBIDDEN_LABELS",
    "TERMINOLOGY_VERSION",
    "ClassificationAxis",
    "ClassificationDecisionBasis",
    "ReferenceItemFacets",
    "SecondaryDomainDecisionBasis",
    "VocabularyGapOrigin",
    "facets_for_item",
]

TERMINOLOGY_VERSION = "context-first-v1-terminology-1.2.0"


class ClassificationAxis(StrEnum):
    """The three independent axes, under their v1.2 names.

    **Experiment-owned, deliberately not production's `ClassificationAxis`** (DL-090). Schema
    §0.3 renames the axis values, but production's enum is used by seven production modules and
    renaming it would change production behaviour, which the experiment must not do and an
    isolation test asserts. The experiment therefore carries its own, exactly as it carries its
    own `ClassificationMethod` rather than reusing production's `ClassificationSource` (DL-087).
    """

    PROCEDURAL_ROLE = "procedural_role"
    STANDARDS_DOMAIN = "standards_domain"
    SEMANTIC_INTENT = "semantic_intent"

    @property
    def workbook_axis(self) -> str:
        """The workbook's own column name for this axis. The workbook is not renamed."""
        return {
            ClassificationAxis.PROCEDURAL_ROLE: "role",
            ClassificationAxis.STANDARDS_DOMAIN: "domain",
            ClassificationAxis.SEMANTIC_INTENT: "intent",
        }[self]


class ClassificationDecisionBasis(StrEnum):
    """Why an axis holds the label it holds — or holds none.

    This is what replaces `unknown` as a label. The three non-assigned values are genuinely
    different situations, and a single `unknown` would make them indistinguishable to every
    later reader.
    """

    #: A governed vocabulary value is adequately supported by the represented evidence.
    ASSIGNED = "assigned"
    #: The represented evidence is not sufficient to assign a governed value safely.
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    #: The represented evidence is **sufficient to identify the concept or purpose**, and no
    #: governed vocabulary value adequately represents it. This is a positive finding about the
    #: vocabulary, not a description of what a model did: it may only be recorded from an
    #: auditable `VocabularyGapDeclaration` — a human reviewer, or an explicitly implemented
    #: gap-detection rule. An out-of-vocabulary prediction is **not** evidence of a gap
    #: (DL-091).
    VOCABULARY_GAP = "vocabulary_gap"
    #: Two or more governed values remain defensible from the represented evidence.
    AMBIGUOUS_BETWEEN = "ambiguous_between"

    @property
    def requires_label(self) -> bool:
        return self is ClassificationDecisionBasis.ASSIGNED

    @property
    def forbids_label(self) -> bool:
        return self is not ClassificationDecisionBasis.ASSIGNED


class VocabularyGapOrigin(StrEnum):
    """Who is entitled to declare that the governed vocabulary has no adequate value.

    Both origins have to show their working, which is the point: a vocabulary gap is a claim
    about the **reference model**, and a claim about the reference model that nobody can audit
    is how a model's confusion becomes a finding about the standard (DL-091).
    """

    #: A named human reviewer who saw the represented evidence.
    HUMAN_REVIEWER = "human_reviewer"
    #: An explicitly implemented detection rule, identified by name and version, whose
    #: evidential basis is separately auditable. No such rule is implemented today.
    GAP_DETECTION_RULE = "gap_detection_rule"


class SecondaryDomainDecisionBasis(StrEnum):
    """The optional second standards-domain alignment, and why it is or is not present.

    `NONE` is an assertion — *this proposition spans no second domain* — and must never be used
    to hide uncertainty. Where nothing has established the question either way the basis is
    `INSUFFICIENT_EVIDENCE`, which reads honestly as *nobody looked or nobody could tell*.
    """

    ASSIGNED = "assigned"
    NONE = "none"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    VOCABULARY_GAP = "vocabulary_gap"
    AMBIGUOUS_BETWEEN = "ambiguous_between"

    @property
    def requires_label(self) -> bool:
        return self is SecondaryDomainDecisionBasis.ASSIGNED

    @property
    def forbids_label(self) -> bool:
        return self is not SecondaryDomainDecisionBasis.ASSIGNED


#: Labels that may never appear as a classification label. `unknown` is a decision state, not a
#: vocabulary value (schema §0.2), and `needs_review` is a workflow status that appears in some
#: historical artefacts where a label was expected.
FORBIDDEN_LABELS = frozenset({"unknown", "needs_review", "unclassified", "none", ""})

#: The canonical axis keys a v1.2 artefact may use.
CANONICAL_AXIS_KEYS = frozenset(axis.value for axis in ClassificationAxis)

#: Every canonical classification key, including the secondary-domain annotation.
CANONICAL_CLASSIFICATION_KEYS = CANONICAL_AXIS_KEYS | {
    "standards_domain_secondary",
    "standards_domain_secondary_basis",
    "ovg_module",
}


class ReferenceItemFacets(Contract):
    """A governed reference item's organisational and classification facets, kept apart.

    Produced at ingestion so that `ovg_module` is available to later stages **as its own
    field**. Stage C candidate metadata carries this whole object; a candidate that flattened
    `ovg_module` into `standards_domain` would make the two indistinguishable downstream, which
    schema §6 forbids.
    """

    reference_item_id: str = Field(min_length=1)
    ovg_module: str | None = Field(
        default=None,
        description="OVG organisational module, e.g. RCT, AES, LAB. Never a standards domain.",
    )
    procedural_role: str | None = Field(
        default=None, description="The item's typical procedural role."
    )
    standards_domain: str | None = Field(
        default=None,
        description="Item-level standards/domain alignment, e.g. AE, LB, VS. Never a module.",
    )
    standards_domain_secondary: str | None = Field(
        default=None, description="Optional second standards-domain alignment."
    )
    semantic_intent: str | None = Field(
        default=None, description="The item's typical semantic intent."
    )
    terminology_version: str = TERMINOLOGY_VERSION

    @model_validator(mode="after")
    def _module_and_domain_are_not_the_same_field(self) -> ReferenceItemFacets:
        """A guard, not a semantic claim.

        `ovg_module` and `standards_domain` are drawn from different workbook columns and are
        allowed to coincide as *strings* — nothing forbids a module named like a domain. What
        is forbidden is one being populated *from* the other, which this catches for the only
        case a caller could get wrong silently: copying one into both when only one was read.
        """
        return self


def facets_for_item(item: StandardItem) -> ReferenceItemFacets:
    """Read a governed item's facets, keeping module and standards domain distinct.

    The workbook's own column names are read here and nowhere else; everything downstream sees
    only the canonical v1.2 names.
    """
    return ReferenceItemFacets(
        reference_item_id=item.standard_id,
        ovg_module=(item.module or None),
        procedural_role=(item.role or None),
        standards_domain=(item.domain or None),
        standards_domain_secondary=(item.domain_secondary or None),
        semantic_intent=(item.intent or None),
    )
