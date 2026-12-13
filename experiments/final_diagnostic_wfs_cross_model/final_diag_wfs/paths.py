from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
EXPERIMENT_DIR = Path(__file__).resolve().parents[1]
FROZEN_DIR = EXPERIMENT_DIR / "frozen"
RUNS_DIR = EXPERIMENT_DIR / "runs"
ANALYSIS_DIR = EXPERIMENT_DIR / "analysis"
MANUAL_CLOUD_DIR = RUNS_DIR / "manual_cloud"
PACK_ZIP = FROZEN_DIR / "final_diagnostic_experiment_pack.zip"
MANIFEST = FROZEN_DIR / "final_diagnostic_experiment_manifest.json"
QWEN_RAW = RUNS_DIR / "qwen_raw_outputs.jsonl"
EXECUTION_MANIFEST = EXPERIMENT_DIR / "execution_manifest.json"

INFERENCE_FILES = (
    "final_diagnostic_wfs_classification_inputs.jsonl",
    "final_diagnostic_wfs_semantic_inputs.jsonl",
    "final_diagnostic_classification_prompt.txt",
    "final_diagnostic_semantic_prompt.txt",
    "final_diagnostic_classification_schema.json",
    "final_diagnostic_semantic_schema.json",
    "final_diagnostic_vocabularies_frozen.json",
)
GOLD_FILES = (
    "final_diagnostic_classification_gold_frozen.csv",
    "final_diagnostic_semantic_gold_frozen.csv",
)
