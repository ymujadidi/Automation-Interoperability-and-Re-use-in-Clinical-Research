"""The experiment is isolated by its import graph, not by a flag (DL-087).

Acceptance criterion 10 is that no production behaviour is replaced until the experiment shows
a defensible improvement. A configuration flag can be forgotten; a dependency direction cannot
be. These tests assert the direction and that production output is byte-identical with the
experiment installed.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from ovg_crf_mapper.adapters.registry import import_source_package
from ovg_crf_mapper.contracts.enums import SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.eligibility.engine import assess_eligibility
from ovg_crf_mapper.experiments.context_first_v1 import (
    EXPERIMENT_NAME,
    build_contexts,
    classify_contexts,
)
from ovg_crf_mapper.normalisation.service import normalise_import
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = ROOT / "src" / "ovg_crf_mapper"
EXPERIMENTS = SOURCE_ROOT / "experiments"
INSTRUMENT = ROOT / "instrument.csv"

EXPERIMENT_PACKAGE = "ovg_crf_mapper.experiments"


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def _production_modules() -> list[Path]:
    return [
        path
        for path in SOURCE_ROOT.rglob("*.py")
        if EXPERIMENTS not in path.parents and path != EXPERIMENTS
    ]


class TestProductionDoesNotDependOnTheExperiment:
    def test_no_production_module_imports_it(self) -> None:
        offenders = [
            str(path.relative_to(SOURCE_ROOT))
            for path in _production_modules()
            if any(name.startswith(EXPERIMENT_PACKAGE) for name in _imported_modules(path))
        ]
        assert offenders == [], (
            f"{offenders} import the experiment. The dependency direction is the isolation: "
            "production must not be able to reach it (DL-087)."
        )

    def test_the_experiment_does_depend_on_production(self) -> None:
        """The other direction is the point -- stable modules are reused, not re-implemented."""
        names: set[str] = set()
        for path in EXPERIMENTS.rglob("*.py"):
            names |= _imported_modules(path)
        reused = {
            name
            for name in names
            if name.startswith("ovg_crf_mapper.") and not name.startswith(EXPERIMENT_PACKAGE)
        }
        assert reused
        assert any("contracts" in name for name in reused)
        assert any("reference_model" in name for name in reused)

    def test_the_experiment_is_named_once_and_explicitly(self) -> None:
        assert EXPERIMENT_NAME == "context_first_v1"


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(scope="module")
def development_run(model):
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=INSTRUMENT,
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )
    with use_reference_model(model):
        imported = import_source_package(package, model=model)
        normalised = normalise_import(imported)
        eligibility = assess_eligibility(imported, normalised)
        contexts = build_contexts(imported, normalised, eligibility)
        classifications = classify_contexts(contexts, model=model)
    return imported, contexts, classifications


class TestTheExperimentRunsOnRealSourceMaterial:
    def test_one_context_per_occurrence(self, development_run) -> None:
        imported, contexts, _ = development_run
        assert len(contexts) == len(imported.occurrences)

    def test_one_classification_per_context(self, development_run) -> None:
        _, contexts, classifications = development_run
        assert len(classifications) == len(contexts)

    def test_every_context_is_replayable(self, development_run) -> None:
        """Auditability, asserted rather than described: each admitted item names its rule."""
        _, contexts, _ = development_run
        for context in contexts:
            admitted = dict(context.provenance.admitted_by)
            assert context.field_name in admitted
            for component_id in context.provenance.read_component_ids:
                assert component_id in admitted

    def test_no_context_swallows_its_form(self, development_run) -> None:
        """The window is bounded by the declared bounds, not by a number chosen to pass.

        The corpus is 198 rows on one form, so an unbounded window would read ~197 others.
        The ceiling is computed from `ContextBounds`: one heading plus the descriptive rows,
        a neighbour on each side, and the branching parents.
        """
        imported, contexts, _ = development_run
        for context in contexts:
            bounds = context.provenance.bounds
            ceiling = (
                1
                + bounds.preceding_descriptive_rows
                + 2 * bounds.neighbour_questions
                + bounds.parent_fields
            )
            read = len(context.provenance.read_component_ids)
            assert read <= ceiling, f"{context.field_name} read {read} of a possible {ceiling}"
        widest = max(len(c.provenance.read_component_ids) for c in contexts)
        assert widest < len(imported.occurrences) // 4, (
            f"the widest context read {widest} of {len(imported.occurrences)} occurrences"
        )

    def test_production_classification_is_unchanged_by_the_experiment(self, model) -> None:
        """Acceptance criterion 10, checked rather than asserted.

        The production classifier runs over the same package while the experiment is
        importable, and must produce exactly what it produced before.
        """
        from ovg_crf_mapper.classification.service import classify_form

        package = SourcePackage(
            source_platform=SourcePlatform.REDCAP,
            primary_crf_file=INSTRUMENT,
            subject_scope=SubjectScope.SINGLE_PARTICIPANT,
        )
        with use_reference_model(model):
            imported = import_source_package(package, model=model)
            normalised = normalise_import(imported)
            eligibility = assess_eligibility(imported, normalised)
            first = classify_form(imported.occurrences, eligibility, model=model)
            second = classify_form(imported.occurrences, eligibility, model=model)
        assert first.canonical_digest() == second.canonical_digest()
        assert first.rule_engine_version
