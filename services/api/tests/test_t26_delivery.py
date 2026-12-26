import json
from pathlib import Path
import pytest
from test_task_run_v2 import task_run
from app.models import GenerationJob
from app.v2.generation_diagnostics import diagnostic
from app.v2.runtime import CallDispatch, DomainError, write, load, dump


def test_scoped_projection(client):
    _, created, _ = task_run(client)
    task = created["task_id"]
    with write() as db:
        obj = db.query(GenerationJob).filter_by(goal_id=task).one()
        run = obj.run_id
    with pytest.raises(DomainError):
        diagnostic("isolated", "foreign", run)
    first = diagnostic("isolated", task, run)
    assert first["validation_state"] == "unknown"
    assert first["call_state"] == "settled"
    assert first["commit_state"] == "committed" and first["version_ref"]
    with write() as db:
        obj = db.query(GenerationJob).filter_by(run_id=run).one()
        state = load(obj.state_json)
        records = state["business_rejections"] = {}
        for i, key in enumerate(["z","a"]):
            db.add(CallDispatch(call_id=key, root_job_id=obj.id, run_id=run, unit_id="u", epoch=1,
                attempt=i+1, idempotency_key=key, request_hash="h", input_hash="h", provider="fake",
                model_family="offline", model="fake", status="settled", started_at=i+1))
            records[key] = dict(run_id=run, initial_call_id="z" if i else None, stage="generating",
                error={"code":["MISSING","INVALID"][i], "message":"TOP SECRET"})
        obj.state_revision += 1
        obj.state_json = dump(state)
    row = diagnostic("isolated", task, run)
    schema = json.loads(Path("app/v2/generation_diagnostics.v1.json").read_text())
    assert set(row) == set(schema["required"])
    assert (row["primary_error"], row["correction_error"]) == ("MISSING","INVALID")
    assert row["recovery_action"] == "inspect_rejection"
    assert row == diagnostic("isolated", task, run)
    assert "SECRET" not in json.dumps(row)
