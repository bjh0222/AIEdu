"""Converted-document API seams: external imports and reference uploads."""
from __future__ import annotations

import io
import json
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest

from test_task_run_v2 import owner, post

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "conversion"
POLICY = {
    "disk_reserve_bytes": 0,
    "temp_quota_bytes": 32 * 1024 * 1024,
    "extractor_memory_bytes": 512 * 1024 * 1024,
    "extractor_timeout_seconds": 30,
    "max_extract_workers": 1,
    "max_expanded_bytes": 16 * 1024 * 1024,
    "max_archive_entries": 1000,
    "ingress_body_policy": "stream",
    "cancel_grace_seconds": 2,
    "policy_version": "test-convert.v1",
    "chunk_bytes": 4096,
    "max_slides": 200,
    "max_pdf_pages": 200,
    "max_assets": 50,
    "max_asset_bytes": 2 * 1024 * 1024,
    "max_total_asset_bytes": 8 * 1024 * 1024,
}


def _import_document(client, name: str):
    headers = owner(client)
    raw = (FIXTURES / name).read_bytes()
    response = client.post(
        "/api/v2/external-imports",
        files=[("files", (name, io.BytesIO(raw), "application/octet-stream"))],
        headers=headers | {"Idempotency-Key": str(uuid4())},
    )
    return response, raw


@pytest.mark.parametrize(
    ("name", "units", "warning"),
    [
        ("docx_normal.docx", 2, "SINGLE_TOP_LEVEL_STRUCTURE"),
        ("pptx_sectioned_40.pptx", 2, "PPTX_NOTES_DROPPED"),
        ("pptx_no_section.pptx", 1, "NO_SECTION_STRUCTURE"),
        ("pdf_text.pdf", 2, None),
    ],
)
def test_external_import_consumes_converted_markdown(client, monkeypatch, name, units, warning):
    from app.v2 import materials
    from app.v2.contracts import sha
    from app.v2.tasks import snapshot

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    response, raw = _import_document(client, name)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["unit_count"] == units
    assert body["title"] == name.rsplit(".", 1)[0]
    assert body["raw_hash"] == sha(raw)
    assert body["converted_markdown_hash"]
    assert body["converter_version"] == "aiedu-format-converter.v1"
    assert body["conversion_policy"]["policy_version"] == "test-convert.v1"
    assert body["parser"]["ai_used"] is False
    assert body["parser"]["ai_outcome"] == "not_applicable_converted_document"
    if warning:
        assert warning in body["warnings"]
    assert snapshot(body["task_id"])["calls"] == []
    assert snapshot(body["task_id"])["budget"]["calls"] == 0


def test_external_import_keeps_original_extension_and_verified_asset(client, monkeypatch):
    from app.v2 import materials
    from app.v2.storage import BlobStore
    from app.models import GoalMaterial
    from app.db import SessionLocal

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    response, _ = _import_document(client, "docx_normal.docx")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_format"] == "docx"
    assert body["assets"] and body["assets"][0]["blob_hash"]
    asset = body["assets"][0]
    assert BlobStore().get(asset["blob_hash"]).startswith(b"\x89PNG\r\n\x1a\n")
    with SessionLocal() as db:
        material = db.query(GoalMaterial).filter_by(goal_id=body["task_id"]).one()
        assert material.ext == ".docx"


def test_reference_upload_accepts_pptx_and_records_conversion_manifest(client, monkeypatch):
    from app.v2 import materials
    from app.v2.contracts import sha

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    headers = owner(client)
    created = post(client, "/tasks", {"title": "ppt 资料", "raw_input": "阅读参考资料"}, headers).json()
    raw = (FIXTURES / "pptx_sectioned_40.pptx").read_bytes()
    upload_headers = headers | {
        "Idempotency-Key": str(uuid4()),
        "X-Expected-Revision": str(created["input_revision"]),
        "X-Filename-UTF8": quote("讲义.pptx"),
    }
    response = client.post(f"/api/v2/tasks/{created['task_id']}/materials", content=raw, headers=upload_headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["raw_hash"] == sha(raw)
    assert body["source_format"] == "pptx"
    assert body["converter_version"] == "aiedu-format-converter.v1"
    assert body["conversion_policy"]["policy_version"] == "test-convert.v1"
    assert body["source_segments"]


def test_legacy_office_upload_is_rejected_with_save_as_hint(client, monkeypatch):
    from app.v2 import materials

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    headers = owner(client)
    created = post(client, "/tasks", {"title": "旧格式", "raw_input": "阅读资料"}, headers).json()
    upload_headers = headers | {
        "Idempotency-Key": str(uuid4()),
        "X-Expected-Revision": str(created["input_revision"]),
        "X-Filename-UTF8": quote("旧讲义.ppt"),
    }
    response = client.post(f"/api/v2/tasks/{created['task_id']}/materials", content=b"legacy", headers=upload_headers)
    assert response.status_code == 422
    assert response.json()["code"] == "LEGACY_OFFICE_FORMAT_REQUIRES_SAVE_AS"

def test_external_markdown_extensions_keep_zero_regression_contract(client):
    from app.models import GoalMaterial
    from app.db import SessionLocal
    from app.v2.contracts import sha
    from app.v2.tasks import snapshot

    for index, name in enumerate(("零回归.md", "零回归.markdown")):
        source = f"# 原文标题 {index}\n\n正文与代码保持原样。\n\n```text\nno rewrite\n```\n"
        headers = owner(client)
        response = client.post(
            "/api/v2/external-imports",
            files=[("files", (name, io.BytesIO(source.encode("utf-8")), "text/markdown"))],
            headers=headers | {"Idempotency-Key": str(uuid4())},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["raw_hash"] == sha(source.encode("utf-8"))
        assert body["unit_count"] == 1
        assert body["parser"]["ai_used"] is False
        assert "source_format" not in body
        assert "converter_version" not in body
        assert "converted_markdown_hash" not in body
        snap = snapshot(body["task_id"])
        assert snap["calls"] == [] and snap["budget"]["calls"] == 0
        read = client.get(f"/api/v2/artifacts/{snap['artifact_id']}/versions/{body['version_id']}")
        assert read.status_code == 200
        assert read.json()["content"]["units"][0]["body"] == source
        with SessionLocal() as db:
            material = db.query(GoalMaterial).filter_by(goal_id=body["task_id"]).one()
            manifest = json.loads(material.manifest_json)
            assert manifest["schema_version"] == "external-import.v1"
            assert manifest["raw_hash"] == body["raw_hash"]
            assert manifest["extracted_hash"] == sha(source.encode("utf-8"))


def test_reference_upload_markdown_extensions_keep_utf8_contract(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import GoalMaterial, ModelCallLog
    from app.v2 import materials
    from app.v2.contracts import sha
    from app.v2.tasks import snapshot

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    for name in ("资料.md", "资料.markdown"):
        headers = owner(client)
        created = post(client, "/tasks", {"title": f"资料 {name}", "raw_input": "阅读资料"}, headers).json()
        raw = f"# 原始资料\n\n{name} 内容保持。\n".encode("utf-8")
        upload_headers = headers | {
            "Idempotency-Key": str(uuid4()),
            "X-Expected-Revision": str(created["input_revision"]),
            "X-Filename-UTF8": quote(name),
        }
        response = client.post(f"/api/v2/tasks/{created['task_id']}/materials", content=raw, headers=upload_headers)
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["raw_hash"] == sha(raw)
        assert body["extracted_hash"] == sha(raw.decode("utf-8").encode("utf-8"))
        assert body["extractor_version"] == "utf8-text.v2"
        assert "source_format" not in body
        assert "converter_version" not in body
        assert "converted_markdown_hash" not in body
        repeated = client.post(f"/api/v2/tasks/{created['task_id']}/materials", content=raw, headers=upload_headers)
        assert repeated.status_code == 201
        assert repeated.json() == body
        with SessionLocal() as db:
            material = db.query(GoalMaterial).filter_by(id=body["source_id"]).one()
            manifest = json.loads(material.manifest_json)
            assert manifest["raw_hash"] == body["raw_hash"]
            assert manifest["extracted_hash"] == body["extracted_hash"]
            assert manifest["extractor_version"] == "utf8-text.v2"
            assert db.query(ModelCallLog).count() == 0
        assert snapshot(created["task_id"])["run"] is None


@pytest.mark.parametrize(("name", "expect_asset"), [("docx_normal.docx", True), ("pdf_text.pdf", False)])
def test_reference_upload_converts_docx_and_pdf_with_persisted_manifest(client, monkeypatch, name, expect_asset):
    from app.db import SessionLocal
    from app.models import GoalMaterial, ModelCallLog
    from app.v2 import materials
    from app.v2.contracts import sha
    from app.v2.storage import BlobStore
    from app.v2.tasks import snapshot

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    headers = owner(client)
    created = post(client, "/tasks", {"title": "文档资料", "raw_input": "阅读参考资料"}, headers).json()
    raw = (FIXTURES / name).read_bytes()
    upload_headers = headers | {
        "Idempotency-Key": str(uuid4()),
        "X-Expected-Revision": str(created["input_revision"]),
        "X-Filename-UTF8": quote(name),
    }
    response = client.post(f"/api/v2/tasks/{created['task_id']}/materials", content=raw, headers=upload_headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["raw_hash"] == sha(raw)
    assert body["source_format"] == Path(name).suffix.lstrip(".").lower()
    assert body["converter_version"] == "aiedu-format-converter.v1"
    assert body["converted_markdown_hash"]
    converted = BlobStore().get(body["converted_markdown_hash"]).decode("utf-8")
    assert converted.strip()
    assert body["source_segments"] and body["coverage"]["complete"] is True
    assert bool(body["assets"]) is expect_asset
    for asset in body["assets"]:
        assert asset["status"] == "stored" and asset["blob_hash"]
        assert BlobStore().get(asset["blob_hash"])
    with SessionLocal() as db:
        material = db.query(GoalMaterial).filter_by(id=body["source_id"]).one()
        manifest = json.loads(material.manifest_json)
        assert manifest["source_format"] == body["source_format"]
        assert manifest["raw_hash"] == body["raw_hash"]
        assert manifest["converted_markdown_hash"] == body["converted_markdown_hash"]
        assert manifest["assets"] == body["assets"]
        assert manifest["conversion_policy"]["policy_version"] == "test-convert.v1"
        assert db.query(ModelCallLog).count() == 0
    assert snapshot(created["task_id"])["run"] is None


def test_reference_upload_converted_document_idempotency_replays_and_conflicts(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import GoalMaterial, ModelCallLog
    from app.v2 import materials

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    headers = owner(client)
    created = post(client, "/tasks", {"title": "幂等资料", "raw_input": "阅读参考资料"}, headers).json()
    key = str(uuid4())

    def upload(name: str):
        raw = (FIXTURES / name).read_bytes()
        upload_headers = headers | {
            "Idempotency-Key": key,
            "X-Expected-Revision": str(created["input_revision"]),
            "X-Filename-UTF8": quote("资料.docx"),
        }
        return client.post(f"/api/v2/tasks/{created['task_id']}/materials", content=raw, headers=upload_headers)

    first = upload("docx_normal.docx")
    assert first.status_code == 201, first.text
    replay = upload("docx_normal.docx")
    assert replay.status_code == 201, replay.text
    assert replay.json() == first.json()
    conflict = upload("docx_no_heading.docx")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    with SessionLocal() as db:
        assert db.query(GoalMaterial).filter_by(goal_id=created["task_id"]).count() == 1
        assert db.query(ModelCallLog).count() == 0

@pytest.mark.parametrize("name", ["旧文档.doc", "旧演示.ppt"])
def test_external_import_rejects_legacy_office_formats_before_task_creation(client, name):
    headers = owner(client)
    response = client.post(
        "/api/v2/external-imports",
        files=[("files", (name, io.BytesIO(b"legacy"), "application/octet-stream"))],
        headers=headers | {"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "LEGACY_OFFICE_FORMAT_REQUIRES_SAVE_AS"
    assert client.get("/api/v2/tasks").json()["items"] == []


def test_external_import_scanned_pdf_fails_explicitly_without_task_or_model_call(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import ModelCallLog
    from app.v2 import materials

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    response, _ = _import_document(client, "pdf_scanned.pdf")
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "PDF_OCR_REQUIRED"
    assert client.get("/api/v2/tasks").json()["items"] == []
    with SessionLocal() as db:
        assert db.query(ModelCallLog).count() == 0


def test_reference_upload_scanned_pdf_fails_explicitly_without_material_row(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import GoalMaterial
    from app.v2 import materials

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    headers = owner(client)
    created = post(client, "/tasks", {"title": "扫描件", "raw_input": "阅读资料"}, headers).json()
    upload_headers = headers | {
        "Idempotency-Key": str(uuid4()),
        "X-Expected-Revision": str(created["input_revision"]),
        "X-Filename-UTF8": quote("扫描件.pdf"),
    }
    response = client.post(
        f"/api/v2/tasks/{created['task_id']}/materials",
        content=(FIXTURES / "pdf_scanned.pdf").read_bytes(),
        headers=upload_headers,
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "PDF_OCR_REQUIRED"
    with SessionLocal() as db:
        assert db.query(GoalMaterial).filter_by(goal_id=created["task_id"]).count() == 0


def test_converted_document_ignores_ai_assist_and_never_calls_model(client, monkeypatch):
    from app.v2 import external_imports, materials

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    monkeypatch.setattr(
        external_imports,
        "ai_structure_suggestion",
        lambda _text: (_ for _ in ()).throw(AssertionError("converted import must not call the model")),
    )
    headers = owner(client)
    raw = (FIXTURES / "docx_normal.docx").read_bytes()
    response = client.post(
        "/api/v2/external-imports",
        files=[("files", ("不允许模型.docx", io.BytesIO(raw), "application/octet-stream"))],
        data={"ai_assist": "true"},
        headers=headers | {"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["parser"]["ai_used"] is False
    assert body["parser"]["ai_outcome"] == "not_applicable_converted_document"
    assert body["parser"]["ai_assist_candidate"] is False
    assert body["parser"]["ai_usage"] == {}


def test_external_document_idempotency_replays_same_result_and_conflicts_on_change(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import LearningGoal
    from app.v2 import materials

    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    headers = owner(client)
    key = str(uuid4())

    def send(name: str):
        raw = (FIXTURES / name).read_bytes()
        return client.post(
            "/api/v2/external-imports",
            files=[("files", (name, io.BytesIO(raw), "application/octet-stream"))],
            headers=headers | {"Idempotency-Key": key},
        )

    first = send("docx_normal.docx")
    assert first.status_code == 201, first.text
    replay = send("docx_normal.docx")
    assert replay.status_code == 201, replay.text
    assert replay.json() == first.json()
    conflict = send("docx_no_heading.docx")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    with SessionLocal() as db:
        assert db.query(LearningGoal).count() == 1