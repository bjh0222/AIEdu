"""Five extraction profiles and the compatible A task-intent contract."""
from __future__ import annotations

import json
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


def test_nested_contract_metadata_is_promoted_before_profile_validation():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": "generate a practice set",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    fields = exercise_fields()
    fields["assumptions"] = ["A audit note"]
    fields["unresolved"] = ["A limitation"]
    fields["field_resolution"] = [{
        "field_path": "fields.practice_groups[].question_blueprint",
        "basis": "derived",
        "confidence": "high",
    }]
    intent = base_intent(frozen_binding["binding_id"], fields=fields)
    result = bind_task_intent_contract(intent, context)
    contract = result["artifact_contracts"][0]
    assert "assumptions" not in contract["fields"]
    assert "unresolved" not in contract["fields"]
    assert "field_resolution" not in contract["fields"]
    assert contract["assumptions"] == ["A audit note"]
    assert contract["unresolved"] == ["A limitation"]
    assert contract["field_resolution"][0]["field_path"] == "fields.practice_groups[].question_blueprint"


def test_question_blueprint_topic_id_must_come_from_frozen_topic_vocabulary():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": "Use B3-EX-01. Cover ES-01..ES-07. Every item requires LA-QUESTION-META.",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    fields = exercise_fields()
    fields["practice_groups"][0]["question_blueprint"] = [{
        "group": "B3-EX-01",
        "topic_id": "ES-08",
        "target": "proof construction",
        "question_form": "constructed_response",
        "quantity": 1,
        "answer_requirement": "complete proof",
        "difficulty_basis": {"basis": "prior"},
    }]
    with pytest.raises(DomainError) as caught:
        bind_task_intent_contract(base_intent(frozen_binding["binding_id"], fields=fields), context)
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_TOPIC_INVALID"

    fields["practice_groups"][0]["question_blueprint"][0]["topic_id"] = "ES-01"
    result = bind_task_intent_contract(base_intent(frozen_binding["binding_id"], fields=fields), context)
    assert result["artifact_contracts"][0]["fields"]["practice_groups"][0]["question_blueprint"][0]["topic_id"] == "ES-01"


def test_question_blueprint_topic_ids_are_filled_from_frozen_topic_sequences():
    from app.v2.planning import bind_task_intent_contract

    ls_topics = [f"LS-{index:02d}" for index in range(1, 8)] + ["LS-02", "LS-04", "LS-06"]
    es_topics = [f"ES-{index:02d}" for index in range(1, 8)] + ["ES-02", "ES-04", "ES-06"]
    raw = (
        "Use LA-B01-LS-01..10 and LA-B01-ES-01..10. Every item requires LA-QUESTION-META. "
        "LS topic序列：" + ",".join(ls_topics) + "；"
        "ES topic序列：" + ",".join(es_topics)
    )
    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": raw,
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    fields = exercise_fields()
    fields["practice_groups"] = [
        {"question_blueprint": [{
            "group": f"LA-B01-LS-{index:02d}",
            "target": "proof construction",
            "question_form": "constructed_response",
            "quantity": 1,
            "answer_requirement": "complete proof",
            "difficulty_basis": {"basis": "prior"},
        } for index in range(1, 11)]},
        {"question_blueprint": [{
            "group": f"LA-B01-ES-{index:02d}",
            "target": "proof construction",
            "question_form": "constructed_response",
            "quantity": 1,
            "answer_requirement": "complete proof",
            "difficulty_basis": {"basis": "prior"},
        } for index in range(1, 11)]},
    ]
    result = bind_task_intent_contract(base_intent(frozen_binding["binding_id"], fields=fields), context)
    contract_rows = result["artifact_contracts"][0]["fields"]["practice_groups"]
    assert [row["topic_id"] for row in contract_rows[0]["question_blueprint"]] == ls_topics
    assert [row["topic_id"] for row in contract_rows[1]["question_blueprint"]] == es_topics
    assert any("BLUEPRINT_TOPIC_SEQUENCE_NORMALIZED" in item for item in result["assumptions"])


def test_g042_variant_prose_fills_blueprint_topic_ids_without_explicit_sequence():
    from app.v2.planning import _normalize_question_blueprint_topic_sequences

    raw = (
        "A组必须覆盖 LS-01、LS-02、LS-03、LS-04、LS-05、LS-06、LS-07，并对 LS-02、LS-04、LS-06 各追加1道变式；"
        "B组必须覆盖 ES-01、ES-02、ES-03、ES-04、ES-05、ES-06、ES-07，并对 ES-01、ES-03、ES-06 各追加1道变式。"
    )
    fields = {"practice_groups": [
        {"question_blueprint": [{"group": f"LA-B01-LS-{index:02d}", "difficulty_basis": {}} for index in range(1, 11)]},
        {"question_blueprint": [{"group": f"LA-B01-ES-{index:02d}", "difficulty_basis": {}} for index in range(1, 11)]},
    ]}
    normalizations = _normalize_question_blueprint_topic_sequences(fields, raw)
    assert len(normalizations) == 20
    assert [row["topic_id"] for row in fields["practice_groups"][0]["question_blueprint"]] == [
        "LS-01", "LS-02", "LS-03", "LS-04", "LS-05", "LS-06", "LS-07", "LS-02", "LS-04", "LS-06",
    ]
    assert [row["topic_id"] for row in fields["practice_groups"][1]["question_blueprint"]] == [
        "ES-01", "ES-02", "ES-03", "ES-04", "ES-05", "ES-06", "ES-07", "ES-01", "ES-03", "ES-06",
    ]


def test_question_blueprint_group_id_is_accepted_as_identifier_alias():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": "Use B3-EX-01 as the hard blueprint id.",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    fields = exercise_fields()
    fields["practice_groups"][0]["question_blueprint"] = [{
        "group_id": "B3-EX-01",
        "target": "proof construction",
        "question_form": "constructed_response",
        "quantity": 1,
        "answer_requirement": "complete proof",
        "difficulty_basis": {"basis": "prior"},
    }]
    result = bind_task_intent_contract(
        base_intent(frozen_binding["binding_id"], fields=fields), context
    )
    assert result["artifact_contracts"][0]["fields"]["practice_groups"][0]["question_blueprint"][0]["group_id"] == "B3-EX-01"


def test_exam_blueprint_allows_shared_group_ids_with_explicit_item_coverage():
    from app.v2.planning import _validate_question_blueprints

    rows = [
        {"group_id": "judgement", "item_number": number}
        for number in (1, 2, 3)
    ]
    _validate_question_blueprints(
        "exam_paper.extract.v1",
        {"paper_definitions": [{"question_blueprint": rows}]},
        raw_request="paper has 3 题",
    )
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows[:2]}]},
            raw_request="paper has 3 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_COVERAGE_INVALID"


def test_exam_item_no_alias_accepts_complete_1_to_41_coverage():
    from app.v2.planning import _validate_question_blueprints

    rows = [{"item_no": number} for number in range(1, 42)]
    _validate_question_blueprints(
        "exam_paper.extract.v1",
        {"paper_definitions": [{"question_blueprint": rows}]},
        raw_request="paper has 41 题",
    )


@pytest.mark.parametrize(
    "numbers",
    [
        list(range(1, 41)),
        list(range(1, 41)) + [40],
        list(range(2, 42)) + [1],
    ],
    ids=["missing-item", "duplicate-item", "out-of-order"],
)
def test_exam_item_no_alias_keeps_coverage_fail_closed(numbers):
    from app.v2.planning import _validate_question_blueprints

    rows = [{"item_no": number} for number in numbers]
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows}]},
            raw_request="paper has 41 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_COVERAGE_INVALID"


@pytest.mark.parametrize("invalid_value", ["1", 0], ids=["string", "zero"])
def test_exam_item_no_alias_requires_positive_integer(invalid_value):
    from app.v2.planning import _validate_question_blueprints

    rows = [{"item_no": 1}, {"item_no": invalid_value}]
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows}]},
            raw_request="paper has 2 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_ID_REQUIRED"


def test_exam_item_number_and_item_no_conflict_fails_closed():
    from app.v2.planning import _validate_question_blueprints

    rows = [{"item_no": "invalid"}, {"item_number": 1, "item_no": 2}]
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows}]},
            raw_request="paper has 2 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_ID_CONFLICT"
    assert caught.value.details["item_number"] == 1
    assert caught.value.details["item_no"] == 2


def test_exam_question_blueprint_rejects_other_item_number_aliases():
    from app.v2.planning import _validate_question_blueprints

    rows = [{"question_no": 1}, {"question_no": 2}]
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows}]},
            raw_request="paper has 2 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_UNKNOWN_FIELD"


def test_reading_guide_material_intent_accepts_chapter_count_basis():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(
        scene="reading_guide",
        spec_id="spec-reading",
        version=2,
        snapshot_hash="d" * 64,
    )
    context = {
        "raw_input": "根据上传材料生成逐卷导读，并说明章节数如何确定。",
        "domain_key": "humanities",
        "branch": "",
        "scene": "reading_guide",
        "artifact_role": "tutorial",
        "generation_scope": "focused",
        "material_ids": ["material-1"],
        "spec_bindings": [frozen_binding],
    }
    fields = reading_fields()
    fields["chapter_count"] = 2
    fields["chapter_count_basis"] = "按上传材料中的两个篇目标题计数。"
    intent = base_intent(frozen_binding["binding_id"], fields=fields)
    intent.update({
        "domain_key": "humanities",
        "scene": "reading_guide",
        "artifact_role": "tutorial",
        "requested_artifacts": ["tutorial"],
    })

    result = bind_task_intent_contract(intent, context)
    contract = result["artifact_contracts"][0]
    assert contract["profile_id"] == "reading_guide.extract.v1"
    assert contract["fields"]["chapter_count"] == 2
    assert contract["fields"]["chapter_count_basis"] == "按上传材料中的两个篇目标题计数。"
    assert "chapter_count_basis" in frozen_binding["extraction_profile"]["contract_schema"]["properties"]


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


def test_knowledge_need_kind_is_canonicalized_from_frozen_profile():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding()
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
    intent = base_intent(
        frozen_binding["binding_id"],
        resolutions=[{
            "field_path": "fields.practice_groups[].question_blueprint",
            "basis": "unknown",
            "confidence": "unknown",
        }],
        needs=[{
            "need_id": "need-blueprint",
            "binding_id": frozen_binding["binding_id"],
            "field_path": "fields.practice_groups[].question_blueprint",
            "need_kind": "curriculum_scope",
            "question": "蓝图应如何映射章节？",
            "scope": "第四、七、八章",
            "required_evidence_level": "full_text",
            "public_query_hint": "",
            "priority": "critical",
        }],
    )
    result = bind_task_intent_contract(intent, context)
    assert result["knowledge_need_map"][0]["need_kind"] == "assessment_rule"
    assert any("normalization replaced knowledge need kind" in row for row in result["assumptions"])


def test_duplicate_knowledge_needs_for_same_field_are_merged():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding()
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
    needs = [
        {
            "need_id": "need-difficulty-a",
            "binding_id": frozen_binding["binding_id"],
            "field_path": "fields.practice_groups[].difficulty_basis",
            "need_kind": "assessment_rule",
            "question": "A 组难度依据是什么？",
            "scope": "A 组第 7 章",
            "required_evidence_level": "full_text",
            "public_query_hint": "",
            "priority": "useful",
        },
        {
            "need_id": "need-difficulty-b",
            "binding_id": frozen_binding["binding_id"],
            "field_path": "fields.practice_groups[].difficulty_basis",
            "need_kind": "assessment_rule",
            "question": "B 组难度依据是什么？",
            "scope": "B 组第 8 章",
            "required_evidence_level": "full_text",
            "public_query_hint": "",
            "priority": "critical",
        },
    ]
    intent = base_intent(
        frozen_binding["binding_id"],
        resolutions=[{
            "field_path": "fields.practice_groups[].difficulty_basis",
            "basis": "unknown",
            "confidence": "unknown",
        }],
        needs=needs,
    )
    result = bind_task_intent_contract(intent, context)
    assert len(result["knowledge_need_map"]) == 1
    merged = result["knowledge_need_map"][0]
    assert "A 组难度依据" in merged["question"]
    assert "B 组难度依据" in merged["question"]
    assert merged["priority"] == "critical"
    assert any("merged duplicate knowledge needs" in row for row in result["assumptions"])


def test_unbound_material_resolution_is_downgraded_not_rejected():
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
    intent = base_intent(
        frozen_binding["binding_id"],
        resolutions=[{
            "field_path": "fields.practice_groups[].question_blueprint",
            "basis": "material",
            "source_ref": "m-not-supplied",
            "quote": "not from a supplied material",
            "confidence": "high",
        }],
    )
    result = bind_task_intent_contract(intent, context)
    resolution = result["artifact_contracts"][0]["field_resolution"][0]
    assert resolution["basis"] == "unknown"
    assert resolution["source_ref"] == ""
    assert resolution["confidence"] == "unknown"
    assert "material_basis_not_bound_to_supplied_material" in resolution["limitations"]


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


def test_redundant_knowledge_need_for_resolved_field_is_skipped_and_audited():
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
    intent = base_intent(
        frozen_binding["binding_id"],
        resolutions=[{
            "field_path": "fields.practice_groups[].question_blueprint",
            "basis": "derived",
            "confidence": "high",
            "rationale": "The request contains enough item-form information.",
        }],
        needs=[{
            "need_id": "need-redundant",
            "binding_id": frozen_binding["binding_id"],
            "field_path": "fields.practice_groups[].question_blueprint",
            "need_kind": "assessment_rule",
            "question": "是否还需要外部题型证据？",
            "scope": "math",
            "public_query_hint": "数学 练习 题型",
            "priority": "background",
        }],
    )
    result = bind_task_intent_contract(intent, context)
    assert result["knowledge_need_map"] == []
    assert any("knowledge need skipped" in item for item in result["unresolved"])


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


def test_exercise_blueprint_range_requires_exact_one_to_one_coverage():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": "生成三道练习，冻结蓝图编号 B3-EX-01 至 B3-EX-03。",
        "hard_constraints": ["must cover B3-EX-01 至 B3-EX-03 exactly once"],
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    fields = exercise_fields()
    fields["practice_groups"] = [{
        "question_blueprint": ["B3-EX-01", "B3-EX-02"],
    }]
    intent = base_intent(frozen_binding["binding_id"], fields=fields)
    with pytest.raises(DomainError) as caught:
        bind_task_intent_contract(intent, context)
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_COVERAGE_INVALID"
    assert caught.value.details["missing"] == ["B3-EX-03"]

    fields["practice_groups"] = [{
        "question_blueprint": ["B3-EX-01", "B3-EX-02", "B3-EX-03"],
    }]
    bound = bind_task_intent_contract(
        base_intent(frozen_binding["binding_id"], fields=fields), context,
    )
    emitted = bound["artifact_contracts"][0]["fields"]["practice_groups"][0]["question_blueprint"]
    assert emitted == ["B3-EX-01", "B3-EX-02", "B3-EX-03"]


def test_exercise_blueprint_series_placeholder_is_bound_from_frozen_request():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": "冻结蓝图 LA-B01-LS-01 至 LA-B01-LS-10，以及 LA-B01-ES-01 至 LA-B01-ES-10。",
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    fields = exercise_fields()
    fields["practice_groups"] = [
        {"question_blueprint": [{
            "required_blueprint_series": "LA-B01-LS-01..10",
            "status": "unresolved_required_slot",
        }]},
        {"question_blueprint": [{
            "required_blueprint_series": "LA-B01-ES-01..10",
            "status": "unresolved_required_slot",
        }]},
    ]
    bound = bind_task_intent_contract(
        base_intent(frozen_binding["binding_id"], fields=fields), context,
    )
    groups = bound["artifact_contracts"][0]["fields"]["practice_groups"]
    assert [row["blueprint_id"] for row in groups[0]["question_blueprint"]] == [
        f"LA-B01-LS-{number:02d}" for number in range(1, 11)
    ]
    assert [row["blueprint_id"] for row in groups[1]["question_blueprint"]] == [
        f"LA-B01-ES-{number:02d}" for number in range(1, 11)
    ]
    assert any(
        "EXERCISE_BLUEPRINT_SERIES_NORMALIZED" in item
        for item in bound["assumptions"]
    )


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


def test_exam_contract_schema_declares_question_blueprint_row_contract():
    value = profile("exam_paper")
    paper = value["contract_schema"]["properties"]["paper_definitions"]
    question_blueprint = paper["items"]["properties"]["question_blueprint"]
    row = question_blueprint["items"]
    assert question_blueprint["type"] == "array"
    assert question_blueprint["minItems"] == 1
    assert row["type"] == "object"
    assert row["additionalProperties"] is False
    assert row["required"] == ["item_number"]
    assert row["properties"]["item_number"] == {"type": "integer", "minimum": 1}
    assert row["properties"]["number"] == {"type": "integer", "minimum": 1}
    assert row["properties"]["item_no"] == {"type": "integer", "minimum": 1}


@pytest.mark.parametrize("alias", ["item_number", "item_no", "number"])
def test_exam_41_row_fixture_accepts_each_compatible_number_alias(alias):
    from app.v2.planning import _validate_question_blueprints

    rows = [{alias: number} for number in range(1, 42)]
    _validate_question_blueprints(
        "exam_paper.extract.v1",
        {"paper_definitions": [{"question_blueprint": rows}]},
        raw_request="paper has 41 题",
    )


@pytest.mark.parametrize(
    "numbers",
    [
        list(range(1, 41)),
        list(range(1, 41)) + [40],
        list(range(2, 42)) + [1],
    ],
    ids=["number-missing", "number-duplicate", "number-out-of-order"],
)
def test_exam_number_alias_coverage_fail_closed(numbers):
    from app.v2.planning import _validate_question_blueprints

    rows = [{"number": number} for number in numbers]
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows}]},
            raw_request="paper has 41 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_COVERAGE_INVALID"


def test_exam_all_number_aliases_must_agree_when_combined():
    from app.v2.planning import _validate_question_blueprints

    rows = [{"item_number": 1, "item_no": 1, "number": 1},
            {"item_number": 2, "item_no": 2, "number": 2}]
    _validate_question_blueprints(
        "exam_paper.extract.v1",
        {"paper_definitions": [{"question_blueprint": rows}]},
        raw_request="paper has 2 题",
    )
    rows[1]["number"] = 3
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows}]},
            raw_request="paper has 2 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_ID_CONFLICT"
    assert caught.value.details["number"] == 3


def test_exam_question_blueprint_unknown_row_field_fails_closed():
    from app.v2.planning import _validate_question_blueprints

    rows = [{"number": 1, "question_number": 1}, {"number": 2, "question_number": 2}]
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows}]},
            raw_request="paper has 2 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_UNKNOWN_FIELD"
    assert caught.value.details["fields"] == ["question_number"]


@pytest.mark.parametrize("alias", ["item_number", "item_no", "number"])
@pytest.mark.parametrize("invalid_value", ["1", 0], ids=["string", "zero"])
def test_exam_each_number_alias_requires_positive_integer(alias, invalid_value):
    from app.v2.planning import _validate_question_blueprints

    rows = [{alias: 1}, {alias: invalid_value}]
    with pytest.raises(DomainError) as caught:
        _validate_question_blueprints(
            "exam_paper.extract.v1",
            {"paper_definitions": [{"question_blueprint": rows}]},
            raw_request="paper has 2 题",
        )
    assert caught.value.code == "TASK_INTENT_QUESTION_BLUEPRINT_ID_REQUIRED"

def test_v8_repair_d1_high_difficulty_conflict_is_normalized_from_frozen_source():
    from app.v2.planning import bind_task_intent_contract

    frozen_binding = binding(scene="exercise")
    constraints = [
        "只修复源 Run 745aa415-31e1-46d2-80a9-55ea81708c62 的源 Artifact SHA-256 "
        "989126e166d38790b58101fa6fa2b6a84801339bd9bb118faae7abbb8125b273。",
        "只允许替换缺失的 LA-QUESTION-META；不得增加/删除题目；不得改动数学内容。",
    ]
    context = {
        "raw_input": "V8 Control 修复任务：保留 D1 基础常考声明，同时满足高难综合大题质量描述。",
        "hard_constraints": constraints,
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
        "source_run_id": "745aa415-31e1-46d2-80a9-55ea81708c62",
        "source_artifact_sha256": "989126e166d38790b58101fa6fa2b6a84801339bd9bb118faae7abbb8125b273",
    }
    intent = base_intent(
        frozen_binding["binding_id"],
        conflicts=["D1 基础常考与高难综合大题同时出现，无法判定应采用哪一项。"],
        task_common={
            "user_goal": "只修复源 Artifact 的结构缺陷",
            "hard_constraints": constraints,
        },
    )
    result = bind_task_intent_contract(intent, context)
    assert result["conflicts"] == []
    assert any(
        "D1_HIGH_DIFFICULTY_REPAIR_LABEL_NORMALIZED" in item
        and "frozen source artifact" in item
        for item in result["assumptions"]
    )


def test_v8_repair_full_output_es_metadata_scope_is_merged_deterministically():
    from app.v2.planning import bind_task_intent_contract
    from app.v2.resolver import normalize_intent_conflicts

    frozen_binding = binding(scene="exercise")
    constraints = [
        "请完成完整 20 题输出契约：A 组 10 道线性空间，B 组 10 道欧氏空间，"
        "固定蓝图 LA-B01-LS-01..10 与 LA-B01-ES-01..10。",
        "修复源 Run 745aa415-31e1-46d2-80a9-55ea81708c62 的源 Artifact "
        "SHA-256 989126e166d38790b58101fa6fa2b6a84801339bd9bb118faae7abbb8125b273。",
        "只修复10道欧氏空间题缺失的 LA-QUESTION-META 和绑定字段；不得重写已有题目、答案或题号。",
    ]
    scope_conflict = {
        "code": "INTENT_CONFLICT",
        "description": (
            "输入同时包含完整20题命制口径与仅修复10道欧氏空间元数据/绑定字段的"
            "修复口径，操作范围未完全合并。"
        ),
    }
    kept, normalizations = normalize_intent_conflicts(
        [scope_conflict],
        raw_request="完整20题输出与欧氏空间 metadata 修复",
        hard_constraints=constraints,
        source_binding={"source_run_id": "745aa415-31e1-46d2-80a9-55ea81708c62"},
    )
    assert kept == []
    normalization = next(
        item for item in normalizations
        if item["code"] == "REPAIR_FULL_OUTPUT_WITH_ES_METADATA_ONLY_SCOPE_MERGED"
    )
    assert normalization["output_contract"]["question_count"] == 20
    assert normalization["output_contract"]["distribution"] == {
        "linear_space": 10, "euclidean_space": 10,
    }
    assert normalization["mutation_scope"]["blueprint_ids"] == [
        f"LA-B01-ES-{index:02d}" for index in range(1, 11)
    ]
    assert "rewrite_existing_stems" in normalization["mutation_scope"]["forbidden_changes"]

    context = {
        "raw_input": constraints[0] + constraints[1] + constraints[2],
        "hard_constraints": constraints,
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
        "source_run_id": "745aa415-31e1-46d2-80a9-55ea81708c62",
    }
    intent = base_intent(
        frozen_binding["binding_id"],
        conflicts=[
            "输入同时要求 D1基础常考 与 高难综合大题，难度口径互相制约且未明确裁定。",
            scope_conflict["description"],
        ],
        task_common={
            "user_goal": "完成完整20题输出并仅修复欧氏空间 metadata/binding",
            "hard_constraints": constraints,
        },
    )
    contract = bind_task_intent_contract(intent, context)
    assert contract["conflicts"] == []
    assert any(
        "D1_HIGH_DIFFICULTY_REPAIR_LABEL_NORMALIZED" in item
        for item in contract["assumptions"]
    )
    assert any(
        "REPAIR_FULL_OUTPUT_WITH_ES_METADATA_ONLY_SCOPE_MERGED" in item
        for item in contract["assumptions"]
    )


def test_full_output_metadata_scope_conflict_without_repair_binding_stays_structured():
    from app.v2.resolver import normalize_intent_conflicts

    conflict = {
        "code": "INTENT_CONFLICT",
        "description": (
            "输入同时包含完整20题命制口径与仅修复10道欧氏空间元数据/绑定字段的"
            "修复口径，操作范围未完全合并。"
        ),
    }
    kept, normalizations = normalize_intent_conflicts(
        [conflict],
        raw_request="生成一份完整 20 题练习。",
        hard_constraints=[],
    )
    assert kept == [conflict]
    assert normalizations == []


def test_repair_normalization_evidence_is_derived_even_when_a_reports_no_conflict():
    from app.v2.planning import bind_task_intent_contract
    from app.v2.resolver import derive_intent_normalizations

    frozen_binding = binding(scene="exercise")
    constraints = [
        "请完成完整 20 题输出契约：A 组 10 道线性空间，B 组 10 道欧氏空间，"
        "固定蓝图 LA-B01-LS-01..10 与 LA-B01-ES-01..10。",
        "修复源 Run 745aa415-31e1-46d2-80a9-55ea81708c62 的源 Artifact "
        "SHA-256 989126e166d38790b58101fa6fa2b6a84801339bd9bb118faae7abbb8125b273。",
        "D1 基础常考与高难综合大题并存；只修复10道欧氏空间题缺失的 LA-QUESTION-META 和绑定字段。",
    ]
    source = {
        "source_run_id": "745aa415-31e1-46d2-80a9-55ea81708c62",
        "source_artifact_sha256": "989126e166d38790b58101fa6fa2b6a84801339bd9bb118faae7abbb8125b273",
    }
    structured_common = {
        "in_scope": [
            "exercise artifact repair",
            "complete missing LA-QUESTION-META for 10 Euclidean-space items",
            "complete necessary binding fields",
            "preserve existing item structure and mathematical content",
        ],
        "out_of_scope": ["creating new questions", "deleting questions", "changing mathematical content"],
        "desired_outcomes": ["10 linear-space plus 10 Euclidean-space top-level items", "20/20 LA-QUESTION-META present"],
        "hard_constraints": constraints,
    }
    derived = derive_intent_normalizations(
        raw_request=constraints[2], hard_constraints=constraints,
        task_common=structured_common, source_binding=source,
    )
    assert {item["code"] for item in derived} == {
        "D1_HIGH_DIFFICULTY_REPAIR_LABEL_NORMALIZED",
        "REPAIR_FULL_OUTPUT_WITH_ES_METADATA_ONLY_SCOPE_MERGED",
    }
    context = {
        "raw_input": "".join(constraints), "hard_constraints": constraints,
        "domain_key": "math_logic", "branch": "", "scene": "exercise", "artifact_role": "exercise",
        "generation_scope": "focused", "material_ids": [], "spec_bindings": [frozen_binding], **source,
    }
    contract = bind_task_intent_contract(
        base_intent(frozen_binding["binding_id"], conflicts=[], task_common={
            **structured_common,
            "user_goal": "完整20题输出并补齐欧氏空间 metadata/binding",
        }),
        context,
    )
    assert contract["conflicts"] == []
    assert any("D1_HIGH_DIFFICULTY_REPAIR_LABEL_NORMALIZED" in row for row in contract["assumptions"])
    assert any("REPAIR_FULL_OUTPUT_WITH_ES_METADATA_ONLY_SCOPE_MERGED" in row for row in contract["assumptions"])


def test_scope_normalization_uses_structured_repair_fields_without_repair_phrase():
    from app.v2.resolver import derive_intent_normalizations

    hard = [
        "源 Run 745aa415-31e1-46d2-80a9-55ea81708c62；源 Artifact SHA-256 "
        "989126e166d38790b58101fa6fa2b6a84801339bd9bb118faae7abbb8125b273。",
        "恰好 20 道顶层题；A 组 10 道线性空间，B 组 10 道欧氏空间。",
        "10 道欧氏空间题只补缺失的 LA-QUESTION-META 和必要绑定字段；不得增加/删除题目，不得改动数学内容。",
    ]
    task_common = {
        "in_scope": [
            "exercise artifact repair",
            "complete missing LA-QUESTION-META for 10 Euclidean-space items",
            "complete necessary binding fields",
            "preserve existing item structure and mathematical content",
        ],
        "out_of_scope": ["creating new questions", "deleting questions", "changing mathematical content"],
        "desired_outcomes": [
            "10 linear-space plus 10 Euclidean-space top-level items",
            "20/20 LA-QUESTION-META present",
        ],
        "hard_constraints": hard,
    }
    normalized = derive_intent_normalizations(
        raw_request="基于冻结源工件完成第 4/7/8 章练习交付。",
        hard_constraints=hard,
        task_common=task_common,
        source_binding={"source_run_id": "745aa415-31e1-46d2-80a9-55ea81708c62"},
    )
    assert "REPAIR_FULL_OUTPUT_WITH_ES_METADATA_ONLY_SCOPE_MERGED" in {
        item["code"] for item in normalized
    }
    assert "只修复" not in json.dumps(task_common, ensure_ascii=False)
    assert "仅修复" not in json.dumps(task_common, ensure_ascii=False)
    assert "修复口径" not in json.dumps(task_common, ensure_ascii=False)


def test_scope_normalization_does_not_fire_for_ordinary_generation():
    from app.v2.resolver import derive_intent_normalizations

    normalized = derive_intent_normalizations(
        raw_request="生成一份完整 20 题的新练习，覆盖线性空间和欧氏空间。",
        hard_constraints=["A 组 10 道，B 组 10 道。"],
        task_common={
            "in_scope": ["generate a new exercise"],
            "desired_outcomes": ["10 linear-space plus 10 Euclidean-space top-level items"],
            "hard_constraints": ["A 组 10 道，B 组 10 道。"],
        },
    )
    assert "REPAIR_FULL_OUTPUT_WITH_ES_METADATA_ONLY_SCOPE_MERGED" not in {
        item["code"] for item in normalized
    }


def test_ordinary_d1_conflict_without_repair_source_is_not_misclassified():
    from app.v2.resolver import normalize_intent_conflicts

    conflict = {"code": "INTENT_CONFLICT", "description": "D1 基础常考与高难综合大题冲突"}
    kept, normalizations = normalize_intent_conflicts(
        [conflict],
        raw_request="生成一份普通 D1 基础常考练习，覆盖常规课堂题。",
        hard_constraints=[],
    )
    assert kept == [conflict]
    assert normalizations == []


def test_unresolved_intent_conflict_returns_structured_system_error():
    from app.v2.resolver import ensure_no_intent_conflicts

    conflict = {"code": "INTENT_CONFLICT", "description": "D1 基础常考与高难综合大题冲突"}
    with pytest.raises(DomainError) as caught:
        ensure_no_intent_conflicts([conflict], stage="planning")
    error = caught.value
    assert error.code == "INTENT_CONFLICT_UNRESOLVED"
    assert error.status == 422
    assert error.details["stage"] == "planning"
    assert error.details["human_decision_required"] is False
    assert error.details["correction_scope"] == {
        "scope": "current_task",
        "automatic": True,
        "human_decision_required": False,
    }

def test_blueprint_coverage_ignores_topic_only_ranges():
    from app.v2.planning import _expected_blueprint_ids

    raw = (
        "必须覆盖LS-01..LS-07与ES-01..ES-07，并为每个固定蓝图ID各生成一道独立题："
        "LA-B01-LS-01..LA-B01-LS-10、LA-B01-ES-01..LA-B01-ES-10。"
    )
    expected = _expected_blueprint_ids(raw)

    assert expected == [
        *(f"LA-B01-LS-{index:02d}" for index in range(1, 11)),
        *(f"LA-B01-ES-{index:02d}" for index in range(1, 11)),
    ]
    assert "LS-01" not in expected
    assert "ES-01" not in expected


def test_r6_topic_sequences_satisfy_topic_binding_and_blueprint_coverage():
    from app.v2.planning import bind_task_intent_contract

    ls_topics = [f"LS-{index:02d}" for index in range(1, 8)] + ["LS-02", "LS-04", "LS-06"]
    es_topics = [f"ES-{index:02d}" for index in range(1, 8)] + ["ES-01", "ES-03", "ES-06"]
    raw = (
        "必须覆盖LS-01..LS-07与ES-01..ES-07，并为每个固定蓝图ID各生成一道独立题："
        "LA-B01-LS-01..LA-B01-LS-10、LA-B01-ES-01..LA-B01-ES-10。"
        "最终Markdown中每道题前必须紧跟唯一一个 LA-QUESTION-META JSON 注释。 "
        "LS topic序列：" + ",".join(ls_topics) + "；"
        "ES topic序列：" + ",".join(es_topics)
    )
    frozen_binding = binding(scene="exercise")
    context = {
        "raw_input": raw,
        "domain_key": "math_logic",
        "branch": "",
        "scene": "exercise",
        "artifact_role": "exercise",
        "generation_scope": "focused",
        "material_ids": [],
        "spec_bindings": [frozen_binding],
    }
    fields = exercise_fields()
    fields["practice_groups"] = [
        {"question_blueprint": [{
            "group": f"LA-B01-LS-{index:02d}",
            "target": "proof construction",
            "question_form": "constructed_response",
            "quantity": 1,
            "answer_requirement": "complete proof",
            "difficulty_basis": {"basis": "prior"},
        } for index in range(1, 11)]},
        {"question_blueprint": [{
            "group": f"LA-B01-ES-{index:02d}",
            "target": "proof construction",
            "question_form": "constructed_response",
            "quantity": 1,
            "answer_requirement": "complete proof",
            "difficulty_basis": {"basis": "prior"},
        } for index in range(1, 11)]},
    ]

    result = bind_task_intent_contract(base_intent(frozen_binding["binding_id"], fields=fields), context)
    rows = result["artifact_contracts"][0]["fields"]["practice_groups"]

    assert [row["topic_id"] for row in rows[0]["question_blueprint"]] == ls_topics
    assert [row["topic_id"] for row in rows[1]["question_blueprint"]] == es_topics

