"""Dynamic provider/root admission and queue top-up contracts."""
from __future__ import annotations

import threading
import time
from uuid import uuid4

import pytest

from test_task_run_v2 import task_run
from test_task_run_v2_guards import queued


def _wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_capacity_precedence_never_guesses_a_business_limit(monkeypatch):
    from app.v2.capacity import concurrency_capacity
    from app.v2.contracts import DomainError

    monkeypatch.delenv("AIEDU_PROVIDER_CONCURRENCY", raising=False)
    monkeypatch.delenv("AIEDU_MAX_ACTIVE_ROOTS", raising=False)
    fallback = concurrency_capacity({})
    assert fallback["provider_concurrency"] == 1
    assert fallback["known"] is False
    assert fallback["source"] == "conservative_unknown_fallback"

    config = {
        "active_id": "key-a",
        "max_concurrency": 4,
        "profiles": [{"id": "key-a", "provider_concurrency": 7}],
    }
    config_capacity = concurrency_capacity(config)
    assert config_capacity["provider_concurrency"] == 4
    assert config_capacity["source"] == "config.max_concurrency"
    assert config_capacity["known"] is True

    config.pop("max_concurrency")
    profile_capacity = concurrency_capacity(config)
    assert profile_capacity["provider_concurrency"] == 7
    assert profile_capacity["source"] == "profile.provider_concurrency:key-a"

    monkeypatch.setenv("AIEDU_PROVIDER_CONCURRENCY", "9")
    monkeypatch.setenv("AIEDU_MAX_ACTIVE_ROOTS", "6")
    env_capacity = concurrency_capacity(config)
    assert env_capacity["provider_concurrency"] == 9
    assert env_capacity["max_active_roots"] == 6
    assert env_capacity["provider_source"] == "environment.AIEDU_PROVIDER_CONCURRENCY"
    assert env_capacity["root_source"] == "environment.AIEDU_MAX_ACTIVE_ROOTS"

    monkeypatch.setenv("AIEDU_PROVIDER_CONCURRENCY", "not-a-number")
    with pytest.raises(DomainError, match="CONCURRENCY_INVALID"):
        concurrency_capacity(config)


def test_root_slots_are_replenished_after_terminal_state(client, monkeypatch):
    from app.v2.contracts import DomainError
    from app.v2.runtime import claim_root, job, write

    monkeypatch.setenv("AIEDU_PROVIDER_CONCURRENCY", "2")
    monkeypatch.setenv("AIEDU_MAX_ACTIVE_ROOTS", "2")
    _, first = queued(client)
    _, second = queued(client)
    _, third = queued(client)

    first_lease = claim_root(first["run_id"], "slot-one")
    claim_root(second["run_id"], "slot-two")
    assert first_lease["root_capacity"] == 2
    with pytest.raises(DomainError, match="RESOURCE_BACKPRESSURE"):
        claim_root(third["run_id"], "slot-three")

    with write() as db:
        obj = job(db, first["run_id"])
        obj.status = "completed"
        obj.lease_until = 0

    third_lease = claim_root(third["run_id"], "slot-three")
    assert third_lease["active_before_claim"] == 1


def test_provider_calls_share_capacity_across_roots(client, monkeypatch):
    from app.v2.contracts import DomainError
    from app.v2.runtime import authorize_call, claim_root

    monkeypatch.setenv("AIEDU_PROVIDER_CONCURRENCY", "2")
    monkeypatch.setenv("AIEDU_MAX_ACTIVE_ROOTS", "2")
    _, first = queued(client)
    _, second = queued(client)
    first_lease = claim_root(first["run_id"], "root-one")
    second_lease = claim_root(second["run_id"], "root-two")

    first_call = authorize_call(
        first["run_id"], "unit-1", "a" * 64, "input-1",
        first_lease["epoch"], "root-one", str(uuid4()),
    )
    assert first_call
    second_call = authorize_call(
        second["run_id"], "unit-2", "b" * 64, "input-2",
        second_lease["epoch"], "root-two", str(uuid4()),
    )
    assert second_call
    with pytest.raises(DomainError, match="PROVIDER_BACKPRESSURE"):
        authorize_call(
            first["run_id"], "unit-3", "c" * 64, "input-3",
            first_lease["epoch"], "root-one", str(uuid4()),
        )


def test_dispatcher_tops_up_when_a_slot_is_released(client, monkeypatch):
    from app.v2 import worker
    from app.v2.runtime import claim_root, job, write

    monkeypatch.setattr(worker, "concurrency_capacity", lambda: {
        "method_version": "dynamic-concurrency-capacity.v1",
        "provider_concurrency": 2,
        "max_active_roots": 2,
        "known": True,
        "source": "test",
        "provider_source": "test",
        "root_source": "test",
        "conservative_fallback": False,
    })
    queued(client)
    queued(client)
    queued(client)

    started = []
    lock = threading.Lock()
    release = threading.Event()
    two_started = threading.Event()
    three_started = threading.Event()

    def fake_execute(run_id, provider_factory=None):
        lease = claim_root(run_id, "scheduler-" + run_id)
        with lock:
            started.append(run_id)
            if len(started) >= 2:
                two_started.set()
            if len(started) >= 3:
                three_started.set()
        release.wait(2)
        with write() as db:
            obj = job(db, run_id)
            if obj.cancel_epoch == lease["epoch"] and obj.status == "running":
                obj.status = "completed"
                obj.lease_until = 0

    monkeypatch.setattr(worker, "execute_run", fake_execute)
    stop = threading.Event()
    coordinator = threading.Thread(target=worker.dispatcher, args=(stop,), daemon=True)
    coordinator.start()
    try:
        assert _wait_until(two_started.is_set)
        time.sleep(0.2)
        assert len(started) == 2
        release.set()
        assert _wait_until(three_started.is_set)
        assert len(started) == 3
    finally:
        stop.set()
        release.set()
        coordinator.join(timeout=3)
    assert not coordinator.is_alive()

def test_run_internal_model_calls_are_serial_while_root_capacity_can_be_five(client, monkeypatch):
    """Five roots may run concurrently, but each root only has one model call in flight."""
    from app.db import SessionLocal
    from app.v2.contracts import StartRun
    from app.v2.runtime import job, load
    from app.v2.tasks import start_run

    monkeypatch.setenv("AIEDU_PROVIDER_CONCURRENCY", "5")
    monkeypatch.setenv("AIEDU_MAX_ACTIVE_ROOTS", "5")
    _, created, _ = task_run(client, False, execution_policy={
        "generation_concurrency": 99,
        "check_concurrency": 99,
    })
    run = start_run(
        created["task_id"],
        StartRun(expected_revision=1, confirmed_context_hash=created["context_hash"]),
        "serial-root-policy",
    )
    with SessionLocal() as db:
        state = load(job(db, run["run_id"]).state_json)
    policy = state["execution_policy"]
    assert policy["provider_concurrency"] == 5
    assert policy["max_active_roots"] == 5
    assert policy["generation_concurrency"] == 1
    assert policy["check_concurrency"] == 1
