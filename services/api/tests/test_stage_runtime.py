"""Persisted StageResult gates are consumed by worker boundaries."""
from __future__ import annotations

import pytest

from app.v2.contracts import DomainError
from app.v2.stage_runtime import (
    accepted_stage, artifact_ref, rejected_stage, require_accepted, store_stage_result,
)


def test_accepted_stage_is_persisted_and_consumable():
    state = {}
    result = accepted_stage(
        "planning", artifact_id="plan-1", content={"units": [{"unit_id": "u1"}]},
        contract_version="aiedu.plan.v1", metadata={"call_id": "a1"},
    )
    store_stage_result(state, "planning", result)
    required = require_accepted(state, "planning")
    assert required["state"] == "accepted"
    assert required["can_consume"] is True
    assert [row["to"] for row in required["history"]][-1] == "accepted"


def test_stage_gate_rejects_missing_rejected_or_stale_artifacts():
    with pytest.raises(DomainError) as exc:
        require_accepted({}, "planning")
    assert exc.value.code == "STAGE_RESULT_REQUIRED"

    state = {}
    rejected = rejected_stage(
        "generating:u1", artifact_id="u1", content={"body": ""},
        contract_version="unit.v1", code="OUTPUT_SCHEMA_MISMATCH",
    )
    store_stage_result(state, "generating:u1", rejected)
    with pytest.raises(DomainError) as exc:
        require_accepted(state, "generating:u1")
    assert exc.value.code == "STAGE_NOT_ACCEPTED"

    accepted = accepted_stage(
        "generating:u2", artifact_id="u2", content={"body": "ok"}, contract_version="unit.v1",
    )
    store_stage_result(state, "generating:u2", accepted)
    stale = artifact_ref("u2", {"body": "changed"}, "unit.v1").as_dict()
    with pytest.raises(DomainError) as exc:
        require_accepted(state, "generating:u2", current_artifact=stale)
    assert exc.value.code == "STAGE_ARTIFACT_STALE"
