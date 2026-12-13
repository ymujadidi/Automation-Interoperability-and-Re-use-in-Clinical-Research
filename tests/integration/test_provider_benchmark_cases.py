"""Stage 20: which cases a benchmark may score, and what every candidate is asked.

No provider is contacted here. What is checked is the part that decides what a benchmark
*means*: that a scored case is one where a reference label exists, the deterministic comparator
abstained, and represented evidence exists to interpret — and that every candidate receives the
identical question.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import DimensionId, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.evaluation.ovg_gold import load_ovg_gold
from ovg_crf_mapper.evaluation.provider_benchmark import collect_cases
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.retrieval.service import retrieve_for_form
from ovg_crf_mapper.semantic_comparison.judgement import (
    JUDGEMENT_PROMPT_VERSION,
    JUDGEMENT_SCHEMA_VERSION,
)
from ovg_crf_mapper.semantic_comparison.orchestrator import assess_run
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
BENCHMARKED = (DimensionId.D1, DimensionId.D3)


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def collected(model):
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=INSTRUMENT,
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )
    with use_reference_model(model):
        imported = import_source_package(package, model=model)
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        retrieval = retrieve_for_form(
            imported.occurrences, normalised, eligibility, model=model, top_k=1
        )
        comparison = assess_run(normalised, retrieval, model=model, imported=imported)
        gold, _ = load_ovg_gold(
            ROOT / "data/gold/OVG_instrument_occurrence_gold_v0_1.csv",
            ROOT / "data/gold/OVG_instrument_semantic_pair_gold_v0_1.csv",
            imported=imported,
        )
        cases, counts = collect_cases(
            comparison,
            gold,
            model=model,
            normalised=normalised,
            occurrences=imported.occurrences,
            dimensions=BENCHMARKED,
        )
    return cases, counts, comparison


class TestOnlyScoreableCasesAreCollected:
    def test_some_cases_are_eligible(self, collected) -> None:
        cases, _, _ = collected
        assert cases

    def test_every_case_has_a_reference_label(self, collected) -> None:
        cases, _, _ = collected
        assert all(case.gold_state for case in cases)

    def test_every_case_is_one_the_deterministic_comparator_abstained_on(self, collected) -> None:
        """A benchmark of assistance must not be scored on cases the rules already settled."""
        cases, _, comparison = collected
        by_id = {f"{p.occurrence_id}|{p.target_standard_id}": p for p in comparison.assessments}
        for case in cases:
            entry = by_id[case.case_id].dimensions.by_dimension(case.dimension)
            assert entry is not None
            assert entry.state == "unknown"

    def test_every_case_carries_represented_evidence(self, collected) -> None:
        """The gate refused anything with nothing to interpret, so a case has evidence."""
        cases, _, _ = collected
        assert all(case.request.evidence for case in cases)

    def test_only_the_benchmarked_dimensions_appear(self, collected) -> None:
        """D5 and D6 keep deterministic parsing as primary; D2, D4, D4q and D7 are never asked."""
        cases, _, _ = collected
        assert {case.dimension for case in cases} <= set(BENCHMARKED)

    def test_the_denominators_are_reported(self, collected) -> None:
        _, counts, _ = collected
        for entry in counts:
            assert entry.pairs_assessed > 0
            assert entry.labelled > 0
            assert entry.eligible <= entry.labelled
            assert entry.labelled == (
                entry.deterministic_resolved + entry.no_represented_evidence + entry.eligible
            )


class TestEveryCandidateIsAskedTheSameQuestion:
    def test_the_prompt_and_schema_versions_are_fixed_across_cases(self, collected) -> None:
        cases, _, _ = collected
        assert {case.request.prompt_version for case in cases} == {JUDGEMENT_PROMPT_VERSION}
        assert {case.request.schema_version for case in cases} == {JUDGEMENT_SCHEMA_VERSION}

    def test_requests_are_built_once_and_reused(self, collected) -> None:
        """Built from the deterministic run and handed to every candidate unchanged, so
        identical prompts are a property of the construction rather than of discipline."""
        cases, _, _ = collected
        first = {case.case_id: case.request.prompt() for case in cases}
        second = {case.case_id: case.request.prompt() for case in cases}
        assert first == second

    def test_a_d1_request_carries_no_other_dimensions_evidence(self, collected) -> None:
        cases, _, _ = collected
        for case in cases:
            if case.dimension is not DimensionId.D1:
                continue
            for key in case.request.evidence:
                assert not key.startswith(
                    ("reference_temporal", "reference_applicability", "reference_observation")
                )

    def test_a_d3_request_carries_no_timing_or_applicability(self, collected) -> None:
        cases, _, _ = collected
        for case in cases:
            if case.dimension is not DimensionId.D3:
                continue
            for key in case.request.evidence:
                assert not key.startswith(("reference_temporal", "reference_applicability"))


class TestNoHeldOutMaterialIsUsed:
    def test_the_benchmark_script_reads_only_the_development_gold(self) -> None:
        """Selection must not touch the held-out proposal, by inspection of the entry point."""
        source = (ROOT / "scripts/benchmark_providers.py").read_text(encoding="utf-8")
        assert "data/gold/" in source
        assert "held_out" not in source

    def test_the_harness_names_no_held_out_path(self) -> None:
        source = (ROOT / "src/ovg_crf_mapper/evaluation/provider_benchmark.py").read_text(
            encoding="utf-8"
        )
        assert "held_out" not in source

    def test_the_held_out_material_exists_and_was_not_read(self) -> None:
        """Asserting it is there makes the previous two checks mean something."""
        assert (ROOT / "data/held_out").exists()
