"""S1 P02. Measure the provider envelope independently of the billing ledger."""
import json
from types import SimpleNamespace

import httpx
import pytest

from test_response_contract_wire import _create_fixture_run
from test_t23_recovery import offline_provider


def test_example_is_not_an_array_cardinality_constraint():
    from app.v2.model_contracts import normalize_json_schema
    from app.v2.contract_runtime import validate_json_schema, ContractValidationError
    schema = normalize_json_schema({"items": [{"id": "string"}], "optional?": None})
    assert normalize_json_schema(schema) == schema
    validate_json_schema({"items": []}, schema)
    validate_json_schema({"items": [{"id": "x"}] * 2, "optional": None}, schema)
    for invalid in ({}, {"items": None}, {"items": {}}, {"items": [], "optional": False}):
        with pytest.raises(ContractValidationError):
            validate_json_schema(invalid, schema)
    explicit = {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"enum": [1, 2]}}
    for invalid in ([], [1, 1], [3]):
        with pytest.raises(ContractValidationError):
            validate_json_schema(invalid, normalize_json_schema(explicit))


@pytest.mark.parametrize("mode", ["text", "json_object", "strict_json_schema"])
def test_capacity_is_bound_to_wire_bytes(client, offline_provider, monkeypatch, mode):
    from app.v2 import inference
    from app.v2.contracts import DomainError
    from app.v2.runtime import write, load
    from app.v2.storage import CallDispatch
    monkeypatch.setenv("AIEDU_STRUCTURED_CONTRACT_V2", "0" if mode == "text" else "1")
    monkeypatch.setenv("AIEDU_STRUCTURED_CONTRACT_MODE", "" if mode == "text" else mode)
    capacity = dict(context_tokens=100000, max_output_tokens=1, safety_margin_tokens=7,
                    estimate_method="fixture", source_uri_or_config="fixture", output_limit_parameter="max_tokens")
    monkeypatch.setattr(inference, "get_capacity", lambda *args: capacity)
    _, run, lease, state = _create_fixture_run(monkeypatch)
    profile = SimpleNamespace(llm_model="fixture", llm_base_url="https://fixture.invalid/v1",
                              llm_api_key="fixture", llm_timeout=2, llm_json_mode=mode != "text",
                              llm_supports_json_object=mode != "text", llm_supports_json_schema=True,
                              llm_supports_strict_schema=True)
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"body":"ok"}'},
                                                      "finish_reason": "stop"}], "usage": {"total_tokens": 2}})

    monkeypatch.setattr(inference.httpx, "post", post)

    def invoke(uid):
        return inference.invoke(run["run_id"], "fixture", lease["epoch"], state, stage="generating",
                                unit_id=uid, data={"topic": "校验", "history": ["first"]},
                                system="Produce a tutorial", output_schema={"body": "string"}, profile=profile)

    _, audit = invoke("one")
    payload = sent[0]
    wire_bytes = len(httpx.Request("POST", "https://fixture.invalid", json=payload).content)
    assert payload["messages"][0]["content"].count("OUTPUT RESPONSE CONTRACT") == int(mode != "strict_json_schema")
    assert ("response_format" in payload) == (mode != "text")
    with write() as db:
        estimate = load(db.get(CallDispatch, audit["call_id"]).request_json)["capacity"]
    assert estimate["estimated_input_tokens"] == wire_bytes + 7
    capacity["context_tokens"] = wire_bytes + 8
    invoke("two")
    capacity["context_tokens"] -= 1
    with pytest.raises(DomainError, match="CALL_CAPACITY_EXCEEDED"):
        invoke("three")
    capacity.clear()
    with pytest.raises(DomainError, match="CAPACITY_UNKNOWN"):
        invoke("four")
    with write() as db:
        assert db.query(CallDispatch).count() == len(sent) == 2


def _stages():
    import ast
    from pathlib import Path
    from app.v2.model_contracts import STAGE_CONTRACTS
    stages = set(STAGE_CONTRACTS)
    for filename in (Path(__file__).parents[1] / "app/v2").rglob("*.py"):
        for expr in ast.walk(ast.parse(filename.read_text(encoding="utf-8-sig"))):
            if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "invoke":
                for key in expr.keywords:
                    if key.arg == "stage" and isinstance(key.value, ast.Constant):
                        stages.add(key.value.value)
    stages.update(["understanding", "training_b", "training_c", "synthesis_generating",
                   "synthesis_repairing", "synthesis_reviewing", "synthesis_rubric_reviewing",
                   "synthesis_rubric_contract_correcting", "research_screening", "research_scope_review_unit_0_batch_0",
                   "generating_content_block_source_continuation"])
    return sorted(stages)


@pytest.mark.parametrize("mode", ["text", "json_object", "strict_json_schema"])
def test_stage_wire_matrix(client, offline_provider, monkeypatch, mode):
    """Exercise inference + durable dispatch. Business entry tests exercise the actual stage builders."""
    from app.v2 import inference
    from app.v2.contract_runtime import resolve_contract_for_stage, ContractValidationError
    from app.v2.contracts import DomainError, canonical
    from app.v2.runtime import write, load
    from app.v2.storage import CallDispatch
    monkeypatch.setenv("AIEDU_STRUCTURED_CONTRACT_V2", "0" if mode == "text" else "1")
    monkeypatch.setenv("AIEDU_STRUCTURED_CONTRACT_MODE", "" if mode == "text" else mode)
    _, run, lease, state = _create_fixture_run(monkeypatch)
    profile = offline_provider
    profile.llm_api_key = "fixture"
    profile.llm_timeout = 1
    profile.llm_json_mode = mode != "text"
    profile.llm_supports_json_object = mode != "text"
    profile.llm_supports_json_schema = profile.llm_supports_strict_schema = True
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"rows":[]}'},
                                                      "finish_reason": "stop"}], "usage": {"total_tokens": 2}})

    monkeypatch.setattr(inference.httpx, "post", post)
    stages = _stages()
    for stage in stages:
        schema = {"rows": [{"id": "string"}]}
        data = {"items": [{"item_id": "a", "fields": {"stem_markdown": "fixture"}}],
                "requests": [{"request_id": "r", "item_id": "a", "check_id": "x",
                              "criterion": {"clauses": {"c": "test"}}}], "fields": {"unit:body": "body"}}
        if stage == "item_correctness_contract_correcting":
            data = {"original_task": data, "previous_output_untrusted": {}, "output_schema": schema,
                    "maximum_calls": 1, "method_version": "correctness-only-contract-correction.v1",
                    "validation_error": {"code": "ITEM_CORRECTNESS_CONTRACT_INVALID"}}
        contract = resolve_contract_for_stage(stage, data=data, legacy_schema=schema)
        valid = True
        if contract:
            try:
                contract.validate_output({"rows": []})
            except ContractValidationError:
                valid = False
        try:
            output, audit = inference.invoke(run["run_id"], "fixture", lease["epoch"], state,
                stage=stage, unit_id=stage, data=data, system="Inspect supplied fixtures",
                output_schema=schema, profile=profile)
        except DomainError as exc:
            assert not valid and exc.details.get("failure_code") == "OUTPUT_SCHEMA_MISMATCH", (stage, exc.code)
        else:
            assert valid and output == {"rows": []}
        payload = sent[-1]
        rendered = canonical(contract.output_schema if contract else schema).decode()
        assert payload["messages"][0]["content"].count(rendered) == int(mode != "strict_json_schema")
        if mode == "strict_json_schema":
            assert payload["response_format"]["json_schema"]["schema"] == contract.output_schema
        elif mode == "text":
            assert "response_format" not in payload
        else:
            assert payload["response_format"] == {"type": "json_object"}
    with write() as db:
        calls = db.query(CallDispatch).all()
        assert len(calls) == len(stages) == len(sent)
        assert {load(call.manifest_json)["stage"] for call in calls} == set(stages)
        assert all(call.status == "settled" and call.result_blob_hash for call in calls)
