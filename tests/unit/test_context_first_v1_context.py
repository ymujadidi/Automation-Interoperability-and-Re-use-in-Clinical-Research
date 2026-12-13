"""Stage A: bounded, auditable occurrence context (DL-087).

Fixtures are constructed REDCap data dictionaries, not a study's, so nothing here depends on a
variable name that exists in one corpus.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.experiments.context_first_v1.context import (
    ContextBounds,
    ContextSource,
    build_contexts,
    clean_label,
)
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

HEADER = (
    "Variable / Field Name,Form Name,Section Header,Field Type,Field Label,"
    '"Choices, Calculations, OR Slider Labels",Field Note,'
    "Text Validation Type OR Show Slider Number,Text Validation Min,Text Validation Max,"
    "Identifier?,Branching Logic (Show field only if...),Required Field?,"
    "Custom Alignment,Question Number (surveys only),Matrix Group Name,Matrix Ranking?,"
    "Field Annotation"
)


def row(
    name: str,
    form: str,
    field_type: str,
    label: str,
    *,
    section: str = "",
    choices: str = "",
    note: str = "",
    branching: str = "",
    validation: str = "",
) -> str:
    cells = [
        name,
        form,
        f'"{section}"',
        field_type,
        f'"{label}"',
        f'"{choices}"',
        f'"{note}"',
        validation,
        "",
        "",
        "",
        f'"{branching}"',
        "",
        "",
        "",
        "",
        "",
        "",
    ]
    return ",".join(cells)


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


def build(rows: list[str], tmp_path: Path, model, bounds: ContextBounds | None = None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "constructed.csv"
    target.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=target,
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )
    with use_reference_model(model):
        imported = import_source_package(package, model=model)
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        contexts = build_contexts(imported, normalised, eligibility, bounds=bounds)
    return {context.field_name: context for context in contexts}


@pytest.fixture(scope="module")
def screening(model, tmp_path_factory):
    """A form with a heading row, an instruction, a parent question and a dependent field."""
    rows = [
        row("sc_hd", "screening", "descriptive", "Vital signs", section="Vital signs"),
        row("sc_note", "screening", "descriptive", "Measure after five minutes seated."),
        row("sc_temp", "screening", "text", "Oral temperature", validation="number"),
        row(
            "sc_collected",
            "screening",
            "yesno",
            "Was the sample collected as scheduled?",
        ),
        row(
            "sc_reason",
            "screening",
            "text",
            "Reason",
            branching="[sc_collected] = '0'",
        ),
        row("sc_pulse", "screening", "text", "Pulse rate", note="beats per minute"),
    ]
    return build(rows, tmp_path_factory.mktemp("screening"), model)


class TestTheContextCarriesWhatTheSourceRepresents:
    def test_identity_and_wording(self, screening) -> None:
        context = screening["sc_temp"]
        assert context.field_name == "sc_temp"
        assert context.cleaned_field_label == "Oral temperature"
        assert context.form_name == "screening"

    def test_the_original_label_is_kept_beside_the_cleaned_one(self, screening) -> None:
        """The canonical layer is additional, never a replacement (design rule 9)."""
        context = screening["sc_pulse"]
        assert context.field_label is not None
        assert context.cleaned_field_label is not None

    def test_the_field_note_is_carried(self, screening) -> None:
        assert screening["sc_pulse"].field_note == "beats per minute"

    def test_representation_is_carried(self, screening) -> None:
        context = screening["sc_collected"]
        assert context.field_type == "yesno"
        assert context.datatype

    def test_choices_are_carried_where_the_source_states_them(self, model, tmp_path) -> None:
        """REDCap's `yesno` leaves the codes implicit and the normaliser does not invent
        them, so the explicit case is the one that shows choices travel."""
        contexts = build(
            [row("s", "f", "radio", "Severity", choices="1, Mild | 2, Moderate")],
            tmp_path,
            model,
        )
        assert dict(contexts["s"].choices) == {"1": "Mild", "2": "Moderate"}

    def test_the_section_path_runs_outermost_first(self, screening) -> None:
        path = screening["sc_temp"].section_path
        assert path[0] == "screening"
        assert len(path) >= 2

    def test_the_section_source_is_recorded(self, screening) -> None:
        """REDCap section context comes from a native header *or* a heading row; which one
        it was is a fact about the source, not an implementation detail."""
        assert screening["sc_temp"].section_source

    def test_the_typing_decision_is_reused_not_remade(self, screening) -> None:
        """Substantiveness comes from `TypingDecision`, not from `ComponentKind`.

        The typing stage frequently admits an ordinary question while declining to name its
        kind, so a context keyed on the kind would treat most of a form as non-substantive.
        """
        question = screening["sc_temp"]
        banner = screening["sc_hd"]
        assert question.typing_decision is TypingDecision.LINKABLE
        assert question.is_substantive
        assert banner.typing_decision is TypingDecision.NOT_APPLICABLE
        assert not banner.is_substantive


class TestHeadingAndDescriptiveContext:
    def test_the_nearest_preceding_heading_is_found(self, screening) -> None:
        assert screening["sc_temp"].nearest_preceding_heading == "Vital signs"

    def test_descriptive_text_before_the_field_is_retained(self, screening) -> None:
        assert (
            "Measure after five minutes seated." in screening["sc_temp"].preceding_descriptive_text
        )

    def test_a_field_before_any_heading_has_none(self, model, tmp_path) -> None:
        contexts = build(
            [row("a", "f", "text", "First question"), row("b", "f", "text", "Second")],
            tmp_path,
            model,
        )
        assert contexts["a"].nearest_preceding_heading is None
        assert contexts["a"].preceding_descriptive_text == ()


class TestNeighbourQuestions:
    def test_the_previous_and_next_substantive_questions_are_named(self, screening) -> None:
        context = screening["sc_reason"]
        assert context.previous_question is not None
        assert context.previous_question.component_id == "sc_collected"
        assert context.next_question is not None
        assert context.next_question.component_id == "sc_pulse"

    def test_headings_and_instructions_are_skipped_as_neighbours(self, screening) -> None:
        """They are context of a different kind, retained separately and not as questions."""
        context = screening["sc_temp"]
        # sc_temp is preceded only by the heading and the instruction, so it has no
        # previous *question* even though two rows come before it.
        assert context.previous_question is None
        assert context.nearest_preceding_heading == "Vital signs"

    def test_neighbours_do_not_cross_a_form_boundary(self, model, tmp_path) -> None:
        contexts = build(
            [
                row("a1", "form_one", "text", "Only question on form one"),
                row("b1", "form_two", "text", "Only question on form two"),
            ],
            tmp_path,
            model,
        )
        assert contexts["a1"].next_question is None
        assert contexts["b1"].previous_question is None


class TestGenericDependentFieldsInheritTheirParent:
    def test_the_parent_is_resolved_from_the_branching_expression(self, screening) -> None:
        parents = screening["sc_reason"].parent_fields
        assert [parent.component_id for parent in parents] == ["sc_collected"]
        assert parents[0].label == "Was the sample collected as scheduled?"
        assert parents[0].occurrence_id is not None

    def test_the_generic_label_is_recognised(self, screening) -> None:
        assert screening["sc_reason"].is_generic_label
        assert not screening["sc_temp"].is_generic_label

    @pytest.mark.parametrize(
        "label", ["Reason", "Please specify", "Date", "Other", "Comments", "Status"]
    )
    def test_the_generic_set_is_wording_not_a_naming_convention(
        self, model, tmp_path, label
    ) -> None:
        contexts = build(
            [
                row("parent", "f", "yesno", "Did an event occur?"),
                row("child", "f", "text", label, branching="[parent] = '1'"),
            ],
            tmp_path,
            model,
        )
        assert contexts["child"].is_generic_label

    def test_the_parent_label_is_kept_beside_the_child_never_merged(self, screening) -> None:
        context = screening["sc_reason"]
        assert context.cleaned_field_label == "Reason"
        assert context.parent_fields[0].label != context.cleaned_field_label

    def test_an_unresolvable_parent_is_listed_not_invented(self, model, tmp_path) -> None:
        contexts = build(
            [row("child", "f", "text", "Reason", branching="[not_here] = '1'")],
            tmp_path,
            model,
        )
        context = contexts["child"]
        assert "not_here" in context.provenance.unresolved_references
        assert context.parent_fields[0].occurrence_id is None
        assert context.parent_fields[0].label is None


class TestTheWindowIsBoundedAndAuditable:
    def test_every_admitted_item_names_the_rule_that_admitted_it(self, screening) -> None:
        admitted = dict(screening["sc_reason"].provenance.admitted_by)
        assert admitted["sc_reason"] == ContextSource.OWN_ROW.value
        assert admitted["sc_collected"] in {
            ContextSource.PREVIOUS_QUESTION.value,
            ContextSource.BRANCHING_PARENT.value,
        }

    def test_the_read_set_is_the_components_that_contributed(self, screening) -> None:
        read = set(screening["sc_reason"].provenance.read_component_ids)
        assert "sc_collected" in read
        assert "sc_reason" not in read, "the field's own row is not a context item"

    def test_a_whole_form_is_never_included(self, model, tmp_path) -> None:
        """Twenty questions on one form; a field sees a handful, not nineteen others."""
        rows = [row(f"q{i}", "big", "text", f"Question {i}") for i in range(20)]
        contexts = build(rows, tmp_path, model)
        read = contexts["q10"].provenance.read_component_ids
        assert len(read) <= 4, read

    def test_the_bounds_travel_with_the_context(self, screening) -> None:
        assert screening["sc_temp"].provenance.bounds.neighbour_questions >= 1
        assert screening["sc_temp"].provenance.builder_version

    def test_narrowing_the_bounds_narrows_what_was_read(self, model, tmp_path) -> None:
        rows = [
            row("a", "f", "text", "First"),
            row("b", "f", "text", "Second"),
            row("c", "f", "text", "Third"),
        ]
        wide = build(rows, tmp_path / "wide", model)
        narrow = build(
            rows, tmp_path / "narrow", model, bounds=ContextBounds(neighbour_questions=0)
        )
        assert wide["b"].previous_question is not None
        assert narrow["b"].previous_question is None
        assert narrow["b"].provenance.read_component_ids == ()

    def test_truncation_is_reported_rather_than_silent(self, model, tmp_path) -> None:
        rows = [
            row("h1", "f", "descriptive", "Note one"),
            row("h2", "f", "descriptive", "Note two"),
            row("h3", "f", "descriptive", "Note three"),
            row("q", "f", "text", "A question"),
        ]
        contexts = build(rows, tmp_path, model, bounds=ContextBounds(preceding_descriptive_rows=1))
        assert contexts["q"].provenance.truncated


class TestCleanLabel:
    def test_markup_is_stripped_and_the_words_survive(self) -> None:
        assert clean_label('<div class="x"><b>Date of birth</b></div>') == "Date of birth"

    def test_whitespace_is_collapsed(self) -> None:
        assert clean_label("  Oral   temperature \n") == "Oral temperature"

    def test_nothing_becomes_none_rather_than_an_empty_string(self) -> None:
        assert clean_label(None) is None
        assert clean_label("   ") is None
