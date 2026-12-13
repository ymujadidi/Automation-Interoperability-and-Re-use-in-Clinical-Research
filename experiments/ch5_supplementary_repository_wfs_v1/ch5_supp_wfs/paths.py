from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
EXPERIMENT_DIR = Path(__file__).resolve().parents[1]
WORK_RETRO = REPO_ROOT / "experiments" / "ch5_llm_semantics" / "work" / "retrospective"
RESTRICTED = (
    REPO_ROOT
    / "experiments"
    / "ch5_llm_semantics"
    / "restricted"
    / "Ch5_Rapid_Reanalysis_Restricted_References"
)
WORKBOOK = REPO_ROOT / "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx"
FAILED_RUN_ID = "ch5_llm_retrospective_reviewed_v1-ollama-qwen3.6-27b"
FAILED_LEDGER = WORK_RETRO / "ledger.sqlite3"

FAILED_22_PAIR_IDS = frozenset(
    {
        "PR-0432ff05a973b7ff6641",
        "PR-1292f0977bf550185e23",
        "PR-179832ac2957c2839a38",
        "PR-282ef5b145827d7a27f4",
        "PR-2b277b2fef0a8c7277c5",
        "PR-2bcac249edfde8c264eb",
        "PR-393ac1c912d61830709e",
        "PR-3d8aece89d7e44181c12",
        "PR-643c53121e17eaa1ce03",
        "PR-694c81e25c54d86c5d2f",
        "PR-6da57f95bf6c7e619859",
        "PR-9c8dee6743729adef755",
        "PR-a54562c96bb4e01d0410",
        "PR-a6ab4dbd5bef711ad58d",
        "PR-b9159f9b92c9bc976554",
        "PR-be664b352a09f4bbb371",
        "PR-c161948bca6695be7a90",
        "PR-e7674585cb38b44f76bf",
        "PR-ecffe625ffcb3c048b63",
        "PR-f60ebcecf181542d4b20",
        "PR-f6964d2ddf587af36619",
        "PR-f79d7164123877cb037a",
    }
)
