"""Compact Chapter 5 supplementary W/F/S v2 runner."""

from __future__ import annotations

import sys
from pathlib import Path

V2_DIR = Path(__file__).resolve().parents[1]
V1_DIR = V2_DIR.parent / "ch5_supplementary_repository_wfs_v1"
REPO_ROOT = V2_DIR.parents[1]
SRC = REPO_ROOT / "src"

for path in (str(V2_DIR), str(V1_DIR), str(SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from ch5_supp_wfs_v2.runner import main

if __name__ == "__main__":
    raise SystemExit(main())
