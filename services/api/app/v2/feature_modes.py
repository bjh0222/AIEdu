"""One consistent admission mode for opt-in structural-output features.

Individual flags remain available for compatibility and focused tests. New
configured canaries should set ``AIEDU_STRUCTURAL_RUN_MODE=enforce`` so every
dependent stage uses the same contract/projection/identity/coverage policy.
"""
from __future__ import annotations

import os
from collections.abc import Mapping

from .contracts import DomainError

RUN_MODE_FLAG = "AIEDU_STRUCTURAL_RUN_MODE"
_TRUE = {"1", "true", "yes", "on", "enforce", "enabled"}
_FALSE = {"0", "false", "no", "off", "legacy", "disabled"}

FLAGS = {
    "contract": "AIEDU_STRUCTURED_CONTRACT_V2",
    "projection": "AIEDU_CONTEXT_PROJECTION_V1",
    "strict_identity": "AIEDU_STRICT_IDENTITY",
    "coverage": "AIEDU_COVERAGE_LEDGER_V1",
    "batching": "AIEDU_OUTPUT_BATCHING_V1",
    "a_stage_split": "AIEDU_A_STAGE_SPLIT_V1",
    "content_blocks": "AIEDU_CONTENT_BLOCKS_V1",
    "correction_guard": "AIEDU_CORRECTION_GUARD_V1",
}

_DEPENDENCIES = {
    "projection": ("contract",),
    "strict_identity": ("contract",),
    "coverage": ("contract",),
    "batching": ("contract", "coverage"),
    "a_stage_split": ("contract",),
    "content_blocks": ("contract", "coverage"),
    "correction_guard": ("contract",),
}


def _values(environ: Mapping[str, str] | None = None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def _truth(value: object) -> bool:
    return str(value or "").strip().lower() in _TRUE


def run_mode(environ: Mapping[str, str] | None = None) -> str:
    raw = str(_values(environ).get(RUN_MODE_FLAG, "")).strip().lower()
    if raw in _TRUE:
        return "enforce"
    if raw in _FALSE:
        return "legacy"
    return "custom"


def feature_enabled(name: str, environ: Mapping[str, str] | None = None) -> bool:
    """Resolve one feature without changing the historical flag-off default."""

    if name not in FLAGS:
        raise KeyError(name)
    values = _values(environ)
    mode = run_mode(values)
    if mode == "enforce":
        return True
    if mode == "legacy":
        return False
    return _truth(values.get(FLAGS[name], "0"))


def enabled_features(environ: Mapping[str, str] | None = None) -> dict[str, bool]:
    return {name: feature_enabled(name, environ) for name in FLAGS}


def validate_feature_modes(environ: Mapping[str, str] | None = None) -> dict[str, bool]:
    """Fail closed when a partial flag combination would mix incompatible paths."""

    values = _values(environ)
    mode = run_mode(values)
    features = enabled_features(values)
    if features["contract"]:
        configured_mode = str(values.get("AIEDU_STRUCTURED_CONTRACT_MODE", "")).strip()
        if configured_mode and configured_mode not in {"strict_json_schema", "json_object", "text"}:
            raise DomainError(
                "STRUCTURAL_FLAGS_INCONSISTENT",
                409,
                mode=mode,
                reason="AIEDU_STRUCTURED_CONTRACT_MODE is invalid",
                configured_mode=configured_mode,
            )
    elif str(values.get("AIEDU_STRUCTURED_CONTRACT_MODE", "")).strip():
        raise DomainError(
            "STRUCTURAL_FLAGS_INCONSISTENT",
            409,
            mode=mode,
            reason="AIEDU_STRUCTURED_CONTRACT_MODE requires AIEDU_STRUCTURED_CONTRACT_V2",
        )
    missing = {}
    if mode != "enforce":
        for feature, dependencies in _DEPENDENCIES.items():
            if not features[feature]:
                continue
            absent = [FLAGS[dependency] for dependency in dependencies if not features[dependency]]
            if absent:
                missing[FLAGS[feature]] = absent
    if missing:
        raise DomainError(
            "STRUCTURAL_FLAGS_INCONSISTENT",
            409,
            mode=mode,
            missing_dependencies=missing,
            remediation="Use AIEDU_STRUCTURAL_RUN_MODE=enforce for one coherent run, or enable the listed dependencies.",
        )
    return features


def structural_snapshot():
    return {"version": "structural.v1", "mode": run_mode(),
            "features": validate_feature_modes(),
            "wire": os.getenv("AIEDU_STRUCTURED_CONTRACT_MODE", "").strip()}


def require_snapshot(state):
    if "structural_snapshot" in state and state["structural_snapshot"] != structural_snapshot():
        raise DomainError("STRUCTURAL_SNAPSHOT_MISMATCH", 409)


__all__ = [
    "FLAGS",
    "RUN_MODE_FLAG",
    "enabled_features",
    "feature_enabled",
    "run_mode",
    "validate_feature_modes",
]
