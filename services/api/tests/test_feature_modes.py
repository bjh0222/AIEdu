"""One coherent structural run mode; no partial flag combinations."""
from __future__ import annotations

import pytest

from app.v2.contracts import DomainError
from app.v2.feature_modes import enabled_features, feature_enabled, run_mode, validate_feature_modes


def test_default_is_legacy_and_all_features_off(monkeypatch):
    monkeypatch.delenv("AIEDU_STRUCTURAL_RUN_MODE", raising=False)
    for name in (
        "AIEDU_STRUCTURED_CONTRACT_V2", "AIEDU_CONTEXT_PROJECTION_V1",
        "AIEDU_STRICT_IDENTITY", "AIEDU_COVERAGE_LEDGER_V1",
        "AIEDU_OUTPUT_BATCHING_V1", "AIEDU_A_STAGE_SPLIT_V1",
        "AIEDU_CONTENT_BLOCKS_V1", "AIEDU_CORRECTION_GUARD_V1",
    ):
        monkeypatch.delenv(name, raising=False)
    assert run_mode() == "custom"
    assert not any(enabled_features().values())


def test_enforce_mode_activates_the_complete_structural_path(monkeypatch):
    monkeypatch.setenv("AIEDU_STRUCTURAL_RUN_MODE", "enforce")
    features = validate_feature_modes()
    assert all(features.values())
    assert feature_enabled("batching") is True
    assert feature_enabled("content_blocks") is True


def test_partial_batching_without_coverage_is_refused(monkeypatch):
    monkeypatch.delenv("AIEDU_STRUCTURAL_RUN_MODE", raising=False)
    monkeypatch.setenv("AIEDU_STRUCTURED_CONTRACT_V2", "1")
    monkeypatch.setenv("AIEDU_OUTPUT_BATCHING_V1", "1")
    monkeypatch.delenv("AIEDU_COVERAGE_LEDGER_V1", raising=False)
    with pytest.raises(DomainError) as exc:
        validate_feature_modes()
    assert exc.value.code == "STRUCTURAL_FLAGS_INCONSISTENT"
    assert "AIEDU_COVERAGE_LEDGER_V1" in exc.value.details["missing_dependencies"]["AIEDU_OUTPUT_BATCHING_V1"]


def test_partial_projection_without_contract_is_refused(monkeypatch):
    monkeypatch.delenv("AIEDU_STRUCTURAL_RUN_MODE", raising=False)
    monkeypatch.setenv("AIEDU_CONTEXT_PROJECTION_V1", "1")
    monkeypatch.delenv("AIEDU_STRUCTURED_CONTRACT_V2", raising=False)
    with pytest.raises(DomainError) as exc:
        validate_feature_modes()
    assert exc.value.code == "STRUCTURAL_FLAGS_INCONSISTENT"


def test_contract_mode_without_contract_feature_is_refused(monkeypatch):
    monkeypatch.delenv("AIEDU_STRUCTURAL_RUN_MODE", raising=False)
    monkeypatch.delenv("AIEDU_STRUCTURED_CONTRACT_V2", raising=False)
    monkeypatch.setenv("AIEDU_STRUCTURED_CONTRACT_MODE", "json_object")
    with pytest.raises(DomainError) as exc:
        validate_feature_modes()
    assert exc.value.code == "STRUCTURAL_FLAGS_INCONSISTENT"


def test_explicit_custom_dependencies_are_allowed(monkeypatch):
    monkeypatch.delenv("AIEDU_STRUCTURAL_RUN_MODE", raising=False)
    monkeypatch.setenv("AIEDU_STRUCTURED_CONTRACT_V2", "1")
    monkeypatch.setenv("AIEDU_COVERAGE_LEDGER_V1", "1")
    monkeypatch.setenv("AIEDU_OUTPUT_BATCHING_V1", "1")
    features = validate_feature_modes()
    assert features["batching"] and features["coverage"] and features["contract"]
