"""Stage 17: D3, D4q, D5 and D6 as governed comparators.

Four properties carry the stage and each is tested from more than one angle:

* **Missing evidence fails closed.** Every comparator has an "I cannot tell" answer and takes
  it rather than guessing, and each records *what* was missing.
* **Evidence is dimension-specific.** D3's view carries no value domain; D5's carries no
  datatype; neither carries a classification axis. Checked structurally, so a leak breaks the
  build rather than the science.
* **No comparator can create a relation.** None of the decision types has a relation field,
  and D4q in particular neither creates nor approves a transformation.
* **OpenClinica missing-rule semantics are preserved.** A package supplied without its Rule
  files is ignorance, not absence.
"""

from __future__ import annotations

import pytest

from ovg_crf_mapper.expressions.ast import (
    Comparison,
    ComparisonOp,
    FieldRef,
    LiteralValue,
    Logical,
    LogicalOp,
    Membership,
    NullTest,
    OpaqueCall,
    Unparsed,
)
from ovg_crf_mapper.normalisation.datatypes import CanonicalDatatype, ResponseInteraction
from ovg_crf_mapper.normalisation.units import UnitDimension
from ovg_crf_mapper.provenance.scientific_policy import scientific_policy_versions
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.d3_observation import (
    D3_COMPARATOR_VERSION,
    UNDECIDED_MODE_PAIRS,
    ObservationMode,
    ObservationSourceView,
    compare_modes,
    reference_mode,
    resolve_source_mode,
)
from ovg_crf_mapper.semantic_comparison.d4q_decisive import (
    D4qDecision,
    ValueDomainFinding,
    ValueDomainMismatch,
    decide_d4q,
)
from ovg_crf_mapper.semantic_comparison.d5_temporal import (
    Aggregation,
    TemporalExpression,
    TemporalKind,
    TemporalSourceView,
    TemporalUnit,
    compare_temporal,
    parse_reference_temporal,
    parse_source_temporal,
)
from ovg_crf_mapper.semantic_comparison.d6_constraints import (
    ConstraintForm,
    ConstraintRelation,
    classify_constraint,
    compare_constraints,
    relation_to_conclusion,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion
from tests.support.workbook import WORKBOOK_PATH


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


def obs(text: str | None = None, **kwargs) -> ObservationSourceView:
    return ObservationSourceView(occurrence_id="OCC-1", question_text=text, **kwargs)


def temporal(text: str | None = None, **kwargs) -> TemporalSourceView:
    return TemporalSourceView(occurrence_id="OCC-1", question_text=text, **kwargs)


def field(name: str = "x") -> FieldRef:
    return FieldRef(name=name)


# ======================================================================================
# D3 — observation mode
# ======================================================================================


class TestD3ResolvesFromProductionEvidence:
    def test_a_calculated_field_is_calculated(self) -> None:
        resolution = resolve_source_mode(
            obs("Body mass index", interaction=ResponseInteraction.CALCULATED)
        )
        assert resolution.mode is ObservationMode.CALCULATED
        assert resolution.rule_id == "D3-R01"

    def test_a_parsed_derivation_is_calculated_whatever_the_wording_says(self) -> None:
        """The value is produced by the computation, not by whoever wrote the label."""
        resolution = resolve_source_mode(
            obs("Did you have a fever?", has_derivation=True, derivation_quote="[temp] > 38")
        )
        assert resolution.mode is ObservationMode.CALCULATED

    def test_second_person_wording_is_self_report(self) -> None:
        resolution = resolve_source_mode(obs("Did you have a headache?"))
        assert resolution.mode is ObservationMode.SELF_REPORTED
        assert resolution.rule_id == "D3-R03"

    def test_an_assessment_construction_is_clinician_assessed(self) -> None:
        resolution = resolve_source_mode(obs("Abnormality on examination"))
        assert resolution.mode is ObservationMode.CLINICIAN_ASSESSED
        assert resolution.rule_id == "D3-R04"

    def test_a_bare_role_noun_is_not_an_observation_mode(self) -> None:
        """DL-073 defect 5: "Investigator's Comment" says who wrote it, not who observed."""
        resolution = resolve_source_mode(obs("Investigator's Comment"))
        assert resolution.mode is ObservationMode.UNKNOWN

    def test_an_instrument_unit_on_a_numeric_field_is_measured(self) -> None:
        resolution = resolve_source_mode(
            obs(
                "Systolic blood pressure",
                datatype=CanonicalDatatype.INTEGER,
                unit_dimension=UnitDimension.PRESSURE,
                unit_quote="mmHg",
            )
        )
        assert resolution.mode is ObservationMode.MEASURED
        assert resolution.rule_id == "D3-R06"

    def test_a_time_unit_is_not_an_instrument_reading(self) -> None:
        """ "Age (years)" carries a time unit and is not a measurement."""
        resolution = resolve_source_mode(
            obs("Age", datatype=CanonicalDatatype.INTEGER, unit_dimension=UnitDimension.TIME)
        )
        assert resolution.mode is ObservationMode.UNKNOWN

    def test_ambiguous_wording_resolves_nothing(self) -> None:
        resolution = resolve_source_mode(
            obs("Did you have a fever, as assessed by the investigator?")
        )
        assert resolution.mode is ObservationMode.UNKNOWN
        assert resolution.unresolved_reason

    def test_no_evidence_resolves_nothing_and_says_what_is_missing(self) -> None:
        resolution = resolve_source_mode(obs("Something"))
        assert resolution.mode is ObservationMode.UNKNOWN
        assert resolution.unresolved_reason
        assert resolution.comparator_version == D3_COMPARATOR_VERSION


class TestD3DoesNotReadAnotherDimensionsEvidence:
    def test_the_view_carries_no_value_domain_or_classification(self) -> None:
        forbidden = {
            "value_set",
            "response_domain",
            "role",
            "domain",
            "intent",
            "applicability",
            "temporal_frame",
            "subject",
        }
        assert not forbidden & set(ObservationSourceView.__dataclass_fields__)

    def test_a_section_heading_is_not_evidence_of_a_mode(self) -> None:
        """A field in a "Physical Examination" section is not thereby clinician assessed."""
        assert "section" not in ObservationSourceView.__dataclass_fields__


class TestD3Comparison:
    def test_identical_modes_are_compatible(self) -> None:
        conclusion, _, rule = compare_modes(ObservationMode.MEASURED, ObservationMode.MEASURED)
        assert conclusion is Conclusion.COMPATIBLE
        assert rule == "D3-C02"

    def test_a_non_defining_reference_mode_cannot_make_a_pair_incompatible(self) -> None:
        conclusion, _, rule = compare_modes(
            ObservationMode.SELF_REPORTED, ObservationMode.NOT_DEFINING
        )
        assert conclusion is Conclusion.COMPATIBLE
        assert rule == "D3-C01"

    def test_calculated_against_an_observation_is_incompatible(self) -> None:
        conclusion, _, rule = compare_modes(ObservationMode.CALCULATED, ObservationMode.MEASURED)
        assert conclusion is Conclusion.INCOMPATIBLE
        assert rule == "D3-C04"

    def test_different_observers_are_incompatible(self) -> None:
        conclusion, _, rule = compare_modes(
            ObservationMode.SELF_REPORTED, ObservationMode.CLINICIAN_ASSESSED
        )
        assert conclusion is Conclusion.INCOMPATIBLE
        assert rule == "D3-C06"

    def test_measured_against_clinician_assessed_is_left_undecided(self) -> None:
        """A clinician often records a finding *by* measuring it, and nothing says which."""
        conclusion, _reason, rule = compare_modes(
            ObservationMode.MEASURED, ObservationMode.CLINICIAN_ASSESSED
        )
        assert conclusion is Conclusion.UNKNOWN
        assert rule == "D3-C03"
        assert frozenset({ObservationMode.MEASURED, ObservationMode.CLINICIAN_ASSESSED}) in (
            UNDECIDED_MODE_PAIRS
        )

    def test_the_undecided_relation_is_symmetric(self) -> None:
        assert (
            compare_modes(ObservationMode.CLINICIAN_ASSESSED, ObservationMode.MEASURED)[0]
            is Conclusion.UNKNOWN
        )

    def test_an_unmodelled_reference_mode_is_unknown_not_guessed(self) -> None:
        assert reference_mode("telepathy") is ObservationMode.UNKNOWN

    def test_every_workbook_observation_mode_is_modelled(self, model) -> None:
        """A mode the workbook uses and this comparator cannot name would silently abstain."""
        declared = {item.observation_mode for item in model.items if item.observation_mode}
        assert all(reference_mode(mode) is not ObservationMode.UNKNOWN for mode in declared)


# ======================================================================================
# D5 — temporal frame
# ======================================================================================


class TestD5ParsesSourceWording:
    def test_a_past_window(self) -> None:
        parsed = parse_source_temporal(temporal("Fever in the last 7 days"))
        assert parsed.temporal_kind is TemporalKind.WINDOW
        assert parsed.lower_bound == -7.0
        assert parsed.upper_bound == 0.0
        assert parsed.unit is TemporalUnit.DAY

    def test_a_worst_over_period_is_an_aggregate(self) -> None:
        parsed = parse_source_temporal(temporal("Worst headache in the last 3 days"))
        assert parsed.temporal_kind is TemporalKind.MAXIMUM_OVER_PERIOD
        assert parsed.aggregation is Aggregation.MAXIMUM

    def test_a_window_after_a_named_event(self) -> None:
        parsed = parse_source_temporal(temporal("Reaction within 30 days after vaccination"))
        assert parsed.temporal_kind is TemporalKind.WINDOW
        assert parsed.anchor_event == "vaccination"
        assert parsed.upper_bound == 30.0

    def test_ever(self) -> None:
        assert parse_source_temporal(temporal("Have you ever smoked?")).temporal_kind is (
            TemporalKind.EVER
        )

    def test_current(self) -> None:
        assert parse_source_temporal(temporal("Currently pregnant")).temporal_kind is (
            TemporalKind.CURRENT
        )

    def test_a_date_of_a_named_event(self) -> None:
        parsed = parse_source_temporal(temporal("Date of vaccination"))
        assert parsed.temporal_kind is TemporalKind.EVENT_DATE
        assert parsed.anchor_event == "vaccination"

    def test_an_instant_from_the_section_heading(self) -> None:
        """A CRF states timing in the visit structure far more often than in the field."""
        parsed = parse_source_temporal(temporal("Weight", section="Assessments at screening"))
        assert parsed.temporal_kind is TemporalKind.INSTANT
        assert parsed.anchor_event == "screening"

    def test_a_period_with_no_recognised_unit_resolves_nothing(self) -> None:
        parsed = parse_source_temporal(temporal("Fever in the last 7 fortnights"))
        assert not parsed.resolved
        assert parsed.unresolved_reason

    def test_a_period_with_no_named_anchor_resolves_nothing(self) -> None:
        parsed = parse_source_temporal(temporal("Reaction within 30 days after the thing"))
        assert not parsed.resolved

    def test_two_mentioned_events_resolve_nothing(self) -> None:
        """DL-073 defect 4: a mention is not an anchor.

        "Abstain from alcohol before vaccination", assessed at screening, mentions two events
        and the wording does not say which frames the field.
        """
        parsed = parse_source_temporal(
            temporal("Agrees to abstain before vaccination", section="Assessments at screening")
        )
        assert not parsed.resolved
        assert any("study events" in reason for reason in parsed.unresolved_reason)

    def test_no_temporal_wording_resolves_nothing(self) -> None:
        parsed = parse_source_temporal(temporal("Participant initials"))
        assert not parsed.resolved
        assert parsed.unresolved_reason


class TestD5ReadsTheReferenceRatherThanInferringIt:
    def test_a_declared_frame_and_anchor_are_read(self) -> None:
        parsed = parse_reference_temporal("window", "Vaccination event")
        assert parsed.temporal_kind is TemporalKind.WINDOW
        assert parsed.anchor_event == "vaccination"

    def test_a_placeholder_anchor_is_not_an_event(self) -> None:
        """DL-073 defect 2: "Named visit/assessment" is a slot, not a visit."""
        parsed = parse_reference_temporal("relative_to_event", "Named visit/assessment")
        assert parsed.anchor_event is None
        assert parsed.unresolved_reason

    def test_an_unmodelled_frame_resolves_nothing(self) -> None:
        parsed = parse_reference_temporal("epoch", None)
        assert not parsed.resolved

    def test_every_workbook_temporal_frame_is_modelled(self, model) -> None:
        declared = {item.temporal_frame for item in model.items if item.temporal_frame}
        assert all(parse_reference_temporal(frame, None).resolved for frame in declared)


class TestD5Comparison:
    def test_a_not_applicable_reference_frame_short_circuits(self) -> None:
        reference = parse_reference_temporal("not_applicable", None)
        conclusion, _, rule = compare_temporal(TemporalExpression(), reference)
        assert conclusion is Conclusion.NOT_APPLICABLE
        assert rule == "D5-C01"

    def test_an_anchored_source_instant_realises_relative_to_event(self) -> None:
        """DL-073 defect 1, from the workbook's own usage.

        Of its 18 `instant` items none carries a temporal reference; of its 74
        `relative_to_event` items all 74 do. The distinction is *anchored or not*.
        """
        source = parse_source_temporal(temporal("Weight", section="Assessments at screening"))
        reference = parse_reference_temporal("relative_to_event", "At screening")
        conclusion, _, _ = compare_temporal(source, reference)
        assert conclusion is Conclusion.SAME

    def test_the_workbook_never_anchors_an_instant(self, model) -> None:
        """The evidence behind defect 1's fix, asserted so it cannot rot silently."""
        instants = [item for item in model.items if item.temporal_frame == "instant"]
        relative = [item for item in model.items if item.temporal_frame == "relative_to_event"]
        assert instants
        assert relative
        assert not any(item.temporal_reference for item in instants)
        assert all(item.temporal_reference for item in relative)

    def test_different_anchors_are_different_frames(self) -> None:
        source = parse_source_temporal(temporal("Date of vaccination"))
        reference = parse_reference_temporal("relative_to_event", "At screening")
        conclusion, _, rule = compare_temporal(source, reference)
        assert conclusion is Conclusion.DIFFERENT
        assert rule == "D5-C06"

    def test_a_contained_window_is_source_narrower(self) -> None:
        source = TemporalExpression(
            temporal_kind=TemporalKind.WINDOW,
            anchor_event="vaccination",
            lower_bound=0.0,
            upper_bound=7.0,
            unit=TemporalUnit.DAY,
        )
        reference = TemporalExpression(
            temporal_kind=TemporalKind.WINDOW,
            anchor_event="vaccination",
            lower_bound=0.0,
            upper_bound=30.0,
            unit=TemporalUnit.DAY,
        )
        conclusion, _, rule = compare_temporal(source, reference)
        assert conclusion is Conclusion.SOURCE_NARROWER
        assert rule == "D5-C09"

    def test_windows_in_different_units_are_compared_in_days(self) -> None:
        source = TemporalExpression(
            temporal_kind=TemporalKind.WINDOW,
            anchor_event="vaccination",
            lower_bound=0.0,
            upper_bound=1.0,
            unit=TemporalUnit.WEEK,
        )
        reference = TemporalExpression(
            temporal_kind=TemporalKind.WINDOW,
            anchor_event="vaccination",
            lower_bound=0.0,
            upper_bound=7.0,
            unit=TemporalUnit.DAY,
        )
        assert compare_temporal(source, reference)[0] is Conclusion.SAME

    def test_an_unresolved_side_resolves_nothing(self) -> None:
        reference = parse_reference_temporal("window", "Vaccination event")
        assert compare_temporal(TemporalExpression(), reference)[0] is Conclusion.UNKNOWN

    def test_a_reference_needing_an_anchor_without_one_resolves_nothing(self) -> None:
        source = parse_source_temporal(temporal("Date of vaccination"))
        reference = parse_reference_temporal("relative_to_event", "Named visit/assessment")
        conclusion, _, rule = compare_temporal(source, reference)
        assert conclusion is Conclusion.UNKNOWN
        assert rule == "D5-C02"


class TestD5DoesNotReadAnotherDimensionsEvidence:
    def test_the_view_carries_no_datatype_or_value_domain(self) -> None:
        forbidden = {
            "datatype",
            "value_set",
            "response_domain",
            "unit",
            "role",
            "domain",
            "intent",
            "applicability",
        }
        assert not forbidden & set(TemporalSourceView.__dataclass_fields__)


# ======================================================================================
# D6 — applicability as logic
# ======================================================================================


class TestD6ClassifiesConstraints:
    def test_a_plain_condition(self) -> None:
        node = Comparison(op=ComparisonOp.EQ, left=field(), right=LiteralValue(raw="1"))
        assert classify_constraint(node) is ConstraintForm.CONDITION

    def test_a_tautology_from_a_null_test_and_its_negation(self) -> None:
        node = Logical(
            op=LogicalOp.OR,
            operands=(
                NullTest(value=field(), negated=False),
                NullTest(value=field(), negated=True),
            ),
        )
        assert classify_constraint(node) is ConstraintForm.TAUTOLOGY

    def test_a_tautology_from_opposite_comparisons(self) -> None:
        left = Comparison(op=ComparisonOp.EQ, left=field(), right=LiteralValue(raw="1"))
        right = Comparison(op=ComparisonOp.NE, left=field(), right=LiteralValue(raw="1"))
        assert (
            classify_constraint(Logical(op=LogicalOp.OR, operands=(left, right)))
            is ConstraintForm.TAUTOLOGY
        )

    def test_a_contradiction_from_a_condition_and_its_negation(self) -> None:
        node = Logical(
            op=LogicalOp.AND,
            operands=(
                Membership(value=field(), options=(LiteralValue(raw="1"),), negated=False),
                Membership(value=field(), options=(LiteralValue(raw="1"),), negated=True),
            ),
        )
        assert classify_constraint(node) is ConstraintForm.CONTRADICTION

    def test_a_contradiction_between_two_literals(self) -> None:
        node = Comparison(
            op=ComparisonOp.EQ, left=LiteralValue(raw="1"), right=LiteralValue(raw="2")
        )
        assert classify_constraint(node) is ConstraintForm.CONTRADICTION

    def test_an_unparsed_fragment_makes_the_whole_tree_indeterminate(self) -> None:
        """A partially understood expression implies nothing, in either direction."""
        node = Logical(
            op=LogicalOp.AND,
            operands=(
                Comparison(op=ComparisonOp.EQ, left=field(), right=LiteralValue(raw="1")),
                Unparsed(raw="???", reason="unrecognised syntax"),
            ),
        )
        assert classify_constraint(node) is ConstraintForm.INDETERMINATE

    def test_an_uninterpreted_call_makes_the_tree_indeterminate(self) -> None:
        """ "We saw a function" is not "we know what it restricts"."""
        node = Logical(
            op=LogicalOp.AND,
            operands=(
                Comparison(op=ComparisonOp.EQ, left=field(), right=LiteralValue(raw="1")),
                OpaqueCall(name="datediff", arguments=(field(),), raw="datediff(x)"),
            ),
        )
        assert classify_constraint(node) is ConstraintForm.INDETERMINATE

    def test_no_tree_is_indeterminate(self) -> None:
        assert classify_constraint(None) is ConstraintForm.INDETERMINATE


class TestD6Compares:
    def test_a_generic_reference_and_an_unconditional_source_are_equivalent(self) -> None:
        relation, _, rule = compare_constraints(ConstraintForm.TAUTOLOGY, ConstraintForm.TAUTOLOGY)
        assert relation is ConstraintRelation.EQUIVALENT
        assert rule == "D6-C03"
        assert relation_to_conclusion(relation) is Conclusion.SAME

    def test_a_condition_implies_a_generic_scope(self) -> None:
        relation, _, rule = compare_constraints(ConstraintForm.CONDITION, ConstraintForm.TAUTOLOGY)
        assert relation is ConstraintRelation.SOURCE_IMPLIES_REFERENCE
        assert rule == "D6-C05"
        assert relation_to_conclusion(relation) is Conclusion.SOURCE_NARROWER

    def test_a_gate_that_can_never_be_satisfied_is_materially_different(self) -> None:
        """Not a narrow scope — a field that is never collected. Probably a source defect."""
        relation, reason, rule = compare_constraints(
            ConstraintForm.CONTRADICTION, ConstraintForm.TAUTOLOGY
        )
        assert relation is ConstraintRelation.MATERIALLY_DIFFERENT
        assert rule == "D6-C04"
        assert relation_to_conclusion(relation) is Conclusion.DIFFERENT
        assert "never" in reason

    def test_an_unrepresentable_reference_condition_resolves_nothing(self) -> None:
        relation, _, rule = compare_constraints(
            ConstraintForm.CONDITION, ConstraintForm.INDETERMINATE
        )
        assert relation is ConstraintRelation.UNRESOLVED
        assert rule == "D6-C01"

    def test_an_unrepresentable_source_constraint_resolves_nothing(self) -> None:
        relation, _, rule = compare_constraints(
            ConstraintForm.INDETERMINATE, ConstraintForm.TAUTOLOGY
        )
        assert relation is ConstraintRelation.UNRESOLVED
        assert rule == "D6-C02"

    def test_every_relation_maps_to_a_conclusion(self) -> None:
        for relation in ConstraintRelation:
            assert relation_to_conclusion(relation) in set(Conclusion)


# ======================================================================================
# D4q — decisive value-domain mismatch
# ======================================================================================


def finding(**kwargs) -> ValueDomainFinding:
    return ValueDomainFinding(**kwargs)


class TestD4qDecidesFromGovernedRules:
    def test_incommensurable_units_are_decisive(self, model) -> None:
        decision = decide_d4q(
            finding(
                mismatch=ValueDomainMismatch.UNIT_DIMENSION,
                source_unit_dimension="mass",
                reference_unit_dimension="length",
            ),
            model=model,
        )
        assert decision.conclusion is Conclusion.YES
        assert decision.rule_id == "D4q-R01"

    def test_string_disjoint_value_sets_are_not_decisive(self, model) -> None:
        """DL-072 defect 3: no shared spelling is not no shared meaning.

        TR-002 maps by label meaning and requires only that both labels be present and
        unambiguous. "Examined - no abnormalities" and "Normal" may denote the same category.
        """
        decision = decide_d4q(
            finding(
                mismatch=ValueDomainMismatch.VALUE_SET_DISJOINT,
                reference_value_set="OVG-VS-NORMABN",
                source_labels=3,
                reference_labels=3,
            ),
            model=model,
        )
        assert decision.conclusion is Conclusion.UNKNOWN
        assert decision.rule_id == "D4q-R02"
        assert decision.missing_information
        assert "TR-002" in decision.governed_rules

    def test_a_governed_lossless_normalisation_makes_it_not_decisive(self, model) -> None:
        decision = decide_d4q(
            finding(
                mismatch=ValueDomainMismatch.VALUE_SET_PARTIAL_OVERLAP,
                reference_value_set="OVG-VS-YESNO",
                source_native_field_type="yesno",
                source_labels=2,
                reference_labels=2,
                shared_labels=1,
            ),
            model=model,
        )
        assert decision.conclusion is Conclusion.NO
        assert decision.rule_id == "D4q-R03"
        assert decision.governed_rules

    def test_a_partial_overlap_without_a_governed_bridge_is_unknown(self, model) -> None:
        decision = decide_d4q(
            finding(
                mismatch=ValueDomainMismatch.VALUE_SET_PARTIAL_OVERLAP,
                reference_value_set="OVG-VS-SEV-3",
                source_labels=5,
                reference_labels=4,
                shared_labels=3,
            ),
            model=model,
        )
        assert decision.conclusion is Conclusion.UNKNOWN
        assert decision.rule_id == "D4q-R04"
        assert decision.missing_information

    def test_a_datatype_difference_is_never_decisive_on_its_own(self, model) -> None:
        decision = decide_d4q(
            finding(
                mismatch=ValueDomainMismatch.DATATYPE_FAMILY,
                source_datatype="string",
                reference_datatype="coded",
                reference_value_set="OVG-VS-LOCAL",
            ),
            model=model,
        )
        assert decision.conclusion is Conclusion.UNKNOWN
        assert decision.rule_id == "D4q-R05"
        assert "not decisive on its own" in decision.reason

    def test_an_unrecorded_mismatch_shape_decides_nothing(self, model) -> None:
        decision = decide_d4q(finding(), model=model)
        assert decision.conclusion is Conclusion.UNKNOWN
        assert decision.missing_information

    def test_only_incommensurable_units_can_reach_yes(self, model) -> None:
        """After DL-072, `yes` is reachable through exactly one rule. Asserted so that a
        future rule producing `yes` has to be a deliberate change."""
        decisions = [
            decide_d4q(finding(mismatch=mismatch, reference_value_set="OVG-VS-SEV-3"), model=model)
            for mismatch in ValueDomainMismatch
            if mismatch is not ValueDomainMismatch.UNIT_DIMENSION
        ]
        assert all(decision.conclusion is not Conclusion.YES for decision in decisions)


class TestD4qNeitherCreatesNorApprovesATransformation:
    def test_the_decision_has_no_transformation_field(self) -> None:
        forbidden = {"transformation", "transformation_rule", "relation", "executable", "approved"}
        assert not forbidden & set(D4qDecision.__dataclass_fields__)

    def test_it_only_names_governed_rules_that_already_exist(self, model) -> None:
        decision = decide_d4q(
            finding(
                mismatch=ValueDomainMismatch.VALUE_SET_PARTIAL_OVERLAP,
                reference_value_set="OVG-VS-YESNO",
                source_native_field_type="yesno",
            ),
            model=model,
        )
        known = {rule.rule_id for rule in model.transformation_rules}
        assert set(decision.governed_rules) <= known

    def test_a_rule_that_is_not_active_is_not_relied_on(self, model) -> None:
        """A rule whose boundary is not frozen is a candidate, not a governed answer."""
        unfrozen = [
            rule.rule_id
            for rule in model.transformation_rules
            if rule.rule_status.strip().casefold() != "active"
        ]
        assert unfrozen, "the workbook is expected to carry at least one non-active rule"
        decision = decide_d4q(
            finding(
                mismatch=ValueDomainMismatch.VALUE_SET_DISJOINT,
                reference_value_set="OVG-VS-SEV-3",
            ),
            model=model,
        )
        assert not set(decision.governed_rules) & set(unfrozen)


# ======================================================================================
# Versioning
# ======================================================================================


class TestVersioning:
    @pytest.mark.parametrize(
        "key",
        [
            "d3_observation_mode",
            "d5_temporal_frame",
            "d6_constraint_logic",
            "d4q_decisive_mismatch",
        ],
    )
    def test_every_stage_17_comparator_is_in_the_scientific_policy(self, key: str) -> None:
        """A comparator outside the policy hash would let a changed reading reuse old batches."""
        assert scientific_policy_versions()[key]

    def test_the_policy_still_covers_the_earlier_stages(self) -> None:
        policy = scientific_policy_versions()
        for key in (
            "applicability",
            "reference_applicability",
            "subject_resolution",
            "occurrence_context",
            "correspondence_flags",
            "d1_comparator",
        ):
            assert policy[key]
