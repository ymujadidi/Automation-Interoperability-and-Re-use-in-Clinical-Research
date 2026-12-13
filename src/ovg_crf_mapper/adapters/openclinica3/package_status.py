"""Decide the rule-artefact and applicability-evidence status for a package.

This is the module where "we looked and there is nothing" must stay separate from "we could
not look". Getting it wrong turns a missing file into an assertion that an item is
unconditional, which is the single failure the optional-rules design exists to prevent.

The five cases from the implementation plan, and the sixth the Stage 3 brief adds:

===== =========================== ================== ==================================
Case  Inline condition            External XML       Result
===== =========================== ================== ==================================
A     present                     none supplied      represented_inline / not_supplied
B     any                         supplied, parsed   represented_external or _combined
C     absent                      none, expected=false  none_encoded / not_expected
D     absent                      none, expected=unknown  not_available / not_supplied
E     any                         supplied, invalid  status preserved / provided_but_invalid
F     absent                      none, expected=true    not_available + missing-artefact finding
===== =========================== ================== ==================================
"""

from __future__ import annotations

from dataclasses import dataclass

from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    ExternalRulesExpected,
    RuleArtifactStatus,
)

__all__ = ["RulePackageStatus", "applicability_status_for_item", "decide_rule_artifact_status"]


@dataclass(frozen=True)
class RulePackageStatus:
    """Package-level status of the optional rule artefacts."""

    status: RuleArtifactStatus
    files_supplied: int
    files_parsed: int
    files_failed: int
    expected: ExternalRulesExpected

    @property
    def external_evidence_usable(self) -> bool:
        """Whether any external rule evidence was actually obtained."""
        return self.status is RuleArtifactStatus.PROVIDED_AND_PARSED and self.files_parsed > 0

    @property
    def expected_but_absent(self) -> bool:
        """Rules were said to exist and none were supplied."""
        return self.expected is ExternalRulesExpected.TRUE and self.files_supplied == 0


def decide_rule_artifact_status(
    *,
    files_supplied: int,
    files_parsed: int,
    expected: ExternalRulesExpected,
) -> RulePackageStatus:
    """Classify what happened to the optional rule artefacts.

    ``not_expected`` is reachable only from an explicit ``expected=false``. An unknown
    expectation with no files supplied is ``not_supplied`` — the evidence is unavailable, and
    unavailable is not absence.
    """
    failed = max(0, files_supplied - files_parsed)

    if files_supplied == 0:
        status = (
            RuleArtifactStatus.NOT_EXPECTED
            if expected is ExternalRulesExpected.FALSE
            else RuleArtifactStatus.NOT_SUPPLIED
        )
    elif files_parsed == 0:
        status = RuleArtifactStatus.PROVIDED_BUT_INVALID
    elif failed > 0:
        # Some parsed and some did not. The invalid ones dominate: treating this as fully
        # parsed would present partial evidence as complete.
        status = RuleArtifactStatus.PROVIDED_BUT_INVALID
    else:
        status = RuleArtifactStatus.PROVIDED_AND_PARSED

    return RulePackageStatus(
        status=status,
        files_supplied=files_supplied,
        files_parsed=files_parsed,
        files_failed=failed,
        expected=expected,
    )


def applicability_status_for_item(
    *,
    has_inline_condition: bool,
    has_external_assignment: bool,
    package: RulePackageStatus,
) -> ApplicabilityEvidenceStatus:
    """Decide one item's applicability-evidence status.

    Never returns a value implying the item is unconditional. The absence of a condition is
    recorded as an evidence state, and it is Stage 9's business what that means for D6.
    """
    if has_inline_condition and has_external_assignment:
        return ApplicabilityEvidenceStatus.REPRESENTED_COMBINED
    if has_external_assignment:
        return ApplicabilityEvidenceStatus.REPRESENTED_EXTERNAL
    if has_inline_condition:
        return ApplicabilityEvidenceStatus.REPRESENTED_INLINE

    # No condition of any kind for this item. What that means depends entirely on whether
    # anyone told us external rules exist.
    if package.status is RuleArtifactStatus.NOT_EXPECTED:
        return ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES
    if package.status is RuleArtifactStatus.PROVIDED_AND_PARSED:
        # Rules were supplied and read, and none targets this item. That is a genuine
        # observation about the supplied sources, not an unconditional assertion.
        return ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES
    return ApplicabilityEvidenceStatus.NOT_AVAILABLE
