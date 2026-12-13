"""Contradictory contract states must fail.

Each test names the scientific rule it protects, so a future relaxation is a visible
decision rather than a passing test that quietly stopped checking anything.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.correspondence import CorrespondenceDecision, PredicateTrace
from ovg_crf_mapper.contracts.enums import (
    ActorKind,
    ApplicabilityEvidenceStatus,
    ClassificationStatus,
    ComponentKind,
    CoverageGapType,
    CoverageOutcome,
    DecisionOutcome,
    DimensionId,
    EvidenceSource,
    ExternalRulesExpected,
    PreconditionState,
    SourcePlatform,
    TypingDecision,
    VocabularyAxis,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import (
    InvalidVocabularyValueError,
    use_reference_model,
)
from tests.support import builders
from tests.support.fake_validator import FakeReferenceModelValidator

pytestmark = pytest.mark.usefixtures("bound_model")


class TestD4qIsConditionalOnD4:
    """Plan Stage 1 rule: D4q is only valid when D4 is incompatible."""

    def test_d4q_is_permitted_when_d4_is_incompatible(self) -> None:
        assessments = (
            builders.dimension_assessment(DimensionId.D4, "incompatible"),
            builders.dimension_assessment(DimensionId.D4Q, "yes"),
        )
        assert builders.dimension_set(assessments).by_dimension(DimensionId.D4Q) is not None

    def test_d4q_is_rejected_when_d4_is_compatible(self) -> None:
        assessments = (
            builders.dimension_assessment(DimensionId.D4, "equivalent"),
            builders.dimension_assessment(DimensionId.D4Q, "yes"),
        )
        with pytest.raises(ValueError, match="only valid when D4"):
            builders.dimension_set(assessments)

    def test_d4q_is_rejected_without_d4(self) -> None:
        assessments = (builders.dimension_assessment(DimensionId.D4Q, "yes"),)
        with pytest.raises(ValueError, match="without D4"):
            builders.dimension_set(assessments)

    def test_the_trigger_state_is_recorded_on_the_set(self) -> None:
        """The condition applied must be reconstructable, not implied by code."""
        assert builders.dimension_set().d4q_trigger_state == "incompatible"


class TestD7IsNeverCorrespondenceDetermining:
    """design rule 6 and Dimensions.role_in_correspondence."""

    def test_d7_cannot_be_marked_determining(self) -> None:
        with pytest.raises(ValueError, match="contextual evidence"):
            builders.dimension_assessment(
                DimensionId.D7, "aligned", correspondence_determining=True
            )

    def test_d7_may_be_recorded_as_context(self) -> None:
        assessment = builders.dimension_assessment(DimensionId.D7, "different")
        assert assessment.correspondence_determining is False

    def test_d7_cannot_enter_a_predicate_trace(self) -> None:
        with pytest.raises(ValueError, match="must not appear in a correspondence predicate"):
            PredicateTrace(dimension_inputs={DimensionId.D7: "aligned"})

    def test_d7_is_excluded_from_the_defining_set(self) -> None:
        assessments = (
            builders.dimension_assessment(DimensionId.D1, "same"),
            builders.dimension_assessment(DimensionId.D7, "different"),
        )
        defining = builders.dimension_set(assessments).defining
        assert [a.dimension for a in defining] == [DimensionId.D1]


class TestOutOfScopeIsNotARelation:
    """design rules 3 and 5: outOfScope is coverage, abstain is a decision outcome.

    Two independent layers reject these. Runtime vocabulary validation refuses them because
    the workbook does not list them as correspondence relations, and a reserved-value guard
    refuses them regardless of what a loaded model permits. Both are tested, because the
    first layer depends on workbook content and the second must not.
    """

    def test_out_of_scope_is_rejected_by_vocabulary_validation(self) -> None:
        with pytest.raises(InvalidVocabularyValueError, match="correspondence_relation"):
            CorrespondenceDecision(relation="outOfScope", decision_outcome=DecisionOutcome.ASSERT)

    def test_abstain_is_rejected_by_vocabulary_validation(self) -> None:
        with pytest.raises(InvalidVocabularyValueError, match="correspondence_relation"):
            CorrespondenceDecision(relation="abstain", decision_outcome=DecisionOutcome.ASSERT)

    @pytest.mark.parametrize("reserved", ["outOfScope", "abstain", "notApplicable", "uncertain"])
    def test_reserved_values_are_refused_even_if_a_model_permits_them(self, reserved: str) -> None:
        """The guard must not depend on the workbook happening to exclude these."""
        permissive = FakeReferenceModelValidator()
        original = permissive.permitted_values

        def widened(
            axis: VocabularyAxis, *, dimension: DimensionId | None = None
        ) -> frozenset[str]:
            values = original(axis, dimension=dimension)
            if axis is VocabularyAxis.CORRESPONDENCE_RELATION:
                return values | {reserved}
            return values

        permissive.permitted_values = widened  # type: ignore[method-assign]

        with (
            use_reference_model(permissive),
            pytest.raises(ValueError, match="not a semantic relation"),
        ):
            CorrespondenceDecision(relation=reserved, decision_outcome=DecisionOutcome.ASSERT)

    def test_out_of_scope_coexists_with_a_named_pair_adjudication(self) -> None:
        """A source may be out of scope while a named candidate is still doesNotMatch."""
        coverage = builders.coverage_decision(
            outcome=CoverageOutcome.OUT_OF_SCOPE,
            coverage_gap_type=CoverageGapType.WORKFLOW_OR_SYSTEM_METADATA,
            rationale="Database lock status is repository workflow metadata.",
        )
        correspondence = builders.correspondence_decision(relation="doesNotMatch")
        assert coverage.outcome is CoverageOutcome.OUT_OF_SCOPE
        assert correspondence.relation == "doesNotMatch"


class TestAbstain:
    def test_abstain_cannot_coexist_with_a_relation(self) -> None:
        with pytest.raises(ValueError, match="cannot coexist with a relation"):
            CorrespondenceDecision(
                relation="closeMatch",
                decision_outcome=DecisionOutcome.ABSTAIN,
                abstention_reason="D6 unknown",
            )

    def test_abstain_requires_a_reason(self) -> None:
        with pytest.raises(ValueError, match="requires abstention_reason"):
            CorrespondenceDecision(decision_outcome=DecisionOutcome.ABSTAIN)

    def test_abstain_with_a_reason_is_valid(self) -> None:
        decision = CorrespondenceDecision(
            decision_outcome=DecisionOutcome.ABSTAIN,
            abstention_reason="D6 unknown: external rule evidence not supplied",
        )
        assert decision.relation is None

    def test_assert_requires_a_relation_and_a_trace(self) -> None:
        with pytest.raises(ValueError, match="requires a relation"):
            CorrespondenceDecision(decision_outcome=DecisionOutcome.ASSERT)
        with pytest.raises(ValueError, match="requires a predicate_trace"):
            CorrespondenceDecision(relation="refines", decision_outcome=DecisionOutcome.ASSERT)


class TestFrameworkGap:
    """DL-001: an unresolvable state combination is reported, not forced."""

    def test_framework_gap_cannot_be_asserted(self) -> None:
        with pytest.raises(ValueError, match="framework_gap cannot be recorded"):
            builders.correspondence_decision(framework_gap=True)

    def test_framework_gap_is_recordable_alongside_abstain(self) -> None:
        decision = CorrespondenceDecision(
            decision_outcome=DecisionOutcome.ABSTAIN,
            abstention_reason="no relation rule resolves this fully determined combination",
            framework_gap=True,
        )
        assert decision.framework_gap is True

    def test_derived_flags_must_declare_their_policy_version(self) -> None:
        with pytest.raises(ValueError, match="flag_policy_version"):
            PredicateTrace(derived_flags={"NARROWING_PRESENT": True})


class TestNotApplicableCannotProceed:
    """Plan Stage 1 rule: notApplicable cannot proceed to ordinary candidate retrieval."""

    def test_not_applicable_carries_no_candidates(self) -> None:
        with pytest.raises(ValueError, match="cannot carry retrieval candidates"):
            builders.retrieval_result(typing_decision=TypingDecision.NOT_APPLICABLE)

    def test_not_applicable_with_no_candidates_is_valid(self) -> None:
        result = builders.retrieval_result(
            typing_decision=TypingDecision.NOT_APPLICABLE, candidates=()
        )
        assert result.candidates == ()

    def test_not_applicable_assertion_carries_no_target(self) -> None:
        with pytest.raises(ValueError, match="cannot carry a target_standard_id"):
            builders.governed_assertion(
                component_typing=builders.component_typing(
                    component_kind=ComponentKind.SECTION_HEADING,
                    decision=TypingDecision.NOT_APPLICABLE,
                    reason_codes=("section_heading",),
                ),
            )

    def test_not_applicable_assertion_carries_no_dimensions(self) -> None:
        with pytest.raises(ValueError, match="cannot carry dimension assessments"):
            builders.governed_assertion(
                component_typing=builders.component_typing(
                    component_kind=ComponentKind.INSTRUCTION,
                    decision=TypingDecision.NOT_APPLICABLE,
                    reason_codes=("instruction",),
                ),
                target_standard_id=None,
                correspondence=None,
            )

    def test_presentational_kinds_cannot_be_linkable(self) -> None:
        with pytest.raises(ValueError, match="cannot be decided linkable"):
            builders.component_typing(
                component_kind=ComponentKind.INTERFACE_CONTROL,
                decision=TypingDecision.LINKABLE,
            )

    def test_derived_values_remain_linkable(self) -> None:
        """design rule 8: a calculated field can be eligible for semantic linking."""
        typing = builders.component_typing(
            component_kind=ComponentKind.DERIVED_VALUE,
            decision=TypingDecision.LINKABLE,
            reason_codes=("calculated_clinical_value",),
        )
        assert typing.may_enter_retrieval is True


class TestApprovalRequiresReview:
    """design rule 10: automated output cannot become curated or approved."""

    def test_approved_requires_reviewer_and_timestamp(self) -> None:
        with pytest.raises(ValueError, match="requires reviewed_by and reviewed_at"):
            builders.governed_assertion(link_status="approved")

    def test_approved_requires_a_human_reviewer(self, now, automated_actor) -> None:
        with pytest.raises(ValueError, match="requires review by a human actor"):
            builders.governed_assertion(
                link_status="approved",
                reviewed_at=now,
                reviewed_by=automated_actor,
            )

    def test_approved_with_a_human_reviewer_is_valid(self, now, human_actor) -> None:
        assertion = builders.governed_assertion(
            link_status="approved", reviewed_at=now, reviewed_by=human_actor
        )
        assert assertion.reviewed_by is not None
        assert assertion.reviewed_by.kind is ActorKind.HUMAN

    def test_automated_output_defaults_to_suggested(self) -> None:
        assert builders.governed_assertion().link_status == "suggested"

    def test_a_negative_assertion_can_be_approved(self, now, human_actor) -> None:
        """doesNotMatch is a substantive negative finding, distinct from status rejected."""
        assertion = builders.governed_assertion(
            correspondence=builders.correspondence_decision(relation="doesNotMatch"),
            link_status="approved",
            reviewed_at=now,
            reviewed_by=human_actor,
        )
        assert assertion.correspondence is not None
        assert assertion.correspondence.relation == "doesNotMatch"
        assert assertion.link_status == "approved"


class TestApplicabilityEvidence:
    """Missing optional evidence must never become an unconditional assertion."""

    def test_represented_status_requires_raw_evidence(self) -> None:
        with pytest.raises(ValueError, match="claims applicability is represented"):
            builders.source_occurrence(
                applicability_evidence_status=ApplicabilityEvidenceStatus.REPRESENTED_INLINE,
            )

    def test_absent_status_cannot_carry_an_expression(self) -> None:
        """Absent evidence must never become an applicability assertion."""
        with pytest.raises(ValueError, match="must not be turned into an applicability"):
            builders.source_occurrence(
                applicability_evidence_status=ApplicabilityEvidenceStatus.NOT_AVAILABLE,
                source_applicability_raw="[a] = '1'",
            )

    def test_not_available_with_nothing_supplied_is_valid(self) -> None:
        occurrence = builders.source_occurrence(
            applicability_evidence_status=ApplicabilityEvidenceStatus.NOT_AVAILABLE
        )
        assert occurrence.source_applicability_raw is None

    def test_none_encoded_is_distinct_from_not_available(self) -> None:
        """Only an explicit owner statement permits none_encoded_in_supplied_sources."""
        declared = builders.source_occurrence(
            applicability_evidence_status=(
                ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES
            )
        )
        unknown = builders.source_occurrence(
            applicability_evidence_status=ApplicabilityEvidenceStatus.NOT_AVAILABLE
        )
        assert declared.applicability_evidence_status != unknown.applicability_evidence_status

    def test_parse_failed_still_retains_the_raw_expression(self) -> None:
        """A failed parse keeps the source text; the parse status itself is Stage 4's (DL-050)."""
        occurrence = builders.source_occurrence(
            source_applicability_raw="[a] = '1' and",
            applicability_evidence_status=ApplicabilityEvidenceStatus.PARSE_FAILED,
        )
        assert occurrence.source_applicability_raw == "[a] = '1' and"

    def test_the_occurrence_carries_no_parse_status_of_its_own(self) -> None:
        """DL-050: one source of truth. The parse lives on the Stage 4 result."""
        fields = set(type(builders.source_occurrence()).model_fields)
        assert "applicability_parse_status" not in fields
        assert "derivation_parse_status" not in fields
        assert "source_applicability_ast" not in fields
        assert "source_derivation_ast" not in fields


class TestSourcePackageRules:
    def test_yaml_false_is_read_as_the_tri_state_false(self) -> None:
        package = builders.source_package(external_rules_expected=False)
        assert package.external_rules_expected is ExternalRulesExpected.FALSE
        assert package.declares_no_external_rules is True

    def test_unknown_is_not_a_declaration_of_absence(self) -> None:
        assert builders.source_package().declares_no_external_rules is False

    def test_redcap_rejects_external_rule_files(self) -> None:
        with pytest.raises(ValueError, match="not supported for the redcap platform"):
            SourcePackage(
                source_platform=SourcePlatform.REDCAP,
                primary_crf_file=Path("instrument.csv"),
                optional_rule_files=(Path("rules.xml"),),
            )

    def test_openclinica_accepts_zero_rule_files(self) -> None:
        assert builders.source_package().optional_rule_files == ()


class TestCoverageRules:
    def test_out_of_scope_requires_a_gap_type(self) -> None:
        with pytest.raises(ValueError, match="requires a coverage_gap_type"):
            builders.coverage_decision(outcome=CoverageOutcome.OUT_OF_SCOPE)

    def test_candidate_found_rejects_a_gap_type(self) -> None:
        with pytest.raises(ValueError, match="not a coverage gap"):
            builders.coverage_decision(coverage_gap_type=CoverageGapType.INSUFFICIENT_EVIDENCE)

    def test_candidate_found_requires_a_considered_candidate(self) -> None:
        with pytest.raises(ValueError, match="requires at least one considered candidate"):
            builders.coverage_decision(considered_candidates=())


class TestRetrievalRules:
    def test_ranks_must_be_dense(self) -> None:
        with pytest.raises(ValueError, match="without gaps or duplicates"):
            builders.retrieval_result(
                candidates=(
                    builders.candidate(rank=1),
                    builders.candidate(standard_id="OVG-DMG-003", rank=3),
                )
            )

    def test_a_candidate_cannot_repeat(self) -> None:
        with pytest.raises(ValueError, match="appears more than once"):
            builders.retrieval_result(
                candidates=(builders.candidate(rank=1), builders.candidate(rank=2))
            )

    def test_a_score_without_components_is_rejected(self) -> None:
        from ovg_crf_mapper.contracts.retrieval import CandidateReference

        with pytest.raises(ValueError, match="explainable by the signals"):
            CandidateReference(standard_id="OVG-DMG-004", rank=1, combined_score=0.9)


class TestTransformationRules:
    def test_unmet_preconditions_must_be_named(self) -> None:
        with pytest.raises(ValueError, match="requires missing_preconditions"):
            builders.transformation_decision(precondition_status=PreconditionState.NO)

    def test_unknown_preconditions_must_be_named(self) -> None:
        with pytest.raises(ValueError, match="requires missing_preconditions"):
            builders.transformation_decision(precondition_status=PreconditionState.UNKNOWN)

    def test_a_positive_outcome_cannot_have_unknown_preconditions(self) -> None:
        """DL-085: the workbook makes both positive outcomes conditional on them holding."""
        with pytest.raises(ValueError, match="requires established preconditions"):
            builders.transformation_decision(
                final_transformation_outcome="canDerive",
                precondition_status=PreconditionState.UNKNOWN,
                missing_preconditions=("the rule states its preconditions in prose",),
            )

    def test_a_positive_outcome_cannot_come_from_a_blocked_rule(self) -> None:
        with pytest.raises(ValueError, match="blocked under the configured policy"):
            builders.transformation_decision(
                final_transformation_outcome="canDerive",
                precondition_status=PreconditionState.NOT_APPLICABLE,
                blocked_reason="TR-015 is a development boundary and must not execute.",
            )

    def test_a_positive_outcome_names_its_rule(self) -> None:
        with pytest.raises(ValueError, match="requires a named rule"):
            builders.transformation_decision(
                final_transformation_outcome="normalisesTo",
                candidate_rule_id=None,
                candidate_rule_ids=(),
                precondition_status=PreconditionState.NOT_APPLICABLE,
            )

    def test_met_preconditions_leave_nothing_missing(self) -> None:
        with pytest.raises(ValueError, match="cannot coexist with missing_preconditions"):
            builders.transformation_decision(missing_preconditions=("threshold",))

    def test_transformation_needs_a_rule_or_evidence(self) -> None:
        """design rule 7: a relation does not prove a transformation."""
        with pytest.raises(ValueError, match="cannot rest on the semantic relation alone"):
            builders.governed_assertion(
                transformation=builders.transformation_decision(
                    final_transformation_outcome="unknown",
                    candidate_rule_id=None,
                    candidate_rule_ids=(),
                    candidate_transform_kind=None,
                    evidence=(),
                )
            )

    def test_development_boundary_status_is_retained(self) -> None:
        decision = builders.transformation_decision(
            # `unknown`, not `canDerive`: a rule the policy will not execute cannot have been
            # applied, and its preconditions are not established either (DL-085).
            final_transformation_outcome="unknown",
            candidate_rule_id="TR-015",
            candidate_rule_ids=("TR-015",),
            precondition_status=PreconditionState.UNKNOWN,
            missing_preconditions=("scale semantics not established",),
            rule_status="development_boundary_not_frozen",
            blocked_reason="TR-015 is a development boundary and must not execute.",
        )
        assert decision.rule_status == "development_boundary_not_frozen"
        assert decision.candidate_rule_id == "TR-015"


class TestDimensionEvidence:
    def test_not_represented_requires_naming_what_is_missing(self) -> None:
        with pytest.raises(ValueError, match="requires missing_information"):
            builders.dimension_assessment(
                DimensionId.D6, "unknown", evidence_source=EvidenceSource.NOT_REPRESENTED
            )

    def test_not_represented_with_named_evidence_is_valid(self) -> None:
        assessment = builders.dimension_assessment(
            DimensionId.D6,
            "unknown",
            evidence_source=EvidenceSource.NOT_REPRESENTED,
            missing_information=("OpenClinica external rule XML not supplied",),
        )
        assert assessment.state == "unknown"

    def test_a_dimension_cannot_be_assessed_twice(self) -> None:
        with pytest.raises(ValueError, match="duplicate assessments"):
            builders.dimension_set(
                (
                    builders.dimension_assessment(DimensionId.D1, "same"),
                    builders.dimension_assessment(DimensionId.D1, "different"),
                )
            )


class TestClassificationRules:
    def test_assigned_requires_a_label(self) -> None:
        from ovg_crf_mapper.contracts.classification import AxisClassification
        from ovg_crf_mapper.contracts.enums import ClassificationAxis, ClassificationSource

        with pytest.raises(ValueError, match="requires a label"):
            AxisClassification(
                axis=ClassificationAxis.ROLE,
                label=None,
                source=ClassificationSource.RULE,
                status=ClassificationStatus.ASSIGNED,
            )

    def test_unclassified_cannot_carry_a_label(self) -> None:
        from ovg_crf_mapper.contracts.enums import ClassificationAxis

        with pytest.raises(ValueError, match="cannot carry a label"):
            builders.axis_classification(
                ClassificationAxis.ROLE, "screening", status=ClassificationStatus.UNCLASSIFIED
            )

    def test_secondary_domain_cannot_duplicate_the_primary(self) -> None:
        with pytest.raises(ValueError, match="duplicates the primary domain"):
            builders.classification_result(domain_secondary="DM")


class TestGovernedAssertionConsistency:
    def test_dimension_set_must_belong_to_the_pair(self) -> None:
        with pytest.raises(ValueError, match="does not match source_occurrence_id"):
            builders.governed_assertion(
                dimensions=builders.dimension_set(occurrence_id="OCC-other-0000000000000000")
            )

    def test_asserted_relation_requires_a_named_target(self) -> None:
        with pytest.raises(ValueError, match="requires target_standard_id"):
            builders.governed_assertion(target_standard_id=None)

    def test_contracts_are_frozen(self) -> None:
        assertion = builders.governed_assertion()
        with pytest.raises(ValueError, match="frozen"):
            assertion.link_status = "approved"  # type: ignore[misc]

    def test_unknown_fields_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="Extra inputs"):
            builders.governed_assertion(not_a_real_field="x")
