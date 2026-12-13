"""Frozen cross-model W/F/S diagnostic. Inference never loads gold files."""

EXPERIMENT_ID = "final_diagnostic_wfs_cross_model"
RUN_ID = "final_diagnostic_wfs_cross_model-qwen3.5-4b"
PROVIDER = "ollama"
REQUIRED_MODEL = "qwen3.5:4b"
REQUIRED_DIGEST = "2a654d98e6fba55d452b7043684e9b57a947e393bbffa62485a7aac05ee4eefd"
PROMPT_VERSION = "frozen-pack-prompts-unmodified"
TEMPERATURE = 0.0
NUM_CTX = 16384
NUM_PREDICT = 256
KEEP_ALIVE = -1
ARMS = ("W", "F", "S")
CLASSIFICATION_IDS = tuple(f"Q{i:02d}" for i in range(1, 37))
SEMANTIC_IDS = tuple(f"P{i:02d}" for i in range(1, 13))
N_CLASSIFICATION_CALLS = 108
N_SEMANTIC_CALLS = 36
N_TOTAL_CALLS = 144
INSUFFICIENCY = frozenset(
    {"vocabulary_gap", "insufficient_evidence", "ambiguous_between"}
)
RELATIONS = ("conformsTo", "refines", "closeMatch", "doesNotMatch")
DIRECTIONS = ("symmetric", "A_to_B", "B_to_A", "none")
ROLE_SCOREABLE = 33
DOMAIN_SCOREABLE = 36
INTENT_SCOREABLE = 36
