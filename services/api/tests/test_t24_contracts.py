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
