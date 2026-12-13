"""The five transformation outcomes, and what each one requires (DL-085).

The workbook's meanings are conditional, and the conditions differ. These tests construct the
conditions rather than looking for pairs in a corpus that happen to satisfy them, so each
outcome is shown reachable **and** shown unreachable without its condition. A rule is built as
a `TransformationRule` here rather than named from this workbook's 17, so nothing depends on a
particular rule identifier.
"""

from __future__ import annotations

import re

import pytest

from ovg_crf_mapper.contracts.enums import DimensionId, EvidenceSource, PreconditionState
from ovg_crf_mapper.contracts.transformation import (
    POSITIVE_OUTCOMES,
    TransformationDecision,
    preconditions_established,
)
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.reference_model.models import TransformationRule
from ovg_crf_mapper.transformations.outcomes import (
    assess_preconditions,
    decide_outcome,
    representations_already_agree,
)
from tests.support import builders
from tests.support.workbook import WORKBOOK_PATH

_RULE = re.compile(r"TR-\d{3}")
_CANONICAL_DATATYPES = {
    "string",
    "text",
    "integer",
    "decimal",
    "boolean",
    "date",
    "datetime",
    "time",
}


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bound(model):
    """Workbook-owned vocabulary is validated at runtime, so every contract needs a model."""
    with use_reference_model(model):
        yield


def rule(
    *,
    rule_id: str = "TR-001",
    kind: str = "normalisation",
    preconditions: str | None = None,
    status: str = "active",
) -> TransformationRule:
    """A constructed rule. `preconditions=None` means the rule declares none."""
    return TransformationRule(
        rule_id=rule_id,
        transform_kind=kind,
        rule="a constructed rule for the test",
        preconditions=preconditions,
        rule_status=status,
    )


def dimension_set(**states: str):
    """A dimension set carrying only the named states."""
    return builders.dimension_set(
        tuple(
            builders.dimension_assessment(
                DimensionId(
                    name.replace("d4q", "D4q").replace("d", "D").upper().replace("D4Q", "D4q")
                ),
                state,
                evidence_source=EvidenceSource.CH3,
            )
            for name, state in states.items()
        )
    )


# ======================================================================================
# Preconditions
# ======================================================================================


class TestPreconditionsAreReadNotInterpreted:
    def test_a_rule_declaring_none_has_none_outstanding(self) -> None:
        assessed = assess_preconditions(rule(preconditions=None))
        assert assessed.status is PreconditionState.NOT_APPLICABLE
        assert assessed.missing == ()

    @pytest.mark.parametrize("declared", ["", "  ", "-", "none", "N/A", "not applicable"])
    def test_the_ways_a_workbook_says_there_are_none(self, declared) -> None:
        assert (
            assess_preconditions(rule(preconditions=declared)).status
            is PreconditionState.NOT_APPLICABLE
        )

    def test_prose_preconditions_are_unknown_and_quoted(self) -> None:
        """No prose is interpreted: a matcher per rule id would invent semantics (DL-085)."""
        declared = "Threshold/bands defined; unit known; temporal frame agrees."
        assessed = assess_preconditions(rule(preconditions=declared))
        assert assessed.status is PreconditionState.UNKNOWN
        assert declared in assessed.missing[0]

    def test_not_applicable_counts_as_established_and_unknown_does_not(self) -> None:
        assert preconditions_established(PreconditionState.YES)
        assert preconditions_established(PreconditionState.NOT_APPLICABLE)
        assert not preconditions_established(PreconditionState.UNKNOWN)
        assert not preconditions_established(PreconditionState.NO)


# ======================================================================================
# All five outcomes are reachable, and each needs its own condition
# ======================================================================================


class TestEveryOutcomeIsReachable:
    def test_normalises_to(self, model) -> None:
        decision, preconditions, applied = decide_outcome(
            model=model,
            item=None,
            candidates=(rule(kind="normalisation", preconditions=None),),
            normalised=None,
            dimensions=None,
        )
        assert decision.outcome == "normalisesTo"
        assert decision.rule_id == "TX-O01"
        assert preconditions_established(preconditions.status)
        assert applied is not None

    def test_can_derive(self, model) -> None:
        decision, preconditions, applied = decide_outcome(
            model=model,
            item=None,
            candidates=(rule(rule_id="TR-003", kind="derivation", preconditions=None),),
            normalised=None,
            dimensions=None,
        )
        assert decision.outcome == "canDerive"
        assert decision.rule_id == "TX-O02"
        assert preconditions_established(preconditions.status)
        assert applied is not None

    def test_no_safe_transform_from_a_governed_rule(self, model) -> None:
        decision, _, _ = decide_outcome(
            model=model,
            item=None,
            candidates=(rule(rule_id="TR-004", kind="no_safe_transform", preconditions=None),),
            normalised=None,
            dimensions=None,
        )
        assert decision.outcome == "noSafeTransform"
        assert decision.rule_id == "TX-O03"

    def test_no_safe_transform_from_represented_evidence(self, model) -> None:
        """D4=incompatible with a decisive mismatch: the meaning cannot be preserved."""
        dimensions = dimension_set(d4="incompatible", d4q="yes")
        decision, _, applied = decide_outcome(
            model=model,
            item=None,
            candidates=(),
            normalised=None,
            dimensions=dimensions,
        )
        assert decision.outcome == "noSafeTransform"
        assert decision.rule_id == "TX-O04"
        assert applied is None

    def test_unknown(self, model) -> None:
        decision, preconditions, applied = decide_outcome(
            model=model,
            item=None,
            candidates=(rule(preconditions="stated in prose a curator must establish"),),
            normalised=None,
            dimensions=None,
        )
        assert decision.outcome == "unknown"
        assert decision.rule_id == "TX-O05"
        assert preconditions.status is PreconditionState.UNKNOWN
        # Item 4: the candidate survives so a curator knows which rule to evaluate.
        assert applied is not None
        assert applied.rule_id == "TR-001"

    def test_none(self, model) -> None:
        """Requires positive evidence that the representations already agree.

        The item is chosen by the properties the rule needs -- no named rule, a stated
        datatype, no unit, and a value set that names a measurement domain rather than an
        enumeration -- not by identifier.
        """
        enumerated = {candidate.value_set_id for candidate in model.value_sets if candidate.values}
        item = next(
            candidate
            for candidate in model.items
            if not _RULE.search(candidate.transformation_guidance or "")
            and (candidate.datatype or "").strip() in _CANONICAL_DATATYPES
            and not (candidate.unit or "").strip()
            and (candidate.value_set or "").strip() not in enumerated
        )
        normalised = _matching_source(item)
        decision, preconditions, applied = decide_outcome(
            model=model,
            item=item,
            candidates=(),
            normalised=normalised,
            dimensions=None,
        )
        assert decision.outcome == "none"
        assert decision.rule_id == "TX-O06"
        assert preconditions.status is PreconditionState.NOT_APPLICABLE
        assert applied is None

    def test_all_five_are_covered(self, model) -> None:
        """A guard: if the workbook gains an outcome this file must gain a case."""
        assert model.transformation_outcomes == {
            "normalisesTo",
            "canDerive",
            "none",
            "noSafeTransform",
            "unknown",
        }


def _matching_source(item):
    """A normalised occurrence whose representation matches a reference item exactly."""
    from ovg_crf_mapper.contracts.enums import SourcePlatform
    from ovg_crf_mapper.normalisation.constraints import ConstraintSet
    from ovg_crf_mapper.normalisation.datatypes import (
        CanonicalDatatype,
        NormalisedDatatype,
        ResponseInteraction,
    )
    from ovg_crf_mapper.normalisation.service import NormalisedOccurrence

    return NormalisedOccurrence(
        occurrence_id="OCC-constructed",
        source_platform=SourcePlatform.REDCAP,
        datatype=NormalisedDatatype(
            datatype=CanonicalDatatype(item.datatype.strip()),
            interaction=ResponseInteraction.FREE_TEXT,
        ),
        response_domain=None,
        unit=None,
        constraints=ConstraintSet(),
    )


# ======================================================================================
# Each outcome needs its own condition
# ======================================================================================


class TestAnOutcomeIsNotReachedWithoutItsCondition:
    def test_prose_preconditions_block_a_positive_outcome(self, model) -> None:
        for kind in ("normalisation", "derivation"):
            decision, _, applied = decide_outcome(
                model=model,
                item=None,
                candidates=(rule(kind=kind, preconditions="stated in prose"),),
                normalised=None,
                dimensions=None,
            )
            assert decision.outcome == "unknown", kind
            assert applied is not None, "the candidate is still preserved"

    def test_a_non_executable_rule_blocks_a_positive_outcome(self, model) -> None:
        """TR-015 is a development boundary; a rule the policy refuses cannot have run."""
        assert model.is_executable("TR-015") is False
        decision, preconditions, _ = decide_outcome(
            model=model,
            item=None,
            candidates=(rule(rule_id="TR-015", kind="derivation", preconditions=None),),
            normalised=None,
            dimensions=None,
        )
        assert decision.outcome == "unknown"
        assert preconditions.status is PreconditionState.UNKNOWN

    def test_absence_of_a_named_rule_is_not_none(self, model) -> None:
        """Explicitly required: absence of a rule does not establish that none is needed."""
        decision, _, _ = decide_outcome(
            model=model, item=None, candidates=(), normalised=None, dimensions=None
        )
        assert decision.outcome == "unknown"
        assert decision.rule_id == "TX-O07"

    def test_more_than_one_candidate_is_not_narrowed_silently(self, model) -> None:
        decision, preconditions, applied = decide_outcome(
            model=model,
            item=None,
            candidates=(
                rule(rule_id="TR-001", preconditions=None),
                rule(rule_id="TR-002", preconditions=None),
            ),
            normalised=None,
            dimensions=None,
        )
        assert decision.outcome == "unknown"
        assert applied is None
        assert preconditions.status is PreconditionState.UNKNOWN

    def test_an_unrecognised_transform_kind_yields_unknown(self, model) -> None:
        decision, _, applied = decide_outcome(
            model=model,
            item=None,
            candidates=(rule(kind="something the policy has never seen", preconditions=None),),
            normalised=None,
            dimensions=None,
        )
        assert decision.outcome == "unknown"
        assert applied is not None


class TestNoneRequiresPositiveEvidence:
    def test_an_absent_representation_does_not_agree(self) -> None:
        agrees, reason = representations_already_agree(None, None)
        assert not agrees
        assert "not available" in reason

    def test_a_value_set_naming_a_scale_is_not_an_enumeration(self, model) -> None:
        """OVG-VS-TEMP-C and OVG-VS-DATE name a measurement domain and list no values.

        Reading the identifier alone would treat every date field as enumerated and make
        `none` unreachable for any of them.
        """
        scales = [c for c in model.value_sets if not c.values]
        enumerations = [c for c in model.value_sets if c.values]
        assert scales
        assert enumerations


# ======================================================================================
# The contract refuses a record the workbook's meanings forbid
# ======================================================================================


class TestTheContractEnforcesTheWorkbookMeanings:
    @pytest.mark.parametrize("outcome", sorted(POSITIVE_OUTCOMES))
    def test_a_positive_outcome_with_unknown_preconditions_is_refused(self, outcome) -> None:
        with pytest.raises(ValueError, match="requires established preconditions"):
            TransformationDecision(
                candidate_rule_id="TR-001",
                candidate_rule_ids=("TR-001",),
                candidate_transform_kind="normalisation",
                precondition_status=PreconditionState.UNKNOWN,
                missing_preconditions=("stated in prose",),
                final_transformation_outcome=outcome,
            )

    def test_the_candidate_must_be_one_of_the_candidates(self) -> None:
        with pytest.raises(ValueError, match="not among candidate_rule_ids"):
            TransformationDecision(
                candidate_rule_id="TR-001",
                candidate_rule_ids=("TR-002",),
                precondition_status=PreconditionState.NOT_APPLICABLE,
                final_transformation_outcome="unknown",
            )

    def test_unknown_with_a_preserved_candidate_is_valid(self) -> None:
        """The shape the specification names: TR-012, preconditions unknown, outcome unknown."""
        decision = TransformationDecision(
            candidate_rule_id="TR-012",
            candidate_rule_ids=("TR-012",),
            candidate_transform_kind="derivation",
            precondition_status=PreconditionState.UNKNOWN,
            missing_preconditions=("DOB precision and the age rule are not represented",),
            final_transformation_outcome="unknown",
        )
        assert decision.candidate_rule_id == "TR-012"
        assert decision.final_transformation_outcome == "unknown"
