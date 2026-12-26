from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.v2.contracts import DomainError, sha
from app.v2.quality import compile_plan, normalize_quality_layers
from app.v2.quality_suite import CORRECTNESS_ONLY_V1, normalize_quality_profile


pytestmark = pytest.mark.usefixtures("client")

TASK = {
    "title": "item correctness",
    "raw_input": "generate exercises",
    "task_intent": {},
    "spec_bindings": [{"artifact_role": "exercise", "scene": "exercise"}],
    "subject_bindings": [{"domain_key": "math_logic"}],
    "requested_artifacts": ["exercise"],
}


def fixture_state(items):
    body = "\n\n".join(
        f"{item['stem_markdown']}\n\n{item['answer']['final']}\n\n{item['answer']['reasoning']}"
        for item in items
    )
    unit = {
        "unit_id": "unit-1",
        "artifact_role": "exercise",
        "body": body,
        "content_hash": sha(body),
        "items": items,
    }
    profile = normalize_quality_profile(CORRECTNESS_ONLY_V1)
    plan = compile_plan(
        deepcopy(TASK),
        quality_layers=normalize_quality_layers({
            "correctness": True,
            "completeness": False,
            "quality_specific": False,
        }),
        quality_profile=profile,
    )
    state = {
        "quality_profile": profile,
        "execution_policy": {
            "criterion_assessment": False,
            "quality_profile": profile,
        },
        "context": {
            "domain_key": "math_logic",
            "raw_input": TASK["raw_input"],
            "hard_constraints": [],
            "spec_bindings": [],
            "material_ids": [],
        },
        "plan": {
            "units": [{"unit_id": "unit-1", "required": True, "material_chunk_ids": []}],
        },
        "check_plan": plan,
    }
    return state, [unit]


def patch_contract(monkeypatch):
    from app.v2.quality_suite import correctness_only_v1

    monkeypatch.setattr(correctness_only_v1, "SYSTEM_PROMPT", "fixture prompt")
    monkeypatch.setattr(correctness_only_v1, "OUTPUT_SCHEMA", {"items": "fixture"})
    monkeypatch.setattr(correctness_only_v1, "for_role", lambda *args, **kwargs: object())
    return correctness_only_v1


def test_plan_contains_only_generated_item_correctness():
    state, _ = fixture_state([])
    assert [row["item_id"] for row in state["check_plan"]["check_items"]] == ["Q.item_correctness"]
    assert state["check_plan"]["derivation_contract"]["enabled"] is False


def test_all_items_reviewed_without_errors_signs_correctness_only_pass(monkeypatch):
    module = patch_contract(monkeypatch)
    items = [{
        "item_id": "i1",
        "stem_markdown": "1+1=?",
        "answer": {"final": "2", "reasoning": "1+1=2"},
    }]
    state, units = fixture_state(items)
    monkeypatch.setattr(module, "invoke", lambda *args, **kwargs: ({
        "items": [{
            "item_id": "i1",
            "result": "correct",
            "field": "",
            "quote": "",
            "claim": "",
            "required_change": "",
        }]
    }, {"call_id": "c1", "request_hash": "h1"}))
    report = module.evaluate("r", "w", 0, state, units, "v1")
    assert report["tqi_verdict"] == "pass"
    assert report["quality_status"] == "passed"
    assert report["calibration_status"] == "not_calibrated"
    assert report["checks"][0]["result"] == "satisfied"
    assert report["item_correctness"]["professional_certification"] is False
    from app.v2.delivery import delivery_decision
    decision = delivery_decision(report, state["check_plan"], profile_binding_current=True)
    assert decision["final_allowed"] is True
    assert decision["hard_blockers"] == []


def test_concrete_item_error_is_bound_for_directive_repair(monkeypatch):
    module = patch_contract(monkeypatch)
    items = [{
        "item_id": "i1",
        "stem_markdown": "2+2=?",
        "answer": {"final": "5", "reasoning": "2+2=5"},
    }]
    state, units = fixture_state(items)
    monkeypatch.setattr(module, "invoke", lambda *args, **kwargs: ({
        "items": [{
            "item_id": "i1",
            "result": "incorrect",
            "field": "answer.final",
            "quote": "5",
            "claim": "final answer is incorrect",
            "required_change": "replace the final answer with 4",
        }]
    }, {"call_id": "c1", "request_hash": "h1"}))
    report = module.evaluate("r", "w", 0, state, units, "v1")
    assert report["tqi_verdict"] == "needs_repair"
    assert report["quality_status"] == "failed"
    assert report["checks"][0]["result"] == "violated"
    finding = report["findings"][0]
    assert finding["category"] == "item_correctness"
    assert finding["suggested_fix"] == "replace the final answer with 4"
    assert finding["acceptance_assertion"]["item_id"] == "i1"
    assert finding["acceptance_assertion"]["method"] == report["checks"][0]["method_version"]
    directive = report["item_correctness"]["repair_directives"][0]
    assert directive["finding_id"] == finding["finding_id"]
    assert directive["target"]["item_ordinal"] == 1
    assert directive["change_mode"] == "whole_item"
    assert "answer.final" not in directive["forbidden_changes"]
    assert "stem_markdown" in directive["forbidden_changes"]
    assert {"item_count", "unit_title", "unrelated_items"} <= set(
        directive["forbidden_changes"])
    from app.v2.optimization import correctness_package
    from app.v2.repair_directives import normalize_directives
    version = SimpleNamespace(id="v1", content_hash=units[0]["content_hash"])
    package = correctness_package(state, version, units, report["findings"])
    _, normalized = normalize_directives(package)
    assert normalized[0] == directive


def test_missing_item_result_is_repaired_once_without_signing_final(monkeypatch):
    module = patch_contract(monkeypatch)
    items = [{
        "item_id": "i1",
        "stem_markdown": "3+3=?",
        "answer": {"final": "6", "reasoning": "3+3=6"},
    }]
    state, units = fixture_state(items)
    calls = []
    def invoke(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {"items": []}, {"call_id": "c1", "request_hash": "h1"}
        assert kwargs["stage"] == "item_correctness_contract_correcting"
        assert kwargs["data"]["validation_error"]["code"] == "ITEM_CORRECTNESS_CONTRACT_INVALID"
        return {"items": [{
            "item_id": "i1", "result": "undecidable", "field": "", "quote": "",
            "claim": "", "required_change": "",
        }]}, {"call_id": "c2", "request_hash": "h2"}
    monkeypatch.setattr(module, "invoke", invoke)
    report = module.evaluate("r", "w", 0, state, units, "v1")
    assert len(calls) == 2
    assert report["tqi_verdict"] == "blocked"
    assert report["quality_status"] == "needs_review"
    assert report["checks"][0]["result"] == "undecidable"
    trace = report["item_correctness"]["traces"][0]
    assert trace["call_id"] == "c2"
    assert trace["contract_correction"]["initial_call_id"] == "c1"


def test_repeated_invalid_item_result_fails_closed_after_one_correction(monkeypatch):
    module = patch_contract(monkeypatch)
    items = [{
        "item_id": "i1",
        "stem_markdown": "3+3=?",
        "answer": {"final": "6", "reasoning": "3+3=6"},
    }]
    state, units = fixture_state(items)
    monkeypatch.setattr(module, "invoke", lambda *args, **kwargs: ({
        "items": []
    }, {"call_id": kwargs.get("stage"), "request_hash": "h"}))
    with pytest.raises(DomainError, match="ITEM_CORRECTNESS_CORRECTION_INVALID"):
        module.evaluate("r", "w", 0, state, units, "v1")


def test_correction_restores_only_omitted_item_ids_from_unique_previous_order(monkeypatch):
    module = patch_contract(monkeypatch)
    items = [{
        "item_id": "i1",
        "stem_markdown": "2+2=?",
        "answer": {"final": "5", "reasoning": "2+2=5"},
    }]
    state, units = fixture_state(items)
    calls = []
    def invoke(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {"items": [{
                "item_id": "i1", "result": "incorrect", "field": "answer.final",
                "quote": "not a literal substring", "claim": "final answer is wrong",
                "required_change": "replace 5 with 4",
            }]}, {"call_id": "c1", "request_hash": "h1"}
        assert kwargs["stage"] == "item_correctness_contract_correcting"
        return {"items": [{
            "result": "incorrect", "field": "answer.final", "quote": "5",
            "claim": "final answer is wrong", "required_change": "replace 5 with 4",
        }]}, {"call_id": "c2", "request_hash": "h2"}
    monkeypatch.setattr(module, "invoke", invoke)
    report = module.evaluate("r", "w", 0, state, units, "v1")
    assert len(calls) == 2
    assert report["tqi_verdict"] == "needs_repair"
    assert report["checks"][0]["result"] == "violated"
    assert report["findings"][0]["location"]["field"] == "answer.final"
    trace = report["item_correctness"]["traces"][0]
    restoration = trace["contract_correction"]["item_id_positional_restoration"]
    assert restoration["count"] == 1 and restoration["item_ids"] == ["i1"]
    assert trace["call_id"] == "c2"


def test_structured_answer_error_binds_when_answer_is_not_rendered_in_unit_body(monkeypatch):
    module = patch_contract(monkeypatch)
    items = [{
        "item_id": "i1",
        "stem_markdown": "2+2=?",
        "answer": {"final": "5", "reasoning": "2+2=5"},
    }]
    state, units = fixture_state(items)
    units[0]["body"] = "2+2=?"
    units[0]["content_hash"] = sha(units[0]["body"])
    monkeypatch.setattr(module, "invoke", lambda *args, **kwargs: ({
        "items": [{
            "item_id": "i1",
            "result": "incorrect",
            "field": "answer.reasoning",
            "quote": "2+2=5",
            "claim": "the reasoning has the wrong sum",
            "required_change": "replace the reasoning with 2+2=4",
        }]
    }, {"call_id": "c1", "request_hash": "h1"}))
    report = module.evaluate("r", "w", 0, state, units, "v1")
    finding = report["findings"][0]
    assert report["tqi_verdict"] == "needs_repair"
    assert finding["location"]["location_basis"] == "structured_item_field"
    assert finding["location"]["field"] == "answer.reasoning"
    assert finding["location"]["unit_hash"] == units[0]["content_hash"]
    assert report["item_correctness"]["repair_directives"][0]["finding_id"] == finding["finding_id"]
    from app.v2.optimization import optimization_trigger
    trigger = optimization_trigger(
        state["check_plan"], report, units=units, version_id="v1")
    assert trigger["status"] == "repair"
    assert trigger["findings"][0]["finding_id"] == finding["finding_id"]


def test_non_item_content_is_not_applicable_without_a_model_call(monkeypatch):
    module = patch_contract(monkeypatch)
    state, units = fixture_state([])
    monkeypatch.setattr(module, "invoke", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("non-item content must not call the item checker")
    ))
    report = module.evaluate("r", "w", 0, state, units, "v1")
    assert report["tqi_verdict"] == "pass"
    assert report["quality_status"] == "passed"
    assert report["checks"][0]["result"] == "not_applicable"


def test_profile_without_approved_prompt_fails_closed(monkeypatch):
    module = patch_contract(monkeypatch)
    monkeypatch.setattr(module, "SYSTEM_PROMPT", None)
    state, units = fixture_state([])
    try:
        module.evaluate("r", "w", 0, state, units, "v1")
    except DomainError as exc:
        assert exc.code == "QUALITY_PROFILE_PROMPT_NOT_APPROVED"
    else:
        raise AssertionError("missing prompt must not produce a quality result")


def _strict_items():
    return [
        {
            "item_id": "a",
            "stem_markdown": "1+1=?",
            "answer": {"final": "2", "reasoning": "1+1=2"},
        },
        {
            "item_id": "b",
            "stem_markdown": "2+2=?",
            "answer": {"final": "5", "reasoning": "2+2=5"},
        },
    ]


def _result(result, field="", quote="", claim="", required_change=""):
    return {
        "result": result,
        "field": field,
        "quote": quote,
        "claim": claim,
        "required_change": required_change,
    }


def test_strict_rejects_reordered_rows_without_ids_and_never_restores_positionally(monkeypatch):
    module = patch_contract(monkeypatch)
    state, units = fixture_state(_strict_items())
    monkeypatch.setenv(module.STRICT_IDENTITY_ENV, "1")
    monkeypatch.setattr(
        module,
        "_restore_missing_item_ids",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("strict identity must never restore IDs by position")
        ),
    )
    calls = []

    def invoke(*args, **kwargs):
        calls.append(kwargs)
        return {
            "items": [
                _result(
                    "incorrect",
                    "answer.final",
                    "5",
                    "wrong final answer",
                    "replace with 4",
                ),
                _result("correct"),
            ]
        }, {"call_id": "c1", "request_hash": "h1"}

    monkeypatch.setattr(module, "invoke", invoke)
    with pytest.raises(DomainError) as exc:
        module.evaluate("r", "w", 0, state, units, "v1")
    assert exc.value.code == "OUTPUT_IDENTITY_MISSING"
    assert exc.value.details["stage_result"]["state"] == "schema_rejected"
    assert len(calls) == 1


def test_strict_id_keyed_results_bind_by_id_and_use_expanded_schema(monkeypatch):
    module = patch_contract(monkeypatch)
    state, units = fixture_state(_strict_items())
    monkeypatch.setenv(module.STRICT_IDENTITY_ENV, "1")
    calls = []

    def invoke(*args, **kwargs):
        calls.append(kwargs)
        return {
            "results": {
                "b": _result(
                    "incorrect",
                    "answer.final",
                    "5",
                    "wrong final answer",
                    "replace with 4",
                ),
                "a": _result("correct"),
            }
        }, {"call_id": "strict-call", "request_hash": "strict-request"}

    monkeypatch.setattr(module, "invoke", invoke)
    report = module.evaluate("r", "w", 0, state, units, "v1")

    assert len(calls) == 1
    schema = calls[0]["output_schema"]
    results = schema["properties"]["results"]
    assert results["required"] == ["a", "b"]
    assert results["minProperties"] == results["maxProperties"] == 2
    assert set(results["properties"]) == {"a", "b"}
    assert "STRICT IDENTITY CONTRACT" in calls[0]["system"]

    unit_rows = report["item_correctness"]["unit_results"][0]["items"]
    assert [entry["item_id"] for entry in unit_rows] == ["a", "b"]
    assert [entry["result"] for entry in unit_rows] == ["correct", "incorrect"]
    assert report["findings"][0]["acceptance_assertion"]["item_id"] == "b"
    assert report["item_correctness"]["identity_mode"] == "strict_id_keyed"
    trace = report["item_correctness"]["traces"][0]
    assert trace["identity_mode"] == "strict_id_keyed"
    assert trace["stage_result"]["state"] == "accepted"
    assert trace["stage_result"]["can_consume"] is True
    assert "contract_correction" not in trace


def test_strict_schema_mismatch_after_identity_is_typed(monkeypatch):
    module = patch_contract(monkeypatch)
    state, units = fixture_state(_strict_items())
    monkeypatch.setenv(module.STRICT_IDENTITY_ENV, "1")

    def invoke(*args, **kwargs):
        return {
            "results": {
                "a": {"result": "correct"},
                "b": _result("correct"),
            }
        }, {"call_id": "c1", "request_hash": "h1"}

    monkeypatch.setattr(module, "invoke", invoke)
    with pytest.raises(DomainError) as exc:
        module.evaluate("r", "w", 0, state, units, "v1")
    assert exc.value.code == "OUTPUT_SCHEMA_MISMATCH"
    assert exc.value.details["stage_result"]["state"] == "schema_rejected"


def test_strict_duplicate_id_is_typed_and_fails_without_correction(monkeypatch):
    module = patch_contract(monkeypatch)
    state, units = fixture_state(_strict_items())
    monkeypatch.setenv(module.STRICT_IDENTITY_ENV, "1")
    calls = []

    def invoke(*args, **kwargs):
        calls.append(kwargs)
        return {
            "items": [
                {"item_id": "a", **_result("correct")},
                {"item_id": "a", **_result("correct")},
                {"item_id": "b", **_result("correct")},
            ]
        }, {"call_id": "c1", "request_hash": "h1"}

    monkeypatch.setattr(module, "invoke", invoke)
    with pytest.raises(DomainError) as exc:
        module.evaluate("r", "w", 0, state, units, "v1")
    assert exc.value.code == "OUTPUT_IDENTITY_DUPLICATE"
    assert len(calls) == 1


def test_flag_off_keeps_legacy_correction_and_receipt_semantics(monkeypatch):
    module = patch_contract(monkeypatch)
    state, units = fixture_state([_strict_items()[1]])
    monkeypatch.delenv(module.STRICT_IDENTITY_ENV, raising=False)
    calls = []

    def invoke(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {"items": [{
                "item_id": "b",
                "result": "incorrect",
                "field": "answer.final",
                "quote": "not present",
                "claim": "wrong final answer",
                "required_change": "replace with 4",
            }]}, {"call_id": "c1", "request_hash": "h1"}
        return {"items": [{
            "result": "incorrect",
            "field": "answer.final",
            "quote": "5",
            "claim": "wrong final answer",
            "required_change": "replace with 4",
        }]}, {"call_id": "c2", "request_hash": "h2"}

    monkeypatch.setattr(module, "invoke", invoke)
    report = module.evaluate("r", "w", 0, state, units, "v1")
    assert len(calls) == 2
    trace = report["item_correctness"]["traces"][0]
    assert trace["call_id"] == "c2"
    assert trace["contract_correction"]["initial_call_id"] == "c1"
    assert trace["contract_correction"]["item_id_positional_restoration"]["item_ids"] == ["b"]
    assert "identity_mode" not in report["item_correctness"]

def test_legacy_restores_all_missing_item_ids_by_fixed_group_order():
    from app.v2.quality_suite.correctness_only_v1 import _restore_missing_item_ids

    candidate = {"items": [_result("correct"), _result("undecidable")]}
    source = {"items": [{"item_id": "a"}, {"item_id": "b"}]}
    restored, ids = _restore_missing_item_ids(candidate, source, ["a", "b"])
    assert ids == ["a", "b"]
    assert [row["item_id"] for row in restored["items"]] == ["a", "b"]


@pytest.mark.parametrize("fault", ["rewrite", "anonymous", "stale", "clean"])
def test_frozen_review_binding_and_partial_protection(monkeypatch, fault):
    module = patch_contract(monkeypatch)
    monkeypatch.delenv(module.STRICT_IDENTITY_ENV, raising=False)
    state, units = fixture_state(_strict_items())
    state["candidate_checkpoint_version"] = "aiedu.accepted-unit-checkpoint.v1"
    a, b = [dict(_result("correct"), item_id=k) for k in "ab"]
    initial = [a] if fault == "rewrite" else [a, dict(b, result="invalid")]
    corrected = [b, dict(a, result="undecidable")] if fault == "rewrite" else [_result("correct")] * 2
    if fault in ("anonymous", "stale"):
        corrected = [a, b] if fault == "stale" else [dict(a), dict(b)]
        if fault == "anonymous":
            for row in corrected:
                del row["item_id"]
    if fault == "stale":
        units[0]["body"] += "!"
    calls = iter([[b, a] if fault == "clean" else initial, corrected])
    monkeypatch.setattr(module, "invoke", lambda *args, **kwargs: ({"items": next(calls)}, {}))
    if fault == "clean":
        report = module.evaluate("r", "w", 0, state, units, "v2")
        trace = report["item_correctness"]["traces"][0]
        assert trace["version_id"] == "v2"
        assert trace["reviewed_hash"] == module.digest(units)
    else:
        with pytest.raises(DomainError):
            module.evaluate("r", "w", 0, state, units, "v2")
