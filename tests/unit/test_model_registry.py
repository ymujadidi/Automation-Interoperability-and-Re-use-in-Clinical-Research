"""Model registry capability reporting.

A missing checkpoint must produce a clear capability status, never a fabricated model and
never an exception that halts the pipeline.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.config.model_registry import ModelArtifact, ModelRegistry


def artifact(**overrides: object) -> ModelArtifact:
    return ModelArtifact(
        **{
            "name": "bio-clinicalbert-role",
            "version": "1.0.0",
            "role": "role_classifier",
            **overrides,
        }  # type: ignore[arg-type]
    )


class TestCapability:
    def test_no_declared_artefact_reports_unavailable(self) -> None:
        capability = ModelRegistry().capability("role_classifier")
        assert capability.unavailable
        assert "no enabled artefact" in capability.reason

    def test_a_disabled_artefact_is_not_used(self) -> None:
        registry = ModelRegistry(artifacts=(artifact(enabled=False),))
        assert registry.capability("role_classifier").unavailable

    def test_an_enabled_artefact_without_a_path_reports_why(self) -> None:
        registry = ModelRegistry(artifacts=(artifact(enabled=True),))
        capability = registry.capability("role_classifier")
        assert capability.unavailable
        assert "declares no local path" in capability.reason

    def test_a_missing_file_reports_why(self, tmp_path: Path) -> None:
        registry = ModelRegistry(artifacts=(artifact(enabled=True, path=tmp_path / "absent.pt"),))
        capability = registry.capability("role_classifier")
        assert capability.unavailable
        assert "does not exist" in capability.reason

    def test_a_present_file_is_available(self, tmp_path: Path) -> None:
        weights = tmp_path / "weights.pt"
        weights.write_bytes(b"not really weights")
        registry = ModelRegistry(artifacts=(artifact(enabled=True, path=weights),))
        assert registry.capability("role_classifier").available

    def test_a_checksum_mismatch_reports_why(self, tmp_path: Path) -> None:
        weights = tmp_path / "weights.pt"
        weights.write_bytes(b"not really weights")
        registry = ModelRegistry(
            artifacts=(artifact(enabled=True, path=weights, expected_checksum="f" * 64),)
        )
        capability = registry.capability("role_classifier")
        assert capability.unavailable
        assert "checksum mismatch" in capability.reason

    def test_capability_never_raises_for_a_missing_model(self, tmp_path: Path) -> None:
        """Degrade to rule-only operation, not a crash."""
        registry = ModelRegistry(artifacts=(artifact(enabled=True, path=tmp_path / "x"),))
        assert registry.capability("role_classifier").unavailable is True


class TestDeclaration:
    def test_downloads_are_off_by_default(self) -> None:
        """Weights are never fetched implicitly."""
        assert artifact().allow_download is False

    def test_artefacts_are_disabled_by_default(self) -> None:
        assert artifact().enabled is False

    def test_duplicate_name_and_version_is_refused(self) -> None:
        with pytest.raises(ValueError, match="duplicate"):
            ModelRegistry(artifacts=(artifact(), artifact()))

    def test_version_refs_cover_only_enabled_artefacts(self, tmp_path: Path) -> None:
        registry = ModelRegistry(
            artifacts=(
                artifact(enabled=True, path=tmp_path),
                artifact(name="dense-encoder", role="dense_encoder", enabled=False),
            )
        )
        refs = registry.enabled_version_refs()
        assert [ref.name for ref in refs] == ["bio-clinicalbert-role"]
