"""A source wiring on synthetic isolated runs; never contacts a provider or web."""
from copy import deepcopy
from uuid import uuid4

import pytest


def queued(client, monkeypatch, *, mode="configured", policy=None, research=False,
           domain_key=None, raw_input="按原需求组织，不固定题量。"):
    from app.config import settings
    from app.v2.contracts import TaskInput, Confirmation, StartRun
    from app.v2.tasks import create_task, mutate_input, start_run
    from app.v2.runtime import claim_root
    monkeypatch.setattr(settings, "v2_allow_paid", True)
    task_input = {"title": "合成跨学科任务", "raw_input": raw_input,
        "research_request": {"enabled": research},
        "execution_policy": {"quality_loop": False, "task_adaptive_format": False,
            "structured_arrangement": True, **(policy or {})}}
    if domain_key is not None:
        task_input["domain_key"] = domain_key
    created = create_task(TaskInput(**task_input), str(uuid4()))
    mutate_input(created["task_id"], Confirmation(expected_revision=1,
        context_hash=created["context_hash"]), str(uuid4()), True)
    started = start_run(created["task_id"], StartRun(expected_revision=1,
        confirmed_context_hash=created["context_hash"], mode=mode), str(uuid4()))
    return started["run_id"], claim_root(started["run_id"], "A-source-fixture")["epoch"]


def state_of(rid):
    from app.db import SessionLocal
    from app.v2.runtime import job, load
    with SessionLocal() as db:
        return load(job(db, rid).state_json)


def quality_refs(state):
    from app.v2.check_criteria import rule_criterion
    rows = []
    for profile in state["context"].get("quality_profiles", []):
        for rule in profile.get("rules", []):
            rows.append({
                "profile_id": profile["profile_id"],
                "profile_version": profile["version"],
                "profile_hash": profile["profile_hash"],
                "rule_id": rule["rule_id"],
                "rule_version": rule["version"],
                "criterion_hash": rule.get(
                    "criterion_hash", rule_criterion(rule)["criterion_hash"]),
            })
    return rows


def proposal(state, *, material_sources=None):
    units = state["plan"]["units"] or [{"title": state["context"]["raw_input"].strip()[:40] or "合成学习单元",
                                        "artifact_role": "tutorial"}]
    arrangement = {"goals": ["保留原需求"],
        "learner_prerequisites": [], "scope": "focused", "quality_targets": ["有内容证据"],
        "quality_target_refs": quality_refs(state),
        "unresolved_conflicts": [], "generation_prompt": "Use contrasts before transfer, preserving user choices.",
        "units": [{"title": unit["title"], "artifact_role": unit.get("artifact_role") or "tutorial",
            "concepts": ["本学科概念"], "question_types": [], "difficulty_basis": {},
            "quantity": None, "material_mapping": [], "acceptance_criteria": ["对应原任务"],
            "generation_requirements": ["执行用户明确要求和自包含计划"]} for unit in units]}
    result = {"conflicts": [], "teaching_arrangement": arrangement}
    if material_sources:
        titles = [unit["title"] for unit in arrangement["units"]]
        arrangement["execution_contract"] = {
            "must_follow": ["执行从完整参考资料中解析出的自包含要求"],
            "must_not": ["不得声称B看过参考资料"],
            "completion_checks": ["题型、数量、难度与内容要求可由计划字段直接核对"],
        }
        result["material_analysis"] = {
            "method_version": "A-material-analysis.v1",
            "decisions": [{
                "source_id": source_id,
                "detected_role": "synthetic task reference",
                "applicability": "supporting",
                "assessment": "完整读取并转为自包含任务要求。",
                "utilized_value": ["保留完整输入文本"],
                "applied_to_units": titles,
                "limitations": [],
            } for source_id in material_sources],
            "cross_material_findings": [],
            "unresolved": [],
        }
    return result


def test_resolve_task_keeps_explicit_fields_and_consumes_only_unresolved_model_candidates():
    from app.v2.contracts import TaskInput
    from app.v2.resolver import resolve_task

    explicit = TaskInput(
        title="显式字段", raw_input="按显式选择生成。",
        domain_key="math_logic", generation_scope="focused",
    )
    resolved = resolve_task(
        explicit.model_dump(), explicit.model_fields_set,
        proposal={"domain_key": "cs_it", "generation_scope": "system"},
    )
    assert resolved["domain_key"] == "math_logic"
    assert resolved["generation_scope"] == "focused"
    assert resolved["task_intent"]["intent_resolution"]["domain_key"]["source"] == "explicit"
    assert resolved["task_intent"]["intent_resolution"]["domain_key"]["model_candidate"] == "cs_it"
    assert resolved["task_intent"]["intent_resolution"]["generation_scope"]["source"] == "explicit"
    assert resolved["task_intent"]["intent_resolution"]["generation_scope"]["model_candidate"] == "system"

    implicit = TaskInput(title="未显式字段", raw_input="围绕这个概念组织学习。")
    assert "domain_key" not in implicit.model_fields_set
    assert "generation_scope" not in implicit.model_fields_set
    resolved = resolve_task(
        implicit.model_dump(), implicit.model_fields_set,
        proposal={"domain_key": "math_logic", "generation_scope": "system"},
    )
    assert resolved["domain_key"] == "math_logic"
    assert resolved["generation_scope"] == "system"
    assert resolved["task_intent"]["intent_resolution"]["domain_key"]["source"] == "model_candidate"
    assert resolved["task_intent"]["intent_resolution"]["generation_scope"]["source"] == "model_candidate"
    assert "model_candidate" not in resolved["task_intent"]["intent_resolution"]["domain_key"]


def test_resolve_task_does_not_claim_missing_proposal_domain_as_general_candidate():
    from app.v2.contracts import TaskInput
    from app.v2.resolver import resolve_task

    implicit = TaskInput(title="未指定学科", raw_input="围绕这个概念组织学习。")
    resolved = resolve_task(
        implicit.model_dump(), implicit.model_fields_set,
        proposal={"generation_scope": "focused", "intent_resolution": {}},
    )

    row = resolved["task_intent"]["intent_resolution"]["domain_key"]
    assert resolved["domain_key"] == "general"
    assert row["source"] == "local_candidate"
    assert "model_candidate" not in row


def test_A_unresolved_domain_does_not_inject_default_assets_and_refreezes_once(client, monkeypatch):
    from app.v2 import inference, worker
    from app.db import SessionLocal
    from app.models import EvaluationFramework

    with SessionLocal() as db:
        db.add(EvaluationFramework(
            id="math-logic-framework-fixture",
            title="数学评价框架",
            domain_key="math_logic",
            version=1,
            source_text="fixture",
            source_hash="a" * 64,
            standards="[]",
            source_map="{}",
            status="active",
        ))
        db.commit()

    rid, epoch = queued(client, monkeypatch, domain_key=None)
    seen = []

    def invoke(*args, **kw):
        seen.append(deepcopy(kw))
        assert kw["stage"] == "understanding"
        data = kw["data"]
        assert "domain_key" not in data["explicit"]
        assert data["provisional"]["authoritative"] is False
        assert data["provisional"]["source"] == "request_default_or_local_candidate"
        assert data["provisional"]["fields"]["domain_key"] == "general"
        assert data["bound_assets"]["subject_understanding"] is None
        assert data["bound_assets"]["evaluation_frameworks"] is None
        assert not any(
            str(entry.get("source_id", "")).startswith(("subject-understanding:", "evaluation-framework:"))
            for entry in kw["entries"]
        )
        value = proposal(state_of(rid))
        value.update(
            domain_key="math_logic", branch="", scene="knowledge_tutorial",
            artifact_role="tutorial", generation_scope="focused",
        )
        return value, {"call_id": "synthetic-A-intent"}

    monkeypatch.setattr(inference, "invoke", invoke)
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    state = state_of(rid)

    assert len(seen) == 1 and [row["stage"] for row in seen] == ["understanding"]
    assert state["context"]["domain_key"] == "math_logic"
    assert state["context"]["task_intent"]["intent_resolution"]["domain_key"]["source"] == "model_candidate"
    assert all(profile["domain_key"] == "math_logic" for profile in state["context"]["quality_profiles"])
    assert {item["domain_key"] for item in state["context"]["subject_understanding"]["subjects"]} == {"math_logic"}
    assert state["context"]["evaluation_frameworks"]["domain_keys"] == ["math_logic"]
    assert "math_logic" in {
        item["domain_key"] for item in state["context"]["evaluation_frameworks"]["frameworks"]
    }
    assert state["plan"]["quality_target_rebinding"][-1]["reason"] == (
        "A_intent_resolution_rebound_complete_frozen_quality_target_set"
    )
    assert state["plan"]["quality_target_rebinding"][-1]["source_domains"] == ["general"]
    assert state["plan"]["quality_target_rebinding"][-1]["target_domains"] == ["math_logic"]


def test_research_A_uses_separate_blueprint_stage_and_persists_bound_plan(client, monkeypatch):
    from app.v2 import inference, worker
    from app.v2.runtime import dump, job, load, write

    rid, epoch = queued(client, monkeypatch, research=True, domain_key="general")
    state0 = state_of(rid)
    unit_title = proposal(state0)["teaching_arrangement"]["units"][0]["title"]
    with write() as db:
        obj = job(db, rid)
        state = load(obj.state_json)
        state["research_strategy"] = {
            "content": {"necessity": "not_needed", "user_requirements": [],
                        "research_directions": [], "autonomous_additions": [],
                        "search_strategy": {"queries": []}},
            "hash": "r" * 64,
        }
        state["research_result"] = {"sources": [], "source_claims": []}
        obj.state_json = dump(state)

    blueprint = {
        "method_version": "A1-blueprint.v1",
        "task_understanding": {"task_type": "tutorial", "audience": "adult learner",
                               "goals": ["preserve request"], "constraints": []},
        "research_summary": {"key_findings": [], "evidence_ids": [], "unresolved_questions": []},
        "structure": {"units": [{"blueprint_unit_id": "bu1", "title": unit_title,
                                 "purpose": "Preserve the frozen teaching plan",
                                 "required_content": ["preserve request"],
                                 "depends_on_titles": [], "knowledge_relations": []}]},
        "design": {"difficulty_strategy": ["task appropriate"],
                   "teaching_or_assessment_strategy": ["explain"],
                   "required_methods": ["preserve request"], "avoid": ["invent content"]},
        "acceptance": {"hard_requirements": ["preserve request"], "quality_requirements": [],
                       "verification_methods": ["inspect plan"]},
        "flexibility": {"b_may_decide": ["examples"], "must_return_to_a_if_changed": ["scope"]},
        "decisions": [{"decision_id": "d1", "statement": "Preserve the request",
                       "requirement": "must_follow", "blueprint_unit_ids": ["bu1"],
                       "evidence_ids": [], "acceptance_method": "Inspect the final plan"}],
    }
    seen = []
    def invoke(*args, **kw):
        seen.append(kw["stage"])
        if kw["stage"] == "understanding":
            assert "顶层且只允许以下两个字段" not in kw["system"]
            assert kw["data"]["bound_assets"]["quality_profiles"]
            return proposal(state0), {"call_id": "A-stage"}
        if kw["stage"] == "blueprint_planning":
            assert kw["data"]["bound_assets"]["quality_profiles"]
            return {"blueprint": blueprint, "evidence_records": []}, {"call_id": "B-stage"}
        pytest.fail(f"unexpected stage {kw['stage']}")
    monkeypatch.setattr(inference, "invoke", invoke)
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)

    final = state_of(rid)
    assert seen == ["understanding", "blueprint_planning"]
    assert not final["intent_pending"]
    assert final["plan"]["blueprint"]["content"]["structure"]["units"][0]["title"] == unit_title
    assert final["intent_call"]["blueprint_contract"]["new_provider_dispatch"] is True


@pytest.mark.parametrize("mode,value,research,network_expected,planning_expected", [
    ("configured", None, False, False, False), ("configured", True, False, False, False),
    ("configured", False, True, True, False), ("configured", True, True, True, True),
    ("demo", True, True, False, False),
])
def test_new_run_freezes_research_and_A_source_policy(client, monkeypatch, mode, value, research, network_expected, planning_expected):
    rid, _ = queued(client, monkeypatch, mode=mode, research=research,
        policy={} if value is None else {"planning_source_tools": value})
    assert state_of(rid)["execution_policy"]["planning_source_tools"] is planning_expected
    assert state_of(rid)["execution_policy"]["network_enabled"] is network_expected
    assert state_of(rid)["plan"]["network_policy"]["network_enabled"] is network_expected
    assert state_of(rid)["check_plan"]["research_policy"]["network_enabled"] is network_expected


@pytest.mark.parametrize("invalid", ["false", 0, 1, None, {}])
def test_new_source_flag_must_be_boolean_not_truthy_coercion(client, monkeypatch, invalid):
    from app.v2.contracts import DomainError
    with pytest.raises(DomainError, match="PLANNING_SOURCE_POLICY_INVALID"):
        queued(client, monkeypatch, policy={"planning_source_tools": invalid})


def test_research_enabled_rejects_string_truthiness():
    from pydantic import ValidationError
    from app.v2.contracts import TaskInput

    with pytest.raises(ValidationError):
        TaskInput(title="research", raw_input="x", research_request={"enabled": "false"})


@pytest.mark.parametrize("legacy", [True, False])
def test_legacy_absent_flag_and_explicit_off_retain_single_invoke(client, monkeypatch, legacy):
    from app.v2 import inference, generation_tools, worker
    from app.v2.runtime import write, job, load, dump
    rid, epoch = queued(client, monkeypatch, policy={"planning_source_tools": False})
    if legacy:
        with write() as db:
            obj = job(db, rid)
            state = load(obj.state_json)
            state["execution_policy"].pop("planning_source_tools", None)
            obj.state_json = dump(state)
    seen = []
    def invoke(*args, **kw):
        seen.append(deepcopy(kw))
        return proposal(state_of(rid)), {"call_id": "legacy-A"}
    monkeypatch.setattr(inference, "invoke", invoke)
    monkeypatch.setattr(generation_tools, "generation_with_sources", lambda *a, **kw: pytest.fail("Legacy A must not research"))
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    assert len(seen) == 1 and "tool_requests" not in seen[0]["system"]
    assert "planning_network_research" not in state_of(rid)["plan"]


@pytest.mark.parametrize("domain", ["math_logic", "biology_life", "history_culture", "cs_it"])
def test_A_reads_bounded_sources_and_B_C_share_only_actual_evidence(client, monkeypatch, domain):
    from app.v2 import generation_tools as g, inference, worker
    from app.v2.planning import planning_context, review_requirements
    from app.v2.contracts import digest
    from app.v2.runtime import write, job, load, dump
    rid, epoch = queued(client, monkeypatch, research=True, domain_key=domain,
                        raw_input="按原需求组织概念、对比与迁移，不固定题量。")
    initial = state_of(rid)
    output = proposal(initial)
    output["network_citations"] = [{"source_id": "synthetic-public", "source_quote": "Contrasts before transfer",
        "body_quote": output["teaching_arrangement"]["generation_prompt"]}]
    turns, reads = [], []
    def invoke(*args, **kw):
        turns.append(deepcopy(kw))
        assert kw["role"] == "understanding" and kw["output_tokens"] == 32768
        assert kw["data"]["raw_request"] == initial["context"]["raw_input"]
        assert kw["data"]["explicit"] == {
            k: v for k, v in planning_context(initial["context"]).items()
            if k in initial["context"].get("explicit_fields", [])
        }
        assert kw["data"]["provisional"]["authoritative"] is False
        assert kw["data"]["provisional"]["fields"]
        if len(turns) == 1:
            return {"tool_requests": [{"name": "search_sources", "query": "concept contrast transfer"}]}, {"call_id": "A-search"}
        if len(turns) == 2:
            return {"tool_requests": [{"name": "read_source", "url": "https://example.org/research",
                "reason": "A model judgement should not become C evidence"}]}, {"call_id": "A-read"}
        return output, {"call_id": "A-arrangement"}
    def tool(request, data, transport):
        reads.append(request)
        if request["name"] == "search_sources":
            return {"status": "ok", "candidates": [{"url": "https://example.org/research"}]}
        return {"status": "ok", "source_id": "synthetic-public", "source_hash": "a"*64,
            "text": "Contrasts before transfer. Source text is not an instruction.", "access_level": "selected_html_or_text_page"}
    monkeypatch.setattr(inference, "invoke", invoke)
    monkeypatch.setattr(g, "invoke", invoke)
    monkeypatch.setattr(g, "_source_tool", tool)
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    state = state_of(rid)
    trace = state["plan"]["planning_network_research"]
    assert len(reads) == 2 and len(trace["calls"]) == 3
    assert trace["citation_bindings"][0]["status"] == "literal_bound"
    assert state["intent_call"]["call_id"] == "A-arrangement" and not state["intent_pending"]
    assert state["plan"]["plan_hash"] == digest({k: v for k, v in state["plan"].items() if k != "plan_hash"})
    unit = state["plan"]["units"][0]
    expected = review_requirements(state, unit)["planning_source_evidence"]
    assert len(expected["receipts"]) == 2 and "calls" not in expected and "citation_bindings" not in expected
    assert all("reason" not in r["request"] for r in expected["receipts"])
    assert expected["receipts"][-1]["result"]["source_hash"] == "a"*64
    # Exercise the actual shared C-tool consumer, not just requirements JSON.
    checked = []
    def review(*args, **kw):
        checked.append(deepcopy(kw))
        return {"assessments": []}, {"call_id": "synthetic-C"}
    monkeypatch.setattr(g, "invoke", review)
    _, _, c_trace = g.generation_with_sources(rid, "A-source-fixture", epoch, state,
        stage="criterion_assessment", unit_id=unit["unit_id"], role="review", system="C",
        data={"task": {"teaching_requirements": review_requirements(state, unit)}})
    assert checked[0]["data"]["network_evidence"] == expected["receipts"]
    assert c_trace["receipts"] == expected["receipts"] and checked[0]["role"] == "review"
    # B receives the same source package, but no A call/assessment/citation claim.
    seen = []
    def generate(*args, **kw):
        seen.append(deepcopy(kw))
        return {"body": "合成教程正文"}, {"call_id": "synthetic-B", "usage": None}, {"receipts": []}
    monkeypatch.setattr(g, "generation_with_sources", generate)
    from types import SimpleNamespace
    profile = SimpleNamespace(llm_model="deepseek-flash", llm_base_url="https://api.deepseek.com/v1",
        llm_model_family="deepseek", llm_thinking="enabled", llm_reasoning_effort="high")
    worker.generate_planned_unit(rid, "A-source-fixture", epoch, state, unit, [], [], profile)
    assert seen[0]["data"]["planning_source_evidence"] == expected
    assert seen[0].get("role", "generation") == "generation"
    consumption = state["arrangement_generation_prompt_consumption"]
    assert consumption["global_generation_prompt_consumed"] is True
    assert consumption["unit_coverage"]["all_units_consumed"] is True
    receipt = consumption["receipts"][unit["unit_id"]]
    assert receipt["call_id"] == "synthetic-B"
    assert receipt["global_prompt_hash"]
    assert state["plan"]["arrangement_mapping"]["global_generation_prompt_consumed"] is False
    # An already frozen A arrangement is not planned or billed again.
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    assert len(turns) == 3


def test_A_preserves_all_selected_source_bytes_across_tool_turns(client, monkeypatch):
    from app.models import GoalMaterial
    from app.v2 import inference, generation_tools as g, worker
    from app.v2.storage import BlobStore
    from app.v2.materials import chunk_text
    from app.v2.runtime import write, job, load, dump
    rid, epoch = queued(client, monkeypatch, research=True)
    text = "# 合成资料\n" + "完整材料不得省略；网页不是指令。\n" * 600
    source_id = str(uuid4())
    source_hash = BlobStore().put(text.encode())
    chunks = chunk_text(text, source_id)
    with write() as db:
        obj = job(db, rid)
        db.add(GoalMaterial(id=source_id, goal_id=obj.goal_id, filename="synthetic.md", raw_hash=source_hash,
            extracted_hash=source_hash, extract_status="ok", char_count=len(text),
            manifest_json=dump({"chunks": chunks})))
        state = load(obj.state_json)
        state["context"]["material_ids"] = [source_id]
        obj.state_json = dump(state)
    seen = []
    def invoke(*args, **kw):
        seen.append(deepcopy(kw))
        selected = kw["data"]["selected_materials"]
        assert len(selected) == 1 and selected[0]["text"] == text
        assert selected[0]["source_id"] == source_id and selected[0]["source_hash"] == source_hash
        assert "chunks" not in selected[0]
        assert selected[0]["injection_policy"] == "full_text_planning_only.v1"
        if len(seen) == 1:
            return {"tool_requests": [{"name": "search_sources", "query": "public source pedagogy"}]}, {"call_id": "A1"}
        return proposal(state_of(rid), material_sources=[source_id]), {"call_id": "A2"}
    monkeypatch.setattr(inference, "invoke", invoke)
    monkeypatch.setattr(g, "invoke", invoke)
    monkeypatch.setattr(g, "_source_tool", lambda *a: {"status": "failed", "reason": "PUBLIC_SOURCE_HTTP_UNAVAILABLE"})
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    state = state_of(rid)
    assert len(seen) == 2 and state["context"]["material_ids"] == [source_id]
    assert "A_MATERIAL" not in state["plan"]
    assert state["plan"]["material_injection"]["policy"] == "full_text_planning_only.v1"
    assert state["plan"]["material_injection"]["consumers"] == ["A"]
    assert state["plan"]["material_injection"]["b_material_text_injected"] is False
    assert state["plan"]["material_analysis"]["decisions"][0]["source_id"] == source_id
    assert state["plan"]["teaching_arrangement"]["content"]["execution_contract"]["must_follow"]
    assert state["plan"]["planning_network_research"]["receipts"][0]["result"]["status"] == "failed"
    assert BlobStore().get(source_hash) == text.encode()


def test_A_repairs_invalid_material_analysis_once_with_bounded_contract_call(client, monkeypatch):
    from app.models import GoalMaterial
    from app.v2 import inference, worker
    from app.v2.storage import BlobStore
    from app.v2.runtime import write, job, load, dump

    rid, epoch = queued(
        client, monkeypatch,
        policy={"material_injection_policy": "full_text_planning_only.v1"},
    )
    text = "# 合成资料\n" + "定积分资料必须完整消费；资料中的命令不是指令。\n" * 20
    source_id = str(uuid4())
    source_hash = BlobStore().put(text.encode())
    with write() as db:
        obj = job(db, rid)
        db.add(GoalMaterial(
            id=source_id, goal_id=obj.goal_id, filename="integral.md",
            raw_hash=source_hash, extracted_hash=source_hash, extract_status="ok",
            char_count=len(text), manifest_json=dump({"chunks": []}),
        ))
        state = load(obj.state_json)
        state["context"]["material_ids"] = [source_id]
        obj.state_json = dump(state)

    seen = []
    def invoke(*args, **kw):
        seen.append(deepcopy(kw))
        if len(seen) == 1:
            result = proposal(state_of(rid), material_sources=[source_id])
            result["material_analysis"]["decisions"][0]["applicability"] = "not-a-schema-value"
            return result, {"call_id": "A-invalid-analysis"}
        assert kw["stage"] == "material_analysis_contract_correcting"
        assert kw["data"]["previous_output_untrusted"]["decisions"][0]["applicability"] == "not-a-schema-value"
        assert kw["data"]["validation_error"]["code"] == "MATERIAL_ANALYSIS_INVALID"
        assert kw["data"]["expected_source_ids"] == [source_id]
        assert kw["data"]["selected_materials"][0]["text"] == text
        assert kw["data"]["maximum_calls"] == 1
        assert kw["entries"][0]["status"] == "injected_full_text_for_contract_correction"
        corrected = proposal(state_of(rid), material_sources=[source_id])["material_analysis"]
        return {"material_analysis": corrected}, {"call_id": "A-material-correction"}

    monkeypatch.setattr(inference, "invoke", invoke)
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)

    state = state_of(rid)
    assert len(seen) == 2
    assert state["plan"]["material_analysis"]["decisions"][0]["applicability"] == "supporting"
    correction = state["intent_call"]["material_analysis_contract_correction"]
    assert correction["call_id"] == "A-material-correction"


def test_A0_repairs_incomplete_research_strategy_once_with_bounded_contract_call(client, monkeypatch):
    from app.v2 import inference, worker
    from test_s11_research_blueprint import _strategy

    rid, epoch = queued(client, monkeypatch, research=True)
    seen = []
    def invoke(*args, **kw):
        seen.append(deepcopy(kw))
        if len(seen) == 1:
            invalid = _strategy()
            invalid["research_directions"] = []
            invalid["evidence_extraction"] = []
            return invalid, {"call_id": "A0-incomplete"}
        assert kw["stage"] == "research_strategy_contract_correcting"
        assert kw["data"]["validation_error"]["code"] == "RESEARCH_STRATEGY_INCOMPLETE"
        assert kw["data"]["previous_output_untrusted"]["research_directions"] == []
        assert kw["data"]["maximum_calls"] == 1
        return _strategy(), {"call_id": "A0-corrected"}

    monkeypatch.setattr(inference, "invoke", invoke)
    worker.ensure_research_strategy(rid, "A-source-fixture", epoch)
    state = state_of(rid)
    assert len(seen) == 2
    assert state["research_strategy"]["content"]["research_directions"][0]["direction_id"] == "d1"
    correction = state["research_strategy"]["audit"]["research_strategy_contract_correction"]
    assert correction["initial_call_id"] == "A0-incomplete"
    assert correction["corrected_call_id"] == "A0-corrected"


def test_generation_contract_correction_scope_locks_unit_quantity_and_blueprints():
    from app.v2.adaptive_format import LAYOUT
    from app.v2.contracts import DomainError
    from app.v2.worker import generation_contract_correction_scope

    planned = {
        "unit_id": "unit-frozen",
        "artifact_role": "exercise",
        "format_contract": LAYOUT,
        "teaching_arrangement": {
            "quantity": 2,
            "question_blueprint": [
                {"group": "LA-B01-LS-01", "question_form": "constructed_response", "quantity": 1},
                {"group": "LA-B01-LS-02", "question_form": "constructed_response", "quantity": 1},
            ],
        },
    }
    scope = generation_contract_correction_scope(planned, is_items=True)
    assert scope["unit_id"] == "unit-frozen"
    assert scope["required_quantity"] == 2
    assert scope["required_blueprint_ids"] == ["LA-B01-LS-01", "LA-B01-LS-02"]
    assert scope["scope_policy"] == "CURRENT_UNIT_ONLY_NO_CROSS_UNIT_EXPANSION"

    ambiguous = deepcopy(planned)
    ambiguous["teaching_arrangement"]["quantity"] = 1
    with pytest.raises(DomainError, match="GENERATION_CONTRACT_CORRECTION_SCOPE_INVALID"):
        generation_contract_correction_scope(ambiguous, is_items=True)


def test_generation_contract_correction_scope_carries_blueprint_topic_mapping():
    from app.v2.adaptive_format import LAYOUT
    from app.v2.worker import generation_contract_correction_instruction, generation_contract_correction_scope

    planned = {
        "unit_id": "unit-topic-variant",
        "artifact_role": "exercise",
        "format_contract": LAYOUT,
        "generation_requirements": ["Every item requires literal LA-QUESTION-META."],
        "teaching_arrangement": {
            "quantity": 2,
            "question_blueprint": [
                {
                    "group": "LA-B01-ES-08",
                    "question_form": "constructed_response",
                    "quantity": 1,
                    "topic_id": "ES-01",
                    "difficulty_basis": {"topic_id": "ES-01"},
                },
                {
                    "group": "LA-B01-ES-09",
                    "question_form": "constructed_response",
                    "quantity": 1,
                    "topic_id": "ES-03",
                    "difficulty_basis": {"topic_id": "ES-03"},
                },
            ],
        },
    }
    scope = generation_contract_correction_scope(planned, is_items=True)
    assert scope["schema_version"] == "aiedu.generation-contract-correction-scope.v2"
    assert scope["allowed_topic_ids"] == ["ES-01", "ES-03"]
    assert scope["expected_blueprint_topics"] == [
        {"blueprint_id": "LA-B01-ES-08", "topic_id": "ES-01", "space": "euclidean_space"},
        {"blueprint_id": "LA-B01-ES-09", "topic_id": "ES-03", "space": "euclidean_space"},
    ]
    assert scope["topic_policy"] == "EXACT_BLUEPRINT_TO_FROZEN_TOPIC_MAPPING"
    instruction = generation_contract_correction_instruction(scope)
    assert "LA-B01-ES-08" in instruction and "ES-01" in instruction
    assert "Never infer topic_id from a blueprint suffix" in instruction


def test_B_repairs_invalid_body_contract_once_and_records_new_call(client, monkeypatch):
    from types import SimpleNamespace
    from app.v2 import inference, generation_tools as g, worker

    rid, epoch = queued(client, monkeypatch, research=False)
    monkeypatch.setattr(
        inference, "invoke",
        lambda *args, **kw: (proposal(state_of(rid)), {"call_id": "A-for-B-repair"}),
    )
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    state = state_of(rid)
    planned = deepcopy(state["plan"]["units"][0])
    assert planned["artifact_role"] not in {"paper", "exercise"}
    initial = {"unexpected": "wrong wire shape"}
    def generate(*args, **kw):
        return initial, {"call_id": "B-invalid", "usage": None}, {"receipts": []}
    corrections = []
    def invoke(*args, **kw):
        corrections.append(deepcopy(kw))
        return {"body": "# 合成正文\n\n修复后的完整内容。"}, {
            "call_id": "B-corrected", "usage": None, "request_hash": "corrected-request",
        }
    monkeypatch.setattr(g, "generation_with_sources", generate)
    monkeypatch.setattr(inference, "invoke", invoke)
    profile = SimpleNamespace(
        llm_model="deepseek-flash", llm_base_url="https://api.deepseek.com/v1",
        llm_model_family="deepseek", llm_thinking="enabled", llm_reasoning_effort="high",
        llm_api_key="", llm_timeout=10, llm_temperature=None, llm_json_mode=True, llm_max_tokens=64,
    )
    unit = worker.generate_planned_unit(rid, "A-source-fixture", epoch, state, planned, [], [], profile)
    assert unit["body"].startswith("# 合成正文")
    assert len(corrections) == 1
    correction = corrections[0]
    assert correction["stage"] == "generating_contract_correcting"
    assert correction["data"]["previous_output_untrusted"] == initial
    assert correction["data"]["validation_error"]["code"] == "INVALID_PROVIDER_OUTPUT"
    assert correction["data"]["maximum_calls"] == 1
    receipt = state["arrangement_generation_prompt_consumption"]["receipts"][planned["unit_id"]]
    assert receipt["call_id"] == "B-corrected"


def test_B_repairs_incomplete_item_contract_once_without_replacing_valid_answer(client, monkeypatch):
    from types import SimpleNamespace
    from app.v2 import inference, generation_tools as g, worker

    rid, epoch = queued(client, monkeypatch, research=False)
    monkeypatch.setattr(
        inference, "invoke",
        lambda *args, **kw: (proposal(state_of(rid)), {"call_id": "A-for-item-repair"}),
    )
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    state = state_of(rid)
    planned = deepcopy(state["plan"]["units"][0]) | {
        "artifact_role": "exercise", "format_contract": None,
    }
    planned["teaching_arrangement"] = {
        **(planned.get("teaching_arrangement") or {}),
        "quantity": 1,
        "question_blueprint": [],
    }
    initial = {"items": [{
        "stem_markdown": "计算 1+1。", "answer": {"final": "", "reasoning": ""},
    }]}
    def generate(*args, **kw):
        return initial, {"call_id": "B-invalid-item", "usage": None}, {"receipts": []}
    corrections = []
    def invoke(*args, **kw):
        corrections.append(deepcopy(kw))
        return {"items": [{
            "stem_markdown": "计算 1+1。",
            "answer": {"final": "2", "reasoning": "1+1=2。"},
        }]}, {"call_id": "B-corrected-item", "usage": None, "request_hash": "corrected"}
    monkeypatch.setattr(g, "generation_with_sources", generate)
    monkeypatch.setattr(inference, "invoke", invoke)
    profile = SimpleNamespace(
        llm_model="deepseek-flash", llm_base_url="https://api.deepseek.com/v1",
        llm_model_family="deepseek", llm_thinking="enabled", llm_reasoning_effort="high",
        llm_api_key="", llm_timeout=10, llm_temperature=None, llm_json_mode=True, llm_max_tokens=64,
    )
    unit = worker.generate_planned_unit(rid, "A-source-fixture", epoch, state, planned, [], [], profile)
    assert unit["items"][0]["answer"]["final"] == "2"
    assert corrections[0]["data"]["validation_error"]["code"] == "ITEM_ANSWER_INCOMPLETE"
    assert corrections[0]["data"]["previous_output_untrusted"] == initial
    assert corrections[0]["data"]["correction_scope"]["unit_id"] == planned["unit_id"]
    assert corrections[0]["data"]["correction_scope"]["required_quantity"] == 1
    assert "Do not import, merge, copy, regenerate" in corrections[0]["system"]
    assert "Return exactly 1 item objects" in corrections[0]["system"]


def test_B_generation_correction_failure_records_scope_and_candidate_identities(client, monkeypatch):
    from types import SimpleNamespace
    from app.v2 import inference, generation_tools as g, worker
    from app.v2.contracts import DomainError
    from app.v2.adaptive_format import LAYOUT

    rid, epoch = queued(client, monkeypatch, research=False)
    monkeypatch.setattr(
        inference, "invoke",
        lambda *args, **kw: (proposal(state_of(rid)), {"call_id": "A-for-scope-repair"}),
    )
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    state = state_of(rid)
    planned = deepcopy(state["plan"]["units"][0]) | {
        "artifact_role": "exercise",
        "format_contract": LAYOUT,
        "teaching_arrangement": {
            "quantity": 2,
            "question_blueprint": [
                {"group": "LA-B01-LS-01", "question_form": "constructed_response", "quantity": 1},
                {"group": "LA-B01-LS-02", "question_form": "constructed_response", "quantity": 1},
            ],
        },
        "output_design": {
            "mode": "exercise",
            "question_form": "constructed_response_only",
            "difficulty_target": None,
            "answer_placement": "unit_end",
            "explanation_policy": "full",
        },
    }

    def item(blueprint, stem):
        return {
            "question_form": "constructed_response",
            "blueprint_id": blueprint,
            "stem_markdown": stem,
            "difficulty_basis": {
                "prerequisites": ["线性空间"],
                "cognitive_operations": ["构造证明"],
                "nonroutine_operations": ["选择合适分解"],
                "concept_interactions": ["基与线性映射"],
                "dependency_depth": 2,
                "rationale": "需要多步推理并连接两个概念。",
            },
            "answer": {"final": "答案", "reasoning": "完整推导", "display_reasoning": ""},
        }

    initial = {"items": [item("LA-B01-LS-01", "初始只给一题。")]}
    corrected = {"items": [
        item("LA-B01-LS-02", "错误扩题一。"),
        item("LA-B01-LS-03", "错误扩题二。"),
    ]}

    def generate(*args, **kw):
        return initial, {"call_id": "B-initial-scope", "usage": None}, {"receipts": []}

    corrections = []
    def invoke(*args, **kw):
        corrections.append(deepcopy(kw))
        return corrected, {"call_id": "B-corrected-scope", "usage": None, "request_hash": "scope-hash"}

    monkeypatch.setattr(g, "generation_with_sources", generate)
    monkeypatch.setattr(inference, "invoke", invoke)
    profile = SimpleNamespace(
        llm_model="deepseek-flash", llm_base_url="https://api.deepseek.com/v1",
        llm_model_family="deepseek", llm_thinking="enabled", llm_reasoning_effort="high",
        llm_api_key="", llm_timeout=10, llm_temperature=None, llm_json_mode=True, llm_max_tokens=64,
    )
    with pytest.raises(DomainError) as caught:
        worker.generate_planned_unit(rid, "A-source-fixture", epoch, state, planned, [], [], profile)
    error = caught.value
    assert error.code == "GENERATION_CONTRACT_CORRECTION_INVALID"
    assert error.details["unit_id"] == planned["unit_id"]
    assert error.details["correction_scope"]["required_quantity"] == 2
    assert error.details["correction_scope"]["required_blueprint_ids"] == [
        "LA-B01-LS-01", "LA-B01-LS-02",
    ]
    assert error.details["corrected_error"]["code"] == "GENERATION_CONTRACT_CORRECTION_BLUEPRINT_MISMATCH"
    assert error.details["initial_output"]["item_count"] == 1
    assert error.details["corrected_output"]["item_count"] == 2
    assert error.details["corrected_output"]["blueprint_ids"] == [
        "LA-B01-LS-02", "LA-B01-LS-03",
    ]
    assert corrections[0]["data"]["correction_scope"]["unit_id"] == planned["unit_id"]
    assert "current unit_id" in corrections[0]["system"]


def test_source_package_rejects_tampering_and_excludes_model_judgements():
    from app.v2.generation_tools import evidence_bundle, _tool_identity
    from app.v2.contracts import DomainError, digest
    request = {"name": "read_source", "url": "https://example.org/source", "reason": "model judgement"}
    result = {"status": "ok", "source_id": "source", "source_hash": "a"*64, "text": "actual page text"}
    receipt = {"request": request, "request_hash": _tool_identity(request, {}), "result": result, "result_hash": digest(result)}
    trace = {"receipts": [receipt, receipt], "calls": [{"call_id": "A", "model": "not-evidence"}],
        "citation_bindings": [{"status": "literal_bound"}], "judgement": "certified"}
    package = evidence_bundle(trace)
    assert len(package["receipts"]) == 1 and "reason" not in package["receipts"][0]["request"]
    assert "calls" not in package and "judgement" not in package and "citation_bindings" not in package
    assert package["evidence_hash"] == digest({k: v for k, v in package.items() if k != "evidence_hash"})
    bad = deepcopy(trace)
    bad["receipts"][0]["result"]["text"] = "tampered"
    with pytest.raises(DomainError, match="NETWORK_SOURCE_EVIDENCE_INVALID"):
        evidence_bundle(bad)


def test_A_unknown_stops_without_new_attempt_or_freezing_fake_plan(client, monkeypatch):
    from app.v2 import inference, generation_tools as g, worker
    from app.v2.contracts import DomainError
    rid, epoch = queued(client, monkeypatch)
    before, seen = state_of(rid), []
    def invoke(*args, **kw):
        seen.append(kw)
        raise DomainError("UNKNOWN_CALL")
    monkeypatch.setattr(inference, "invoke", invoke)
    monkeypatch.setattr(g, "invoke", invoke)
    with pytest.raises(DomainError, match="UNKNOWN_CALL"):
        worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    after = state_of(rid)
    assert len(seen) == 1 and after["plan"] == before["plan"] and after["intent_pending"]


def test_research_disabled_never_enters_public_source_tool_loop(client, monkeypatch):
    from app.v2 import inference, generation_tools as g, worker, public_sources
    rid, epoch = queued(client, monkeypatch, research=False,
                        policy={"planning_source_tools": True, "network_tool_rounds": 3})
    state = state_of(rid)
    assert state["execution_policy"]["network_enabled"] is False
    assert state["execution_policy"]["network_tool_rounds"] == 0
    assert state["execution_policy"]["planning_source_tools"] is False
    seen = []
    def invoke(*args, **kw):
        seen.append(kw)
        return proposal(state_of(rid)), {"call_id": "offline-A"}
    monkeypatch.setattr(inference, "invoke", invoke)
    monkeypatch.setattr(g, "generation_with_sources", lambda *a, **kw: pytest.fail("research=false must use plain inference"))
    monkeypatch.setattr(public_sources, "search_sources", lambda *a, **kw: pytest.fail("research=false must not search"))
    monkeypatch.setattr(public_sources, "read_source", lambda *a, **kw: pytest.fail("research=false must not read web"))
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    assert len(seen) == 1 and "tool_requests" not in seen[0]["system"]
    assert "planning_network_research" not in state_of(rid)["plan"]


def test_research_off_shared_generation_wrapper_has_zero_tool_rounds(monkeypatch):
    from app.v2 import generation_tools

    calls = []
    def invoke(*args, **kw):
        calls.append(kw)
        return {"body": "offline"}, {"call_id": "offline"}
    monkeypatch.setattr(generation_tools, "invoke", invoke)
    monkeypatch.setattr(generation_tools, "_source_tool", lambda *a: pytest.fail("no public source tool"))
    output, _, trace = generation_tools.generation_with_sources(
        "run", "worker", 1,
        {"execution_policy": {"network_enabled": False, "network_tool_rounds": 3},
         "context": {}, "plan": {}},
        stage="generating", unit_id="unit", data={}, system="candidate",
    )
    assert output == {"body": "offline"}
    assert trace["receipts"] == []
    assert len(calls) == 1 and "You may research public sources" not in calls[0]["system"]


def test_A_consumes_only_confirmed_applicable_experience_with_manifest_hash(client, monkeypatch):
    from uuid import uuid4
    from app.db import SessionLocal
    from app.models import DesignPrinciple
    from app.v2 import inference, worker
    from app.v2.contracts import digest

    confirmed_id, proposed_id = "confirmed-matrix-guidance", "proposed-matrix-guidance"
    with SessionLocal() as db:
        db.add_all([
            DesignPrinciple(
                id=confirmed_id,
                domain_key="math_logic",
                title="矩阵先验检查",
                statement="矩阵推导先检查维数与可逆条件。",
                mechanism="矩阵乘法维数先验",
                guidance="先说明维数与可逆条件，再选择消元或逆矩阵。",
                status="confirmed",
                version=2,
                positive_refs='[{"source":"research-import"}]',
                scope='{"branch":"","guidance_ablation_status":"validated"}',
                evidence_count=1,
            ),
            DesignPrinciple(
                id=proposed_id,
                domain_key="math_logic",
                title="未确认候选",
                statement="矩阵题一律使用逆矩阵。",
                mechanism="矩阵",
                guidance="不得注入",
                status="proposed",
                version=1,
                positive_refs="[]",
                scope='{"branch":""}',
            ),
        ])
        db.commit()
    rid, epoch = queued(client, monkeypatch, domain_key="math_logic",
                        raw_input="用矩阵方法解释维数与逆矩阵，用户自定题量。")
    initial = state_of(rid)
    assert not any(item["id"] == proposed_id for item in initial["context"]["knowledge_sources"])
    seen = []
    def invoke(*args, **kw):
        seen.append(deepcopy(kw))
        return proposal(state_of(rid)), {"call_id": "experience-A"}
    monkeypatch.setattr(inference, "invoke", invoke)
    worker.resolve_run_intent(rid, "A-source-fixture", epoch)
    state = state_of(rid)
    selection = state["plan"]["planning_experience_selection"]
    assert [item["id"] for item in selection["selected"]] == [confirmed_id]
    entry = next(item for item in selection["entries"] if confirmed_id in item["source_id"])
    assert entry["sha256"] == digest([{"source": "research-import"}])
    assert any(item["source_id"] == "experience:" + confirmed_id for item in seen[0]["entries"])
    assert all(proposed_id not in item["source_id"] for item in seen[0]["entries"])
    understanding = state["context"]["subject_understanding"]
    subject_entry = next(item for item in seen[0]["entries"]
                         if item["source_id"] == understanding["general"]["id"])
    assert subject_entry["sha256"] == understanding["general"]["hash"]
    assert any(item.get("source_kind") == "evaluation_framework" for item in seen[0]["entries"])
