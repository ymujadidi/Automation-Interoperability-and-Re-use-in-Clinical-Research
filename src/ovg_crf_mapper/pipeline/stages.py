"""The stage sequence, declared once.

Every stage has an id, the stages it depends on, a version, and the contract it produces.
Declaring them in one place is what makes the pipeline resumable: a stage's cache key is
computed from its own version plus the digests of the results it depends on, so changing a
stage invalidates it and everything downstream, and nothing else.

The order here is the order of the implementation plan, and the dependencies are real data
dependencies rather than a convenient linearisation — ``coverage`` needs retrieval but not
classification's labels, and saying so keeps a re-run of classification from discarding a
coverage result that could not have changed.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel

from ovg_crf_mapper.classification.service import CLASSIFIER_VERSION, ClassificationRun
from ovg_crf_mapper.contracts.governance import GovernedAssertion
from ovg_crf_mapper.contracts.import_result import CanonicalImportResult
from ovg_crf_mapper.correspondence.deriver import DERIVER_VERSION, DerivationRun
from ovg_crf_mapper.coverage.service import COVERAGE_VERSION, CoverageRun
from ovg_crf_mapper.eligibility.engine import EligibilityResult
from ovg_crf_mapper.eligibility.rules import RULESET_VERSION
from ovg_crf_mapper.normalisation.service import NORMALISER_VERSION, NormalisationResult
from ovg_crf_mapper.retrieval.service import RETRIEVAL_VERSION, RetrievalRun
from ovg_crf_mapper.semantic_comparison.orchestrator import COMPARISON_VERSION, ComparisonRun
from ovg_crf_mapper.transformations.engine import TRANSFORMATION_VERSION, TransformationRun

__all__ = ["STAGES", "STAGE_ORDER", "StageId", "StageSpec", "downstream_of", "spec_for"]

#: The import stage has no version constant of its own; the adapters are versioned together.
IMPORT_VERSION = "import-1.0.0"

#: Assembly is Stage 11's assembler, versioned separately from the stages it reads.
ASSEMBLY_VERSION = "assembly-1.0.0"


class StageId(StrEnum):
    """Pipeline-owned stage identifiers."""

    IMPORT = "import"
    NORMALISE = "normalise"
    TYPE = "type"
    CLASSIFY = "classify"
    RETRIEVE = "retrieve"
    COVERAGE = "coverage"
    ASSESS = "assess"
    DERIVE = "derive"
    TRANSFORM = "transform"
    ASSEMBLE = "assemble"


@dataclass(frozen=True)
class StageSpec:
    """What a stage is, what it needs, and what it produces."""

    stage_id: StageId
    depends_on: tuple[StageId, ...]
    version: str
    result_type: type[BaseModel]
    description: str
    #: True where the stage degrades rather than fails when an optional model is absent.
    degrades_without_model: bool = False


STAGES: dict[StageId, StageSpec] = {
    StageId.IMPORT: StageSpec(
        stage_id=StageId.IMPORT,
        depends_on=(),
        version=IMPORT_VERSION,
        result_type=CanonicalImportResult,
        description="Read the source package into the canonical representation.",
    ),
    StageId.NORMALISE: StageSpec(
        stage_id=StageId.NORMALISE,
        depends_on=(StageId.IMPORT,),
        version=NORMALISER_VERSION,
        result_type=NormalisationResult,
        description="Normalise datatypes, response domains, units, and constraints.",
    ),
    StageId.TYPE: StageSpec(
        stage_id=StageId.TYPE,
        depends_on=(StageId.IMPORT, StageId.NORMALISE),
        version=RULESET_VERSION,
        result_type=EligibilityResult,
        description="Type each component and decide whether it is eligible for linking.",
    ),
    StageId.CLASSIFY: StageSpec(
        stage_id=StageId.CLASSIFY,
        depends_on=(StageId.IMPORT, StageId.TYPE),
        version=CLASSIFIER_VERSION,
        result_type=ClassificationRun,
        description="Assign role, domain, and intent, or abstain.",
        degrades_without_model=True,
    ),
    StageId.RETRIEVE: StageSpec(
        stage_id=StageId.RETRIEVE,
        depends_on=(StageId.IMPORT, StageId.NORMALISE, StageId.TYPE, StageId.CLASSIFY),
        version=RETRIEVAL_VERSION,
        result_type=RetrievalRun,
        description="Retrieve top-K reference-item candidates.",
        degrades_without_model=True,
    ),
    StageId.COVERAGE: StageSpec(
        stage_id=StageId.COVERAGE,
        depends_on=(StageId.IMPORT, StageId.RETRIEVE),
        version=COVERAGE_VERSION,
        result_type=CoverageRun,
        description="Decide covered, uncertain, or a possible gap. Never outOfScope.",
    ),
    StageId.ASSESS: StageSpec(
        stage_id=StageId.ASSESS,
        # IMPORT joined the list when D2 gained the subject declaration and the source
        # text it scans for another named entity (DL-054).
        depends_on=(
            StageId.IMPORT,
            StageId.NORMALISE,
            StageId.RETRIEVE,
            StageId.CLASSIFY,
        ),
        version=COMPARISON_VERSION,
        result_type=ComparisonRun,
        description="Assess D1-D7 and D4q for each adjudicated pair.",
        degrades_without_model=True,
    ),
    StageId.DERIVE: StageSpec(
        stage_id=StageId.DERIVE,
        depends_on=(StageId.ASSESS,),
        version=DERIVER_VERSION,
        result_type=DerivationRun,
        description="Derive the correspondence relation from the workbook's predicates.",
    ),
    StageId.TRANSFORM: StageSpec(
        stage_id=StageId.TRANSFORM,
        # Normalisation as well as the comparison: `none` requires positive evidence that the
        # representations already agree, which is read from the normalised source (DL-085).
        depends_on=(StageId.NORMALISE, StageId.ASSESS),
        version=TRANSFORMATION_VERSION,
        result_type=TransformationRun,
        description="Assess transformation separately from correspondence.",
    ),
    StageId.ASSEMBLE: StageSpec(
        stage_id=StageId.ASSEMBLE,
        depends_on=(
            StageId.IMPORT,
            # DL-086: derivedFrom provenance is built at assembly from the parsed derivations.
            StageId.NORMALISE,
            StageId.TYPE,
            StageId.CLASSIFY,
            StageId.COVERAGE,
            StageId.ASSESS,
            StageId.DERIVE,
            StageId.TRANSFORM,
        ),
        version=ASSEMBLY_VERSION,
        result_type=GovernedAssertion,
        description="Assemble governed assertions with full provenance.",
    ),
}

#: Execution order. Every stage appears after everything it depends on.
STAGE_ORDER: tuple[StageId, ...] = (
    StageId.IMPORT,
    StageId.NORMALISE,
    StageId.TYPE,
    StageId.CLASSIFY,
    StageId.RETRIEVE,
    StageId.COVERAGE,
    StageId.ASSESS,
    StageId.DERIVE,
    StageId.TRANSFORM,
    StageId.ASSEMBLE,
)


def spec_for(stage_id: StageId) -> StageSpec:
    """The specification for one stage."""
    return STAGES[stage_id]


def downstream_of(stage_id: StageId) -> tuple[StageId, ...]:
    """Every stage that depends on ``stage_id``, directly or transitively.

    Used when a stage is invalidated: its dependents cannot keep a cached result computed
    from an input that has changed.
    """
    invalidated = {stage_id}
    for candidate in STAGE_ORDER:
        if invalidated & set(STAGES[candidate].depends_on):
            invalidated.add(candidate)
    return tuple(stage for stage in STAGE_ORDER if stage in invalidated and stage != stage_id)


def _dependencies_precede_dependents() -> None:
    """Fail loudly at import if the declared order contradicts the declared dependencies."""
    seen: set[StageId] = set()
    for stage_id in STAGE_ORDER:
        missing = set(STAGES[stage_id].depends_on) - seen
        if missing:
            raise RuntimeError(
                f"stage {stage_id.value!r} runs before its dependencies "
                f"{sorted(m.value for m in missing)}."
            )
        seen.add(stage_id)
    if set(STAGE_ORDER) != set(STAGES):
        raise RuntimeError("STAGE_ORDER and STAGES disagree about which stages exist.")


_dependencies_precede_dependents()
