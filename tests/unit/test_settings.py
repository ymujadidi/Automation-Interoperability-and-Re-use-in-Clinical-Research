"""Configuration loading, hashing, and policy validation against the reference model."""

from __future__ import annotations

from pathlib import Path

import pytest

from ovg_crf_mapper.config.settings import (
    ClassificationPolicy,
    GenerativeModelPolicy,
    GovernancePolicy,
    ReferenceModelSettings,
    SemanticPolicy,
    Settings,
    get_settings,
    use_settings,
)
from ovg_crf_mapper.contracts.validation import InvalidVocabularyValueError, use_reference_model
from tests.support.fake_validator import FakeReferenceModelValidator


class TestDefaults:
    def test_generative_model_is_disabled_by_default(self) -> None:
        """No cloud LLM calls are enabled by default."""
        settings = Settings()
        assert settings.generative_model.enabled is False
        assert settings.generative_model.allow_remote is False

    def test_remote_cannot_be_allowed_while_disabled(self) -> None:
        with pytest.raises(ValueError, match="cannot be set while the generative model"):
            GenerativeModelPolicy(enabled=False, allow_remote=True)

    def test_reference_model_is_not_required_to_be_frozen_by_default(self) -> None:
        """1.7-RC1 is a content candidate; requiring a freeze would block all work."""
        assert ReferenceModelSettings().require_frozen is False

    def test_classification_baseline_matches_the_documented_values(self) -> None:
        policy = ClassificationPolicy()
        assert policy.rule_accept_threshold == 0.55
        assert policy.rule_weight == 0.70
        assert policy.model_weight == 0.30

    def test_fusion_weights_must_sum_to_one(self) -> None:
        with pytest.raises(ValueError, match=r"must equal 1\.0"):
            ClassificationPolicy(rule_weight=0.7, model_weight=0.5)


class TestGovernancePolicy:
    def test_human_only_statuses_must_also_be_reviewed(self) -> None:
        with pytest.raises(ValueError, match="not listed as reviewed"):
            GovernancePolicy(human_only_statuses=("approved",), reviewed_statuses=("rejected",))

    def test_defaults_name_curated_and_approved(self) -> None:
        assert GovernancePolicy().human_only_statuses == ("curated", "approved")


class TestYamlAndEnvironment:
    def test_settings_load_from_yaml(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.yaml"
        path.write_text(
            "random_seed: 7\n"
            "classification:\n"
            "  rule_accept_threshold: 0.6\n"
            "  rule_weight: 0.5\n"
            "  model_weight: 0.5\n",
            encoding="utf-8",
        )
        settings = Settings.from_yaml(path)
        assert settings.random_seed == 7
        assert settings.classification.rule_accept_threshold == 0.6

    def test_non_mapping_yaml_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "bad.yaml"
        path.write_text("- just\n- a list\n", encoding="utf-8")
        with pytest.raises(TypeError, match="YAML mapping"):
            Settings.from_yaml(path)

    def test_environment_variables_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OVG_RANDOM_SEED", "99")
        assert Settings().random_seed == 99

    def test_nested_environment_variables_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OVG_GENERATIVE_MODEL__ENABLED", "true")
        assert Settings().generative_model.enabled is True

    def test_unknown_keys_are_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.yaml"
        path.write_text("nonsense_key: 1\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Extra inputs"):
            Settings.from_yaml(path)


class TestConfigHash:
    def test_identical_settings_hash_identically(self) -> None:
        assert Settings().config_hash() == Settings().config_hash()

    def test_a_changed_setting_changes_the_hash(self) -> None:
        assert Settings().config_hash() != Settings(random_seed=1).config_hash()

    def test_nested_policy_changes_reach_the_hash(self) -> None:
        changed = Settings(classification=ClassificationPolicy(rule_accept_threshold=0.6))
        assert changed.config_hash() != Settings().config_hash()


class TestBinding:
    def test_use_settings_binds_and_restores(self) -> None:
        original = get_settings().random_seed
        with use_settings(Settings(random_seed=1234)):
            assert get_settings().random_seed == 1234
        assert get_settings().random_seed == original


class TestValidationAgainstReferenceModel:
    def test_default_policies_validate_against_the_model(self) -> None:
        validator = FakeReferenceModelValidator()
        with use_reference_model(validator):
            Settings().validate_against_reference_model(validator)

    def test_an_unknown_link_status_is_rejected(self) -> None:
        settings = Settings(
            governance=GovernancePolicy(
                human_only_statuses=("blessed",),
                reviewed_statuses=("blessed", "curated", "approved", "rejected"),
            )
        )
        validator = FakeReferenceModelValidator()
        with use_reference_model(validator), pytest.raises(InvalidVocabularyValueError):
            settings.validate_against_reference_model(validator)

    def test_an_unknown_d4q_trigger_state_is_rejected(self) -> None:
        settings = Settings(semantic=SemanticPolicy(d4q_trigger_state="not_a_state"))
        validator = FakeReferenceModelValidator()
        with use_reference_model(validator), pytest.raises(InvalidVocabularyValueError):
            settings.validate_against_reference_model(validator)

    def test_require_frozen_rejects_a_release_candidate(self) -> None:
        settings = Settings(reference_model=ReferenceModelSettings(require_frozen=True))
        validator = FakeReferenceModelValidator(frozen=False)
        with use_reference_model(validator), pytest.raises(ValueError, match="not a dated freeze"):
            settings.validate_against_reference_model(validator)

    def test_checksum_mismatch_is_rejected(self) -> None:
        settings = Settings(reference_model=ReferenceModelSettings(expected_checksum="f" * 64))
        validator = FakeReferenceModelValidator(checksum="0" * 64)
        with (
            use_reference_model(validator),
            pytest.raises(ValueError, match="checksum does not match"),
        ):
            settings.validate_against_reference_model(validator)

    def test_the_flag_policy_is_marked_deferred(self) -> None:
        """DL-001 is not implemented at Stage 1 and must not appear to be."""
        assert SemanticPolicy().correspondence_flag_policy_version == "DL-001-deferred"
