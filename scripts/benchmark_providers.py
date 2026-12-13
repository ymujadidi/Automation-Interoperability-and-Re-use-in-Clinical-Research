"""Run the Stage 20 judgement-provider benchmark.

    python scripts/benchmark_providers.py --config config/judgement_providers.yaml \
        --out docs/overnight/stage20_benchmark.json

**Development material only.** The cases come from the existing development/regression gold and
nothing else. No held-out case is read, and the held-out review proposal is not touched.

Every candidate is asked the **same** questions: the requests are built once from the
deterministic run and reused, so the prompt version, schema version, evidence view, routing
policy and repetition policy are identical across models by construction rather than by
discipline.

``--dry-run`` reports the eligible cases and the projected call count without contacting any
provider, which is how to size a run before starting one.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from ovg_crf_mapper.config.settings import Settings
from ovg_crf_mapper.contracts.enums import DimensionId, SourcePlatform
from ovg_crf_mapper.contracts.source_package import SourcePackage
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.evaluation.cli_entry import evaluate_package
from ovg_crf_mapper.evaluation.ovg_gold import load_ovg_gold
from ovg_crf_mapper.evaluation.provider_benchmark import (
    BENCHMARK_VERSION,
    SELECTION_RULE,
    EligibilityCountsRecord,
    ProviderBenchmark,
    build_freeze_record,
    collect_cases,
    rank_candidates,
    run_candidate,
    select,
)
from ovg_crf_mapper.infrastructure.ollama_provider import OLLAMA_ADAPTER_VERSION
from ovg_crf_mapper.infrastructure.provider_config import load_candidates
from ovg_crf_mapper.infrastructure.registry import build_provider
from ovg_crf_mapper.provenance.scientific_policy import scientific_policy_hash
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.judgement import (
    JUDGEMENT_PROMPT_VERSION,
    JUDGEMENT_SCHEMA_VERSION,
)
from ovg_crf_mapper.semantic_comparison.judgement_router import AssistancePolicy, JudgementCache
from ovg_crf_mapper.semantic_comparison.states import DimensionStatePolicy
from ovg_crf_mapper.semantic_comparison.subject_resolution import SubjectScope

#: Assistance is benchmarked for D1 and D3 only. D5 and D6 keep deterministic parsing as
#: primary for this first benchmark; D2, D4, D4q and D7 are never asked at all.
BENCHMARKED = (DimensionId.D1, DimensionId.D3)

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/judgement_providers.yaml")
    parser.add_argument("--crf", type=Path, default=ROOT / "instrument.csv")
    parser.add_argument(
        "--workbook", type=Path, default=ROOT / "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx"
    )
    parser.add_argument("--out", type=Path, default=ROOT / "docs/overnight/stage20_benchmark.json")
    parser.add_argument(
        "--freeze", type=Path, default=ROOT / "docs/overnight/STAGE_20_PROVIDER_SELECTION.json"
    )
    parser.add_argument("--cache-dir", type=Path, default=ROOT / ".ovg-benchmark-cache")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report eligible cases and projected calls; contact no provider.",
    )
    parser.add_argument(
        "--corpus-occurrences",
        type=int,
        default=100_000,
        help="Corpus size the call projection is stated for.",
    )
    args = parser.parse_args()

    candidates = load_candidates(args.config)
    model = load_reference_model(args.workbook)
    package = SourcePackage(
        source_platform=SourcePlatform.REDCAP,
        primary_crf_file=args.crf,
        subject_scope=SubjectScope.SINGLE_PARTICIPANT,
    )

    print(f"[benchmark] dataset: {candidates.benchmark_dataset_id}", flush=True)
    with use_reference_model(model):
        _, run, _ = evaluate_package(
            package,
            model=model,
            settings=Settings(),
            occurrence_gold=ROOT / "data/gold/OVG_instrument_occurrence_gold_v0_1.csv",
            pair_gold=ROOT / "data/gold/OVG_instrument_semantic_pair_gold_v0_1.csv",
            work_dir=ROOT / ".ovg-runs-stage20",
        )
        gold, _ = load_ovg_gold(
            ROOT / "data/gold/OVG_instrument_occurrence_gold_v0_1.csv",
            ROOT / "data/gold/OVG_instrument_semantic_pair_gold_v0_1.csv",
            imported=run.imported,
        )
        outputs = run.outputs()
        assert outputs.comparison is not None, "the assess stage did not run"
        assert outputs.normalised is not None, "the normalise stage did not run"
        cases, eligibility = collect_cases(
            outputs.comparison,
            gold,
            model=model,
            normalised=outputs.normalised,
            occurrences=run.imported.occurrences,
            dimensions=BENCHMARKED,
        )

    policy = AssistancePolicy(repetitions=3, require_unanimous=True)
    occurrences = len(run.imported.occurrences)
    projected = round(len(cases) / occurrences * args.corpus_occurrences * policy.repetitions)

    print(f"[benchmark] occurrences in this corpus : {occurrences}", flush=True)
    for entry in eligibility:
        print(
            f"[benchmark] {entry.dimension}: assessed={entry.pairs_assessed} "
            f"labelled={entry.labelled} deterministic_resolved={entry.deterministic_resolved} "
            f"no_evidence={entry.no_represented_evidence} eligible={entry.eligible}",
            flush=True,
        )
    print(
        f"[benchmark] eligible cases: {len(cases)}  calls per candidate: "
        f"{len(cases) * policy.repetitions}",
        flush=True,
    )
    print(
        f"[benchmark] projected calls for {args.corpus_occurrences:,} occurrences: {projected:,}",
        flush=True,
    )

    if args.dry_run:
        print("[benchmark] dry run: no provider was contacted", flush=True)
        return 0

    results = []
    for configured in candidates.candidates:
        provider = build_provider(configured)
        print(
            f"\n[benchmark] === {configured.name} ({configured.model_identifier}) "
            f"available={provider.available}",
            flush=True,
        )
        if not provider.available:
            print(f"[benchmark]     {provider.unavailable_reason}", flush=True)
        started = time.perf_counter()

        def progress(
            done: int,
            total: int,
            name: str,
            case: object,
            outcome: object,
            since: float = started,
        ) -> None:
            """Progress for a long run. `since` is bound per candidate by default argument,
            because a closure over the loop variable would report the last candidate's clock."""
            if done % 5 == 0 or done == total:
                print(
                    f"[benchmark]     {name} {done}/{total} "
                    f"({time.perf_counter() - since:.0f}s elapsed)",
                    flush=True,
                )

        with use_reference_model(model):
            result = run_candidate(
                configured.name,
                provider,
                cases,
                model=model,
                policy=policy,
                state_policy=DimensionStatePolicy(),
                cache=JudgementCache(args.cache_dir / configured.name),
                on_case=progress,
            )
        results.append(result)
        if result.available:
            print(
                f"[benchmark]     resolved={result.resolved}/{result.eligible} "
                f"agreement={result.agreement} stability={result.stability} "
                f"wrong_positive={result.wrong_positive_states} "
                f"incorrect_relations={result.incorrect_relations} "
                f"median={result.median_latency_seconds}s",
                flush=True,
            )

    winner, reason = select(results)
    benchmark = ProviderBenchmark(
        benchmark_dataset_id=candidates.benchmark_dataset_id,
        generated_at=datetime.now(UTC),
        scientific_policy_hash=scientific_policy_hash(),
        assisted_dimensions=tuple(dimension.value for dimension in BENCHMARKED),
        repetitions=policy.repetitions,
        require_unanimous=policy.require_unanimous,
        eligibility=tuple(EligibilityCountsRecord(**entry.__dict__) for entry in eligibility),
        candidates=rank_candidates(results),
        selection_rule=SELECTION_RULE,
        selected=winner.name if winner else None,
        selection_reason=reason,
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(benchmark.model_dump_json(indent=2), encoding="utf-8")
    args.freeze.write_text(
        json.dumps(
            build_freeze_record(
                benchmark,
                winner,
                adapter_version=OLLAMA_ADAPTER_VERSION,
                d1_prompt_version=JUDGEMENT_PROMPT_VERSION,
                d3_prompt_version=JUDGEMENT_PROMPT_VERSION,
                schema_version=JUDGEMENT_SCHEMA_VERSION,
            ),
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n[benchmark] version {BENCHMARK_VERSION}")
    print(f"[benchmark] selected: {winner.name if winner else 'no accepted provider'}")
    print(f"[benchmark] reason  : {reason}")
    print(f"[benchmark] written : {args.out}\n[benchmark] freeze  : {args.freeze}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
