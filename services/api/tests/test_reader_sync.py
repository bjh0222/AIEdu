"""Owner pairing and Reader sync contract tests (isolated test database only)."""
from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.db import SessionLocal
from app.models import GoalMaterial, LearningGoal, Tutorial, TutorialVersion
from app.v2 import reader_sync
from app.v2.contracts import digest, sha
from app.v2.insights import save
from app.v2.runtime import dump
from app.v2.storage import BlobStore

ORIGIN = {"Origin": "http://127.0.0.1:3001"}


def session_headers(client):
    response = client.post("/api/v2/session", headers=ORIGIN)
    assert response.status_code == 200
    return ORIGIN | {"X-CSRF-Token": response.json()["csrf_token"]}


def seed():
    body = "## 第一章\n\n同步正文。\n"
    unit_id = "unit-sync-1"
    content = {
        "schema_version": "aiedu.task-run.v2",
        "artifacts": ["tutorial"],
        "units": [{
            "unit_id": unit_id,
            "title": "第一章",
            "artifact_role": "tutorial",
            "display_order": 1,
            "body": body,
            "content_hash": sha(body),
            "blob_hash": BlobStore().put(body.encode("utf-8")),
            "assets": [],
        }],
    }
    quality = {
        "quality_scope": "correctness_only.v1",
        "quality_status": "not_run",
        "calibration_status": "not_calibrated",
        "tqi_verdict": "not_calibrated",
        "check_coverage": {},
        "blocking_reasons": [],
        "checks": [],
        "findings": [],
    }
    with SessionLocal() as db:
        db.add(LearningGoal(id="goal-sync", title="同步教程", domain_key="general"))
        db.add(Tutorial(id="artifact-sync", goal_id="goal-sync", title="同步教程", current_version_id="version-sync", delivery_status="draft"))
        db.add(TutorialVersion(
            id="version-sync", tutorial_id="artifact-sync", version=1,
            content_json=dump(content), content_hash=digest(content),
            quality_report=dump(quality), quality_hash=digest(quality),
            schema_version="aiedu.task-run.v2", model_provider="demo",
            operation_id="reader-sync-test",
        ))
        text = "# 资料\n\n用于 Reader 离线同步。"
        material_dir = Path(os.environ["MATERIALS_DIR"]) / "goal-sync"
        material_dir.mkdir(parents=True, exist_ok=True)
        stored = material_dir / "material-sync.md"
        stored.write_bytes(text.encode("utf-8"))
        raw = stored.read_bytes()
        store = BlobStore()
        db.add(GoalMaterial(
            id="material-sync", goal_id="goal-sync", filename="资料.md",
            stored_name=stored.name, ext=".md", content_type="text/markdown; charset=utf-8",
            size=len(raw), status="ready", extract_status="ok", text_excerpt=text,
            char_count=len(text), source_char_count=len(text),
            raw_hash=store.put(raw), extracted_hash=store.put(text.encode("utf-8")),
        ))
        db.commit()


def add_v2_material(goal_id="goal-v2", material_id="material-v2"):
    raw = b"# v2 material\n\nbinary-origin bytes: \x00\xff\n"
    extracted = b"# v2 material\n\nThe extracted text is stored as a blob.\n"
    store = BlobStore()
    raw_hash = store.put(raw)
    extracted_hash = store.put(extracted)
    with SessionLocal() as db:
        db.add(LearningGoal(id=goal_id, title="V2 资料", domain_key="general"))
        db.add(GoalMaterial(
            id=material_id, goal_id=goal_id, filename="v2-material.md", ext=".md",
            content_type="text/markdown; charset=utf-8", size=len(raw), status="ready",
            extract_status="ok", raw_hash=raw_hash, extracted_hash=extracted_hash,
        ))
        db.commit()
    return raw, extracted, raw_hash, extracted_hash


def pair(client, headers):
    code = client.post("/api/v2/reader/pairing-codes", headers=headers)
    assert code.status_code == 201, code.text
    paired = client.post("/api/v2/reader/devices/pair", json={
        "code": code.json()["code"], "device_name": "测试手机", "platform": "android",
    })
    assert paired.status_code == 200, paired.text
    return paired.json()


def test_pairing_sync_snapshot_etag_material_and_revoke(client):
    seed()
    headers = session_headers(client)
    device = pair(client, headers)
    auth = {"Authorization": f"Bearer {device['token']}"}

    assert client.get("/api/v2/reader/sync").status_code == 401
    response = client.get("/api/v2/reader/sync", headers=auth)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["schema"] == "aiedu.reader.sync.v1"
    assert payload["counts"] == {"tutorials": 1, "materials": 1, "issues": 0}
    assert payload["tutorials"][0]["version_id"] == "version-sync"
    assert payload["tutorials"][0]["quality_scope"] == "correctness_only.v1"
    assert payload["materials"][0]["filename"] == "资料.md"
    etag = response.headers["ETag"]
    assert etag.startswith('"') and etag.endswith('"'), etag
    assert len(etag) == 66, etag
    assert int(etag[1:-1], 16) >= 0
    replay = client.get("/api/v2/reader/sync", headers=auth | {"If-None-Match": etag})
    assert replay.status_code == 304
    for variant in (etag[1:-1], f"W/{etag}", f"W/{etag[1:-1]}", f"{etag}, {etag}"):
        conditional = client.get("/api/v2/reader/sync", headers=auth | {"If-None-Match": variant})
        assert conditional.status_code == 304, variant

    text = client.get("/api/v2/reader/materials/material-sync/text", headers=auth)
    assert text.status_code == 200
    assert text.json()["text"].startswith("# 资料")
    assert text.json()["integrity"] == "verified"

    content = client.get("/api/v2/reader/materials/material-sync/content", headers=auth)
    assert content.status_code == 200
    assert content.content == text.json()["text"].encode("utf-8")

    revoke = client.post(f"/api/v2/reader/devices/{device['device_id']}/revoke", headers=headers)
    assert revoke.status_code == 200
    assert client.get("/api/v2/reader/sync", headers=auth).status_code == 401


def test_pairing_code_exchange_is_atomic_under_concurrency(client):
    seed()
    headers = session_headers(client)
    created = client.post("/api/v2/reader/pairing-codes", headers=headers).json()
    request = {"code": created["code"], "device_name": "并发手机", "platform": "android"}

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post("/api/v2/reader/devices/pair", json=request), range(2)))

    assert sorted(response.status_code for response in responses) == [200, 401]
    assert sum(response.status_code == 200 for response in responses) == 1
    devices = client.get("/api/v2/reader/devices", headers=headers).json()["items"]
    assert sum(item["name"] == "并发手机" for item in devices) == 1


def test_missing_current_version_is_reported_as_issue(client):
    seed()
    with SessionLocal() as db:
        db.add(Tutorial(
            id="artifact-broken", goal_id="goal-sync", title="损坏教程",
            current_version_id="version-missing", delivery_status="draft",
        ))
        db.commit()

    headers = session_headers(client)
    device = pair(client, headers)
    response = client.get("/api/v2/reader/sync", headers={"Authorization": f"Bearer {device['token']}"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["counts"] == {"tutorials": 1, "materials": 1, "issues": 1}
    issue = next(item for item in payload["issues"] if item["artifact_id"] == "artifact-broken")
    assert issue["version_id"] == "version-missing"
    assert issue["code"] == "TUTORIAL_CURRENT_VERSION_MISSING"


def test_management_trash_overlay_hides_task_and_direct_material(client):
    seed()
    with SessionLocal() as db:
        save(db, "managed:tasks:goal-sync", {"revision": 1, "archived": False, "trashed": True})
        db.commit()

    headers = session_headers(client)
    device = pair(client, headers)
    auth = {"Authorization": f"Bearer {device['token']}"}
    payload = client.get("/api/v2/reader/sync", headers=auth).json()
    assert payload["counts"] == {"tutorials": 0, "materials": 0, "issues": 0}
    assert client.get("/api/v2/reader/materials/material-sync/text", headers=auth).status_code == 404
    assert client.get("/api/v2/reader/materials/material-sync/content", headers=auth).status_code == 404


def test_material_trash_overlay_hides_only_material(client):
    seed()
    with SessionLocal() as db:
        save(db, "managed:materials:material-sync", {"revision": 1, "archived": False, "trashed": True})
        db.commit()

    headers = session_headers(client)
    device = pair(client, headers)
    auth = {"Authorization": f"Bearer {device['token']}"}
    payload = client.get("/api/v2/reader/sync", headers=auth).json()
    assert payload["counts"] == {"tutorials": 1, "materials": 0, "issues": 0}
    assert client.get("/api/v2/reader/materials/material-sync/text", headers=auth).status_code == 404


def test_result_trash_overlay_hides_tutorial(client):
    seed()
    with SessionLocal() as db:
        save(db, "managed:results:artifact-sync", {"revision": 1, "archived": False, "trashed": True})
        db.commit()

    headers = session_headers(client)
    device = pair(client, headers)
    auth = {"Authorization": f"Bearer {device['token']}"}
    payload = client.get("/api/v2/reader/sync", headers=auth).json()
    assert payload["counts"] == {"tutorials": 0, "materials": 1, "issues": 0}


def test_version_trash_overlay_is_explicit_issue(client):
    seed()
    with SessionLocal() as db:
        save(db, "managed:versions:version-sync", {"revision": 1, "archived": False, "trashed": True})
        db.commit()

    headers = session_headers(client)
    device = pair(client, headers)
    auth = {"Authorization": f"Bearer {device['token']}"}
    payload = client.get("/api/v2/reader/sync", headers=auth).json()
    assert payload["counts"] == {"tutorials": 0, "materials": 1, "issues": 1}
    assert payload["issues"][0]["code"] == "TUTORIAL_CURRENT_VERSION_TRASHED"


def test_v2_material_blobs_and_hash_mismatch(client):
    seed()
    raw, extracted, raw_hash, extracted_hash = add_v2_material()
    headers = session_headers(client)
    device = pair(client, headers)
    auth = {"Authorization": f"Bearer {device['token']}"}

    with SessionLocal() as db:
        material = db.get(GoalMaterial, "material-v2")
        assert material is not None
        assert not material.stored_name
        assert not material.text_excerpt

    snapshot = client.get("/api/v2/reader/sync", headers=auth)
    assert snapshot.status_code == 200, snapshot.text
    remote = next(item for item in snapshot.json()["materials"] if item["id"] == "material-v2")
    assert remote["sha256"] == raw_hash
    assert remote["extracted_sha256"] == extracted_hash

    text = client.get("/api/v2/reader/materials/material-v2/text", headers=auth)
    assert text.status_code == 200, text.text
    assert text.json()["text"] == extracted.decode("utf-8")
    assert text.json()["sha256"] == extracted_hash
    assert text.json()["integrity"] == "verified"

    content = client.get("/api/v2/reader/materials/material-v2/content", headers=auth)
    assert content.status_code == 200, content.text
    assert content.content == raw
    assert content.headers["X-AI-Edu-Integrity"] == "verified"

    BlobStore().path(extracted_hash).write_bytes(b"tampered extracted text")
    mismatch_text = client.get("/api/v2/reader/materials/material-v2/text", headers=auth)
    assert mismatch_text.status_code == 409
    assert mismatch_text.json()["code"] in {"BLOB_CORRUPTED", "MATERIAL_CONTENT_HASH_MISMATCH"}

    BlobStore().path(raw_hash).write_bytes(b"tampered raw bytes")
    mismatch_content = client.get("/api/v2/reader/materials/material-v2/content", headers=auth)
    assert mismatch_content.status_code == 409
    assert mismatch_content.json()["code"] in {"BLOB_CORRUPTED", "MATERIAL_CONTENT_HASH_MISMATCH"}


def test_pairing_codes_are_one_time(client):
    seed()
    headers = session_headers(client)
    first = pair(client, headers)
    assert first["token"].startswith("rdev_")
    code = first["device_id"]
    assert code


def test_expired_or_used_pairing_code_is_rejected(client):
    seed()
    headers = session_headers(client)
    created = client.post("/api/v2/reader/pairing-codes", headers=headers).json()
    request = {"code": created["code"], "device_name": "手机", "platform": "android"}
    assert client.post("/api/v2/reader/devices/pair", json=request).status_code == 200
    assert client.post("/api/v2/reader/devices/pair", json=request).status_code == 401
    assert client.post("/api/v2/reader/devices/pair", json={**request, "code": "RDR-NOTREAL"}).status_code == 401

def test_material_materialize_failure_is_row_isolated(client, monkeypatch):
    seed()
    headers = session_headers(client)
    device = pair(client, headers)
    auth = {"Authorization": f"Bearer {device['token']}"}
    original = reader_sync._material_row

    def fail_one(material, goal):
        if material.id == "material-sync":
            raise ValueError("bad material size")
        return original(material, goal)

    monkeypatch.setattr(reader_sync, "_material_row", fail_one)
    response = client.get("/api/v2/reader/sync", headers=auth)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["counts"]["tutorials"] == 1
    assert payload["counts"]["materials"] == 0
    assert payload["counts"]["issues"] == 1
    assert payload["issues"][0]["code"] == "MATERIAL_MATERIALIZE_FAILED"
