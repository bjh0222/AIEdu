from __future__ import annotations

import threading

from app.v2 import worker
from app.v2.contracts import DomainError


def test_heartbeat_retries_transient_renewal_failure(monkeypatch, capsys):
    calls = []
    stop = threading.Event()
    monkeypatch.setattr(worker, "LEASE_RENEW_SECONDS", 0.01)

    def fake_renew(run_id, worker_id, epoch):
        calls.append((run_id, worker_id, epoch))
        if len(calls) == 1:
            raise RuntimeError("transient sqlite lock")
        stop.set()

    monkeypatch.setattr(worker, "renew", fake_renew)
    worker._heartbeat("run-a", "worker-a", 3, stop)
    assert calls == [
        ("run-a", "worker-a", 3),
        ("run-a", "worker-a", 3),
    ]
    assert "AIEDU_HEARTBEAT_ERROR type=RuntimeError" in capsys.readouterr().err


def test_heartbeat_stops_immediately_when_lease_is_fenced(monkeypatch):
    calls = []
    stop = threading.Event()
    monkeypatch.setattr(worker, "LEASE_RENEW_SECONDS", 0.01)

    def fake_renew(run_id, worker_id, epoch):
        calls.append((run_id, worker_id, epoch))
        raise DomainError("FENCED")

    monkeypatch.setattr(worker, "renew", fake_renew)
    worker._heartbeat("run-a", "worker-a", 3, stop)
    assert calls == [("run-a", "worker-a", 3)]
