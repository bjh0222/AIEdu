from __future__ import annotations

ORIGIN = {"Origin": "http://127.0.0.1:3001"}


def _headers(client):
    session = client.post("/api/v2/session", headers=ORIGIN)
    assert session.status_code == 200
    return {**ORIGIN, "X-CSRF-Token": session.json()["csrf_token"]}


def test_storage_usage_and_retention_are_persisted_with_receipt(client):
    headers = _headers(client)
    usage = client.get("/api/v2/storage/usage", headers=ORIGIN)
    assert usage.status_code == 200, usage.text
    body = usage.json()
    assert body["retention"]["delta_days"] == 14
    assert body["retention"]["backups_keep"] == 1
    assert body["total_bytes"] == body["user_assets_bytes"] + body["run_artifacts_bytes"] + body["config_bytes"]
    assert all(item["domain"] in {"user_assets", "run_artifacts", "config"} for item in body["breakdown"])

    current = client.get("/api/v2/storage/retention", headers=ORIGIN).json()
    change = client.put(
        "/api/v2/storage/retention",
        headers=headers | {"Idempotency-Key": "retention-seven-days"},
        json={"delta_days": 7, "expected_hash": current["policy_hash"]},
    )
    assert change.status_code == 200, change.text
    assert change.json()["delta_days"] == 7
    repeated = client.put(
        "/api/v2/storage/retention",
        headers=headers | {"Idempotency-Key": "retention-seven-days"},
        json={"delta_days": 7, "expected_hash": current["policy_hash"]},
    )
    assert repeated.status_code == 200
    assert repeated.json() == change.json()
    receipt = client.get("/api/v2/actions/receipt", headers=headers | {"Idempotency-Key": "retention-seven-days"})
    assert receipt.status_code == 200
    assert receipt.json()["status"] == "completed"


def test_storage_prune_preview_is_read_only_and_execution_requires_offline_cli(client):
    headers = _headers(client)
    preview = client.post(
        "/api/v2/storage/prune",
        headers=headers,
        json={"dry_run": True, "keep_days": 14, "targets": ["delta"]},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["execution"] == "offline_cli_required"
    assert body["command"] and "--execute" in body["command"]
    assert body["dry_run"] is True

    full = client.post(
        "/api/v2/storage/prune",
        headers=headers,
        json={"dry_run": True, "keep_days": 14, "full_scan": True, "targets": ["delta"]},
    )
    assert full.status_code == 200, full.text
    assert full.json()["estimated"] is False

    denied = client.post(
        "/api/v2/storage/prune",
        headers=headers,
        json={"dry_run": False, "keep_days": 14, "targets": ["delta"]},
    )
    assert denied.status_code == 409
    assert "OFFLINE_PRUNE_REQUIRED" in denied.text
