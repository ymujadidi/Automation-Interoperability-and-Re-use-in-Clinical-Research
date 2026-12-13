"""A durable, restart-safe store for one expensive decision per key.

Extracted because two caches now need exactly this and the tricky part — writing a file that
is either wholly there or not there at all — should have one implementation rather than two.
`FileD1Cache` (Stage 16) and `JudgementCache` (Stage 18) both sit on it.

**Atomic by construction.** Stage into a temporary file *in the destination directory*, flush,
`fsync`, then `os.replace`. A crash mid-write leaves a `.partial` file that is never readable
as a hit, and `sweep_temporaries` clears them. Staging in the destination directory rather than
the system temp matters: `os.replace` is only atomic within a filesystem.

**Sharded by digest prefix.** A 100,000-occurrence run at five candidates each would otherwise
put half a million files in one directory, which is slow on every filesystem and hostile on
some.

**A corrupt entry is a miss, not a crash.** It will be overwritten by the recomputation that
follows. So is an entry whose stored key does not match the key it was found under — a digest
collision or a hand-edited file is a reason to recompute, not to trust.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

__all__ = ["AtomicKeyedStore"]

_E = TypeVar("_E", bound=BaseModel)


class AtomicKeyedStore[E: BaseModel]:
    """One JSON file per entry, addressed by a digest, written atomically.

    Generic in the entry type so each caller keeps its own contract: a store that returned
    `BaseModel` would push a cast onto every call site and lose the type check that keeps the
    wiring honest.
    """

    def __init__(
        self,
        root: Path | str,
        entry_type: type[E],
        *,
        digest_of: Callable[[E], str],
    ) -> None:
        self.root = Path(root)
        self._entry_type = entry_type
        #: How to read the key digest back off a stored entry, so a mismatch can be detected.
        self._digest_of = digest_of
        self._hits = 0
        self._misses = 0

    # ------------------------------------------------------------------ paths

    def path_for(self, digest: str) -> Path:
        return self.root / digest[:2] / f"{digest}.json"

    # ------------------------------------------------------------------ read

    def get(self, digest: str) -> E | None:
        path = self.path_for(digest)
        if not path.exists():
            self._misses += 1
            return None
        try:
            entry = self._entry_type.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._misses += 1
            return None
        if self._digest_of(entry) != digest:
            self._misses += 1
            return None
        self._hits += 1
        return entry

    # ------------------------------------------------------------------ write

    def put(self, digest: str, entry: E) -> None:
        path = self.path_for(digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = entry.model_dump_json()
        handle, staged = tempfile.mkstemp(
            dir=path.parent, prefix=f".{path.stem}.", suffix=".partial"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(staged, path)
        except BaseException:
            Path(staged).unlink(missing_ok=True)
            raise

    # ------------------------------------------------------------------ housekeeping

    def sweep_temporaries(self) -> int:
        """Remove staged files a crash left behind. Returns how many."""
        removed = 0
        for stale in self.root.rglob("*.partial"):
            stale.unlink(missing_ok=True)
            removed += 1
        return removed

    def entries(self) -> int:
        return sum(1 for _ in self.root.rglob("*.json"))

    def summary(self) -> dict[str, object]:
        """Hit rate and size, for a run report."""
        looked = self._hits + self._misses
        return {
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": (self._hits / looked) if looked else None,
            "entries_on_disk": self.entries(),
            "root": str(self.root),
        }

    @property
    def hits(self) -> int:
        return self._hits

    @property
    def misses(self) -> int:
        return self._misses
