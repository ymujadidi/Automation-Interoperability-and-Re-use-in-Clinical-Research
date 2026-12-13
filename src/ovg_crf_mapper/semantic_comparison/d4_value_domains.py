"""D4 enumerated value domains: what label comparison can and cannot establish.

**The defect this module corrects (DL-077).** The previous comparator concluded
``incompatible`` when two enumerated value sets shared no label *string*. That inference does
not hold. Literal label difference establishes **lexical** difference; it says nothing about
whether the two domains can express compatible values. Source categories reading

    Examined - no abnormalities / Examined - non-clinically significant abnormalities

share no character with a reference set reading ``Normal; Abnormal; Not done`` and plainly do
not share zero *meanings*.

The workbook says so itself. **TR-002** maps "by LABEL, not numeric code", with the precondition
that both labels be "present and unambiguous" — not that they be spelled the same. So the old
rule answered a different question from the one the framework poses.

**The principle now enforced:**

    string-disjoint value labels alone MUST NOT imply D4 = incompatible

**What this module does *not* do.** No synonym inference, no embeddings, no fuzzy matching, no
generative judgement. A mapping between two differently-spelled labels is used only where the
workbook **publishes** it. Where the framework is silent, so is the comparator: the answer is
``unknown`` with the missing mapping named, not a guess in either direction.

**The four ways a relation can be established**

===========================================  =====================================
Evidence                                     Conclusion
===========================================  =====================================
labels identical under canonical comparison  the existing deterministic relation
a governed mapping makes them identical,     the existing deterministic relation,
a subset, or a superset                      with the rules used recorded
a governed rule declares the two domains     ``incompatible``
cannot be safely bridged
only the fact that the strings differ        **``unknown``**
===========================================  =====================================

``incompatible`` therefore survives exactly one route from label comparison: a governed
declaration. Everything else that used to reach it now abstains.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel
from ovg_crf_mapper.semantic_comparison.d4q_decisive import ValueDomainMismatch
from ovg_crf_mapper.semantic_comparison.states import Conclusion

__all__ = [
    "D4_VALUE_DOMAIN_VERSION",
    "GovernedDisjointness",
    "GovernedValueEvidence",
    "GovernedValueMapping",
    "ValueSetComparison",
    "build_governed_value_evidence",
    "compare_value_sets",
    "normalise_label",
]

#: Bumped by Stage 19. Part of the scientific policy, so the correction invalidates the batches
#: assessed under the previous reading — and only those.
D4_VALUE_DOMAIN_VERSION = "d4-value-domain-1.1.0"

#: Rule statuses that may settle a dimension. A rule whose boundary is not frozen is a
#: candidate, not a governed answer.
_USABLE_STATUS = frozenset({"active"})

#: ``A -> B`` pairs in a rule's own text, separated by ``;``. An exact reading of what the
#: workbook wrote, not a parse of prose: a rule with no such pairs contributes no mapping.
_EXPLICIT_PAIR = re.compile(r"([^;>]+?)\s*->\s*([^;.]+)")


def normalise_label(label: str) -> str:
    """The canonical comparison form of one value label.

    Whitespace collapsed and case folded, and nothing else. Deliberately not stemming,
    punctuation-stripping or token-sorting: each of those would start deciding that two
    differently-written labels mean the same thing, which is precisely the judgement this
    module refuses to make on its own authority.
    """
    return " ".join(label.split()).casefold()


@dataclass(frozen=True)
class GovernedValueMapping:
    """An explicit label-to-label mapping the workbook publishes.

    Read from ``Transformation_Rules``: a rule whose target names a value-set id and whose own
    text states ``A -> B`` pairs. That is the framework telling us what these labels mean in
    terms of that value set — not this module inferring it.
    """

    rule_id: str
    target_value_set: str
    #: Normalised source label -> normalised reference label.
    pairs: Mapping[str, str]
    information_loss: str
    rule_status: str

    @property
    def lossless(self) -> bool:
        return self.information_loss.strip().casefold() == "no"

    def apply(self, labels: set[str]) -> tuple[set[str], tuple[str, ...]]:
        """Rewrite the labels this mapping covers; leave the rest alone.

        Returns the rewritten set and the labels that were actually translated, so the
        evidence can say which part of the answer rested on the mapping.
        """
        translated: list[str] = []
        out: set[str] = set()
        for label in labels:
            mapped = self.pairs.get(label)
            if mapped is None:
                out.add(label)
            else:
                out.add(mapped)
                translated.append(label)
        return out, tuple(sorted(translated))


@dataclass(frozen=True)
class GovernedDisjointness:
    """A governed declaration that two domains cannot be safely bridged.

    Read from ``no_safe_transform`` rules whose source and target both name a value-set id.
    This is the one route by which label comparison may still reach ``incompatible``.
    """

    rule_id: str
    source_value_set: str
    target_value_set: str
    reason: str


@dataclass(frozen=True)
class GovernedValueEvidence:
    """Everything the workbook publishes about how value labels relate."""

    mappings: tuple[GovernedValueMapping, ...] = ()
    disjointness: tuple[GovernedDisjointness, ...] = ()

    def mappings_for(self, target_value_set: str | None) -> tuple[GovernedValueMapping, ...]:
        if not target_value_set:
            return ()
        wanted = target_value_set.casefold()
        return tuple(
            mapping for mapping in self.mappings if mapping.target_value_set.casefold() == wanted
        )

    def disjointness_for(
        self, source_value_set: str | None, target_value_set: str | None
    ) -> GovernedDisjointness | None:
        if not source_value_set or not target_value_set:
            return None
        for declared in self.disjointness:
            if (
                declared.source_value_set.casefold() == source_value_set.casefold()
                and declared.target_value_set.casefold() == target_value_set.casefold()
            ):
                return declared
        return None


def build_governed_value_evidence(model: LoadedReferenceModel) -> GovernedValueEvidence:
    """Read the workbook's published value mappings and disjointness declarations.

    Matching is by **exact value-set id occurrence** in a rule's source or target text — the
    same lookup D4q already uses. It is not a similarity test: an id either appears or it does
    not, so no rule is claimed for a value set by resemblance.
    """
    ids = {value_set.value_set_id for value_set in model.value_sets}
    mappings: list[GovernedValueMapping] = []
    disjointness: list[GovernedDisjointness] = []

    for rule in model.transformation_rules:
        status = (rule.rule_status or "").strip().casefold()
        if status not in _USABLE_STATUS:
            continue
        source_text = (rule.source or "").casefold()
        target_text = (rule.target or "").casefold()
        targets = [identifier for identifier in ids if identifier.casefold() in target_text]
        sources = [identifier for identifier in ids if identifier.casefold() in source_text]
        kind = (rule.transform_kind or "").strip().casefold()

        if kind == "no_safe_transform":
            for source_id in sources:
                for target_id in targets:
                    disjointness.append(
                        GovernedDisjointness(
                            rule_id=rule.rule_id,
                            source_value_set=source_id,
                            target_value_set=target_id,
                            reason=(rule.rule or "no safe transform is available")[:200],
                        )
                    )
            continue

        pairs = {
            normalise_label(left): normalise_label(right)
            for left, right in _EXPLICIT_PAIR.findall(rule.rule or "")
            if left.strip() and right.strip()
        }
        if not pairs:
            continue
        for target_id in targets:
            mappings.append(
                GovernedValueMapping(
                    rule_id=rule.rule_id,
                    target_value_set=target_id,
                    pairs=pairs,
                    information_loss=str(rule.information_loss or ""),
                    rule_status=status,
                )
            )

    return GovernedValueEvidence(mappings=tuple(mappings), disjointness=tuple(disjointness))


class ValueSetRule(StrEnum):
    """Which rule reached the conclusion. The audit handle."""

    IDENTICAL = "D4-VS01"
    GOVERNED_MAPPING = "D4-VS02"
    SOURCE_SUBSET = "D4-VS03"
    SOURCE_SUPERSET = "D4-VS04"
    GOVERNED_DISJOINTNESS = "D4-VS05"
    NO_SHARED_LABEL = "D4-VS06"
    UNMATCHED_RESIDUE = "D4-VS07"


@dataclass(frozen=True)
class ValueSetComparison:
    """The comparison, and everything it rested on."""

    conclusion: Conclusion
    rule_id: str
    reason: str
    source_labels: tuple[str, ...] = ()
    reference_labels: tuple[str, ...] = ()
    #: Labels matching exactly under canonical comparison, before any governed mapping.
    exact_matches: tuple[str, ...] = ()
    #: Governed rules applied, by id. Empty where the answer rested on exact labels alone.
    governed_mappings_used: tuple[str, ...] = ()
    #: Labels a governed mapping translated.
    mapped_labels: tuple[str, ...] = ()
    #: Set where the comparison could not be completed for want of a published mapping. This
    #: is the field that distinguishes "the framework says these differ" from "the framework
    #: is silent".
    missing_semantic_mapping: str | None = None
    #: For D4q, where the conclusion is incompatible. None otherwise: D4q must not be
    #: triggered by an unresolved D4.
    mismatch: ValueDomainMismatch | None = None
    comparator_version: str = D4_VALUE_DOMAIN_VERSION
    missing_information: tuple[str, ...] = field(default_factory=tuple)


def _sorted(labels: set[str]) -> tuple[str, ...]:
    return tuple(sorted(labels))


def compare_value_sets(
    source_labels: set[str],
    reference_labels: set[str],
    *,
    source_value_set: str | None,
    reference_value_set: str | None,
    governed: GovernedValueEvidence,
) -> ValueSetComparison:
    """Compare two enumerated domains on represented and governed evidence only."""
    source = {normalise_label(label) for label in source_labels if label.strip()}
    reference = {normalise_label(label) for label in reference_labels if label.strip()}
    exact = _sorted(source & reference)

    def result(
        conclusion: Conclusion,
        rule: ValueSetRule,
        reason: str,
        *,
        governed_mappings_used: tuple[str, ...] = (),
        mapped_labels: tuple[str, ...] = (),
        missing_semantic_mapping: str | None = None,
        mismatch: ValueDomainMismatch | None = None,
        missing_information: tuple[str, ...] = (),
    ) -> ValueSetComparison:
        """Every outcome carries both label sets and the exact matches, so an auditor sees
        what was compared as well as what was concluded."""
        return ValueSetComparison(
            conclusion=conclusion,
            rule_id=rule.value,
            reason=reason,
            source_labels=_sorted(source),
            reference_labels=_sorted(reference),
            exact_matches=exact,
            governed_mappings_used=governed_mappings_used,
            mapped_labels=mapped_labels,
            missing_semantic_mapping=missing_semantic_mapping,
            mismatch=mismatch,
            missing_information=missing_information,
        )

    # -- D4-VS01: identical under the canonical comparison -------------------------------
    if source == reference:
        return result(
            Conclusion.EQUIVALENT,
            ValueSetRule.IDENTICAL,
            "the source and reference value sets have identical labels",
        )

    # -- D4-VS05: a governed declaration that the domains cannot be bridged --------------
    declared = governed.disjointness_for(source_value_set, reference_value_set)
    if declared is not None:
        return result(
            Conclusion.INCOMPATIBLE,
            ValueSetRule.GOVERNED_DISJOINTNESS,
            (
                f"governed rule {declared.rule_id} declares no safe transform between "
                f"{declared.source_value_set} and {declared.target_value_set}: "
                f"{declared.reason}"
            ),
            governed_mappings_used=(declared.rule_id,),
            mismatch=ValueDomainMismatch.VALUE_SET_DISJOINT,
        )

    # -- containment on exact labels -----------------------------------------------------
    if source < reference:
        return result(
            Conclusion.SOURCE_RESTRICTED,
            ValueSetRule.SOURCE_SUBSET,
            "every source label is valid under the reference value set, and the source "
            "admits fewer",
        )
    if reference < source:
        return result(
            Conclusion.SOURCE_MORE_GRANULAR,
            ValueSetRule.SOURCE_SUPERSET,
            "the source admits every reference label and more besides",
        )

    # -- D4-VS02: try the governed mappings the workbook publishes -----------------------
    for mapping in governed.mappings_for(reference_value_set):
        translated, mapped = mapping.apply(source)
        if not mapped:
            continue
        used = (mapping.rule_id,)
        if translated == reference:
            conclusion, rule = Conclusion.EQUIVALENT, ValueSetRule.GOVERNED_MAPPING
            reason = (
                f"under governed rule {mapping.rule_id} the source labels map onto the "
                "reference value set exactly"
            )
        elif translated < reference:
            conclusion, rule = Conclusion.SOURCE_RESTRICTED, ValueSetRule.GOVERNED_MAPPING
            reason = (
                f"under governed rule {mapping.rule_id} every source label maps to a "
                "reference value, and the source admits fewer"
            )
        elif reference < translated:
            conclusion, rule = Conclusion.SOURCE_MORE_GRANULAR, ValueSetRule.GOVERNED_MAPPING
            reason = (
                f"under governed rule {mapping.rule_id} the source maps onto every reference "
                "value and admits more besides"
            )
        else:
            continue
        return result(
            conclusion,
            rule,
            reason,
            governed_mappings_used=used,
            mapped_labels=mapped,
        )

    # -- D4-VS06 / D4-VS07: the strings differ and the framework is silent ---------------
    #
    # This is the correction. Both branches used to conclude `incompatible`; both rested on
    # reading unmatched *spellings* as unmatched *meanings*. Neither is established.
    unmatched_source = _sorted(source - reference)
    unmatched_reference = _sorted(reference - source)
    if not exact:
        rule = ValueSetRule.NO_SHARED_LABEL
        reason = (
            f"the source's {len(source)} value labels and the reference item's "
            f"{len(reference)} share no spelling, and no governed mapping relates them. "
            "Sharing no spelling is not sharing no meaning: the workbook's own mapping rule "
            "maps by label meaning and requires only that both labels be present and "
            "unambiguous. Whether these domains can express compatible values is not "
            "established by anything represented"
        )
    else:
        rule = ValueSetRule.UNMATCHED_RESIDUE
        reason = (
            f"{len(exact)} label(s) match exactly, but {len(unmatched_source)} source and "
            f"{len(unmatched_reference)} reference label(s) have no counterpart and no "
            "governed mapping relates them. Whether the unmatched categories denote different "
            "things is not established by their spelling"
        )
    return result(
        Conclusion.UNKNOWN,
        rule,
        reason,
        missing_semantic_mapping=(
            "a governed mapping, or an adjudicator's finding, relating "
            + (", ".join(unmatched_source) or "the source labels")
            + " to "
            + (", ".join(unmatched_reference) or "the reference labels")
        ),
        missing_information=(
            "a governed value mapping between these two domains, or an adjudicator's finding "
            "on whether their categories denote the same things",
        ),
    )
