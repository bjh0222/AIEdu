"""Tests for automatic, deduplicated promotion of final tutorial conclusions."""
from __future__ import annotations

from types import SimpleNamespace

from app.db import SessionLocal
from app.models import KBAsset, KBAssetVersion, KBConflict
from app.v2.knowledge_base import get_asset_detail, register_research_report
from app.v2.tutorial_knowledge import build_tutorial_report, promote_tutorial_conclusions


def _state():
    return {
        "goal_id": "task-tutorial-kb",
        "run_id": "run-tutorial-kb",
        "context": {"task_id": "task-tutorial-kb", "title": "测试教程", "domain_key": "physics", "scene": "knowledge_tutorial"},
        "plan": {"units": [{
            "unit_id": "unit-1",
            "title": "核心概念",
            "teaching_arrangement": {
                "knowledge_chain": [{
                    "source_concept": "合外力",
                    "target_concept": "加速度",
                    "relation": "决定",
                    "condition": "惯性参考系中的质点",
                    "evidence_ref": "plan:unit-1:chain-1",
                }],
                "misconceptions": ["把单个力当作合外力，忽略其他外力。"],
            },
        }]},
    }


def test_tutorial_report_structural_claims_pass_strict_gate(client):
    version = SimpleNamespace(id="version-tutorial-kb", content_hash="a" * 64)
    report = build_tutorial_report(_state(), version)
    assert report.quality_audit.accepted_count == 2
    assert report.quality_audit.rejected_count == 0
    assert {claim.claim_type for claim in report.claims} == {"relation", "misconception"}
    assert all(source.source_kind == "tutorial_version" for claim in report.claims for source in claim.source_refs)


def test_tutorial_conclusions_are_registered_active_and_deduplicated(client):
    with SessionLocal() as db:
        state = _state()
        version = SimpleNamespace(id="version-tutorial-kb-2", content_hash="b" * 64)
        first = promote_tutorial_conclusions(db, state, version)
        second = promote_tutorial_conclusions(db, state, version)
        assert first["status"] == "registered"
        assert first["quality_audit"]["accepted_count"] == 2
        assert second["reused"] is True
        assert db.query(KBAsset).count() == 2
        assert db.query(KBAssetVersion).count() == 2
        assert db.query(KBConflict).count() == 0
        detail = get_asset_detail(db, first["asset_refs"][0]["asset_id"])
        assert detail["versions"][0]["status"] == "active"
        assert detail["versions"][0]["source_refs"][0]["source_id"] == "tutorial:version-tutorial-kb-2"


def test_tutorial_without_structured_conclusions_does_not_create_assets(client):
    with SessionLocal() as db:
        state = {"goal_id": "task-empty", "run_id": "run-empty", "context": {"title": "空教程"}, "plan": {"units": []}}
        version = SimpleNamespace(id="version-empty", content_hash="c" * 64)
        result = promote_tutorial_conclusions(db, state, version)
        assert result["status"] == "skipped"
        assert db.query(KBAsset).count() == 0