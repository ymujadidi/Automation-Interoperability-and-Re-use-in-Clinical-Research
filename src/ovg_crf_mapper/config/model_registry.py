"""Registry of model artefacts.

Records what a model is, where it came from, and whether it is available — without
downloading anything. Plan Stage 6B requires that weights are never fetched silently and
that a missing checkpoint produces a clear capability status rather than a fabricated one.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ovg_crf_mapper.contracts.governance import ModelVersionRef
from ovg_crf_mapper.provenance.hashing import hash_file

__all__ = ["ModelArtifact", "ModelCapability", "ModelRegistry"]


class ModelArtifact(BaseModel):
    """One declared model artefact."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    role: str = Field(min_length=1, description="e.g. role_classifier, dense_encoder, reranker.")
    path: Path | None = Field(
        default=None, description="Local artefact path. None means undeclared, not remote."
    )
    expected_checksum: str | None = None
    enabled: bool = Field(default=False, description="Disabled unless explicitly configured.")
    allow_download: bool = Field(
        default=False,
        description="Weights are never fetched implicitly; this must be set deliberately.",
    )

    def to_version_ref(self) -> ModelVersionRef:
        return ModelVersionRef(
            name=self.name,
            version=self.version,
            role=self.role,
            checksum=self.expected_checksum,
        )


class ModelCapability(BaseModel):
    """Whether a declared artefact can actually be used right now."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    name: str
    role: str
    available: bool
    reason: str

    @property
    def unavailable(self) -> bool:
        return not self.available


class ModelRegistry(BaseModel):
    """Declared artefacts and their live capability status."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    artifacts: tuple[ModelArtifact, ...] = ()

    @model_validator(mode="after")
    def _roles_and_names_are_unique(self) -> ModelRegistry:
        keys = [(artifact.name, artifact.version) for artifact in self.artifacts]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate (name, version) in model registry.")
        return self

    def by_role(self, role: str) -> tuple[ModelArtifact, ...]:
        return tuple(artifact for artifact in self.artifacts if artifact.role == role)

    def capability(self, role: str) -> ModelCapability:
        """Report whether ``role`` can be served, and why not when it cannot.

        Never raises for a missing checkpoint: the pipeline is required to degrade to
        rule-only operation with a clear status rather than fail.
        """
        candidates = [artifact for artifact in self.by_role(role) if artifact.enabled]
        if not candidates:
            return ModelCapability(
                name="-",
                role=role,
                available=False,
                reason=f"no enabled artefact is declared for role {role!r}",
            )
        artifact = candidates[0]
        if artifact.path is None:
            return ModelCapability(
                name=artifact.name,
                role=role,
                available=False,
                reason=f"{artifact.name} is enabled but declares no local path",
            )
        if not artifact.path.exists():
            return ModelCapability(
                name=artifact.name,
                role=role,
                available=False,
                reason=f"{artifact.name} path does not exist: {artifact.path}",
            )
        if artifact.expected_checksum is not None:
            actual = hash_file(artifact.path)
            if actual != artifact.expected_checksum:
                return ModelCapability(
                    name=artifact.name,
                    role=role,
                    available=False,
                    reason=(
                        f"{artifact.name} checksum mismatch: expected "
                        f"{artifact.expected_checksum[:12]}, found {actual[:12]}"
                    ),
                )
        return ModelCapability(name=artifact.name, role=role, available=True, reason="available")

    def enabled_version_refs(self) -> tuple[ModelVersionRef, ...]:
        """Version references for every enabled artefact, for audit records."""
        return tuple(a.to_version_ref() for a in self.artifacts if a.enabled)
