"""Crash boundaries in isolated SQLite. Reopen the pool and audit from a fresh process."""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from test_t23_recovery import offline_provider
from test_task_run_v2_guards import queued


def reopen(run):
    from app.db import engine
    engine.dispose()
    probe = """
import json, sqlite3, sys, pathlib, os
p = pathlib.Path(sys.argv[1]).resolve()
assert p == pathlib.Path.cwd() / "tests" / ("test_aiedu"+os.environ["AIEDU_TEST_SUFFIX"]+".db")
db = sqlite3.connect(p.as_uri()+"?mode=ro", uri=True)
def one(sql):
    return db.execute(sql, (sys.argv[2],)).fetchone()[0]
state=json.loads(one("select state_json from generation_jobs where run_id=?"))
print(json.dumps([one("select count(*) from tutorial_versions where run_id=?"),
                  one("select count(*) from generation_call_dispatches where run_id=?"),
                  one("select sum(total_tokens) from model_call_logs where run_id=?"),
                  len(state.get("version_events",{})), len(state.get("accepted_unit_checkpoints",{}))]))
"""
    return json.loads(subprocess.check_output(
        [sys.executable, "-I", "-B", "-c", probe, engine.url.database, run], timeout=15))


def test_unlinked_bytes_are_not_a_settlement(client, offline_provider, monkeypatch):
    from app.v2 import runtime as rt
    from app.v2.contracts import DomainError
    from app.v2.storage import BlobStore, CallDispatch
    _, root = queued(client)
    run = root["run_id"]
    epoch = rt.claim_root(run, "owner")["epoch"]
    call = rt.authorize_call(run, "u", "request", "input", epoch, "owner", "first")
    rt.mark_sent(call, "owner", epoch)
    put = BlobStore.put
    saved = []

    def crash(store, data):
        saved.append(put(store, data))
        raise RuntimeError("after rename")

    with monkeypatch.context() as m:
        m.setattr(BlobStore, "put", crash)
        with pytest.raises(RuntimeError, match="after rename"):
            rt.settle(call, "success", {"total_tokens": 3}, raw_result={"body": "orphan"})
    assert reopen(run) == [0, 1, None, 0, 0]
    assert BlobStore().get(saved[0])
    with rt.write() as db:
        rt.job(db, run).lease_until = 0
    new = rt.claim_root(run, "owner")["epoch"]
    with rt.write() as db:
        row = db.get(CallDispatch, call)
        assert row.status == "unknown" and row.result_blob_hash is None
    with pytest.raises(DomainError, match="UNKNOWN_CALL"):
        rt.authorize_call(run, "u", "request", "input", new, "owner", "second")
    with pytest.raises(DomainError, match="UNKNOWN_CALL"):
        rt.publish(run, "owner", new, [{"body": "orphan"}], {}, "orphan")
    assert reopen(run) == [0, 1, None, 0, 0]


def test_lease_race_and_commit_notification(client, offline_provider):
    from app.v2 import runtime as rt
    from app.v2.contracts import DomainError
    from app.v2.stage_runtime import accepted_stage
    from app.v2.worker import _persist_stage_result

    _, root = queued(client)
    run = root["run_id"]
    worker, epoch = "worker", rt.claim_root(run, "worker")["epoch"]
    unit = {"unit_id": "u", "body": "one"}
    call = rt.authorize_call(run, "u", "request", "input", epoch, worker, "one")
    rt.mark_sent(call, worker, epoch)
    rt.settle(call, "success", {"total_tokens": 3}, raw_result=unit)
    assert reopen(run) == [0, 1, 3, 0, 0]
    with rt.write() as db:
        obj = rt.job(db, run)
        obj.state_json = rt.dump(rt.load(obj.state_json) | {"mode": "configured"})
        raw = rt.load(rt.BlobStore().get(db.get(rt.CallDispatch, call).result_blob_hash))
    assert raw == unit
    stage = accepted_stage("generating:u", artifact_id="u", content=raw,
                           contract_version="aiedu.unit.v1", metadata={"call_id": call})
    _persist_stage_result(run, worker, epoch, "generating:u", stage, accepted_unit=raw)
    assert reopen(run) == [0, 1, 3, 0, 1]
    with ThreadPoolExecutor(2) as pool:
        for n in range(20):
            with rt.write() as db:
                rt.job(db, run).lease_until = 0
            gate = Barrier(2)

            def claim(name):
                gate.wait(timeout=10)
                try:
                    return name, rt.claim_root(run, name)["epoch"]
                except DomainError as exc:
                    assert exc.code == "LEASE_HELD"
                    return None

            winners = list(filter(None, pool.map(claim, [worker, worker if n % 2 else "other"+str(n)])))
            assert len(winners) == 1
            with pytest.raises(DomainError, match="FENCED"):
                rt.publish(run, worker, epoch, [unit], {}, "first")
            worker, epoch = winners[0]

        barrier = Barrier(2)

        def commit(_):
            barrier.wait(timeout=10)
            return rt.publish(run, worker, epoch, [unit], {}, "first")

        first, replay = pool.map(commit, range(2))
        assert first == replay
    assert reopen(run) == [1, 1, 3, 1, 1]
    # Lose the delivery projection, never the authoritative committed version.
    with rt.write() as db:
        obj = rt.job(db, run)
        state = rt.load(obj.state_json)
        state.pop("version_events")
        obj.state_json = rt.dump(state)
    assert reopen(run) == [1, 1, 3, 0, 1]
    for _ in range(2):
        assert rt.publish(run, worker, epoch, [unit], {}, "first") == first
    assert reopen(run) == [1, 1, 3, 1, 1]
    second = rt.publish(run, worker, epoch, [unit], {}, "second", first)
    with pytest.raises(DomainError, match="VERSION_MISMATCH"):
        rt.publish(run, worker, epoch, [unit], {}, "first")
    with rt.write() as db:
        rt.job(db, run).status = "cancelled"
    with pytest.raises(DomainError, match="FENCED"):
        rt.publish(run, worker, epoch, [unit], {}, "third", second)
    assert reopen(run) == [2, 1, 3, 2, 1]
