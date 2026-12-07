"""Provider capability and wire-mode adapter tests; no network is used."""
from __future__ import annotations

from types import SimpleNamespace

import pytest


def profile(**overrides):
    values = {
        "llm_base_url": "https://provider.invalid/v1",
        "llm_api_key": "fixture-key",
        "llm_model": "fixture-model",
        "llm_timeout": 5,
        "llm_temperature": 0.2,
        "llm_json_mode": True,
        "llm_max_tokens": 128,
        "llm_thinking": None,
        "llm_reasoning_effort": None,
        "llm_read_timeout": None,
        "llm_model_family": "fixture",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_capabilities_require_explicit_evidence(monkeypatch):
    from app.llm.provider import provider_capabilities

    monkeypatch.delenv("AIEDU_STRUCTURED_STRICT_SCHEMA_CAPABLE", raising=False)
    default = provider_capabilities(profile())
    assert default.supports_json_object is True
    assert default.supports_json_schema is False
    assert default.supports_strict_schema is False

    explicit = provider_capabilities(profile(
        llm_supports_json_schema=True,
        llm_supports_strict_schema=True,
        llm_supports_id_keyed_map=True,
    ))
    assert explicit.supports_json_schema is True
    assert explicit.supports_strict_schema is True
    assert explicit.supports_id_keyed_map is True

    monkeypatch.setenv("AIEDU_STRUCTURED_STRICT_SCHEMA_CAPABLE", "1")
    env_declared = provider_capabilities(profile())
    assert env_declared.supports_json_schema is True
    assert env_declared.supports_strict_schema is True

    # An explicit profile denial wins over the operator-wide declaration.
    denied = provider_capabilities(profile(
        llm_supports_json_schema=False,
        llm_supports_strict_schema=False,
    ))
    assert denied.supports_strict_schema is False


def test_response_format_for_three_modes_and_unsupported_dispatch():
    from app.llm.provider import (
        ProviderCapabilityError,
        response_format_for_mode,
    )

    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
              "additionalProperties": False}
    strict = response_format_for_mode(
        "strict_json_schema", contract_id="c.item_correctness.v1", schema=schema,
        profile=profile(llm_supports_json_schema=True, llm_supports_strict_schema=True),
    )
    assert strict == {
        "type": "json_schema",
        "json_schema": {
            "name": "c_item_correctness_v1",
            "strict": True,
            "schema": schema,
        },
    }
    assert response_format_for_mode(
        "json_object", contract_id="c.item_correctness.v1", schema=schema,
        profile=profile(llm_supports_json_object=True),
    ) == {"type": "json_object"}
    assert response_format_for_mode(
        "text", contract_id="c.item_correctness.v1", schema=schema,
        profile=profile(llm_supports_json_object=False),
    ) is None
    with pytest.raises(ProviderCapabilityError) as error:
        response_format_for_mode(
            "strict_json_schema", contract_id="c.item_correctness.v1", schema=schema,
            profile=profile(llm_supports_json_schema=False, llm_supports_strict_schema=False),
        )
    assert error.value.code == "CONTRACT_PROVIDER_CAPABILITY_UNSUPPORTED"


def test_openai_compatible_provider_sends_strict_and_json_object_formats(monkeypatch):
    from app.llm import provider as provider_module

    payloads = []

    def post(url, **kwargs):
        payloads.append(kwargs["json"])
        return provider_module.httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        })

    monkeypatch.setattr(provider_module.httpx, "post", post)
    instance = provider_module.OpenAICompatibleProvider(profile())
    strict = {
        "type": "json_schema",
        "json_schema": {"name": "fixture", "strict": True,
                        "schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    }
    result, _, usage = instance.complete_json("Return JSON.", '{"input":true}', response_format=strict)
    assert result == {"ok": True}
    assert usage["total_tokens"] == 5
    assert payloads[-1]["response_format"] == strict

    obj = {"type": "json_object"}
    instance.complete_json("Return JSON.", '{"input":true}', response_format=obj)
    assert payloads[-1]["response_format"] == obj


def test_audited_provider_sends_selected_response_format(monkeypatch):
    from app.v2 import inference as inference_module

    captured = []

    def post(url, **kwargs):
        captured.append(kwargs["json"])
        return inference_module.httpx.Response(200, json={
            "id": "fixture-request",
            "choices": [{"finish_reason": "stop", "message": {"content": '{"items":[]}'}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
        })

    monkeypatch.setattr(inference_module.httpx, "post", post)
    instance = inference_module.AuditedProvider(profile(llm_output_limit_parameter="max_tokens"))
    strict = {
        "type": "json_schema",
        "json_schema": {"name": "fixture", "strict": True,
                        "schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    }
    output, _, _ = instance.complete_json("Return JSON.", "{}", response_format=strict)
    assert output == {"items": []}
    assert captured[-1]["response_format"] == strict


def test_complete_text_never_emits_a_json_response_format(monkeypatch):
    from app.llm import provider as provider_module

    payloads = []

    def post(url, **kwargs):
        payloads.append(kwargs["json"])
        return provider_module.httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": " plain text "}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    monkeypatch.setattr(provider_module.httpx, "post", post)
    instance = provider_module.OpenAICompatibleProvider(profile())
    text, _, _ = instance.complete_text("Write text.", "input")
    assert text == "plain text"
    assert "response_format" not in payloads[-1]
