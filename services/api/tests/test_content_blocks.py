"""Non-item B generation is section-bound and coverage-gated."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.v2.contracts import DomainError
from app.v2.worker import content_blocks_enabled, generate_blocked_content_unit


def planned():
    return {
        "unit_id": "unit-content",
        "title": "合成教程",
        "artifact_role": "chapter",
        "format_contract": "adaptive.layout.v1",
        "required_sections": ["核心概念", "方法示例"],
        "summary_heading": "章末小结",
    }


def messages():
    return [
        {"role": "system", "content": "Write learner content as JSON."},
        {"role": "user", "content": json.dumps({"unit": "synthetic"}, ensure_ascii=False, sort_keys=True)},
    ]


def output_schema():
    return {"body": "string"}


def test_content_blocks_cover_each_frozen_section_in_order(monkeypatch):
    import app.v2.generation_tools as tools

    calls = []

    def generation_with_sources(*args, **kwargs):
        block = kwargs["data"]["output_block"]
        calls.append(block)
        body = f"### {block['section_id']}\n\n合成正文 {len(calls)}。"
        return {
            "unit_id": block["unit_id"], "block_id": block["block_id"], "body": body,
            "knowledge_bindings": [{"id": f"k{len(calls)}", "quote": "合成正文"}],
        }, {
            "call_id": f"block-{len(calls)}", "request_hash": f"hash-{len(calls)}",
            "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5, "usage_source": "provider"},
        }, {"calls": [{"call_id": f"block-{len(calls)}"}]}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    body, execution, knowledge, audit, trace = generate_blocked_content_unit(
        "run", "worker", 1, {"plan": {}, "execution_policy": {}}, planned(),
        messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
    )
    assert [call["section_id"] for call in calls] == ["核心概念", "方法示例", "章末小结"]
    assert body.index("### 核心概念") < body.index("### 方法示例") < body.index("### 章末小结")
    assert execution is None
    assert len(knowledge) == 3
    assert audit["usage"]["total_tokens"] == 15
    assert audit["coverage_assembly"]["status"] == "accepted"
    assert audit["coverage_assembly"]["final"] is False
    assert trace["method_version"] == "content-block-traces.v1"


def test_missing_frozen_section_is_rejected(monkeypatch):
    import app.v2.generation_tools as tools

    def generation_with_sources(*args, **kwargs):
        block = kwargs["data"]["output_block"]
        return {
            "unit_id": block["unit_id"], "block_id": block["block_id"],
            "body": "### 其他小节\n\n不符合覆盖要求。",
        }, {"call_id": "bad", "request_hash": "bad"}, {}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    with pytest.raises(DomainError) as exc:
        generate_blocked_content_unit(
            "run", "worker", 1, {"plan": {}, "execution_policy": {}}, planned(),
            messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
        )
    assert exc.value.code == "CONTENT_BLOCK_SECTION_MISSING"


def test_block_identity_must_be_exact(monkeypatch):
    import app.v2.generation_tools as tools

    def generation_with_sources(*args, **kwargs):
        block = kwargs["data"]["output_block"]
        return {
            "unit_id": block["unit_id"], "block_id": "wrong-id",
            "body": f"### {block['section_id']}\n\n正文。",
        }, {"call_id": "bad", "request_hash": "bad"}, {}

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    with pytest.raises(DomainError) as exc:
        generate_blocked_content_unit(
            "run", "worker", 1, {"plan": {}, "execution_policy": {}}, planned(),
            messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
        )
    assert exc.value.code == "OUTPUT_IDENTITY_INVALID"


def test_single_section_length_exhaustion_never_returns_a_body(monkeypatch):
    import app.v2.generation_tools as tools

    calls = []

    def generation_with_sources(*args, **kwargs):
        calls.append(kwargs["data"]["output_block"]["block_id"])
        raise DomainError(
            "PROVIDER_CALL_FAILED", 502, call_id="length-call",
            failure_code="PROVIDER_OUTPUT_INVALID_OR_TRUNCATED",
            failure_diagnostics={"finish_reason": "length", "validation_reason": "OUTPUT_LENGTH_LIMIT"},
            usage={"prompt_tokens": 1, "completion_tokens": 0, "total_tokens": 1, "usage_source": "provider"},
        )

    monkeypatch.setattr(tools, "generation_with_sources", generation_with_sources)
    with pytest.raises(DomainError) as exc:
        generate_blocked_content_unit(
            "run", "worker", 1, {"plan": {}, "execution_policy": {}}, planned(),
            messages(), output_schema(), {"entries": []}, SimpleNamespace(llm_model="fixture"), None,
        )
    assert exc.value.code == "OUTPUT_TRUNCATED_MINIMUM_CONTENT_BLOCK_EXHAUSTED"
    assert len(calls) == 1


def test_content_block_flag_defaults_off_and_enforce_mode_activates(monkeypatch):
    monkeypatch.delenv("AIEDU_STRUCTURAL_RUN_MODE", raising=False)
    monkeypatch.delenv("AIEDU_CONTENT_BLOCKS_V1", raising=False)
    assert content_blocks_enabled() is False
    monkeypatch.setenv("AIEDU_STRUCTURAL_RUN_MODE", "enforce")
    assert content_blocks_enabled() is True
