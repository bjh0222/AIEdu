"""Knowledge-base registration, versioning, search, compatibility and API tests."""
from __future__ import annotations

import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.models import (
    KBAsset,
    KBAssetEvidence,
    KBAssetVersion,
    KBConflict,
    KBEvidence,
    KBResearchReport,
    KBResearchReportLink,
    KBSearchDocument,
    KBSource,
    Concept,
)
from app.v2.knowledge_base import (
    get_asset_detail,
    knowledge_summary,
    rebuild_knowledge_index,
    register_research_report,
    search_knowledge,
)
from app.v2.security import owner


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _report(report_id: str, statement: str, *, claim_id: str = "claim-1",
            claim_type: str = "fact_standard", field_path: str = "subject.topic",
            source_id: str = "source-1", evidence_id: str = "evidence-1",
            conditions: list[str] | None = None, conflicts: list[dict] | None = None,
            need_id: str = "need-1") -> dict:
    source = {
        "source_id": source_id,
        "source_kind": "official_document",
        "title": "Fixture official document",
        "url": "https://example.org/guide?utm_source=fixture#section",
        "publisher": "Fixture Publisher",
        "access_level": "official_document",
        "license": "test-only metadata",
        "raw_hash": _digest("raw:" + source_id),
        "text_hash": _digest("text:" + source_id),
    }
    evidence = {
        "evidence_id": evidence_id,
        "source_id": source_id,
        "quote": "Fixture source quote supporting the claim.",
        "quote_hash": _digest("quote:" + statement),
        "locator": "section 1",
        "evidence_level": "official_document",
        "status": "candidate",
    }
    claim = {
        "claim_id": claim_id,
        "statement": statement,
        "claim_type": claim_type,
        "field_paths": [field_path],
        "evidence_level": "official_document",
        "source_refs": [source],
        "evidence_refs": [evidence],
        "scope": "fixture-scope",
        "conditions": conditions or [],
        "limitations": [],
        "confidence": "high",
        "conflict_refs": [],
    }
    return {
        "contract_version": "research-report.v1",
        "report_id": report_id,
        "task_id": "task-fixture",
        "run_id": "run-" + report_id,
        "need_id": need_id,
        "binding_id": "binding-fixture",
        "field_path": field_path,
        "question": "Fixture research question",
        "scope": "fixture-scope",
        "answer": statement,
        "answer_status": "answered",
        "claims": [claim],
        "conflicts": conflicts or [],
        "gaps": [],
        "search_trace": {
            "local_queried": True,
            "external_enabled": False,
            "external_attempted": False,
            "queries": [],
            "indexes": [],
            "failures": [],
        },
        "registration": {"status": "pending"},
        "report_hash": "",
        "created_at": "",
    }


def _clear_kb(db) -> None:
    db.query(KBAssetEvidence).delete()
    db.query(KBConflict).delete()
    db.query(KBResearchReportLink).delete()
    db.query(KBResearchReport).delete()
    db.query(KBSearchDocument).delete()
    db.query(KBAssetVersion).delete()
    db.query(KBAsset).delete()
    db.query(KBEvidence).delete()
    db.query(KBSource).delete()
    db.execute(__import__("sqlalchemy").text("DELETE FROM kb_search_fts"))
    db.commit()


def test_registration_is_idempotent_and_source_evidence_are_deduplicated(client):
    with SessionLocal() as db:
        _clear_kb(db)
        first = register_research_report(
            db, _report("report-1", "光合作用将光能转化为化学能。"),
            domain_keys=["biology_life"],
        )
        second = register_research_report(
            db, _report("report-1", "光合作用将光能转化为化学能。"),
            domain_keys=["biology_life"],
        )
        assert first["status"] == second["status"] == "registered"
        assert first["report_hash"] == second["report_hash"]
        assert second["reused"] is True
        assert db.query(KBSource).count() == 1
        assert db.query(KBEvidence).count() == 1
        assert db.query(KBAsset).count() == 1
        assert db.query(KBAssetVersion).count() == 1
        assert db.query(KBResearchReport).count() == 1
        assert db.query(KBResearchReportLink).count() == 3
        assert db.query(KBSearchDocument).count() == 4


def test_same_content_across_reports_reuses_version_but_truth_conflict_preserves_both(client):
    with SessionLocal() as db:
        _clear_kb(db)
        first = register_research_report(
            db, _report("report-a", "水在标准大气压下的沸点是100摄氏度。"),
            domain_keys=["chemistry_materials"],
        )
        same = register_research_report(
            db, _report("report-b", "水在标准大气压下的沸点是100摄氏度。"),
            domain_keys=["chemistry_materials"],
        )
        assert same["asset_refs"][0]["version_id"] == first["asset_refs"][0]["version_id"]
        assert db.query(KBAssetVersion).count() == 1
        conflict = register_research_report(
            db, _report("report-c", "水在标准大气压下的沸点是90摄氏度。"),
            domain_keys=["chemistry_materials"],
        )
        assert conflict["asset_refs"][0]["version"] == 2
        assert db.query(KBAssetVersion).count() == 2
        assert db.query(KBConflict).count() == 1
        detail = get_asset_detail(db, conflict["asset_refs"][0]["asset_id"])
        assert [item["status"] for item in detail["versions"]] == ["contested", "contested"]
        assert detail["versions"][0]["conflicts"]


def test_teaching_example_variants_coexist_without_conflict(client):
    with SessionLocal() as db:
        _clear_kb(db)
        register_research_report(
            db, _report("example-a", "示例：用数轴表示正负数。", claim_type="example"),
            domain_keys=["math_logic"],
        )
        second = register_research_report(
            db, _report("example-b", "示例：用温度变化解释正负数。", claim_type="example"),
            domain_keys=["math_logic"],
        )
        detail = get_asset_detail(db, second["asset_refs"][0]["asset_id"])
        assert [item["status"] for item in detail["versions"]] == ["active", "active"]
        assert all(not item["conflicts"] for item in detail["versions"])


def test_explicit_supersedes_marks_old_version(client):
    with SessionLocal() as db:
        _clear_kb(db)
        first = register_research_report(
            db, _report("old", "旧版本给出了该概念的完整定义。", claim_id="old-claim"),
            domain_keys=["general"],
        )
        old_version_id = first["asset_refs"][0]["version_id"]
        second = register_research_report(
            db, _report("new", "新版本给出了该概念的完整定义。", claim_id="new-claim"),
            domain_keys=["general"], supersedes_by_claim={"new-claim": [old_version_id]},
        )
        detail = get_asset_detail(db, second["asset_refs"][0]["asset_id"])
        assert detail["versions"][0]["status"] == "active"
        assert detail["versions"][1]["status"] == "superseded"
        assert db.query(KBConflict).count() == 0


def test_low_quality_claim_is_rejected_without_creating_assets(client):
    with SessionLocal() as db:
        _clear_kb(db)
        report = _report("low-quality", "仅凭摘要猜测的结论。", claim_type="abstract")
        report["claims"][0]["confidence"] = "low"
        report["claims"][0]["evidence_level"] = "abstract"
        report["claims"][0]["source_refs"][0]["access_level"] = "abstract"
        report["claims"][0]["evidence_refs"][0]["quote"] = ""
        receipt = register_research_report(db, report, domain_keys=["general"])
        assert receipt["quality_audit"]["accepted_count"] == 0
        assert receipt["quality_audit"]["rejected_count"] == 1
        assert db.query(KBAsset).count() == 0
        assert db.query(KBAssetVersion).count() == 0
        assert db.query(KBEvidence).count() == 0
        assert db.query(KBSource).count() == 0


def test_fts_trigram_short_query_fallback_and_fts_unavailable_fallback(client, monkeypatch):
    from app.v2 import knowledge_base

    with SessionLocal() as db:
        _clear_kb(db)
        register_research_report(
            db, _report("biology", "光合作用将光能转化为化学能。"),
            domain_keys=["biology_life"],
        )
        fts = search_knowledge(db, "光合作用", include_legacy=False)
        assert fts["query_mode"] == "fts_trigram"
        assert fts["total"] == 1
        short = search_knowledge(db, "光能", include_legacy=False)
        assert short["query_mode"] == "like_short"
        assert short["total"] == 1
        monkeypatch.setattr(knowledge_base, "_fts_available", lambda _db: False)
        fallback = search_knowledge(db, "化学能", include_legacy=False)
        assert fallback["query_mode"] == "like"
        assert fallback["total"] == 1
        assert "FTS_UNAVAILABLE_OR_FAILED" in fallback["limitations"]


def test_legacy_projection_is_read_only_and_never_upgrades_authority(client):
    with SessionLocal() as db:
        _clear_kb(db)
        legacy = Concept(
            title="二次函数顶点", definition="顶点是抛物线对称轴与图像的交点。",
            domain_key="math_logic", domain_keys='["math_logic"]', status="active",
            source_refs='[{"url":"https://example.org/concept","verification_level":"fixture"}]',
        )
        db.add(legacy)
        db.commit()
        result = search_knowledge(db, "二次函数", include_legacy=True)
        item = next(row for row in result["items"] if row["asset_id"].startswith("legacy:concept:"))
        assert item["status"] == "candidate"
        assert item["legacy_status"] == "active"
        assert item["legacy_read_only"] is True
        assert db.query(KBAsset).count() == 0
        detail = get_asset_detail(db, item["asset_id"])
        assert detail["versions"][0]["professional_certification"] is False


def test_read_only_api_summary_search_assets_detail_and_report(client):
    with SessionLocal() as db:
        _clear_kb(db)
        registered = register_research_report(
            db, _report("api-report", "标准差衡量数据的离散程度。", field_path="math.statistics.std"),
            domain_keys=["math_logic"],
        )
        asset_id = registered["asset_refs"][0]["asset_id"]

    from app.api.v2_knowledge import router

    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[owner] = lambda: "task_owner"
    with TestClient(app) as api:
        summary = api.get("/api/v2/knowledge/summary")
        assert summary.status_code == 200, summary.text
        assert summary.json()["assets"] == 1
        search = api.get("/api/v2/knowledge/search", params={"q": "离散程度", "include_legacy": False})
        assert search.status_code == 200, search.text
        assert search.json()["total"] == 1
        assets = api.get("/api/v2/knowledge/assets", params={"include_legacy": False})
        assert assets.status_code == 200
        assert assets.json()["items"][0]["asset_id"] == asset_id
        detail = api.get(f"/api/v2/knowledge/assets/detail/{asset_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["versions"][0]["evidence_count"] == 1
        report = api.get("/api/v2/knowledge/reports/api-report")
        assert report.status_code == 200, report.text
        assert report.json()["report"]["registration"]["status"] == "registered"


def test_rebuild_index_restores_search_after_documents_removed(client):
    with SessionLocal() as db:
        _clear_kb(db)
        register_research_report(
            db, _report("rebuild", "牛顿第一定律描述了物体保持原有运动状态的惯性。"),
            domain_keys=["physics"],
        )
        db.query(KBSearchDocument).delete()
        db.execute(__import__("sqlalchemy").text("DELETE FROM kb_search_fts"))
        db.commit()
        rebuilt = rebuild_knowledge_index(db)
        db.commit()
        assert rebuilt["status"] == "rebuilt"
        assert search_knowledge(db, "牛顿第一定律", include_legacy=False)["total"] == 1
        summary = knowledge_summary(db, include_legacy=False)
        assert summary["assets"] == 1 and summary["reports"] == 1
