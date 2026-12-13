"""The six end-to-end patterns the implementation plan requires (plan section 4).

Every one runs against a real source artefact — `instrument.csv` and the OpenClinica CRF —
rather than a fixture built to make the assertion pass.

Where the plan's stated expectation is conditional and the condition is not met, the test
asserts what actually happens and says why. Example A is the case: the plan expects
`relation=refines` *"under the supplied predicates when all required states agree"*, and on
CRF metadata alone they do not agree (DL-032), so the pipeline abstains. Asserting `refines`
here would require making the pipeline claim something its evidence does not support.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.enums import (
    ApplicabilityEvidenceStatus,
    ComponentKind,
    CoverageOutcome,
    DecisionOutcome,
    ExpressionParseStatus,
    ExternalRulesExpected,
    RuleArtifactStatus,
    SourcePlatform,
    TypingDecision,
)
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.correspondence.deriver import DerivationStatus
from ovg_crf_mapper.pipeline.orchestrator import PipelineRun, RunStore
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
OC_CRF = ROOT / "openclinica_crf_b.xls"
SYNTHETIC_RULES = (
    ROOT / "tests" / "fixtures" / "openclinica" / "synthetic_rules" / "valid_rules.xml"
)


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


class Run:
    """One completed pipeline run, indexed by the source component id a human would use."""

    def __init__(self, run: PipelineRun) -> None:
        self._run = run
        self.imported = run.imported
        self.by_component = {o.source_component_id: o for o in self.imported.occurrences}
        self.normalised = {o.occurrence_id: o for o in run._normalised().occurrences}
        self.eligibility = {a.occurrence_id: a for a in run._typed().assessments}
        self.classification = {c.occurrence_id: c for c in run._classified().results}
        self.retrieval = {r.occurrence_id: r for r in run._retrieved().results}
        self.coverage = {d.occurrence_id: d for d in run._covered().decisions}
        self.derivations: dict[str, list] = {}
        for derivation in run._derived().derivations:
            self.derivations.setdefault(derivation.occurrence_id, []).append(derivation)
        self.transformations = dict(
            zip(
                run._transformed().pair_keys,
                run._transformed().decisions,
                strict=True,
            )
        )

    def occurrence_id(self, component_id: str) -> str:
        return self.by_component[component_id].occurrence_id

    def ranked(self, component_id: str) -> list[str]:
        result = self.retrieval.get(self.occurrence_id(component_id))
        if result is None:
            return []
        return [c.standard_id for c in sorted(result.candidates, key=lambda c: c.rank)]

    def score(self, component_id: str, standard_id: str) -> float | None:
        result = self.retrieval.get(self.occurrence_id(component_id))
        if result is None:
            return None
        match = next((c for c in result.candidates if c.standard_id == standard_id), None)
        return match.combined_score if match else None

    def text(self, component_id: str) -> str:
        occurrence = self.by_component[component_id]
        raw = occurrence.source_text_normalised or re.sub(
            r"<[^>]+>", " ", occurrence.source_text_original or ""
        )
        return re.sub(r"\s+", " ", raw).strip()


def _run(package: SourcePackage, model, tmp_path, name: str) -> Run:
    with use_reference_model(model):
        pipeline = PipelineRun(package, model=model, store=RunStore(tmp_path, name))
        pipeline.execute()
        return Run(pipeline)


@pytest.fixture(scope="module")
def redcap(model, tmp_path_factory) -> Run:
    return _run(
        SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
        model,
        tmp_path_factory.mktemp("examples"),
        "RUN-examples",
    )


class TestExampleADemographicField:
    """Source: age at screening (`sc_age`)."""

    def test_the_field_is_the_one_the_example_describes(self, redcap) -> None:
        assert "age" in redcap.text("sc_age").lower()

    def test_it_is_eligible(self, redcap) -> None:
        typing = redcap.eligibility[redcap.occurrence_id("sc_age")].typing
        assert typing.decision is TypingDecision.LINKABLE

    def test_role_domain_and_intent_match_the_expectation(self, redcap) -> None:
        """Plan: role=screening, domain=DM, intent=demographics."""
        result = redcap.classification[redcap.occurrence_id("sc_age")]
        assert result.role.label == "screening"
        assert result.domain.label == "DM"
        assert result.intent.label == "demographics"

    def test_the_expected_candidate_is_retrieved_first(self, redcap) -> None:
        """Plan: candidate=OVG-DMG-004."""
        assert redcap.ranked("sc_age")[0] == "OVG-DMG-004"

    def test_coverage_finds_a_candidate(self, redcap) -> None:
        decision = redcap.coverage[redcap.occurrence_id("sc_age")]
        assert decision.outcome is CoverageOutcome.CANDIDATE_FOUND

    def test_the_relation_abstains_because_the_states_do_not_agree(self, redcap) -> None:
        """The plan expects `refines` *when all required states agree*. They do not.

        D2, D6 and others cannot be resolved from CRF metadata (DL-032), so the deriver
        abstains and names what is unresolved. Asserting `refines` here would be asserting a
        correspondence the evidence does not establish.
        """
        derivations = redcap.derivations[redcap.occurrence_id("sc_age")]
        derivation = next(d for d in derivations if d.target_standard_id == "OVG-DMG-004")
        assert derivation.derivation_status is DerivationStatus.ABSTAINED
        assert derivation.correspondence.relation is None
        assert derivation.correspondence.decision_outcome is DecisionOutcome.ABSTAIN

    def test_the_abstention_names_what_is_missing(self, redcap) -> None:
        """An abstention with no stated gap gives a reviewer nothing to resolve."""
        derivations = redcap.derivations[redcap.occurrence_id("sc_age")]
        derivation = next(d for d in derivations if d.target_standard_id == "OVG-DMG-004")
        assert derivation.unresolved_dimensions
        assert derivation.correspondence.abstention_reason


class TestExampleBDerivedToxicityGrade:
    """Source: calculated systolic blood-pressure toxicity grade (`sc_sys_grad`)."""

    def test_the_field_is_a_calculated_grade(self, redcap) -> None:
        occurrence = redcap.by_component["sc_sys_grad"]
        assert occurrence.source_derivation_raw
        assert "sc_sysbp" in occurrence.source_derivation_raw

    def test_it_is_typed_as_a_derived_value(self, redcap) -> None:
        """Plan: component_kind=derived_value."""
        typing = redcap.eligibility[redcap.occurrence_id("sc_sys_grad")].typing
        assert typing.component_kind is ComponentKind.DERIVED_VALUE

    def test_it_is_still_eligible(self, redcap) -> None:
        """A derived clinical value is linkable; DL-025's named failure mode is excluding it."""
        typing = redcap.eligibility[redcap.occurrence_id("sc_sys_grad")].typing
        assert typing.decision is TypingDecision.LINKABLE

    def test_the_derivation_expression_is_retained_and_parsed(self, redcap) -> None:
        """`derivedFrom` provenance: the grade's dependence on sc_sysbp survives.

        The raw formula is on the Stage 3 occurrence and the parsed form on the Stage 4
        normalisation result. There is exactly one of each: the duplicate occurrence-level
        parse fields were removed under DL-050.
        """
        occurrence = redcap.by_component["sc_sys_grad"]
        assert occurrence.source_derivation_raw
        normalised = redcap.normalised[occurrence.occurrence_id]
        assert normalised.derivation is not None
        assert normalised.derivation.parse_status is ExpressionParseStatus.PARSED
        assert normalised.derivation.parsed_ast is not None

    def test_the_parse_has_one_home(self, redcap) -> None:
        """DL-050: the occurrence no longer carries a second, never-written copy."""
        fields = set(type(redcap.by_component["sc_sys_grad"]).model_fields)
        assert not {f for f in fields if f.endswith(("_ast", "_parse_status"))}

    def test_the_raw_measurement_is_not_asserted_as_the_target(self, redcap) -> None:
        """Plan: the raw blood-pressure item is not the correct semantic target.

        OVG-VSP-001 is systolic blood pressure — the quantity the grade is computed *from*,
        not the quantity the grade *is*. The pipeline retrieves it and then asserts nothing.
        """
        derivations = redcap.derivations[redcap.occurrence_id("sc_sys_grad")]
        to_raw = [d for d in derivations if d.target_standard_id == "OVG-VSP-001"]
        assert all(d.correspondence.relation is None for d in to_raw)

    def test_transformation_does_not_claim_an_executable_conversion(self, redcap) -> None:
        """A grading profile and its preconditions are not present in CRF metadata."""
        occurrence_id = redcap.occurrence_id("sc_sys_grad")
        decisions = [
            decision
            for (occurrence, _), decision in redcap.transformations.items()
            if occurrence == occurrence_id
        ]
        assert decisions
        for decision in decisions:
            if decision.final_transformation_outcome != "unknown":
                assert decision.precondition_status.value != "yes"
                assert decision.missing_preconditions


class TestExampleCAdministrativeField:
    """Source: "Has the CRF been transcribed from a paper copy?" (`sc_trans`)."""

    def test_the_field_is_the_one_the_example_describes(self, redcap) -> None:
        assert "transcribed from a paper" in redcap.text("sc_trans").lower()

    def test_a_value_recording_field_is_linkable_at_typing(self, redcap) -> None:
        """Plan: typing does not reject it. Whether it has a clinical target is coverage."""
        typing = redcap.eligibility[redcap.occurrence_id("sc_trans")].typing
        assert typing.decision is TypingDecision.LINKABLE

    def test_classification_gives_the_structural_role_and_abstains_on_the_rest(
        self, redcap
    ) -> None:
        """Role now comes from the form (DL-051): an administrative field on a screening
        form is still used at screening. Domain and intent describe *what* is recorded
        rather than where, and still abstain rather than force a clinical label."""
        result = redcap.classification[redcap.occurrence_id("sc_trans")]
        assert result.role.label == "screening"
        assert result.domain.label is None
        assert result.intent.label is None

    def test_coverage_is_uncertain_rather_than_out_of_scope(self, redcap) -> None:
        """The plan says coverage *may* be outOfScope. Automation may not assert it (DL-030).

        `uncertain` is the correct automated outcome: it routes to a human who may then
        record `outOfScope`, which is a curatorial judgement about the reference model's
        scope rather than something a retriever can conclude.
        """
        decision = redcap.coverage[redcap.occurrence_id("sc_trans")]
        assert decision.outcome is CoverageOutcome.UNCERTAIN
        assert decision.outcome is not CoverageOutcome.OUT_OF_SCOPE

    def test_no_clinical_candidate_is_forced(self, redcap) -> None:
        """Plan: no forced clinical candidate. Items are retrieved; none is asserted."""
        derivations = redcap.derivations.get(redcap.occurrence_id("sc_trans"), [])
        assert all(d.correspondence.relation is None for d in derivations)


@pytest.fixture(scope="module")
def openclinica_without_rules(model, tmp_path_factory) -> Run:
    """The OpenClinica CRF imported with no rule artefacts at all."""
    return _run(
        SourcePackage(
            source_platform=SourcePlatform.OPENCLINICA3,
            primary_crf_file=OC_CRF,
            external_rules_expected=ExternalRulesExpected.UNKNOWN,
        ),
        model,
        tmp_path_factory.mktemp("example-d"),
        "RUN-example-d",
    )


class TestExampleDOpenClinicaWithoutRuleXml:
    """Input: CRF workbook only, `external_rules_expected=unknown`."""

    def test_the_import_succeeds(self, openclinica_without_rules) -> None:
        assert len(openclinica_without_rules.imported.occurrences) == 138

    def test_inline_conditions_are_parsed(self, openclinica_without_rules) -> None:
        parsed = [
            o
            for o in openclinica_without_rules.imported.occurrences
            if o.applicability_evidence_status is ApplicabilityEvidenceStatus.REPRESENTED_INLINE
        ]
        assert len(parsed) == 93
        assert all(o.source_applicability_raw for o in parsed)

    def test_items_without_an_inline_condition_do_not_become_unconditional(
        self, openclinica_without_rules
    ) -> None:
        """The failure this example exists to catch.

        With no rule artefacts supplied, "no inline condition" cannot mean "always shown":
        an external rule may exist and simply not have been provided.
        """
        without = [
            o
            for o in openclinica_without_rules.imported.occurrences
            if o.applicability_evidence_status is not ApplicabilityEvidenceStatus.REPRESENTED_INLINE
        ]
        assert without
        assert all(o.source_applicability_raw is None for o in without)
        assert all(
            o.applicability_evidence_status is ApplicabilityEvidenceStatus.NOT_AVAILABLE
            for o in without
        )

    def test_applicability_is_not_available_where_external_evidence_could_exist(
        self, openclinica_without_rules
    ) -> None:
        """Plan: applicability_evidence_status=not_available."""
        statuses = {
            o.applicability_evidence_status for o in openclinica_without_rules.imported.occurrences
        }
        assert ApplicabilityEvidenceStatus.NOT_AVAILABLE in statuses
        assert ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES not in statuses

    def test_the_rule_artefact_status_records_that_none_was_supplied(
        self, openclinica_without_rules
    ) -> None:
        assert all(
            o.rule_artifact_status is RuleArtifactStatus.NOT_SUPPLIED
            for o in openclinica_without_rules.imported.occurrences
        )

    def test_a_pair_depending_on_unresolved_evidence_abstains(
        self, openclinica_without_rules
    ) -> None:
        """Plan: D6 may become unknown/not_represented if the pair depends on it."""
        derivations = [d for pairs in openclinica_without_rules.derivations.values() for d in pairs]
        assert derivations
        assert all(d.correspondence.relation is None for d in derivations)


@pytest.fixture(scope="module")
def openclinica_pair(model, tmp_path_factory) -> tuple[Run, Run]:
    """The same CRF imported twice: without rule XML, then with the synthetic fixture."""
    root = tmp_path_factory.mktemp("example-e")
    without = _run(
        SourcePackage(source_platform=SourcePlatform.OPENCLINICA3, primary_crf_file=OC_CRF),
        model,
        root / "without",
        "RUN-e-without",
    )
    with_rules = _run(
        SourcePackage(
            source_platform=SourcePlatform.OPENCLINICA3,
            primary_crf_file=OC_CRF,
            optional_rule_files=(SYNTHETIC_RULES,),
        ),
        model,
        root / "with",
        "RUN-e-with",
    )
    return without, with_rules


class TestExampleEOpenClinicaWithRuleXml:
    """Input: the same CRF workbook plus Rule/RuleAssignment XML.

    The XML is the synthetic fixture (DL-003). It exercises the code path; it is not evidence
    about any real study's rules.
    """

    def test_the_external_artefact_is_resolved(self, openclinica_pair) -> None:
        _, with_rules = openclinica_pair
        assert all(
            o.rule_artifact_status is RuleArtifactStatus.PROVIDED_AND_PARSED
            for o in with_rules.imported.occurrences
        )

    def test_applicability_provenance_identifies_the_xml(self, openclinica_pair) -> None:
        _, with_rules = openclinica_pair
        artefacts = [a.path for a in with_rules.imported.artefacts]
        assert any("valid_rules.xml" in path for path in artefacts)

    def test_unrelated_source_fields_remain_unchanged(self, openclinica_pair) -> None:
        """Field-by-field over all 138 components: exactly two fields move (DL-038)."""
        without, with_rules = openclinica_pair
        changed: set[str] = set()
        for component_id, occurrence in without.by_component.items():
            other = with_rules.by_component[component_id]
            changed |= {
                field
                for field in type(occurrence).model_fields
                if getattr(occurrence, field) != getattr(other, field)
            }
        assert changed == {"applicability_evidence_status", "rule_artifact_status"}

    def test_supplying_rules_resolves_unknown_into_a_stated_absence(self, openclinica_pair) -> None:
        """`not_available` -> `none_encoded_in_supplied_sources`.

        Still not a claim that no rule exists: only that none was encoded in what was given.
        """
        without, with_rules = openclinica_pair
        transitions = {
            (
                occurrence.applicability_evidence_status,
                with_rules.by_component[component_id].applicability_evidence_status,
            )
            for component_id, occurrence in without.by_component.items()
            if occurrence.applicability_evidence_status
            != with_rules.by_component[component_id].applicability_evidence_status
        }
        assert transitions == {
            (
                ApplicabilityEvidenceStatus.NOT_AVAILABLE,
                ApplicabilityEvidenceStatus.NONE_ENCODED_IN_SUPPLIED_SOURCES,
            )
        }

    def test_components_with_inline_conditions_are_untouched(self, openclinica_pair) -> None:
        without, with_rules = openclinica_pair
        inline = [
            component_id
            for component_id, occurrence in without.by_component.items()
            if occurrence.applicability_evidence_status
            is ApplicabilityEvidenceStatus.REPRESENTED_INLINE
        ]
        assert len(inline) == 93
        assert all(
            with_rules.by_component[component_id].applicability_evidence_status
            is ApplicabilityEvidenceStatus.REPRESENTED_INLINE
            for component_id in inline
        )


class TestExampleFWrongHighSimilarityCandidate:
    """Source: `sc_sys_dias`, "Hypertension (diastolic, mmHg)".

    A calculated hypertension grade whose wording is dominated by "diastolic". The reference
    model's `OVG-VSP-002` is *Diastolic blood pressure* — the measurement, not a grade of it.
    This is the case the plan asks for: retrieval ranks it first with a comfortable margin,
    and the relation must still not follow.
    """

    def test_the_wrong_candidate_is_ranked_first(self, redcap) -> None:
        assert redcap.ranked("sc_sys_dias")[0] == "OVG-VSP-002"

    def test_it_is_ranked_first_by_a_wide_margin(self, redcap) -> None:
        """Not a marginal call: the top score is roughly three times the runner-up's."""
        top = redcap.score("sc_sys_dias", "OVG-VSP-002")
        second = redcap.score("sc_sys_dias", redcap.ranked("sc_sys_dias")[1])
        assert top is not None
        assert second is not None
        assert top > 2 * second

    def test_the_similarity_score_never_becomes_the_relation(self, redcap) -> None:
        """The single most important assertion in this file."""
        derivations = redcap.derivations[redcap.occurrence_id("sc_sys_dias")]
        derivation = next(d for d in derivations if d.target_standard_id == "OVG-VSP-002")
        assert derivation.correspondence.relation is None
        assert derivation.correspondence.decision_outcome is DecisionOutcome.ABSTAIN

    def test_the_pair_was_genuinely_adjudicated_not_skipped(self, redcap) -> None:
        """Abstention has to mean "assessed and undecidable", not "never looked at"."""
        derivations = redcap.derivations[redcap.occurrence_id("sc_sys_dias")]
        derivation = next(d for d in derivations if d.target_standard_id == "OVG-VSP-002")
        assert derivation.correspondence.predicate_trace is not None
        assert derivation.correspondence.predicate_trace.evaluated_rules
        assert derivation.derivation_status is DerivationStatus.ABSTAINED

    def test_the_proposition_difference_is_visible_in_the_evidence(self, redcap) -> None:
        """A reviewer must be able to see *why* it was not settled."""
        derivations = redcap.derivations[redcap.occurrence_id("sc_sys_dias")]
        derivation = next(d for d in derivations if d.target_standard_id == "OVG-VSP-002")
        assert "D2" in derivation.unresolved_dimensions
