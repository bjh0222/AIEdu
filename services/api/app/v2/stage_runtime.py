"""Worker-facing helpers that persist and gate StageResult transitions."""
from __future__ import annotations

from typing import Any, Mapping

from .contracts import DomainError, digest
from .stage_state import ArtifactRef, StageResult, StageTransitionError

RUNTIME_VERSION = "aiedu.stage-runtime.v1"


def artifact_ref(artifact_id: str, content: Any, contract_version: str) -> ArtifactRef:
    return ArtifactRef(
        artifact_id=artifact_id,
        content_hash=digest(content),
        contract_version=contract_version,
    )


def accepted_stage(
    stage_id: str,
    *,
    artifact_id: str,
    content: Any,
    contract_version: str,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    artifact = artifact_ref(artifact_id, content, contract_version)
    result = (
        StageResult.planned(stage_id, artifact, metadata=metadata)
        .dispatch(artifact)
        .observe(artifact)
        .mark_schema_valid()
        .mark_identity_valid()
        .mark_coverage_valid()
        .mark_semantically_valid()
        .accept()
    )
    return result.as_dict()


def rejected_stage(
    stage_id: str,
    *,
    artifact_id: str,
    content: Any,
    contract_version: str,
    code: str,
    kind: str = "schema",
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    artifact = artifact_ref(artifact_id, content, contract_version)
    result = StageResult.planned(stage_id, artifact, metadata=metadata).dispatch(artifact).observe(artifact)
    if kind == "identity":
        result = result.mark_schema_valid().reject_identity(code)
    elif kind == "coverage":
        result = result.mark_schema_valid().mark_identity_valid().mark_coverage_incomplete(code)
    elif kind == "schema":
        result = result.reject_schema(code)
    elif kind == "unknown":
        result = result.mark_unknown(code)
    else:
        raise ValueError(kind)
    return result.as_dict()


def store_stage_result(state: dict, stage_id: str, result: Mapping[str, Any]) -> dict[str, Any]:
    records = state.setdefault("stage_results", {})
    records[stage_id] = dict(result)
    state.setdefault("stage_result_runtime", RUNTIME_VERSION)
    return records[stage_id]


def require_accepted(
    state: Mapping[str, Any],
    stage_id: str,
    *,
    current_artifact: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    result = (state.get("stage_results") or {}).get(stage_id)
    if not isinstance(result, Mapping):
        raise DomainError("STAGE_RESULT_REQUIRED", 409, stage_id=stage_id)
    if result.get("state") != "accepted" or result.get("can_consume") is not True:
        raise DomainError(
            "STAGE_NOT_ACCEPTED", 409, stage_id=stage_id,
            current_state=result.get("state"), failure_code=result.get("failure_code"),
        )
    if current_artifact is not None:
        expected = result.get("expected_artifact")
        actual = ArtifactRef.coerce(current_artifact)
        if expected != actual.as_dict():
            raise DomainError(
                "STAGE_ARTIFACT_STALE", 409, stage_id=stage_id,
                expected=expected, actual=actual.as_dict(),
            )
    return result


__all__ = [
    "RUNTIME_VERSION", "accepted_stage", "artifact_ref", "rejected_stage",
    "require_accepted", "store_stage_result",
]
