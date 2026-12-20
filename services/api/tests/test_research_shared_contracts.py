from uuid import uuid4

from app.v2.contracts import TaskInput
from app.v2.quality import compile_plan
from app.v2.research_contracts import (
    RESEARCH_PIPELINE_VERSION,
    ResearchBundle,
    ResearchClaim,
    ResearchReport,
)
from app.v2.research_reports import build_bundle


def test_research_pipeline_version_freezes_on_new_task(client):
    from app.db import SessionLocal
    from app.models import LearningGoal
    from app.v2.runtime import load
    from app.v2.tasks import create_task

    created = create_task(
        TaskInput(title="research contract fixture", raw_input="离线教程测试需求"),
        str(uuid4()),
    )
    with SessionLocal() as db:
        goal = db.get(LearningGoal, created["task_id"])
        state = load(goal.task_state_json)
    assert state["context"]["research_pipeline_version"] == RESEARCH_PIPELINE_VERSION
    assert state["context"]["research_policy"]["method_version"] == "task-research-policy.v2"


def test_new_pipeline_keeps_legacy_research_rubrics_out_of_quality_plan():
    task = {
        "domain_key": "general",
        "requested_artifacts": ["tutorial"],
        "spec_bindings": [],
        "quality_profiles": [],
        "task_intent": {"conflicts": []},
        "research_pipeline_version": RESEARCH_PIPELINE_VERSION,
        "research_rubrics": [{
            "id": "legacy-rubric", "version": 1, "hash": "a" * 64,
            "content": {"dimensions": [{"dimension_id": "scope"}]},
        }],
    }
    plan = compile_plan(task)
    assert not [item for item in plan["check_items"] if item["item_id"].startswith("R.")]


def test_research_contract_rejects_unknown_report_status():
    report = ResearchReport.model_validate({
        "report_id": "report-1",
        "need_id": "need-1",
        "answer_status": "answered",
    })
    assert report.contract_version == "research-report.v1"

    bundle = ResearchBundle(
        report_refs=[{"report_id": "report-1"}],
        usable_claims=[ResearchClaim(
            claim_id="claim-1",
            statement="公开证据摘要",
            evidence_level="full_text",
        )],
        gaps=[],
        limitations=["not calibrated"],
    )
    assert bundle.has_raw_web_text is False
    assert bundle.has_source_urls is False

def test_research_bundle_excludes_low_quality_claims():
    report = ResearchReport.model_validate({
        "report_id": "report-low", "need_id": "need-low", "answer_status": "partial",
        "claims": [{
            "claim_id": "claim-low", "statement": "Only a metadata note.",
            "claim_type": "metadata", "evidence_level": "metadata", "confidence": "low",
            "source_refs": [{"source_id": "s1", "source_kind": "paper", "url": "https://example.org/a"}],
            "evidence_refs": [{"evidence_id": "e1", "source_id": "s1", "quote": "", "evidence_level": "metadata"}],
        }],
    })
    bundle = build_bundle([report])
    assert bundle.usable_claims == []
    assert bundle.report_refs[0]["report_id"] == "report-low"


def test_b_projection_excludes_new_research_bundle_and_source_identities():
    import json
    from app.v2.projections import b_projection

    context = {
        "domain_key": "general",
        "scene": "knowledge_tutorial",
        "requested_artifacts": ["tutorial"],
        "material_ids": ["material-private"],
        "task_contract": {
            "contract_version": "A-task-contract.v1",
            "knowledge_need_map": [{"field_path": "fields.knowledge_units"}],
        },
        "research_bundle": {
            "contract_version": "A1-research-bundle.v1",
            "usable_claims": [{"statement": "claim", "source_refs": [{"source_id": "source-private"}]}],
        },
    }
    plan = {
        "task_intent": {
            "domain_key": "general", "branch": "", "scene": "knowledge_tutorial",
            "artifact_role": "tutorial", "generation_scope": "focused",
            "outline": [], "conflicts": [], "intent_resolution": {},
            "requested_artifacts": ["tutorial"],
        },
        "teaching_arrangement": None,
        "blueprint": None,
    }
    unit = {"unit_id": "u1", "title": "单元", "artifact_role": "tutorial"}
    payload, _ = b_projection(context, plan, unit, [])
    encoded = json.dumps(payload, ensure_ascii=False)
    assert "research_bundle" not in payload
    assert "source-private" not in encoded
    assert "material-private" not in encoded
    assert "https://" not in encoded
