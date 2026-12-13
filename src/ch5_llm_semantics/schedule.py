"""Seeded execution schedule. One independent request per pair/model/condition/repetition."""

from __future__ import annotations

import hashlib
import random
from collections.abc import Sequence

from ch5_llm_semantics.config import CONDITIONS, ExperimentConfig
from ch5_llm_semantics.schemas import InferenceBundle

__all__ = ["ScheduledUnit", "build_schedule"]


class ScheduledUnit:
    def __init__(
        self,
        *,
        run_id: str,
        model_revision: str,
        pair_id: str,
        condition: str,
        repetition: int,
        input_hash: str,
        lineage_id: str | None,
    ) -> None:
        self.run_id = run_id
        self.model_revision = model_revision
        self.pair_id = pair_id
        self.condition = condition
        self.repetition = repetition
        self.input_hash = input_hash
        self.lineage_id = lineage_id
        self.unit_id = "|".join(
            (run_id, model_revision, pair_id, condition, str(repetition), input_hash)
        )


def build_schedule(
    config: ExperimentConfig,
    bundles: Sequence[InferenceBundle],
    *,
    run_id: str,
    model_revisions: Sequence[str],
) -> tuple[ScheduledUnit, ...]:
    rng = random.Random(config.schedule_seed)
    units: list[ScheduledUnit] = []
    for bundle in bundles:
        for model in model_revisions:
            conditions = list(CONDITIONS)
            rng.shuffle(conditions)
            for condition in conditions:
                rendering = bundle.renderings[condition.value]
                for repetition in range(config.n_repetitions):
                    units.append(
                        ScheduledUnit(
                            run_id=run_id,
                            model_revision=model,
                            pair_id=bundle.pair_id,
                            condition=condition.value,
                            repetition=repetition,
                            input_hash=rendering.rendering_hash,
                            lineage_id=None,
                        )
                    )
    # Balance condition order within each model across pairs is produced by the per-pair shuffle
    # with a seeded RNG. The order is preserved on resume by storing this sequence.
    digest = hashlib.sha256(config.experiment_id.encode()).hexdigest()[:8]
    _ = digest
    return tuple(units)
