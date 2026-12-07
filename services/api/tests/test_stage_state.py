import pytest

from app.v2.stage_state import (
    ArtifactRef,
    StageResult,
    StageState,
    StageTransitionError,
    StaleArtifactError,
)


ARTIFACT = ArtifactRef(
    artifact_id="unit-1",
    content_hash="a" * 64,
    contract_version="unit.v2",
)


def dispatch_observed(stage=None):
    return (
        (stage or StageResult.planned("generating", ARTIFACT))
        .dispatch(ARTIFACT)
        .observe(ARTIFACT)
    )


def test_happy_path_requires_every_gate_before_accept_and_consume():
    planned = StageResult.planned("generating", ARTIFACT)
    result = planned.dispatch(ARTIFACT)
    assert result.state is StageState.DISPATCHED
    result = result.observe(ARTIFACT)
    assert result.state is StageState.OBSERVED
    result = result.schema_valid().identity_valid().coverage_valid().semantically_valid()
    assert result.state is StageState.SEMANTICALLY_VALID
    assert result.can_consume is False
    with pytest.raises(StageTransitionError) as exc:
        result.consume(current_artifact=ARTIFACT)
    assert exc.value.code == "STAGE_NOT_ACCEPTED"

    accepted = result.accept()
    assert accepted.state is StageState.ACCEPTED
    assert accepted.can_consume is True
    assert accepted.consume(current_artifact=ARTIFACT) is accepted
    assert [entry.to_state for entry in accepted.history] == [
        StageState.DISPATCHED,
        StageState.OBSERVED,
        StageState.SCHEMA_VALID,
        StageState.IDENTITY_VALID,
        StageState.COVERAGE_VALID,
        StageState.SEMANTICALLY_VALID,
        StageState.ACCEPTED,
    ]


def test_out_of_order_gate_is_refused():
    result = dispatch_observed()
    with pytest.raises(StageTransitionError) as exc:
        result.identity_valid()
    assert exc.value.code == "STAGE_IDENTITY_VALIDATION_INVALID_STATE"


def test_stale_artifact_is_rejected_before_dispatch_without_state_mutation():
    stale = ArtifactRef(
        artifact_id="unit-1",
        content_hash="b" * 64,
        contract_version="unit.v2",
    )
    planned = StageResult.planned("generating", ARTIFACT)
    with pytest.raises(StaleArtifactError) as exc:
        planned.dispatch(stale)
    assert exc.value.code == "STAGE_ARTIFACT_STALE"
    assert planned.state is StageState.PLANNED
    assert planned.history == ()
    assert planned.dispatched_artifact is None


def test_observed_artifact_must_still_match_the_dispatched_artifact():
    dispatched = StageResult.planned("generating", ARTIFACT).dispatch(ARTIFACT)
    stale = ArtifactRef(
        artifact_id="unit-1",
        content_hash="c" * 64,
        contract_version="unit.v2",
    )
    with pytest.raises(StaleArtifactError) as exc:
        dispatched.observe(stale)
    assert exc.value.code == "STAGE_ARTIFACT_STALE"
    assert dispatched.state is StageState.DISPATCHED


def test_unknown_is_terminal_and_never_auto_redispatches():
    dispatched = StageResult.planned("generating", ARTIFACT).dispatch(ARTIFACT)
    unknown = dispatched.mark_unknown(call_id="call-1")
    assert unknown.state is StageState.UNKNOWN
    assert unknown.metadata["automatic_redispatch"] is False
    assert unknown.metadata["unknown_call_id"] == "call-1"
    assert unknown.is_terminal is True
    with pytest.raises(StageTransitionError) as exc:
        unknown.dispatch(ARTIFACT)
    assert exc.value.code == "STAGE_UNKNOWN_NOT_REDISPATCHABLE"
    assert unknown.state is StageState.UNKNOWN
    with pytest.raises(StageTransitionError):
        unknown.consume()


def test_rejections_are_terminal_and_not_consumable():
    schema_rejected = dispatch_observed().reject_schema()
    assert schema_rejected.state is StageState.SCHEMA_REJECTED
    assert schema_rejected.failure_code == "OUTPUT_SCHEMA_MISMATCH"

    identity_rejected = dispatch_observed().schema_valid().reject_identity(
        "OUTPUT_IDENTITY_MISSING"
    )
    assert identity_rejected.state is StageState.IDENTITY_REJECTED
    assert identity_rejected.failure_code == "OUTPUT_IDENTITY_MISSING"

    coverage_incomplete = (
        dispatch_observed().schema_valid().identity_valid().mark_coverage_incomplete()
    )
    assert coverage_incomplete.state is StageState.COVERAGE_INCOMPLETE
    assert coverage_incomplete.failure_code == "OUTPUT_COVERAGE_INCOMPLETE"

    for result in (schema_rejected, identity_rejected, coverage_incomplete):
        assert result.is_terminal is True
        with pytest.raises(StageTransitionError):
            result.consume()


def test_unknown_is_not_allowed_from_planned_or_accepted():
    planned = StageResult.planned("generating", ARTIFACT)
    with pytest.raises(StageTransitionError):
        planned.mark_unknown()

    accepted = (
        dispatch_observed()
        .schema_valid()
        .identity_valid()
        .coverage_valid()
        .semantically_valid()
        .accept()
    )
    with pytest.raises(StageTransitionError):
        accepted.mark_unknown()


def test_artifact_hash_and_contract_version_are_required():
    with pytest.raises(ValueError):
        ArtifactRef(artifact_id="unit-1", content_hash="", contract_version="unit.v2")
    with pytest.raises(ValueError):
        ArtifactRef(artifact_id="unit-1", content_hash="a" * 64, contract_version="")


def test_serialisation_preserves_audit_identity():
    accepted = (
        dispatch_observed()
        .schema_valid()
        .identity_valid()
        .coverage_valid()
        .semantically_valid()
        .accept()
    )
    payload = accepted.as_dict()
    assert payload["expected_artifact"]["content_hash"] == "a" * 64
    assert payload["dispatched_artifact"]["content_hash"] == "a" * 64
    assert payload["observed_artifact"]["contract_version"] == "unit.v2"
    assert payload["state"] == "accepted"
    assert payload["can_consume"] is True
