"""Assemble a per-stage evaluation report.

Two rules are structural rather than editorial.

**No collapsed score.** There is no field on :class:`EvaluationReport` for an overall number,
and no function here computes one. A single figure over a pipeline whose stages fail in
different ways and abstain at different rates would hide exactly what the report exists to
show. If a headline is wanted, the reader picks the stage it is a headline *of*.

**Reproducibility is separated from correctness.** Fidelity, distribution, and abstention
figures are properties of a run and are reported whether or not gold exists. Accuracy,
agreement, and recall need adjudicated answers and are marked *not evaluable* without them,
with the reason. The two never appear in the same section.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.evaluation.calibration import expected_calibration_error
from ovg_crf_mapper.evaluation.classification_metrics import evaluate_classification
from ovg_crf_mapper.evaluation.datasets import (
    DatasetAvailability,
    GoldDataset,
    Split,
    summarise,
)
from ovg_crf_mapper.evaluation.dimension_metrics import evaluate_dimensions
from ovg_crf_mapper.evaluation.metrics import MetricResult, Prediction
from ovg_crf_mapper.evaluation.partitions import LeakageReport, check_leakage
from ovg_crf_mapper.evaluation.predicate_check import PredicateCheckResult
from ovg_crf_mapper.evaluation.relation_metrics import (
    decision_outcome_distribution,
    evaluate_coverage,
    evaluate_relations,
)
from ovg_crf_mapper.evaluation.retrieval_metrics import evaluate_retrieval
from ovg_crf_mapper.evaluation.transformation_metrics import evaluate_transformations
from ovg_crf_mapper.evaluation.typing_metrics import (
    evaluate_eligibility,
    evaluate_import_fidelity,
    evaluate_normalisation_fidelity,
)
from ovg_crf_mapper.governance.assembler import PipelineOutputs

__all__ = ["REPORT_VERSION", "EvaluationReport", "StageEvaluation", "build_report"]

REPORT_VERSION = "evaluation-report-1.0.0"


class StageEvaluation(Contract):
    """One stage's metrics, kept separate from every other stage's."""

    stage: str = Field(min_length=1)
    #: Figures that are properties of the run: fidelity, distribution, abstention.
    reproducibility: tuple[MetricResult, ...] = ()
    #: Figures that need adjudicated answers: accuracy, agreement, recall.
    correctness: tuple[MetricResult, ...] = ()

    @property
    def evaluable(self) -> bool:
        return any(metric.value is not None for metric in self.correctness)

    def lines(self) -> tuple[str, ...]:
        out = [f"[{self.stage}]"]
        if self.reproducibility:
            out.append("  reproducibility (properties of this run):")
            out.extend(f"    {metric}" for metric in self.reproducibility)
        if self.correctness:
            out.append("  correctness (requires adjudicated answers):")
            out.extend(f"    {metric}" for metric in self.correctness)
        return tuple(out)


class EvaluationReport(Contract):
    """Every stage's evaluation, and the state of the gold data behind it."""

    report_version: str = REPORT_VERSION
    generated_at: datetime
    reference_model_version: str | None = None
    reference_model_checksum: str | None = None
    config_hash: str | None = None
    code_version: str | None = None

    gold_availability: DatasetAvailability
    gold_absence_reason: str | None = None
    #: True while any gold label awaits curator sign-off. Drives the report title: a number
    #: computed from unapproved labels must not read as a final result.
    gold_is_provisional: bool = False
    gold_approval_counts: dict[str, int] = Field(default_factory=dict)
    gold_summary: dict[str, int] = Field(default_factory=dict)
    frozen_reference_model_checksum: str | None = None
    frozen_model_matches_run: bool | None = Field(
        default=None,
        description=(
            "Dataset discipline rule 3: final evaluation runs against the frozen model. "
            "None where no model was frozen."
        ),
    )
    split: Split | None = None
    leakage: LeakageReport = Field(default_factory=LeakageReport)

    stages: tuple[StageEvaluation, ...] = ()

    def _label_count(self) -> int:
        """Labels counted once, by summing the per-axis counts."""
        return sum(count for key, count in self.gold_summary.items() if key.startswith("axis/"))

    def stage(self, name: str) -> StageEvaluation | None:
        return next((entry for entry in self.stages if entry.stage == name), None)

    @property
    def title(self) -> str:
        """What this report may honestly be called."""
        if self.gold_availability is DatasetAvailability.ABSENT:
            return "evaluation report (no gold data; correctness not evaluated)"
        if self.gold_is_provisional:
            return "PROVISIONAL REFERENCE EVALUATION"
        return "reference evaluation"

    def render(self) -> str:
        """The human-readable report."""
        header = [
            f"{self.title} - {self.report_version}",
            f"generated: {self.generated_at.isoformat()}",
            f"reference model: {self.reference_model_version} "
            f"({(self.reference_model_checksum or '')[:16]})",
            f"config: {(self.config_hash or '')[:16]}",
            "",
        ]

        if self.gold_availability is DatasetAvailability.ABSENT:
            header.extend(
                [
                    "GOLD DATA: NONE",
                    f"  {self.gold_absence_reason}",
                    "",
                    "  Every correctness figure below is reported as not evaluable. No",
                    "  accuracy, agreement, recall, or F1 has been computed, and none should",
                    "  be inferred from the reproducibility figures: those describe what this",
                    "  run did, not whether it was right.",
                    "",
                ]
            )
        else:
            header.extend(
                [
                    f"GOLD DATA: {self._label_count()} labels",
                    *(f"  {key}: {count}" for key, count in sorted(self.gold_summary.items())),
                    f"  split evaluated: {self.split.value if self.split else 'all'}",
                    f"  leakage: {self.leakage.summary()}",
                ]
            )
            if self.gold_is_provisional:
                header.extend(
                    [
                        "",
                        "  These labels are provisional_high_confidence, not curator-approved.",
                        "  Every figure below is a PROVISIONAL REFERENCE EVALUATION and must be",
                        "  reported as such until the reference rows say approved_by_curator.",
                    ]
                )
            if self.frozen_model_matches_run is False:
                header.extend(
                    [
                        "",
                        "  WARNING: the reference model used for this run is not the model",
                        "  frozen for final evaluation. Dataset discipline rule 3 requires the",
                        "  frozen model; results below are not a final evaluation.",
                    ]
                )
            header.append("")

        body: list[str] = []
        for stage in self.stages:
            body.extend(stage.lines())
            body.append("")

        return "\n".join([*header, *body]).rstrip() + "\n"

    def to_json(self) -> str:
        return json.dumps(json.loads(self.model_dump_json()), indent=2, ensure_ascii=False)


def build_report(
    outputs: PipelineOutputs,
    gold: GoldDataset,
    *,
    split: Split | None = None,
    reference_model_version: str | None = None,
    reference_model_checksum: str | None = None,
    config_hash: str | None = None,
    calibration_claimed: bool = False,
    predicate_check: PredicateCheckResult | None = None,
) -> EvaluationReport:
    """Evaluate every stage that ran, keeping the stages apart.

    A stage the run did not reach simply does not appear. It is not reported as scoring zero,
    and it is not silently folded into a neighbouring stage's figures.
    """
    stages: list[StageEvaluation] = [
        StageEvaluation(
            stage="import",
            reproducibility=evaluate_import_fidelity(outputs.imported),
        ),
        StageEvaluation(
            stage="eligibility",
            correctness=evaluate_eligibility(outputs.eligibility, gold, split=split),
        ),
    ]

    if outputs.normalised is not None:
        stages.append(
            StageEvaluation(
                stage="normalisation",
                reproducibility=evaluate_normalisation_fidelity(outputs.normalised),
            )
        )

    if outputs.classification is not None:
        classification = evaluate_classification(outputs.classification, gold, split=split)
        stages.append(
            StageEvaluation(
                stage="classification",
                reproducibility=tuple(m for m in classification if "abstention_rate" in m.name),
                correctness=(
                    *(m for m in classification if "abstention_rate" not in m.name),
                    expected_calibration_error(
                        _classification_predictions(outputs, gold, split),
                        calibration_claimed=calibration_claimed,
                    ),
                ),
            )
        )

    if outputs.retrieval is not None:
        retrieval = evaluate_retrieval(outputs.retrieval, gold, split=split)
        stages.append(
            StageEvaluation(
                stage="retrieval",
                reproducibility=tuple(m for m in retrieval if "scorable_cases" in m.name),
                correctness=tuple(m for m in retrieval if "scorable_cases" not in m.name),
            )
        )

    if outputs.coverage is not None:
        coverage = evaluate_coverage(outputs.coverage, gold, split=split)
        stages.append(
            StageEvaluation(
                stage="coverage",
                reproducibility=tuple(
                    m for m in coverage if m.name.startswith(("coverage/rate", "coverage/viol"))
                ),
                correctness=tuple(
                    m for m in coverage if not m.name.startswith(("coverage/rate", "coverage/viol"))
                ),
            )
        )

    if outputs.comparison is not None:
        dimensions = evaluate_dimensions(outputs.comparison, gold, split=split)
        stages.append(
            StageEvaluation(
                stage="semantic_dimensions",
                reproducibility=tuple(m for m in dimensions if "unknown_rate" in m.name),
                correctness=tuple(m for m in dimensions if "unknown_rate" not in m.name),
            )
        )

    if outputs.derivation is not None:
        relations = evaluate_relations(outputs.derivation, gold, split=split)
        run_properties = ("abstention_rate", "framework_gap_rate", "resolved_rate", "blocking")
        stages.append(
            StageEvaluation(
                stage="correspondence",
                reproducibility=(
                    *(m for m in relations if any(p in m.name for p in run_properties)),
                    *decision_outcome_distribution(outputs.derivation),
                ),
                correctness=tuple(
                    m for m in relations if not any(p in m.name for p in run_properties)
                ),
            )
        )

    if outputs.transformation is not None:
        transformations = evaluate_transformations(outputs.transformation, gold, split=split)
        stages.append(
            StageEvaluation(
                stage="transformation",
                reproducibility=tuple(
                    m for m in transformations if "accuracy" not in m.name and "f1" not in m.name
                ),
                correctness=tuple(
                    m for m in transformations if "accuracy" in m.name or "f1" in m.name
                ),
            )
        )

    if predicate_check is not None:
        # Its own stage. The predicates are tested against the adjudicator's states, which
        # is a different question from whether the pipeline can produce those states, and
        # burying it inside `correspondence` would let one answer stand in for the other.
        stages.append(
            StageEvaluation(
                stage="correspondence_predicates",
                correctness=(
                    predicate_check.agreement(),
                    predicate_check.agreement_on("target"),
                    predicate_check.agreement_on("hard_negative"),
                ),
            )
        )

    frozen = gold.frozen_reference_model_checksum
    return EvaluationReport(
        generated_at=datetime.now(UTC),
        reference_model_version=reference_model_version,
        reference_model_checksum=reference_model_checksum,
        config_hash=config_hash,
        code_version=outputs.code_version,
        gold_availability=gold.availability,
        gold_absence_reason=gold.absence_reason,
        gold_is_provisional=gold.provisional,
        gold_approval_counts=gold.approval_counts,
        gold_summary=summarise(gold.labels),
        frozen_reference_model_checksum=frozen,
        frozen_model_matches_run=(None if frozen is None else frozen == reference_model_checksum),
        split=split,
        leakage=check_leakage(gold.labels),
        stages=tuple(stages),
    )


def _classification_predictions(
    outputs: PipelineOutputs, gold: GoldDataset, split: Split | None
) -> list[Prediction]:
    """Role predictions with their confidences, for the calibration check."""
    from ovg_crf_mapper.evaluation.datasets import LabelledAxis

    if outputs.classification is None:
        return []
    answers = gold.as_lookup(LabelledAxis.ROLE, split)
    return [
        Prediction(
            case_id=result.occurrence_id,
            gold=answers.get(result.occurrence_id),
            predicted=result.role.label,
            confidence=result.role.fused_score or result.role.rule_score,
        )
        for result in outputs.classification.results
    ]
