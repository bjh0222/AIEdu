"""A task-intent and teaching-arrangement are separate, hash-bound calls."""
from __future__ import annotations

from app.v2.worker import _resolve_a_stage_split


def intent_output():
    return {
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "outline": [{"title": "一元一次方程"}],
        "conflicts": [],
        "intent_resolution": {"explicit_object_is_authoritative": True},
        "requested_artifacts": ["exercise"],
        "question_requirements": {"quantity": 2, "question_form": "constructed_response"},
        "difficulty_requirements": {"level": "prior_medium"},
    }


def arrangement_output():
    return {
        "teaching_arrangement": {
            "goals": ["解一元一次方程"],
            "learner_prerequisites": ["等式性质"],
            "scope": "focused",
            "units": [{
                "title": "一元一次方程",
                "concepts": ["移项", "合并同类项"],
                "question_types": ["constructed_response"],
                "difficulty_basis": {"operations": ["select_method"]},
                "quantity": 2,
                "acceptance_criteria": ["两题均含题干、答案和推理"],
            }],
            "quality_targets": ["可独立核对"],
            "quality_target_refs": [],
            "unresolved_conflicts": [],
            "execution_contract": {
                "must_follow": ["只生成两道解答题"],
                "must_not": ["不得引用材料"],
                "completion_checks": ["数量为 2"],
            },
            "generation_prompt": "生成两道一元一次方程解答题。",
            "output_design": None,
            "integration_plan": None,
        },
        "material_analysis": None,
    }


def intent_request():
    return {
        "data": {
            "raw_request": "生成两道一元一次方程解答题",
            "explicit": {},
            "explicit_fields": [],
            "bound_assets": {"spec_bindings": [], "quality_profiles": []},
            "unresolved": {},
            "provisional": {"authoritative": False, "fields": {}},
            "knowledge_sources": [],
            "knowledge_guidance_excluded": [],
            "planning_skill": {"skill_id": "planning", "version": 1, "hash": "a" * 64},
            "catalog": [],
            "scenes": ["exercise"],
            "selected_materials": [],
            "teaching_arrangement_json_schema": {"type": "object"},
            "material_analysis_schema": {"type": "object"},
            "existing_layout": [],
        },
        "system": "Infer a task intent from the complete request. Consume bound_assets.spec_bindings as frozen format data. Match the supplied teaching_arrangement_json_schema. Do not generate learner content.",
        "entries": [
            {"source_id": "planning", "version": 1, "sha256": "a" * 64, "consumer": "A"},
            {"source_id": "material-1", "version": 1, "sha256": "b" * 64, "consumer": "A", "message_position": "user.selected_materials.text"},
        ],
    }


def test_split_a_freezes_intent_before_arrangement(monkeypatch):
    monkeypatch.setenv("AIEDU_A_STAGE_SPLIT_V1", "1")
    import app.v2.inference as inference

    calls = []

    def invoke(*args, **kwargs):
        calls.append(kwargs)
        if kwargs["stage"] == "task_intent":
            assert "teaching_arrangement_json_schema" not in kwargs["data"]
            assert "selected_materials" not in kwargs["data"]
            assert all(entry["source_id"] != "material-1" for entry in kwargs["entries"])
            return intent_output(), {"call_id": "intent-call", "request_hash": "intent-hash"}
        assert kwargs["stage"] == "teaching_arrangement"
        assert kwargs["data"]["task_intent"]["domain_key"] == "math_logic"
        assert kwargs["data"]["task_intent_hash"]
        return arrangement_output(), {"call_id": "arrangement-call", "request_hash": "arrangement-hash"}

    monkeypatch.setattr(inference, "invoke", invoke)
    merged, audit, network = _resolve_a_stage_split(
        "run", "worker", 1, {"context": {}}, None, intent_request(),
        {"skill_id": "planning", "version": 1, "hash": "a" * 64}, False,
    )
    assert [call["stage"] for call in calls] == ["task_intent", "teaching_arrangement"]
    assert merged["domain_key"] == "math_logic"
    assert merged["teaching_arrangement"]["units"][0]["quantity"] == 2
    assert merged["a_stage_artifacts"]["task_intent"]["artifact_hash"]
    assert merged["a_stage_artifacts"]["teaching_arrangement"]["artifact_hash"]
    assert audit["a_stage_split"]["separate_calls"] is True
    assert audit["task_intent"]["call_id"] == "intent-call"
    assert network is None


def test_split_a_corrects_only_invalid_intent_contract(monkeypatch):
    monkeypatch.setenv("AIEDU_A_STAGE_SPLIT_V1", "1")
    import app.v2.inference as inference

    calls = []

    def invoke(*args, **kwargs):
        calls.append(kwargs["stage"])
        if kwargs["stage"] == "task_intent":
            return {"domain_key": "math_logic"}, {"call_id": "bad-intent"}
        if kwargs["stage"] == "task_intent_contract_correcting":
            return intent_output(), {"call_id": "fixed-intent"}
        if kwargs["stage"] == "teaching_arrangement":
            return arrangement_output(), {"call_id": "arrangement"}
        raise AssertionError(kwargs["stage"])

    monkeypatch.setattr(inference, "invoke", invoke)
    merged, audit, _ = _resolve_a_stage_split(
        "run", "worker", 1, {"context": {}}, None, intent_request(),
        {"skill_id": "planning", "version": 1, "hash": "a" * 64}, False,
    )
    assert calls == ["task_intent", "task_intent_contract_correcting", "teaching_arrangement"]
    assert audit["task_intent"]["contract_correction"]["call_id"] == "fixed-intent"
    assert merged["domain_key"] == "math_logic"
