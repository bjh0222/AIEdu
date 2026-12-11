"""Five extraction profiles and the compatible A task-intent contract."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

import app.models  # noqa: F401 - register all ORM tables before the client fixture creates them
from app.v2.contracts import DomainError, digest
from app.v2.format_profiles import (
    PROFILE_SCENES,
    build_extraction_profile,
    freeze_binding_extraction_profile,
    researchable_field_for_path,
    validate_extraction_profile,
)


def profile(scene="knowledge_tutorial", *, spec_id="spec-1", version=1, snapshot_hash="a" * 64):
    return build_extraction_profile(
        scene=scene,
        artifact_role="exercise" if scene == "exercise" else "paper" if scene == "exam_paper" else "tutorial",
        spec_id=spec_id,
        spec_version=version,
        spec_snapshot_hash=snapshot_hash,
    )


def binding(scene="exercise", *, spec_id="spec-exercise", version=3, snapshot_hash="b" * 64):
    role = "exercise" if scene == "exercise" else "paper" if scene == "exam_paper" else "tutorial"
    return freeze_binding_extraction_profile({
        "scene": scene,
        "artifact_role": role,
        "spec_id": spec_id,
        "spec_version": version,
        "snapshot": {"scene": scene, "version": version},
        "snapshot_hash": snapshot_hash,
    })


def exercise_fields():
    return {
        "practice_groups": [{
            "question_blueprint": [{
                "group": "基础练习",
                "target": "移项",
                "question_form": "constructed_response",
                "quantity": 2,
                "answer_requirement": "同题答案",
                "difficulty_basis": {"basis": "prior"},
            }],
        }],
        "coverage_requirements": ["覆盖移项"],
        "answer_placement": "unit_end",
        "answer_projection": {"paired": True},
        "grouping_policy": "按方法分组",
        "forbidden_question_patterns": [],
        "acceptance_criteria": ["题答同 item"],
    }


def reading_fields():
    return {
        "document_identity": {"title": "材料"},
        "chapter_sections": [],
        "source_fidelity_rules": ["不虚构引文"],
        "acceptance_criteria": ["保留材料边界"],
    }


def base_intent(binding_id, *, fields=None, resolutions=None, needs=None,
               assumptions=None, unresolved=None, conflicts=None, task_common=None,
               extra_contracts=None):
    return {
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "outline": [{"title": "练习"}],
        "conflicts": conflicts or [],
        "intent_resolution": {},
        "requested_artifacts": ["exercise", "answer"],
        "question_requirements": {"quantity": 2, "question_form": "constructed_response"},
        "difficulty_requirements": {"level": "prior_medium"},
        "contract_version": "A-task-contract.v1",
        "task_common": task_common or {"user_goal": "生成练习"},
        "artifact_contracts": [{
            "binding_id": binding_id,
            "fields": fields if fields is not None else exercise_fields(),
            "field_resolution": resolutions or [],
            "assumptions": [],
            "unresolved": [],
        }] + list(extra_contracts or []),
        "knowledge_need_map": needs or [],
        "assumptions": assumptions or [],
        "unresolved": unresolved or [],
    }


def test_five_profiles_alias_and_field_surfaces():
    expected = {
        "knowledge_tutorial": "knowledge_tutorial.extract.v1",
        "practical_tutorial": "practical_tutorial.extract.v1",
        "exercise": "exercise.extract.v1",
        "exam_paper": "exam_paper.extract.v1",
        "reading_guide": "reading_guide.extract.v1",
    }
    values = {scene: profile(scene) for scene in PROFILE_SCENES}
    assert {scene: value["profile_id"] for scene, value in values.items()} == expected
    assert profile("default_tutorial") == profile("knowledge_tutorial")
    for value in values.values():
        validate_extraction_profile(value)
        assert value["researchable_fields"]
        assert all(row["field_path"] and row["sufficiency_rule"]
                   for row in value["researchable_fields"])

    tutorial_paths = {row["field_path"] for row in values["knowledge_tutorial"]["field_specs"]}
    practical_paths = {row["field_path"] for row in values["practical_tutorial"]["field_specs"]}
    reading_paths = {row["field_path"] for row in values["reading_guide"]["field_specs"]}
    assert not any("question_blueprint" in row for row in tutorial_paths | practical_paths | reading_paths)
    assert "fields.practice_groups[].question_blueprint" in {
        row["field_path"] for row in values["exercise"]["field_specs"]
    }
    assert "fields.paper_definitions[].question_blueprint" in {
        row["field_path"] for row in values["exam_paper"]["field_specs"]
    }


def test_profile_hash_binds_spec_identity_and_snapshot():
    first = profile("exercise", spec_id="spec-a", version=1, snapshot_hash="1" * 64)
    second = profile("exercise", spec_id="spec-a", version=2, snapshot_hash="1" * 64)
    third = profile("exercise", spec_id="spec-b", version=1, snapshot_hash="2" * 64)
    assert len({first["profile_hash"], second["profile_hash"], third["profile_hash"]}) == 3
    assert first["profile_hash"] == digest({k: v for k, v in first.items() if k != "profile_hash"})


def test_bind_specs_freezes_stable_profile_and_binding_id(client):
    from app.db import SessionLocal
    from app.v2.resolver import bind_specs, resolve_task

    value = {
        "raw_input": "生成一份练习",
        "domain_key": "math_logic",
        "branch": "",
        "generation_scope": "focused",
        "material_ids": [],
        "requested_artifacts": ["exercise"],
        "spec_bindings": [{"scene": "exercise", "artifact_role": "exercise", "spec_id": None, "snapshot": {}}],
        "subject_bindings": [{"domain_key": "math_logic", "branch": "", "unit_keys": []}],
    }
    resolved = resolve_task(value, explicit_fields={"domain_key", "spec_bindings", "requested_artifacts", "generation_scope"})
    with SessionLocal() as db:
        frozen = bind_specs(db, resolved)
    frozen_binding = frozen["spec_bindings"][0]
    assert frozen_binding["binding_id"].startswith("spec-")
    assert frozen_binding["extraction_profile"]["profile_id"] == "exercise.extract.v1"
    assert frozen_binding["extraction_profile"]["spec_snapshot_hash"] == frozen_binding["snapshot_hash"]
    assert frozen_binding["extraction_profile"]["profile_hash"] == digest({
        k: v for k, v in frozen_binding["extraction_profile"].items() if k != "profile_hash"
    })
    from app.v2.resolver import spec_entries
    profile_entries = [row for row in spec_entries(frozen, "planning")
                       if row["field"] == "extraction_profile"]
    assert profile_entries == [{
        "source_id": "exercise.extract.v1",
        "version": "spec-extraction.v1",
        "field": "extraction_profile",
        "sha256": frozen_binding["extraction_profile"]["profile_hash"],
        "selected": True,
        "reason": "frozen_spec_extraction_profile",
        "consumer": "planning",
        "message_position": "context.spec_bindings.exercise.extraction_profile",
    }]


def test_task_contract_fills_frozen_identity_and_does_not_promote_assumptions_to_conflicts():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding()
    context = {
        "raw_input": "生成两道练习并要求解释，但暂不决定配图",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    intent = base_intent(
        frozen_binding["binding_id"],
        resolutions=[{
            "field_path": "fields.practice_groups",
            "basis": "explicit_user",
            "quote": "生成两道练习",
            "confidence": "high",
        }, {
            "field_path": "fields.practice_groups[].question_blueprint",
            "basis": "unknown",
            "confidence": "unknown",
        }],
        needs=[{
            "need_id": "need-blueprint",
            "binding_id": frozen_binding["binding_id"],
            "field_path": "fields.practice_groups[].question_blueprint",
            "need_kind": "assessment_rule",
            "question": "该能力的常见先验题型与认知负荷是什么？",
            "scope": "k12 math",
            "required_evidence_level": "full_text",
            "public_query_hint": "中学数学 移项 题型 认知负荷",
            "priority": "useful",
        }],
        assumptions=["暂不决定是否配图"],
        unresolved=["用户尚未提供目标年级"],
        conflicts=["暂不决定是否配图", "用户同时要求只生成 2 题和 3 题"],
        task_common={
            "user_goal": "生成练习",
            "assumptions": ["暂不决定是否配图"],
            "unresolved": ["用户尚未提供目标年级"],
        },
    )
    result = bind_task_intent_contract(intent, context)
    contract = result["artifact_contracts"][0]
    assert contract["spec_snapshot_hash"] == frozen_binding["extraction_profile"]["spec_snapshot_hash"]
    assert contract["profile_hash"] == frozen_binding["extraction_profile"]["profile_hash"]
    assert result["knowledge_need_map"][0]["sufficiency_rule"] == "best_available"
    assert "暂不决定是否配图" in result["assumptions"]
    assert result["conflicts"] == ["用户同时要求只生成 2 题和 3 题"]
    assert result["task_common"]["assumptions"] == result["assumptions"]
    assert result["task_common"]["unresolved"] == result["unresolved"]


def test_non_exact_explicit_quote_is_downgraded_not_rejected():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="knowledge_tutorial")
    context = {
        "raw_input": "讲解一次函数",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "knowledge_tutorial",
        "artifact_role": "tutorial",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    intent = {
        "domain_key": "math_logic",
        "branch": "",
        "scene": "knowledge_tutorial",
        "artifact_role": "tutorial",
        "generation_scope": "focused",
        "outline": [],
        "artifact_contracts": [{
            "binding_id": frozen_binding["binding_id"],
            "fields": {
                "knowledge_units": [{"title": "一次函数"}],
                "difficulty_target": {},
                "acceptance_criteria": ["可理解"],
            },
            "field_resolution": [{
                "field_path": "fields.knowledge_units",
                "basis": "explicit_user",
                "quote": "解释一次函数",
                "confidence": "high",
            }],
        }],
    }
    result = bind_task_intent_contract(intent, context)
    resolution = result["artifact_contracts"][0]["field_resolution"][0]
    assert resolution["basis"] == "derived"
    assert resolution["quote"] == ""
    assert "explicit_user_quote_not_verified" in resolution["limitations"]


def test_knowledge_need_outside_researchable_fields_is_rejected():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="knowledge_tutorial")
    context = {
        "raw_input": "讲解一次函数",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "knowledge_tutorial",
        "artifact_role": "tutorial",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    intent = {
        "domain_key": "math_logic",
        "branch": "",
        "scene": "knowledge_tutorial",
        "artifact_role": "tutorial",
        "generation_scope": "focused",
        "outline": [],
        "artifact_contracts": [{
            "binding_id": frozen_binding["binding_id"],
            "fields": {
                "knowledge_units": [{"title": "一次函数"}],
                "difficulty_target": {},
                "acceptance_criteria": ["可理解"],
            },
            "field_resolution": [{
                "field_path": "fields.acceptance_criteria",
                "basis": "unknown",
                "confidence": "unknown",
            }],
        }],
        "knowledge_need_map": [{
            "need_id": "need-non-researchable",
            "binding_id": frozen_binding["binding_id"],
            "field_path": "fields.acceptance_criteria",
            "need_kind": "assessment_rule",
            "question": "外部应如何决定验收标准？",
            "scope": "general",
        }],
    }
    with pytest.raises(DomainError) as caught:
        bind_task_intent_contract(intent, context)
    assert caught.value.code == "TASK_INTENT_KNOWLEDGE_NEED_FIELD_NOT_RESEARCHABLE"


def test_multi_artifact_contracts_stay_separate():
    from app.v2.planning import bind_task_intent_contract

    exercise = binding(scene="exercise", spec_id="spec-ex", snapshot_hash="c" * 64)
    reading = binding(scene="reading_guide", spec_id="spec-read", snapshot_hash="d" * 64)
    context = {
        "raw_input": "根据材料生成练习，并附一份阅读导读",
        "domain_key": "language_communication",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": ["m1"],
        "spec_bindings": [exercise, reading],
    }
    intent = base_intent(
        exercise["binding_id"],
        extra_contracts=[{
            "binding_id": reading["binding_id"],
            "fields": reading_fields(),
            "field_resolution": [],
        }],
    )
    intent["domain_key"] = "language_communication"
    result = bind_task_intent_contract(intent, context)
    by_role = {row["artifact_role"]: row for row in result["artifact_contracts"]}
    assert set(by_role) == {"exercise", "tutorial"}
    assert "practice_groups" in by_role["exercise"]["fields"]
    assert "practice_groups" not in by_role["tutorial"]["fields"]
    assert "chapter_sections" in by_role["tutorial"]["fields"]


def test_cross_profile_fields_and_sixth_answer_profile_are_rejected():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": "生成练习",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    intent = base_intent(frozen_binding["binding_id"])
    intent["artifact_contracts"][0]["fields"]["knowledge_units"] = [{"title": "污染字段"}]
    with pytest.raises(DomainError) as caught:
        bind_task_intent_contract(intent, context)
    assert caught.value.code == "TASK_INTENT_FIELD_NOT_IN_PROFILE"

    with pytest.raises(DomainError) as answer_profile:
        profile("answer")
    assert answer_profile.value.code == "SPEC_PROFILE_UNSUPPORTED"


def test_task_intent_rejects_frozen_run_fields_owned_by_server():
    from app.v2.planning import TaskIntentArtifact

    base = base_intent("spec-x")
    for key, value in (
        ("research_policy", {"enabled": True}),
        ("material_ids", ["m1"]),
        ("spec_snapshot_hash", "e" * 64),
    ):
        payload = dict(base)
        payload[key] = value
        with pytest.raises(ValidationError):
            TaskIntentArtifact.model_validate(payload)


def test_question_blueprint_is_required_for_exercise_contract():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": "生成两道练习",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    fields = exercise_fields()
    fields["practice_groups"][0]["question_blueprint"] = []
    intent = base_intent(frozen_binding["binding_id"], fields=fields)
    with pytest.raises(DomainError) as caught:
        bind_task_intent_contract(intent, context)
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_REQUIRED"

    assert researchable_field_for_path(
        frozen_binding["extraction_profile"],
        "fields.practice_groups[0].question_blueprint",
    )["sufficiency_rule"] == "best_available"
