"""Deterministic stage-result state machine for artifact-bound generation."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Iterable, Mapping


class StageState(str, Enum):
    PLANNED = "planned"
    DISPATCHED = "dispatched"
    OBSERVED = "observed"
    SCHEMA_VALID = "schema_valid"
    IDENTITY_VALID = "identity_valid"
    COVERAGE_VALID = "coverage_valid"
    SEMANTICALLY_VALID = "semantically_valid"
    ACCEPTED = "accepted"
    SCHEMA_REJECTED = "schema_rejected"
    IDENTITY_REJECTED = "identity_rejected"
    COVERAGE_INCOMPLETE = "coverage_incomplete"
    UNKNOWN = "unknown"


TERMINAL_STATES = frozenset({
    StageState.ACCEPTED,
    StageState.SCHEMA_REJECTED,
    StageState.IDENTITY_REJECTED,
    StageState.COVERAGE_INCOMPLETE,
    StageState.UNKNOWN,
})

ACTIVE_STATES = frozenset(set(StageState) - TERMINAL_STATES)


class StageTransitionError(RuntimeError):
    def __init__(self, code: str, message: str, **details):
        self.code = code
        self.message = message
        self.details = {"message": message, **details}
        super().__init__(code)


class StaleArtifactError(StageTransitionError):
    pass


@dataclass(frozen=True)
class ArtifactRef:
    artifact_id: str
    content_hash: str
    contract_version: str

    def __post_init__(self):
        for name in ("artifact_id", "content_hash", "contract_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")

    @classmethod
    def coerce(cls, value: "ArtifactRef | Mapping[str, Any]") -> "ArtifactRef":
        if isinstance(value, cls):
            return value
        if isinstance(value, Mapping):
            return cls(
                artifact_id=value.get("artifact_id"),
                content_hash=value.get("content_hash"),
                contract_version=value.get("contract_version"),
            )
        raise ValueError("artifact must be ArtifactRef or a mapping")

    def as_dict(self) -> dict[str, str]:
        return {
            "artifact_id": self.artifact_id,
            "content_hash": self.content_hash,
            "contract_version": self.contract_version,
        }


@dataclass(frozen=True)
class StageTransition:
    from_state: StageState
    to_state: StageState
    code: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "from": self.from_state.value,
            "to": self.to_state.value,
            "code": self.code,
        }


@dataclass(frozen=True)
class StageResult:
    stage_id: str
    state: StageState = StageState.PLANNED
    expected_artifact: ArtifactRef | None = None
    dispatched_artifact: ArtifactRef | None = None
    observed_artifact: ArtifactRef | None = None
    failure_code: str | None = None
    history: tuple[StageTransition, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.stage_id, str) or not self.stage_id.strip():
            raise ValueError("stage_id must be a non-empty string")
        if not isinstance(self.state, StageState):
            object.__setattr__(self, "state", StageState(self.state))
        for name in ("expected_artifact", "dispatched_artifact", "observed_artifact"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, ArtifactRef):
                object.__setattr__(self, name, ArtifactRef.coerce(value))

    @classmethod
    def planned(
        cls,
        stage_id: str,
        expected_artifact: ArtifactRef | Mapping[str, Any] | None = None,
        *,
        artifact_id: str | None = None,
        content_hash: str | None = None,
        contract_version: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> "StageResult":
        provided = (artifact_id, content_hash, contract_version)
        if expected_artifact is not None and any(value is not None for value in provided):
            raise ValueError("use expected_artifact or explicit artifact fields, not both")
        if expected_artifact is None and any(value is not None for value in provided):
            if not all(value is not None for value in provided):
                raise ValueError("artifact_id, content_hash and contract_version are all required")
            expected_artifact = ArtifactRef(
                artifact_id=artifact_id,
                content_hash=content_hash,
                contract_version=contract_version,
            )
        artifact = ArtifactRef.coerce(expected_artifact) if expected_artifact is not None else None
        return cls(
            stage_id=stage_id,
            expected_artifact=artifact,
            metadata=dict(metadata or {}),
        )

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    @property
    def can_consume(self) -> bool:
        return self.state is StageState.ACCEPTED

    def _transition(self, target: StageState, code: str = "", **changes: Any) -> "StageResult":
        transition = StageTransition(self.state, target, code)
        return replace(
            self,
            state=target,
            history=(*self.history, transition),
            **changes,
        )

    def _require(self, expected: StageState | Iterable[StageState], code: str) -> None:
        allowed = {expected} if isinstance(expected, StageState) else set(expected)
        if self.state not in allowed:
            raise StageTransitionError(
                code,
                "stage state does not permit this transition",
                current_state=self.state.value,
                allowed_states=sorted(state.value for state in allowed),
            )

    def assert_dispatchable(self, artifact: ArtifactRef | Mapping[str, Any]) -> ArtifactRef:
        if self.state is StageState.UNKNOWN:
            raise StageTransitionError(
                "STAGE_UNKNOWN_NOT_REDISPATCHABLE",
                "an unknown stage outcome must not be automatically re-dispatched",
                stage_id=self.stage_id,
            )
        self._require(StageState.PLANNED, "STAGE_DISPATCH_INVALID_STATE")
        actual = ArtifactRef.coerce(artifact)
        if self.expected_artifact is not None and actual != self.expected_artifact:
            raise StaleArtifactError(
                "STAGE_ARTIFACT_STALE",
                "artifact changed after the stage was planned",
                stage_id=self.stage_id,
                expected=self.expected_artifact.as_dict(),
                actual=actual.as_dict(),
            )
        return actual

    def dispatch(self, artifact: ArtifactRef | Mapping[str, Any] | None = None) -> "StageResult":
        actual = self.assert_dispatchable(artifact or self.expected_artifact)
        expected = self.expected_artifact or actual
        return self._transition(
            StageState.DISPATCHED,
            "dispatch",
            expected_artifact=expected,
            dispatched_artifact=actual,
            failure_code=None,
        )

    def observe(self, artifact: ArtifactRef | Mapping[str, Any] | None = None) -> "StageResult":
        self._require(StageState.DISPATCHED, "STAGE_OBSERVE_INVALID_STATE")
        observed = (
            ArtifactRef.coerce(artifact)
            if artifact is not None
            else self.dispatched_artifact or self.expected_artifact
        )
        if self.expected_artifact is not None and observed != self.expected_artifact:
            raise StaleArtifactError(
                "STAGE_ARTIFACT_STALE",
                "observed artifact does not match the dispatched artifact",
                stage_id=self.stage_id,
                expected=self.expected_artifact.as_dict(),
                actual=observed.as_dict(),
            )
        return self._transition(
            StageState.OBSERVED,
            "observed",
            observed_artifact=observed,
            failure_code=None,
        )

    def mark_schema_valid(self) -> "StageResult":
        self._require(StageState.OBSERVED, "STAGE_SCHEMA_VALIDATION_INVALID_STATE")
        return self._transition(StageState.SCHEMA_VALID, "schema_valid", failure_code=None)

    def mark_identity_valid(self) -> "StageResult":
        self._require(StageState.SCHEMA_VALID, "STAGE_IDENTITY_VALIDATION_INVALID_STATE")
        return self._transition(StageState.IDENTITY_VALID, "identity_valid", failure_code=None)

    def mark_coverage_valid(self) -> "StageResult":
        self._require(StageState.IDENTITY_VALID, "STAGE_COVERAGE_VALIDATION_INVALID_STATE")
        return self._transition(StageState.COVERAGE_VALID, "coverage_valid", failure_code=None)

    def mark_semantically_valid(self) -> "StageResult":
        self._require(StageState.COVERAGE_VALID, "STAGE_SEMANTIC_VALIDATION_INVALID_STATE")
        return self._transition(
            StageState.SEMANTICALLY_VALID,
            "semantically_valid",
            failure_code=None,
        )

    def accept(self) -> "StageResult":
        self._require(StageState.SEMANTICALLY_VALID, "STAGE_ACCEPT_INVALID_STATE")
        return self._transition(StageState.ACCEPTED, "accepted", failure_code=None)

    def reject_schema(self, code: str = "OUTPUT_SCHEMA_MISMATCH") -> "StageResult":
        self._require(StageState.OBSERVED, "STAGE_SCHEMA_REJECTION_INVALID_STATE")
        return self._transition(StageState.SCHEMA_REJECTED, code, failure_code=code)

    def reject_identity(self, code: str = "OUTPUT_IDENTITY_INVALID") -> "StageResult":
        self._require(StageState.SCHEMA_VALID, "STAGE_IDENTITY_REJECTION_INVALID_STATE")
        return self._transition(StageState.IDENTITY_REJECTED, code, failure_code=code)

    def mark_coverage_incomplete(self, code: str = "OUTPUT_COVERAGE_INCOMPLETE") -> "StageResult":
        self._require(StageState.IDENTITY_VALID, "STAGE_COVERAGE_REJECTION_INVALID_STATE")
        return self._transition(StageState.COVERAGE_INCOMPLETE, code, failure_code=code)

    def mark_unknown(
        self,
        code: str = "PROVIDER_OUTCOME_UNKNOWN",
        *,
        call_id: str | None = None,
    ) -> "StageResult":
        self._require(
            (
                StageState.DISPATCHED,
                StageState.OBSERVED,
                StageState.SCHEMA_VALID,
                StageState.IDENTITY_VALID,
                StageState.COVERAGE_VALID,
                StageState.SEMANTICALLY_VALID,
            ),
            "STAGE_UNKNOWN_INVALID_STATE",
        )
        metadata = dict(self.metadata)
        metadata["unknown_code"] = code
        if call_id is not None:
            metadata["unknown_call_id"] = call_id
        metadata["automatic_redispatch"] = False
        return self._transition(
            StageState.UNKNOWN,
            code,
            failure_code=code,
            metadata=metadata,
        )

    def consume(self, *, current_artifact: ArtifactRef | Mapping[str, Any] | None = None) -> "StageResult":
        if not self.can_consume:
            raise StageTransitionError(
                "STAGE_NOT_ACCEPTED",
                "only accepted stage results may be consumed",
                stage_id=self.stage_id,
                current_state=self.state.value,
            )
        if current_artifact is not None:
            current = ArtifactRef.coerce(current_artifact)
            if self.expected_artifact is not None and current != self.expected_artifact:
                raise StaleArtifactError(
                    "STAGE_ARTIFACT_STALE",
                    "accepted artifact no longer matches the current artifact",
                    stage_id=self.stage_id,
                    expected=self.expected_artifact.as_dict(),
                    actual=current.as_dict(),
                )
        return self

    # Explicit method aliases keep call sites and tests readable.
    schema_valid = mark_schema_valid
    identity_valid = mark_identity_valid
    coverage_valid = mark_coverage_valid
    semantically_valid = mark_semantically_valid

    def as_dict(self) -> dict[str, Any]:
        return {
            "stage_id": self.stage_id,
            "state": self.state.value,
            "expected_artifact": (
                self.expected_artifact.as_dict() if self.expected_artifact else None
            ),
            "dispatched_artifact": (
                self.dispatched_artifact.as_dict() if self.dispatched_artifact else None
            ),
            "observed_artifact": (
                self.observed_artifact.as_dict() if self.observed_artifact else None
            ),
            "failure_code": self.failure_code,
            "can_consume": self.can_consume,
            "history": [transition.as_dict() for transition in self.history],
            "metadata": dict(self.metadata),
        }


__all__ = [
    "ACTIVE_STATES",
    "ArtifactRef",
    "StageResult",
    "StageState",
    "StageTransition",
    "StageTransitionError",
    "StaleArtifactError",
    "TERMINAL_STATES",
]
