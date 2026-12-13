"""Propose a held-out review set, stratified, without adjudicating it.

A held-out set earns the name by never having informed the code it is meant to judge. This
module selects one and records the evidence for that claim; it does not label anything, and
nothing here may be called gold.

Selection is deterministic — a salted hash per case, no random number generator — so the
proposal can be regenerated and checked rather than taken on trust.

Two things are deliberately *not* done here:

* **No adjudication.** The output is a blind packet and a manifest. Someone else decides.
* **No pipeline answers.** Stratification uses pipeline output to pick a varied sample, which
  is influence on *selection*, not on the answer. The manifest says so plainly, because a
  reader has to be able to judge whether that influence matters to them.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.contracts.enums import ComponentKind, CoverageOutcome
from ovg_crf_mapper.contracts.source_occurrence import SourceOccurrence
from ovg_crf_mapper.normalisation.datatypes import CanonicalDatatype
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun
from ovg_crf_mapper.provenance.hashing import hash_text

__all__ = [
    "HELD_OUT_SELECTION_VERSION",
    "HeldOutCase",
    "HeldOutProposal",
    "SemanticCaseType",
    "propose_held_out",
]

#: Bumped when the strata or the selection rule change.
HELD_OUT_SELECTION_VERSION = "held-out-selection-1.0.0"


class SemanticCaseType(StrEnum):
    """The kinds of semantic case a held-out set should contain. Pipeline-owned.

    Chosen so the set exercises different *failure modes*, not just different topics: a
    measurement and a categorical answer fail D4 differently, and a derived value is the case
    the plan's Example B and F are about.
    """

    CLINICAL_MEASUREMENT = "clinical_measurement"
    CLINICAL_CATEGORICAL = "clinical_categorical"
    DERIVED_VALUE = "derived_value"
    ADMINISTRATIVE = "administrative"
    FREE_TEXT = "free_text"
    #: No defensible candidate was retrieved — the coverage question rather than the pair one.
    NO_DEFENSIBLE_CANDIDATE = "no_defensible_candidate"
    NOT_ELIGIBLE = "not_eligible"


class HeldOutCase(Contract):
    """One proposed case, with the stratum it represents."""

    occurrence_id: str = Field(min_length=1)
    source_file: str = Field(min_length=1)
    source_form: str = Field(min_length=1)
    source_field: str = Field(min_length=1)
    case_type: SemanticCaseType
    #: The candidate the pipeline would adjudicate, where there is one. Recorded in the
    #: manifest for audit; withheld from the reviewer's packet.
    proposed_reference_id: str | None = None


class HeldOutProposal(Contract):
    """A proposed held-out set, and the evidence that it is held out."""

    selection_version: str = HELD_OUT_SELECTION_VERSION
    salt: str = Field(min_length=1)
    cases: tuple[HeldOutCase, ...] = ()
    #: Every source considered, and how many cases each contributed.
    sources: dict[str, int] = Field(default_factory=dict)
    #: Counts per stratum, so an unbalanced proposal is visible rather than implied.
    strata: dict[str, int] = Field(default_factory=dict)
    #: Platforms represented. A single-platform set is a limitation, and is reported as one.
    platforms: tuple[str, ...] = ()
    excluded_sources: dict[str, str] = Field(
        default_factory=dict,
        description="Source file -> why it was excluded from the held-out set.",
    )

    def is_stratified_across_platforms(self) -> bool:
        return len(self.platforms) > 1

    def summary(self) -> str:
        return (
            f"{len(self.cases)} case(s) from {len(self.sources)} source(s) across "
            f"{len(self.platforms)} platform(s); strata "
            + ", ".join(f"{k}={v}" for k, v in sorted(self.strata.items()))
        )


def _case_type(
    occurrence: SourceOccurrence,
    *,
    kind: ComponentKind,
    linkable: bool,
    coverage: CoverageOutcome | None,
    datatype: CanonicalDatatype | None,
) -> SemanticCaseType:
    """Which stratum this occurrence belongs to.

    Ordered so the more specific claim wins: an ineligible component is not also a
    measurement, and a component with no defensible candidate is a coverage case whatever it
    would otherwise have been.
    """
    if not linkable:
        return SemanticCaseType.NOT_ELIGIBLE
    if kind is ComponentKind.DERIVED_VALUE or occurrence.source_derivation_raw:
        return SemanticCaseType.DERIVED_VALUE
    if coverage is not None and coverage is not CoverageOutcome.CANDIDATE_FOUND:
        return SemanticCaseType.NO_DEFENSIBLE_CANDIDATE
    if kind is ComponentKind.ADMINISTRATIVE_COLLECTION:
        return SemanticCaseType.ADMINISTRATIVE
    if occurrence.source_response_domain is not None:
        return SemanticCaseType.CLINICAL_CATEGORICAL
    if datatype in {CanonicalDatatype.INTEGER, CanonicalDatatype.DECIMAL}:
        return SemanticCaseType.CLINICAL_MEASUREMENT
    return SemanticCaseType.FREE_TEXT


def _rank(occurrence_id: str, salt: str) -> str:
    """A stable ordering key. Deterministic, so the proposal can be regenerated exactly."""
    return hash_text(f"{salt}|{occurrence_id}")


def propose_held_out(
    runs: Sequence[tuple[str, PipelineRun]],
    *,
    salt: str,
    per_stratum_per_source: int = 4,
    excluded_sources: dict[str, str] | None = None,
) -> HeldOutProposal:
    """Select a stratified sample across the supplied runs.

    ``per_stratum_per_source`` caps each stratum within each source, so one large form cannot
    dominate the set and an over-represented stratum is bounded rather than trimmed later.
    """
    cases: list[HeldOutCase] = []
    sources: dict[str, int] = {}
    platforms: set[str] = set()

    for source_file, run in runs:
        typed = {a.occurrence_id: a for a in run._typed().assessments}
        covered = {d.occurrence_id: d for d in run._covered().decisions}
        normalised = {o.occurrence_id: o for o in run._normalised().occurrences}
        top_candidate = {
            r.occurrence_id: (
                min(r.candidates, key=lambda c: c.rank).standard_id if r.candidates else None
            )
            for r in run._retrieved().results
        }

        buckets: dict[SemanticCaseType, list[HeldOutCase]] = {}
        for occurrence in run.imported.occurrences:
            assessment = typed.get(occurrence.occurrence_id)
            if assessment is None:
                continue
            platforms.add(occurrence.source_platform.value)
            coverage = covered.get(occurrence.occurrence_id)
            norm = normalised.get(occurrence.occurrence_id)
            case_type = _case_type(
                occurrence,
                kind=assessment.typing.component_kind,
                linkable=assessment.typing.decision.value == "linkable",
                coverage=coverage.outcome if coverage else None,
                datatype=norm.datatype.datatype if norm else None,
            )
            buckets.setdefault(case_type, []).append(
                HeldOutCase(
                    occurrence_id=occurrence.occurrence_id,
                    source_file=source_file,
                    source_form=occurrence.source_form,
                    source_field=occurrence.source_component_id,
                    case_type=case_type,
                    proposed_reference_id=top_candidate.get(occurrence.occurrence_id),
                )
            )

        picked = 0
        for case_type in sorted(buckets, key=lambda t: t.value):
            ordered = sorted(buckets[case_type], key=lambda c: _rank(c.occurrence_id, salt))
            chosen = ordered[:per_stratum_per_source]
            cases.extend(chosen)
            picked += len(chosen)
        sources[source_file] = picked

    strata: dict[str, int] = {}
    for case in cases:
        strata[case.case_type.value] = strata.get(case.case_type.value, 0) + 1

    return HeldOutProposal(
        salt=salt,
        cases=tuple(
            sorted(cases, key=lambda c: (c.source_file, c.case_type.value, c.source_field))
        ),
        sources=dict(sorted(sources.items())),
        strata=dict(sorted(strata.items())),
        platforms=tuple(sorted(platforms)),
        excluded_sources=dict(sorted((excluded_sources or {}).items())),
    )
