"""D3 — observation mode: how the value came to be recorded.

The workbook names six modes on its own items (``Standard_Items.observation_mode``):
``measured``, ``self_reported``, ``clinician_assessed``, ``calculated``, ``administrative``
and ``not_defining``. This module maintains the same six as an **internal** normalised
vocabulary so the resolution rules have something typed to work with; the D3 *output* states
are the workbook's (``compatible`` / ``incompatible`` / ``unknown``) and are read from the
loaded model like every other dimension state (DL-011).

**What may establish a source mode.** Only evidence about how the value is produced:

=====================================  ==================================================
Evidence                               Mode it can establish
=====================================  ==================================================
canonical derivation metadata,         ``calculated``
platform calculated-field type
explicit second-person or self-report  ``self_reported``
wording
explicit investigator / clinician /    ``clinician_assessed``
examination wording
explicit measurement wording; or a     ``measured``
physical instrument unit on a
numeric field
=====================================  ==================================================

**What may not.** Role, domain, intent and section membership decide nothing here. A field in
a "Safety" section is not thereby measured, and an item classified `vital_sign` is not thereby
an instrument reading. Those are D7's axes and this comparator never sees them.

``administrative`` is deliberately **not inferrable from the source**. The signals that would
suggest it — that a field records study conduct rather than an observation of the participant —
are the same signals D1 and D2 use, and reading them here would be exactly the double-counting
Stage 16 removed. It stays in the vocabulary because the reference side uses it, and because a
comparator that cannot name the mode it is comparing against cannot explain itself.

**A physical unit is read as evidence of measurement, not as a value domain.** D4 compares the
units; D3 asks only whether the presence of an instrument unit on a numeric field says the
value was read off an instrument. Same fact, two questions. The unit dimensions accepted are
restricted to mass, length, pressure and temperature — quantities that come from an
instrument. Time is excluded on purpose: "Age (years)" carries a time unit and is not a
measurement.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache

from ovg_crf_mapper.contracts.base import EvidencePointer
from ovg_crf_mapper.normalisation.datatypes import CanonicalDatatype, ResponseInteraction
from ovg_crf_mapper.normalisation.units import UnitDimension
from ovg_crf_mapper.semantic_comparison.states import Conclusion

__all__ = [
    "D3_COMPARATOR_VERSION",
    "UNDECIDED_MODE_PAIRS",
    "ObservationMode",
    "ObservationSourceView",
    "SourceModeResolution",
    "compare_modes",
    "resolve_source_mode",
]

#: Bumped when a resolution rule or the compatibility matrix changes. Part of the scientific
#: policy, so a change invalidates the batches assessed under the previous reading.
D3_COMPARATOR_VERSION = "d3-observation-mode-1.1.0"


class ObservationMode(StrEnum):
    """The internal normalised vocabulary. Mirrors the workbook's own six values."""

    MEASURED = "measured"
    SELF_REPORTED = "self_reported"
    CLINICIAN_ASSESSED = "clinician_assessed"
    CALCULATED = "calculated"
    ADMINISTRATIVE = "administrative"
    #: The workbook's way of saying observation mode does not define this item's meaning.
    NOT_DEFINING = "not_defining"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ObservationSourceView:
    """What D3 may look at on the source side.

    Wording, the platform's own type metadata, and the derivation. No value set, no
    applicability, no classification axes — a comparator that reads those is answering another
    dimension's question.
    """

    occurrence_id: str
    question_text: str | None = None
    instruction: str | None = None
    description: str | None = None
    #: The platform's own field type, verbatim ("calc", "text", "radio").
    native_field_type: str | None = None
    interaction: ResponseInteraction = ResponseInteraction.UNKNOWN
    datatype: CanonicalDatatype = CanonicalDatatype.UNKNOWN
    #: True where Stage 4 parsed a derivation expression for this occurrence.
    has_derivation: bool = False
    derivation_quote: str | None = None
    #: The unit's physical dimension, where the source states a recognised unit.
    unit_dimension: UnitDimension = UnitDimension.UNKNOWN
    unit_quote: str | None = None

    @property
    def text(self) -> str:
        return " ".join(
            part for part in (self.question_text, self.description, self.instruction) if part
        )


#: Instrument quantities. Time is excluded deliberately — see the module docstring.
_INSTRUMENT_DIMENSIONS = frozenset(
    {
        UnitDimension.MASS,
        UnitDimension.LENGTH,
        UnitDimension.PRESSURE,
        UnitDimension.TEMPERATURE,
    }
)

_SELF_REPORT_MARKERS: tuple[str, ...] = (
    "did you",
    "have you",
    "do you",
    "are you",
    "were you",
    "your own",
    "in your opinion",
    "self reported",
    "self-reported",
    "self report",
    "participant reported",
    "participant-reported",
    "reported by the participant",
    "reported by the subject",
    "patient reported",
    "patient-reported",
    "as reported by the participant",
    "diary entry",
)

#: Assessment **constructions**, not role nouns. A bare "investigator" names a person, not a
#: mode of observation: "Investigator's Comment" says who wrote a comment, not that a clinical
#: assessment of the participant was made (DL-073, defect 5). The self-report markers were
#: already held to this standard, and these are now brought into line with them.
_CLINICIAN_MARKERS: tuple[str, ...] = (
    "investigator assessed",
    "investigator assessment",
    "assessed by the",
    "assessed by",
    "as determined by the",
    "clinical assessment",
    "clinically assessed",
    "clinician assessed",
    "physician assessed",
    "physical examination",
    "on examination",
    "examined by",
)

_MEASUREMENT_MARKERS: tuple[str, ...] = (
    "measured",
    "measurement",
    "reading",
    "as read from",
    "recorded using",
    "instrument reading",
    "taken with",
)

_CALCULATION_MARKERS: tuple[str, ...] = (
    "calculated",
    "auto calculated",
    "automatically calculated",
    "derived from",
    "computed",
)


@lru_cache(maxsize=4096)
def _markers_present(text: str, markers: tuple[str, ...]) -> str | None:
    """The longest marker present as a whole phrase, or None.

    Memoised because the same question text is compared against the same marker lists once per
    candidate pair, and a form of 200 fields with five candidates each would otherwise scan the
    same string a thousand times. The parse is pure and deterministic, so an in-process memo is
    the right size of cache: a disk cache would cost more than the scan it saves.
    """
    hits = [
        marker
        for marker in markers
        if re.search(rf"(?<![a-z0-9]){re.escape(marker)}(?![a-z0-9])", text)
    ]
    return max(hits, key=len) if hits else None


@dataclass(frozen=True)
class SourceModeResolution:
    """The source's observation mode, and what established it."""

    mode: ObservationMode
    rule_id: str | None = None
    evidence: tuple[EvidencePointer, ...] = ()
    reason: str = ""
    #: Why nothing could be established. Empty where the mode was resolved.
    unresolved_reason: tuple[str, ...] = ()
    comparator_version: str = D3_COMPARATOR_VERSION

    @property
    def resolved(self) -> bool:
        return self.mode is not ObservationMode.UNKNOWN


def _normalise(text: str | None) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").casefold()).strip()


def resolve_source_mode(view: ObservationSourceView) -> SourceModeResolution:
    """Establish the source's observation mode, or say why it cannot be.

    Rules are tried in order of how directly the evidence bears on production. Derivation
    first, because a calculated field's value is produced by the calculation whatever its
    wording says; then explicit wording about *who* observed; then measurement metadata, which
    is the weakest of the accepted signals and so runs last.
    """
    text = _normalise(view.text)

    # -- D3-R01: the platform says the value is calculated ------------------------------
    if view.interaction is ResponseInteraction.CALCULATED or view.has_derivation:
        return SourceModeResolution(
            mode=ObservationMode.CALCULATED,
            rule_id="D3-R01",
            reason=(
                "the source field is a calculated field"
                + (" with a parsed derivation expression" if view.has_derivation else "")
                + "; its value is produced by computation rather than observed"
            ),
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="source_derivation_raw"
                    if view.has_derivation
                    else "source_native_field_type",
                    quote=(view.derivation_quote or view.native_field_type or "")[:160] or None,
                    locator=view.occurrence_id,
                ),
            ),
        )

    # -- D3-R02: explicit calculation wording -------------------------------------------
    calculation = _markers_present(text, _CALCULATION_MARKERS)
    if calculation:
        return SourceModeResolution(
            mode=ObservationMode.CALCULATED,
            rule_id="D3-R02",
            reason=f"the source wording states the value is {calculation!r}",
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="source_text_original",
                    quote=(view.question_text or "")[:160] or None,
                    locator=view.occurrence_id,
                ),
            ),
        )

    self_report = _markers_present(text, _SELF_REPORT_MARKERS)
    clinician = _markers_present(text, _CLINICIAN_MARKERS)

    # -- Both present: who observed is not established ----------------------------------
    if self_report and clinician:
        return SourceModeResolution(
            mode=ObservationMode.UNKNOWN,
            unresolved_reason=(
                f"the source wording carries both a participant-report marker "
                f"({self_report!r}) and a clinician marker ({clinician!r}), so who made the "
                "observation is not established",
            ),
            reason="the source wording is ambiguous about who observed",
        )

    # -- D3-R03: explicit participant-report wording ------------------------------------
    if self_report:
        return SourceModeResolution(
            mode=ObservationMode.SELF_REPORTED,
            rule_id="D3-R03",
            reason=(
                f"the source addresses the participant directly or names self-report "
                f"({self_report!r}), so the observation is the participant's own"
            ),
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="source_text_original",
                    quote=(view.question_text or "")[:160] or None,
                    locator=view.occurrence_id,
                ),
            ),
        )

    # -- D3-R04: explicit clinician wording ---------------------------------------------
    if clinician:
        return SourceModeResolution(
            mode=ObservationMode.CLINICIAN_ASSESSED,
            rule_id="D3-R04",
            reason=(
                f"the source names a clinical assessor or examination ({clinician!r}), so the "
                "observation is made by study staff"
            ),
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="source_text_original",
                    quote=(view.question_text or "")[:160] or None,
                    locator=view.occurrence_id,
                ),
            ),
        )

    # -- D3-R05: explicit measurement wording -------------------------------------------
    measurement = _markers_present(text, _MEASUREMENT_MARKERS)
    if measurement:
        return SourceModeResolution(
            mode=ObservationMode.MEASURED,
            rule_id="D3-R05",
            reason=f"the source wording states the value is {measurement!r}",
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="source_text_original",
                    quote=(view.question_text or "")[:160] or None,
                    locator=view.occurrence_id,
                ),
            ),
        )

    # -- D3-R06: an instrument unit on a numeric field ----------------------------------
    numeric = view.datatype in {CanonicalDatatype.DECIMAL, CanonicalDatatype.INTEGER}
    if numeric and view.unit_dimension in _INSTRUMENT_DIMENSIONS:
        return SourceModeResolution(
            mode=ObservationMode.MEASURED,
            rule_id="D3-R06",
            reason=(
                f"the source records a numeric value in a {view.unit_dimension.value} unit, "
                "which is an instrument reading rather than a report or a computation"
            ),
            evidence=(
                EvidencePointer(
                    side="source",
                    attribute="source_unit_original",
                    quote=view.unit_quote,
                    locator=view.occurrence_id,
                ),
            ),
        )

    return SourceModeResolution(
        mode=ObservationMode.UNKNOWN,
        unresolved_reason=(
            "the source states no derivation, no participant-report or clinician wording, no "
            "measurement wording and no instrument unit; how the value is produced is not "
            "represented",
        ),
        reason="the source carries no evidence of how the value was produced",
    )


#: Mode pairs the workbook distinguishes but CRF metadata does not settle. Held as a set of
#: unordered pairs rather than a matrix, because the relation is symmetric and a matrix would
#: invite half of it being filled in.
#:
#: The one entry is ``measured`` against ``clinician_assessed``. A clinician frequently records
#: a finding *by* measuring it, and nothing represented says which sense an item means. Calling
#: that incompatible would manufacture a `doesNotMatch` out of a distinction the evidence does
#: not support.
UNDECIDED_MODE_PAIRS: frozenset[frozenset[ObservationMode]] = frozenset(
    {frozenset({ObservationMode.MEASURED, ObservationMode.CLINICIAN_ASSESSED})}
)

#: Modes that are observations of the participant. A pair drawn from this set differs in *who*
#: observed, which is the distinction the dimension exists to draw.
_OBSERVATION_MODES = frozenset(
    {
        ObservationMode.MEASURED,
        ObservationMode.SELF_REPORTED,
        ObservationMode.CLINICIAN_ASSESSED,
    }
)


def compare_modes(
    source: ObservationMode, reference: ObservationMode
) -> tuple[Conclusion, str, str | None]:
    """Compare two established modes. Returns the conclusion, a reason and a rule id."""
    if reference is ObservationMode.NOT_DEFINING:
        return (
            Conclusion.COMPATIBLE,
            "the reference item declares observation mode not defining for its meaning, so a "
            f"source mode of {source.value!r} cannot make the pair incompatible",
            "D3-C01",
        )
    if source is reference:
        return (
            Conclusion.COMPATIBLE,
            f"both sides record a {source.value!r} observation",
            "D3-C02",
        )

    if frozenset({source, reference}) in UNDECIDED_MODE_PAIRS:
        return (
            Conclusion.UNKNOWN,
            f"{source.value!r} against {reference.value!r} is a distinction the workbook draws "
            "but CRF metadata does not settle: a clinician's finding is often recorded by "
            "measuring it, and nothing represented says which sense is meant",
            "D3-C03",
        )

    if source is ObservationMode.CALCULATED or reference is ObservationMode.CALCULATED:
        return (
            Conclusion.INCOMPATIBLE,
            "one side is calculated and the other is "
            f"{(reference if source is ObservationMode.CALCULATED else source).value!r}; a "
            "derived value is not the same observation as the value it derives from",
            "D3-C04",
        )
    if source is ObservationMode.ADMINISTRATIVE or reference is ObservationMode.ADMINISTRATIVE:
        return (
            Conclusion.INCOMPATIBLE,
            "one side records study conduct and the other an observation of the participant",
            "D3-C05",
        )
    if source in _OBSERVATION_MODES and reference in _OBSERVATION_MODES:
        return (
            Conclusion.INCOMPATIBLE,
            f"the observation is made by different parties: source {source.value!r}, "
            f"reference {reference.value!r}",
            "D3-C06",
        )
    return (
        Conclusion.UNKNOWN,
        f"no accepted rule compares {source.value!r} with {reference.value!r}",
        None,
    )


def reference_mode(raw: str | None) -> ObservationMode:
    """The reference item's declared mode, as the internal vocabulary.

    A value the workbook carries but this module does not model becomes ``UNKNOWN`` rather
    than being guessed at: an unmodelled mode has established nothing.
    """
    value = (raw or "").strip().casefold()
    try:
        return ObservationMode(value)
    except ValueError:
        return ObservationMode.UNKNOWN
