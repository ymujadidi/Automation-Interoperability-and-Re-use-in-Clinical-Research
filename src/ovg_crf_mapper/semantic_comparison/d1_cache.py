"""A durable cache for expensive D1 pair decisions.

Only layers 2 and 3 are cached. The deterministic layer is cheaper to rerun than to look up,
and caching it would add a staleness risk for no gain.

**The key has six components**, and a decision is reused only when every one is unchanged:

1. ``source_digest`` — the concept view of the source field;
2. ``reference_digest`` — the whole reference item, so any workbook edit invalidates;
3. ``comparator_version`` — the D1 comparator, rules included;
4. ``model_id`` — the checkpoint or model that produced the decision;
5. ``prompt_schema_version`` — where a generative model produced it;
6. ``scientific_policy_hash`` — every accepted scientific reading in force.

The sixth is the one a naive cache would omit. A change to how applicability prose is read
does not change a prompt, a checkpoint or an item — but it changes what the pipeline means by
its answers, and a cached D1 decision carried across that change would be a stale scientific
judgement wearing a fresh run's provenance.

This store is **separate from the Stage 15 batch store** and does not touch it. A batch
checkpoint records the output of a stage over a batch; this records the output of one
expensive inference over one pair, and the two have different lifetimes — a pair decision
stays valid when the batch it happened to fall in is re-planned.

Writes are atomic in the same way batch commits are: stage into the destination directory,
fsync, then :func:`os.replace`. A half-written entry is never readable as a hit.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import Field

from ovg_crf_mapper.contracts.base import Contract
from ovg_crf_mapper.provenance.hashing import hash_mapping, reproducible_digest
from ovg_crf_mapper.provenance.keyed_store import AtomicKeyedStore
from ovg_crf_mapper.reference_model.models import StandardItem
from ovg_crf_mapper.semantic_comparison.d1_evidence import ConceptSourceView

__all__ = [
    "D1_CACHE_VERSION",
    "D1CacheEntry",
    "D1CacheKey",
    "D1DecisionCache",
    "FileD1Cache",
    "NullD1Cache",
    "reference_digest",
    "source_digest",
]

D1_CACHE_VERSION = "d1-decision-cache-1.0.0"


def source_digest(source: ConceptSourceView) -> str:
    """Digest of the source side's concept view.

    Over the concept view rather than the whole occurrence: two occurrences differing only in
    a value set ask the same concept question, and a cache keyed on the whole occurrence
    would miss on a difference D1 never saw.
    """
    return hash_mapping(
        {
            "question_text": source.question_text,
            "instruction": source.instruction,
            "description": source.description,
            "component_id": source.component_id,
        }
    )


def reference_digest(item: StandardItem) -> str:
    """Digest of the whole reference item.

    Whole, not just its concept fields. A workbook edit anywhere on the item is a change to
    the artefact a curator would audit against, and the cost of an occasional unnecessary
    miss is one recomputation.
    """
    return reproducible_digest(item)


class D1CacheKey(Contract):
    """What must be unchanged for a cached D1 decision to be reusable."""

    cache_version: str = D1_CACHE_VERSION
    source_digest: str = Field(min_length=1)
    reference_digest: str = Field(min_length=1)
    comparator_version: str = Field(min_length=1)
    #: Checkpoint or model identifier. ``None`` for a layer that used neither.
    model_id: str | None = None
    #: Set where a generative model produced the decision.
    prompt_schema_version: str | None = None
    scientific_policy_hash: str = Field(min_length=1)

    def digest(self) -> str:
        return hash_mapping(self.model_dump(mode="json"))

    def differs_from(self, other: D1CacheKey) -> tuple[str, ...]:
        """Which components changed. Reported rather than just "miss"."""
        mine = self.model_dump(mode="json")
        theirs = other.model_dump(mode="json")
        return tuple(name for name, value in mine.items() if theirs.get(name) != value)


class D1CacheEntry(Contract):
    """One cached decision, with the key it was made under."""

    key: D1CacheKey
    #: Which layer produced it: ``learned`` or ``generative``.
    layer: str = Field(min_length=1)
    #: The workbook D1 state, or None where the layer abstained. An abstention is cached
    #: too: re-running an expensive model to be told "cannot decide" a second time is waste.
    state: str | None = None
    reason: str | None = None
    missing_information: tuple[str, ...] = ()
    #: The layer's serialised proposal, kept whole for audit.
    payload: dict[str, object] = Field(default_factory=dict)


@runtime_checkable
class D1DecisionCache(Protocol):
    """Somewhere to keep an expensive pair decision between runs."""

    def get(self, key: D1CacheKey) -> D1CacheEntry | None: ...

    def put(self, entry: D1CacheEntry) -> None: ...

    @property
    def hits(self) -> int: ...

    @property
    def misses(self) -> int: ...


class NullD1Cache:
    """No caching. The default where no run directory is available.

    Correct rather than fast: every decision is recomputed, and nothing can go stale.
    """

    def __init__(self) -> None:
        self._misses = 0

    def get(self, key: D1CacheKey) -> D1CacheEntry | None:
        self._misses += 1
        return None

    def put(self, entry: D1CacheEntry) -> None:
        return None

    @property
    def hits(self) -> int:
        return 0

    @property
    def misses(self) -> int:
        return self._misses


class FileD1Cache:
    """One JSON file per decision, on the shared atomic keyed store.

    The storage mechanics — staged write, `fsync`, `os.replace`, sharding, corrupt-entry
    handling — live in :class:`~ovg_crf_mapper.provenance.keyed_store.AtomicKeyedStore`, which
    the Stage 18 judgement cache shares. What stays here is what is specific to a D1 decision:
    the key, and the fact that a stored entry must agree with the key it was found under.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._store: AtomicKeyedStore[D1CacheEntry] = AtomicKeyedStore(
            self.root, D1CacheEntry, digest_of=lambda entry: entry.key.digest()
        )

    def get(self, key: D1CacheKey) -> D1CacheEntry | None:
        return self._store.get(key.digest())

    def put(self, entry: D1CacheEntry) -> None:
        self._store.put(entry.key.digest(), entry)

    def sweep_temporaries(self) -> int:
        """Remove staged files a crash left behind. Returns how many."""
        return self._store.sweep_temporaries()

    def entries(self) -> int:
        return self._store.entries()

    def summary(self) -> dict[str, object]:
        """Hit rate and size, for the run report."""
        return self._store.summary()

    @property
    def hits(self) -> int:
        return self._store.hits

    @property
    def misses(self) -> int:
        return self._store.misses
