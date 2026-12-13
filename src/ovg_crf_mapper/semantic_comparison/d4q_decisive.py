"""D4q — is a value-domain incompatibility decisive?

D4q runs only where D4 is ``incompatible``; the orchestrator enforces that, and the trigger
state is recorded on the assessment. The question it asks is narrow: **does this particular
incompatibility prevent the source from expressing the reference proposition at all?**

A blanket rule is forbidden and would be wrong. "Different datatype" and "different code set"
are the two most common incompatibilities and neither is decisive on its own — a REDCap
``yesno`` field and ``OVG-VS-YESNO`` differ in coding and mean the same thing.

**So the decision is made from the workbook's own transformation rules.** ``Transformation_Rules``
declares, for each governed transformation, its kind, whether it loses information, its status
and its preconditions. That is represented evidence about whether a safe bridge exists, and it
is the framework's own answer rather than this module's:

* an incompatibility no governed rule could bridge in principle — incommensurable physical
  units → **yes**, decisive;
* an **active, lossless** governed normalisation whose declared target is this reference value
  set, and whose stated precondition is checkable and met from represented evidence →
  **no**;
* anything whose resolution depends on a precondition that is not established — a protocol
  threshold, a dictionary version, a reviewed mapping, a grouping rule covering every source
  category → **unknown**.

**D4q neither creates nor approves a transformation.** It observes that the framework already
governs one, and records which. Assessing whether that transformation is executable for this
pair is Stage 11's job and happens separately; nothing here writes a transformation, and
nothing here makes one executable.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.states import Conclusion

__all__ = [
    "D4Q_COMPARATOR_VERSION",
    "D4qDecision",
    "ValueDomainFinding",
    "ValueDomainMismatch",
    "decide_d4q",
]

#: Bumped when the decision rules change. Part of the scientific policy.
D4Q_COMPARATOR_VERSION = "d4q-decisive-mismatch-1.1.0"


class ValueDomainMismatch(StrEnum):
    """Why D4 concluded incompatible. Passed forward, not re-derived.

    This is a **governed** dependency, not a leak: the workbook makes D4q conditional on D4,
    and the orchestrator records the trigger state on every assessment. What travels is the
    *shape* of the mismatch, which is what deciding decisiveness needs; D4's verdict is not
    copied into D4q's answer.
    """

    DATATYPE_FAMILY = "datatype_family"
    UNIT_DIMENSION = "unit_dimension"
    VALUE_SET_DISJOINT = "value_set_disjoint"
    VALUE_SET_PARTIAL_OVERLAP = "value_set_partial_overlap"
    #: D4 was incompatible for a reason this module was not told. Never decided.
    UNSPECIFIED = "unspecified"


@dataclass(frozen=True)
class D4qDecision:
    """Whether the incompatibility is decisive, and on what evidence."""

    conclusion: Conclusion
    reason: str
    rule_id: str | None = None
    evidence: tuple[EvidencePointer, ...] = ()
    missing_information: tuple[str, ...] = ()
    #: Governed rules consulted, by id. The audit handle for "which rule said so".
    governed_rules: tuple[str, ...] = ()
    comparator_version: str = D4Q_COMPARATOR_VERSION


@dataclass(frozen=True)
class ValueDomainFinding:
    """What D4 established, in the shape D4q needs.

    Built by D4 and carried on its outcome, so D4q reads facts rather than re-deriving them
    from evidence it should not be looking at twice.
    """

    mismatch: ValueDomainMismatch = ValueDomainMismatch.UNSPECIFIED
    source_datatype: str | None = None
    reference_datatype: str | None = None
    source_unit_dimension: str | None = None
    reference_unit_dimension: str | None = None
    reference_value_set: str | None = None
    #: The platform's own field type, needed to check a governed rule's precondition — TR-001
    #: is conditioned on "the standard REDCap yesno encoding", which is a fact about the field
    #: type and not about the labels.
    source_native_field_type: str | None = None
    shared_labels: int = 0
    source_labels: int = 0
    reference_labels: int = 0


#: Rule statuses that may be relied on. A rule whose boundary is not frozen is a candidate,
#: not a governed answer, and must not settle a dimension.
_USABLE_STATUS = frozenset({"active"})

#: Platform field types whose coding is the platform's own standard yes/no encoding. Named
#: here because TR-001's precondition is stated in exactly those terms.
_STANDARD_YESNO_TYPES = frozenset({"yesno", "truefalse"})


def _rules_targeting(model: LoadedReferenceModel, value_set: str | None) -> tuple[object, ...]:
    if not value_set:
        return ()
    return tuple(
        rule
        for rule in model.transformation_rules
        if value_set.casefold() in (rule.target or "").casefold()
    )


def decide_d4q(finding: ValueDomainFinding, *, model: LoadedReferenceModel) -> D4qDecision:
    """Decide whether this value-domain incompatibility prevents correspondence."""
    if finding.mismatch is ValueDomainMismatch.UNSPECIFIED:
        return D4qDecision(
            conclusion=Conclusion.UNKNOWN,
            reason=(
                "D4 reported an incompatibility without recording its shape, so whether it is "
                "decisive cannot be assessed"
            ),
            missing_information=("the shape of the value-domain incompatibility",),
        )

    # -- D4q-R01: incommensurable units --------------------------------------------------
    if finding.mismatch is ValueDomainMismatch.UNIT_DIMENSION:
        return D4qDecision(
            conclusion=Conclusion.YES,
            rule_id="D4q-R01",
            reason=(
                f"the source records a {finding.source_unit_dimension} quantity and the "
                f"reference item a {finding.reference_unit_dimension} one. No transformation "
                "converts between physical dimensions, and none is governed: the source cannot "
                "express the reference item's value at all"
            ),
            evidence=(
                EvidencePointer(
                    side="reference",
                    attribute="unit",
                    quote=finding.reference_unit_dimension,
                ),
            ),
        )

    # -- D4q-R02: value sets sharing no *spelling* --------------------------------------
    if finding.mismatch is ValueDomainMismatch.VALUE_SET_DISJOINT:
        # Not decisive, and an earlier version of this rule that said otherwise confused
        # string disjointness with semantic disjointness (DL-072, defect 3). TR-002 maps **by
        # label meaning, not by numeric code**, and its precondition is that both labels are
        # "present and unambiguous" — not that they are spelled the same. "Examined - no
        # abnormalities" and "Normal" share no characters and may denote the same category.
        return D4qDecision(
            conclusion=Conclusion.UNKNOWN,
            rule_id="D4q-R02",
            reason=(
                f"the source's {finding.source_labels} value labels and the reference item's "
                f"{finding.reference_labels} share no spelling. That is not the same as sharing "
                "no meaning: the workbook's label-mapping rule (TR-002) maps by label meaning "
                "and requires only that both labels be present and unambiguous. Whether these "
                "categories denote the same things is not established by anything represented"
            ),
            evidence=(
                EvidencePointer(
                    side="reference", attribute="value_set", quote=finding.reference_value_set
                ),
            ),
            missing_information=(
                "an adjudicator's finding on whether the source's category labels denote the "
                "same categories as the reference value set's, which no represented evidence "
                "settles",
            ),
            governed_rules=("TR-002",),
        )

    # -- D4q-R03: a governed lossless normalisation whose precondition is met -------------
    for rule in _rules_targeting(model, finding.reference_value_set):
        status = str(getattr(rule, "rule_status", "")).strip().casefold()
        loss = str(getattr(rule, "information_loss", "")).strip().casefold()
        rule_id = str(getattr(rule, "rule_id", ""))
        if status not in _USABLE_STATUS or loss != "no":
            continue
        native = (finding.source_native_field_type or "").strip().casefold()
        if (
            native
            and native in _STANDARD_YESNO_TYPES
            and "yesno" in (finding.reference_value_set or "").casefold()
        ):
            return D4qDecision(
                conclusion=Conclusion.NO,
                rule_id="D4q-R03",
                reason=(
                    f"the source field is the platform's standard {native!r} encoding and the "
                    f"reference value set is {finding.reference_value_set!r}. Governed rule "
                    f"{rule_id} normalises exactly that, loses no information and is active, "
                    "so the coding difference does not prevent the source from expressing the "
                    "reference proposition. D4q records that a governed rule exists; it "
                    "neither creates nor approves one, and executability is assessed separately"
                ),
                evidence=(
                    EvidencePointer(
                        side="reference",
                        attribute="transformation_rule",
                        quote=f"{rule_id}: {getattr(rule, 'rule', '')}"[:160],
                        locator=rule_id,
                    ),
                ),
                governed_rules=(rule_id,),
            )

    # -- D4q-R04: partial overlap depends on a grouping that covers every category --------
    if finding.mismatch is ValueDomainMismatch.VALUE_SET_PARTIAL_OVERLAP:
        unmapped = max(finding.source_labels - finding.shared_labels, 0)
        return D4qDecision(
            conclusion=Conclusion.UNKNOWN,
            rule_id="D4q-R04",
            reason=(
                f"{unmapped} of the source's {finding.source_labels} value labels have no "
                "reference counterpart. Whether that is decisive depends on a governed "
                "grouping or collapse rule covering every source category, which every such "
                "rule in the workbook states as a precondition and which nothing represented "
                "establishes for this pair"
            ),
            evidence=(
                EvidencePointer(
                    side="reference", attribute="value_set", quote=finding.reference_value_set
                ),
            ),
            missing_information=(
                "a governed grouping rule covering every source category, or an adjudicator's "
                "finding that the unmapped categories carry no information the reference item "
                "needs",
            ),
            governed_rules=tuple(
                str(getattr(rule, "rule_id", ""))
                for rule in model.transformation_rules
                if str(getattr(rule, "transform_kind", "")).casefold() == "derivation"
            )[:3],
        )

    # -- D4q-R05: a datatype-family mismatch, absent a governed bridge --------------------
    return D4qDecision(
        conclusion=Conclusion.UNKNOWN,
        rule_id="D4q-R05",
        reason=(
            f"the source datatype {finding.source_datatype!r} and the reference datatype "
            f"{finding.reference_datatype!r} belong to different families. Whether that is "
            "decisive depends on a governed conversion whose preconditions are met — the "
            "workbook's text-to-terminology rules require a dictionary version and a reviewed "
            "mapping to be created — and none of that is established here. A datatype "
            "difference is not decisive on its own"
        ),
        evidence=(
            EvidencePointer(
                side="reference", attribute="datatype", quote=finding.reference_datatype
            ),
        ),
        missing_information=(
            "a governed conversion between these datatype families whose preconditions are "
            "established for this pair",
        ),
    )
