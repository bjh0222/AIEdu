"""Optional isolated pytest ledger. No production sessions, bodies or credentials."""
import json
import os
from pathlib import Path


import pytest


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    try:
        return (yield)
    finally:
        collect(item)


def collect(item):
    if "client" not in item.funcargs:
        return
    from app.db import engine, SessionLocal
    from app.models import GenerationJob
    from app.v2.storage import CallDispatch
    from app.v2.runtime import load
    from app.v2.contracts import digest
    dbfile = Path(engine.url.database).resolve()
    assert dbfile == Path.cwd() / "tests" / ("test_aiedu" + os.environ["AIEDU_TEST_SUFFIX"] + ".db")
    path = Path(os.environ["TEMP"]) / (os.environ["AIEDU_LAB_INSTANCE_ID"] + ".jsonl")
    with SessionLocal() as db, path.open("a",encoding="utf8") as stream:
        for obj in db.query(GenerationJob).filter_by(job_type="task_v2"):
            s = load(obj.state_json)
            calls = []
            for c in db.query(CallDispatch).filter_by(run_id=obj.run_id).order_by(CallDispatch.started_at):
                calls.append(dict(stage=load(c.manifest_json).get("stage"), state=c.status,
                    outcome=c.outcome, request=c.request_hash, input_bytes=len(c.request_json.encode()),
                    call=c.call_id, result=c.result_blob_hash, usage=None,
                    rejected=c.call_id in s.get("business_rejections",{})))
            row = dict(node=item.nodeid, task=obj.goal_id, run=obj.run_id, parent=obj.parent_job_id,
                status=obj.status, stages=s.get("stages"), stop=s.get("stop_reason"),
                errors=[v.get("error",{}).get("code") for v in s.get("business_rejections",{}).values()],
                version=s.get("version_id"), commit_keys=list(s.get("version_events",{})),
                protected=digest(s.get("accepted_unit_checkpoints",{})), calls=calls)
            print(json.dumps(row,ensure_ascii=True),file=stream)
