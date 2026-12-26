"""B item generation is lossless, slot-bound and coverage-gated."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.v2.adaptive_format import LAYOUT
from app.v2.contracts import DomainError
from app.v2.worker import generate_batched_item_unit, output_batching_enabled


def planned_item(quantity=5):
    return {
        "unit_id": "unit-batch",
        "title": "批次练习",
        "artifact_role": "exercise",
        "artifact_roles": ["exercise", "answer"],
        "format_contract": LAYOUT,
        "source_sections": [],
        "teaching_arrangement": {
            "quantity": quantity,
            "question_blueprint": [],
            "difficulty_target": None,
        },
        "output_design": {
            "mode": "exercise",
            "question_form": "constructed_response_only",
            "difficulty_target": None,
            "answer_placement": "unit_end",
            "explanation_policy": "answer_only",
        },
    }


def messages():
    return [
        {"role": "system", "content": "Generate exactly the supplied batch."},
        {"role": "user", "content": json.dumps({"unit": "synthetic"}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))},
    ]


def output_schema():
    return {"items": [{
        "question_form": "constructed_response",
        "stem_markdown": "string",
        "answer": {"final": "string", "reasoning": "string", "display_reasoning": "string"},
    }]}


def item_for(slot, ordinal):
    return {
        "slot_id": slot["slot_id"],
        "question_form": "constructed_response",
        "stem_markdown": f"合成题 {ordinal}: 2x + {ordinal} = {2 * ordinal + 4}",
        "answer": {
            "final": "x = 2",
            "reasoning": f"移项后得到 2x = 4，所以 x = 2。",
            "display_reasoning": "",
        },
    }


def test_batches_bind_slots_by_id_and_assemble_in_frozen_order(monkeypatch):
    import app.v2.generation_tools as tools

    calls = []

    def generation_with_sources(*args, **kwargs):
        slots = kwargs["data"]["output_batch"]["slots"]
        assert kwargs["data"]["output_batch"]["authoritative_for_row_count"] is True
        calls.append(slots)
        # Deliberately reverse the provider rows to prove order is not identity.
        items = [item_for(slot, index + 1) for index, slot in enumerate(reversed(slots))]
        return {"items": items}, {
            "call_id": f"batch-{len(calls)}", "request_hash": f"hash-{len(calls)}",
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30, "usage_source": "provider"},
        }, {"calls": [{"call_id": f"batch-{len(calls)}"}], "receipts": []}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    items, body, execution, audit, trace = generate_batched_item_unit(
        "run", "worker", 1, {"plan": {}, "execution_policy": {}}, planned_item(),
        messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
    )
    assert len(calls) == 2
    assert [len(call) for call in calls] == [4, 1]
    assert all(slot.get("question_form") == "constructed_response" for call in calls for slot in call)
    assert [item["item_id"] for item in items] == [f"unit-batch:item:{i:04d}" for i in range(1, 6)]
    assert all(item["stem_markdown"].startswith("合成题") for item in items)
    assert execution is None
    assert audit["coverage_assembly"]["status"] == "accepted"
    assert audit["coverage_ledger"]["requested"][0]["contract_hash"]
    assert audit["coverage_assembly"]["final"] is False
    assert audit["usage"]["total_tokens"] == 60
    assert trace["method_version"] == "batched-generation-traces.v1"
    assert body.count("**") == 4 * len(items)
    stem_positions = [body.index(item["stem_markdown"]) for item in items]
    assert stem_positions == sorted(stem_positions)


def test_length_failure_replans_without_repeating_failed_request(monkeypatch):
    import app.v2.generation_tools as tools

    calls = []

    def generation_with_sources(*args, **kwargs):
        slots = kwargs["data"]["output_batch"]["slots"]
        calls.append(tuple(slot["slot_id"] for slot in slots))
        if len(slots) == 4 and len(calls) == 1:
            raise DomainError(
                "PROVIDER_CALL_FAILED", 502,
                call_id="failed-call-1",
                failure_code="PROVIDER_OUTPUT_INVALID_OR_TRUNCATED",
                usage={"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5, "usage_source": "provider"},
                failure_diagnostics={"finish_reason": "length", "validation_reason": "OUTPUT_LENGTH_LIMIT"},
            )
        items = [item_for(slot, index + 1) for index, slot in enumerate(reversed(slots))]
        return {"items": items}, {
            "call_id": f"batch-{len(calls)}", "request_hash": f"hash-{len(calls)}",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "usage_source": "provider"},
        }, {"calls": [], "receipts": []}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    items, _, _, audit, _ = generate_batched_item_unit(
        "run", "worker", 1, {"plan": {}, "execution_policy": {}}, planned_item(),
        messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
    )
    first = calls[0]
    assert first not in calls[1:]
    assert len(items) == 5
    assert audit["batch_replans"][0]["failed_batch_id"]
    assert audit["batch_replans"][0]["failed_call_id"] == "failed-call-1"
    assert audit["failed_calls"][0]["call_id"] == "failed-call-1"
    assert audit["failed_calls"][0]["usage"]["total_tokens"] == 5
    assert len(audit["batch_replans"][0]["replacement_batch_ids"]) >= 2
    assert audit["coverage_assembly"]["status"] == "accepted"
    assert audit["usage"]["total_tokens"] == 11

def test_contract_correction_usage_and_audit_are_merged(client, monkeypatch):
    import app.v2.generation_tools as tools
    import app.v2.inference as inference

    def generation_with_sources(*args, **kwargs):
        slots = kwargs["data"]["output_batch"]["slots"]
        return {"items": [
            {key: value for key, value in item_for(slot, index + 1).items() if key != "slot_id"}
            for index, slot in enumerate(slots)
        ]}, {
            "call_id": "initial-1", "request_hash": "initial-hash",
            "usage": {"prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10, "usage_source": "provider"},
        }, {"calls": [{"call_id": "initial-1"}], "receipts": []}

    def correction_invoke(*args, **kwargs):
        slots = kwargs["data"]["original_task"]["output_batch"]["slots"]
        return {"items": [item_for(slot, index + 1) for index, slot in enumerate(slots)]}, {
            "call_id": "correction-1", "request_hash": "correction-hash",
            "usage": {"prompt_tokens": 8, "completion_tokens": 12, "total_tokens": 20, "usage_source": "provider"},
        }

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    monkeypatch.setattr(inference, "invoke", correction_invoke)
    items, _, _, audit, _ = generate_batched_item_unit(
        "run", "worker", 1, {"plan": {}, "execution_policy": {}}, planned_item(quantity=1),
        messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
    )
    assert len(items) == 1
    assert audit["usage"]["total_tokens"] == 30
    assert [call["call_id"] for call in audit["batches"][0]["calls"]] == ["initial-1", "correction-1"]


def test_output_batching_flag_defaults_off_and_accepts_explicit_on(monkeypatch):
    monkeypatch.delenv("AIEDU_OUTPUT_BATCHING_V1", raising=False)
    assert output_batching_enabled() is False
    monkeypatch.setenv("AIEDU_OUTPUT_BATCHING_V1", "true")
    assert output_batching_enabled() is True


def test_minimum_single_slot_length_failure_never_returns_final(monkeypatch):
    import app.v2.generation_tools as tools

    def generation_with_sources(*args, **kwargs):
        raise DomainError(
            "PROVIDER_CALL_FAILED", 502,
            call_id="failed-single",
            failure_code="PROVIDER_OUTPUT_INVALID_OR_TRUNCATED",
            failure_diagnostics={"finish_reason": "length", "validation_reason": "OUTPUT_LENGTH_LIMIT"},
        )

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    with pytest.raises(DomainError) as exc:
        generate_batched_item_unit(
            "run", "worker", 1, {"plan": {}, "execution_policy": {}}, planned_item(quantity=1),
            messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
        )
    assert exc.value.code == "OUTPUT_TRUNCATED_MINIMUM_BATCH_EXHAUSTED"
    assert exc.value.details["call_id"] == "failed-single"
    assert exc.value.details["failure_diagnostics"]["finish_reason"] == "length"

def test_blueprint_correction_required_enters_current_unit_contract_correction(client, monkeypatch):
    import app.v2.generation_tools as tools
    import app.v2.inference as inference
    import app.v2.planning as planning

    def generation_with_sources(*args, **kwargs):
        slots = kwargs["data"]["output_batch"]["slots"]
        return {"items": [item_for(slot, index + 1) for index, slot in enumerate(slots)]}, {
            "call_id": "blueprint-1", "request_hash": "blueprint-hash",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "usage_source": "provider"},
        }, {"calls": [{"call_id": "blueprint-1"}], "receipts": []}

    correction_calls = []
    validations = 0

    def correction_invoke(*args, **kwargs):
        correction_calls.append(kwargs)
        slots = kwargs["data"]["original_task"]["output_batch"]["slots"]
        return {"items": [item_for(slot, index + 1) for index, slot in enumerate(slots)]}, {
            "call_id": "correction-1", "request_hash": "correction-hash",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "usage_source": "provider"},
        }

    def validate_blueprint_execution(*args, **kwargs):
        nonlocal validations
        validations += 1
        if validations == 1:
            raise DomainError(
                "BLUEPRINT_EXECUTION_CORRECTION_REQUIRED", 409,
                correction_scope={"scope": "current_unit"}, decision_id="d1",
            )
        return {"status": "compliant", "deviations": []}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    monkeypatch.setattr(inference, "invoke", correction_invoke)
    monkeypatch.setattr(planning, "validate_blueprint_execution", validate_blueprint_execution)
    items, _, _, audit, _ = generate_batched_item_unit(
        "run", "worker", 1, {"plan": {"blueprint": {"status": "draft"}}, "execution_policy": {}},
        planned_item(quantity=1), messages(), output_schema(), {"entries": []},
        SimpleNamespace(llm_model="fixture"), None,
    )
    assert len(items) == 1
    assert len(correction_calls) == 1
    assert correction_calls[0]["data"]["validation_error"]["code"] == "BLUEPRINT_EXECUTION_CORRECTION_REQUIRED"
    assert "never require a human decision" in correction_calls[0]["system"]
    assert audit["batches"][0]["calls"][-1]["call_id"] == "correction-1"

def test_adaptive_blueprint_forms_are_bound_per_slot(monkeypatch):
    import app.v2.generation_tools as tools

    monkeypatch.setenv("AIEDU_BATCH_MAX_SLOTS", "4")
    plan = planned_item(quantity=3)
    plan["output_design"]["question_form"] = "mixed"
    plan["teaching_arrangement"]["question_blueprint"] = [
        {"question_form": "constructed_response", "quantity": 1},
        {"question_form": "judgement", "quantity": 1},
        {"question_form": "choice", "quantity": 1},
    ]
    calls = []

    def generation_with_sources(*args, **kwargs):
        slots = kwargs["data"]["output_batch"]["slots"]
        calls.append(slots)
        items = []
        for slot in reversed(slots):
            item = item_for(slot, len(items) + 1)
            item["question_form"] = slot["question_form"]
            items.append(item)
        return {"items": items}, {
            "call_id": f"typed-{len(calls)}", "request_hash": f"typed-hash-{len(calls)}",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "usage_source": "provider"},
        }, {"calls": [], "receipts": []}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    items, _, _, audit, _ = generate_batched_item_unit(
        "run", "worker", 1, {"plan": {}, "execution_policy": {}}, plan,
        messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
    )
    expected_forms = ["constructed_response", "judgement", "choice"]
    assert [slot["question_form"] for call in calls for slot in call] == expected_forms
    assert [item["question_form"] for item in items] == expected_forms
    assert audit["coverage_assembly"]["status"] == "accepted"


def test_explicit_blueprint_ids_are_slot_bound_and_projected(monkeypatch):
    import app.v2.generation_tools as tools

    monkeypatch.setenv("AIEDU_BATCH_MAX_SLOTS", "4")
    plan = planned_item(quantity=2)
    plan["teaching_arrangement"]["question_blueprint"] = [
        {"group": f"B3-EX-{index:02d}", "question_form": "constructed_response", "quantity": 1}
        for index in range(1, 3)
    ]
    calls = []

    def generation_with_sources(*args, **kwargs):
        slots = kwargs["data"]["output_batch"]["slots"]
        calls.append(slots)
        items = []
        for slot in reversed(slots):
            item = item_for(slot, len(items) + 1)
            item["blueprint_id"] = slot["blueprint_id"]
            item["difficulty_basis"] = {
                "prerequisites": ["synthetic prerequisite"],
                "cognitive_operations": ["construct a route"],
                "nonroutine_operations": ["select a non-routine route"],
                "concept_interactions": ["combine two concepts"],
                "dependency_depth": 3,
                "rationale": "the item requires a multi-step construction",
            }
            items.append(item)
        return {"items": items}, {
            "call_id": "blueprint-id-batch", "request_hash": "blueprint-id-hash",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "usage_source": "provider"},
        }, {"calls": [], "receipts": []}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    items, body, _, audit, _ = generate_batched_item_unit(
        "run", "worker", 1, {"plan": {}, "execution_policy": {}}, plan,
        messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
    )
    assert [slot["blueprint_id"] for call in calls for slot in call] == [
        "B3-EX-01", "B3-EX-02",
    ]
    assert [item["blueprint_id"] for item in items] == ["B3-EX-01", "B3-EX-02"]
    assert "[B3-EX-01]" not in body and "[B3-EX-02]" not in body
    assert "B3-EX-01" not in body and "B3-EX-02" not in body
    assert audit["coverage_assembly"]["status"] == "accepted"


def test_exercise_batches_defer_global_columns_and_sections_to_final_gate(monkeypatch):
    import app.v2.generation_tools as tools
    from app.v2.format_runtime import EXERCISE_LAYOUT

    monkeypatch.setenv("AIEDU_BATCH_MAX_SLOTS", "1")
    plan = planned_item(quantity=2)
    plan["format_contract"] = EXERCISE_LAYOUT
    plan["source_sections"] = ["chapter-a"]
    plan["teaching_arrangement"]["question_blueprint"] = [
        {"question_type": "判断题", "quantity": 1},
        {"question_type": "基础概念题", "quantity": 1},
    ]
    calls = []

    def exercise_schema():
        return {"items": [{
            "question_type": "判断题|基础概念题",
            "stem_markdown": "string",
            "source_sections": ["chapter-a"],
            "answer": {"final": "string", "reasoning": "string", "display_reasoning": ""},
        }]}

    def generation_with_sources(*args, **kwargs):
        slots = kwargs["data"]["output_batch"]["slots"]
        calls.append(slots)
        slot = slots[0]
        return {"items": [{
            "slot_id": slot["slot_id"],
            "question_type": slot["question_type"],
            "stem_markdown": f"合成练习 {len(calls)}",
            "source_sections": ["chapter-a"],
            "answer": {"final": "合成答案", "reasoning": "合成检查推理", "display_reasoning": ""},
        }]}, {
            "call_id": f"exercise-{len(calls)}", "request_hash": f"exercise-hash-{len(calls)}",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "usage_source": "provider"},
        }, {"calls": [], "receipts": []}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    items, _, _, audit, _ = generate_batched_item_unit(
        "run", "worker", 1, {"plan": {}, "execution_policy": {}}, plan,
        messages(), exercise_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
    )
    assert [call[0]["question_type"] for call in calls] == ["判断题", "基础概念题"]
    assert [item["question_type"] for item in items] == ["判断题", "基础概念题"]
    assert audit["coverage_assembly"]["status"] == "accepted"

def test_legacy_direct_bc_uses_explicit_raw_request_quantity(monkeypatch):
    import app.v2.generation_tools as tools

    calls = []

    def generation_with_sources(*args, **kwargs):
        slots = kwargs["data"]["output_batch"]["slots"]
        calls.append(slots)
        return {"items": [item_for(slot, index + 1) for index, slot in enumerate(slots)]}, {
            "call_id": f"legacy-{len(calls)}", "request_hash": f"legacy-hash-{len(calls)}",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "usage_source": "provider"},
        }, {}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    plan = planned_item(quantity=5)
    plan["teaching_arrangement"].pop("quantity")
    items, _, _, _, _ = generate_batched_item_unit(
        "run", "worker", 1,
        {"plan": {}, "execution_policy": {}, "context": {"raw_input": "只生成2道解答题。"}},
        plan, messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
    )
    assert len(items) == 2
    assert [slot["slot_id"] for call in calls for slot in call] == [
        "unit-batch:item:0001", "unit-batch:item:0002"
    ]
