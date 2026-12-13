"""Component typing and eligibility."""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import ComponentKind, SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import EligibilityAssessment, assess_eligibility
from ovg_crf_mapper.eligibility.rules import RULES
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
DIAG_CRF = ROOT / "openclinica_crf_a.xls"

# Properties of the supplied fixture.
FIXTURE_DESCRIPTIVE_ROWS = 44
FIXTURE_CALC_FIELDS = 7
FIXTURE_LINKABLE = 154


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


def run(model, platform: SourcePlatform, path: Path):
    with use_reference_model(model):
        imported = import_source_package(
            SourcePackage(source_platform=platform, primary_crf_file=path), model=model
        )
        return imported, assess_eligibility(imported, normalise_import(imported))


@pytest.fixture(scope="module")
def redcap(model):
    return run(model, SourcePlatform.REDCAP, INSTRUMENT)


class TestRuleset:
    def test_rules_have_unique_ids(self) -> None:
        ids = [rule.rule_id for rule in RULES]
        assert len(set(ids)) == len(ids)

    def test_the_ruleset_ends_with_a_catch_all(self) -> None:
        """No component may fall through without a decision."""
        assert RULES[-1].rule_id == "ELIG-999"

    def test_every_rule_has_a_description(self) -> None:
        assert all(rule.description for rule in RULES)


class TestDecisionsOnTheRealFixture:
    def test_display_rows_are_not_applicable(self, redcap) -> None:
        _, result = redcap
        assert len(result.not_applicable) == FIXTURE_DESCRIPTIVE_ROWS

    def test_value_bearing_components_are_linkable(self, redcap) -> None:
        _, result = redcap
        assert len(result.linkable) == FIXTURE_LINKABLE

    def test_calculated_values_stay_linkable(self, redcap) -> None:
        """design rule 8: a calculated field can be eligible for semantic linking."""
        _, result = redcap
        derived = [
            a for a in result.assessments if a.typing.component_kind is ComponentKind.DERIVED_VALUE
        ]
        assert len(derived) == FIXTURE_CALC_FIELDS
        assert all(a.typing.decision is TypingDecision.LINKABLE for a in derived)

    def test_headings_and_instructions_are_distinguished(self, redcap) -> None:
        _, result = redcap
        kinds = [a.typing.component_kind for a in result.not_applicable]
        assert kinds.count(ComponentKind.SECTION_HEADING) == 19
        assert kinds.count(ComponentKind.INSTRUCTION) == 21

    def test_every_assessment_names_the_rule_that_decided_it(self, redcap) -> None:
        _, result = redcap
        assert all(a.rule_id for a in result.assessments)
        assert all(a.rules_considered for a in result.assessments)

    def test_the_rule_path_is_visible(self, redcap) -> None:
        """Which rules were tried before one fired is part of the audit trail."""
        _, result = redcap
        linkable = result.linkable[0]
        assert linkable.rules_considered[-1] == linkable.rule_id
        assert len(linkable.rules_considered) > 1


class TestKindIsSeparateFromDecision:
    """DL-025: whether a value is clinical or administrative is Chapter 5's question."""

    def test_eligible_components_do_not_claim_a_clinical_kind(self, redcap) -> None:
        _, result = redcap
        plain = [a for a in result.linkable if a.rule_id == "ELIG-005"]
        assert plain
        assert all(a.typing.component_kind is ComponentKind.UNKNOWN for a in plain)

    def test_the_unresolved_kind_is_flagged(self, redcap) -> None:
        _, result = redcap
        assert len(result.kind_unresolved) == 147
        assert all(a.kind_requires_specification for a in result.kind_unresolved)

    def test_an_unsettled_kind_does_not_block_eligibility(self, redcap) -> None:
        _, result = redcap
        assert all(a.may_enter_retrieval for a in result.kind_unresolved)

    def test_an_unsettled_decision_cannot_be_linkable(self, redcap) -> None:
        """The contract refuses to force a boundary the specification does not settle."""
        _, result = redcap
        assessment = result.linkable[0]
        with pytest.raises(ValueError, match="cannot be"):
            EligibilityAssessment(
                occurrence_id=assessment.occurrence_id,
                typing=assessment.typing,
                rule_id="TEST",
                decision_requires_specification=True,
            )


class TestObservationsAreNotDecisions:
    """Stage 3 evidence feeds the rules; it never is the decision."""

    def test_presentation_markup_alone_does_not_decide(self, redcap) -> None:
        _, result = redcap
        # Every not-applicable outcome rests on the platform's own display-only interaction,
        # not on a colour. Markup only refines which kind of display row it is.
        for assessment in result.not_applicable:
            assert "records_no_value" in assessment.typing.reason_codes

    def test_a_label_and_a_type_are_not_sufficient(self, model) -> None:
        """Plan rule 6. A descriptive row has both and is still not linkable."""
        imported, result = run(model, SourcePlatform.REDCAP, INSTRUMENT)
        by_id = {o.occurrence_id: o for o in imported.occurrences}
        heading = next(
            a
            for a in result.not_applicable
            if by_id[a.occurrence_id].source_component_id == "sc_hd"
        )
        assert by_id[heading.occurrence_id].source_text_normalised
        assert by_id[heading.occurrence_id].source_native_field_type == "descriptive"
        assert heading.typing.decision is TypingDecision.NOT_APPLICABLE


class TestNoRetrievalHappens:
    def test_no_assessment_names_a_reference_item(self, redcap) -> None:
        _, result = redcap
        assert "OVG-" not in str(result.model_dump())

    def test_no_assessment_carries_a_relation_or_axis(self, redcap) -> None:
        _, result = redcap
        forbidden = {"relation", "role", "domain", "intent", "standard_id"}
        assert not (forbidden & set(result.assessments[0].model_dump()))


class TestOpenClinica:
    def test_openclinica_components_are_typed(self, model) -> None:
        _, result = run(model, SourcePlatform.OPENCLINICA3, DIAG_CRF)
        assert len(result.assessments) == 71
        assert len(result.linkable) == 71

    def test_the_ruleset_version_is_recorded(self, model) -> None:
        _, result = run(model, SourcePlatform.OPENCLINICA3, DIAG_CRF)
        assert result.ruleset_version


class TestDeterminism:
    def test_repeated_assessment_agrees(self, model) -> None:
        _, first = run(model, SourcePlatform.REDCAP, INSTRUMENT)
        _, second = run(model, SourcePlatform.REDCAP, INSTRUMENT)
        assert first.canonical_digest() == second.canonical_digest()

    def test_order_is_preserved(self, redcap) -> None:
        _, result = redcap
        assert [a.source_order for a in result.assessments] == list(range(1, 199))


class TestMismatchedInputs:
    def test_a_missing_normalised_counterpart_fails_loudly(self, model) -> None:
        with use_reference_model(model):
            imported = import_source_package(
                SourcePackage(source_platform=SourcePlatform.REDCAP, primary_crf_file=INSTRUMENT),
                model=model,
            )
            normalised = normalise_import(imported)
            trimmed = normalised.model_copy(update={"occurrences": normalised.occurrences[1:]})
            with pytest.raises(ValueError, match="no normalised counterpart"):
                assess_eligibility(imported, trimmed)
