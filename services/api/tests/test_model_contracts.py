"""Offline contract registry, validation and projection tests."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.v2.contract_runtime import (
    ContractValidationError,
    append_schema_once,
    compile_contract,
    project_user_data,
    validate_json_schema,
)
from app.v2.model_contracts import (
    EXPECTED_INVOKE_SITE_COUNT,
    INVOKE_SITE_CONTRACTS,
    REGISTRY,
    build_contract,
    canonical_json,
    normalize_json_schema,
    registry_inventory,
    schema_hash,
    stage_contract_id,
)


def test_registry_stable_hash_and_priority_contracts_are_materialized():
    inventory = registry_inventory()
    by_id = {row["contract_id"]: row for row in inventory}
    for contract_id in (
        "a1.blueprint_planning.v1",
        "a.task_intent.v1",
        "a.task_intent_contract_correction.v1",
        "a.teaching_arrangement.v1",
        "a.teaching_arrangement_contract_correction.v1",
        "b.generating.v1",
        "b.generating_batch_correction.v1",
        "c.item_correctness.v1",
        "c.criterion_assessing.v1",
        "c.difficulty_reviewing.v1",
    ):
        assert contract_id in by_id
        assert by_id[contract_id]["schema_hash"].startswith("sha256:")
    first, _ = build_contract("c.item_correctness.v1", provider_mode="json_object")
    second, _ = build_contract("c.item_correctness.v1", provider_mode="json_object")
    assert first == second
    assert first.schema_hash == second.schema_hash


def test_validate_json_schema_required_enum_const_ranges_and_extra_fields():
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["item_id", "result", "score", "mode", "quote"],
        "properties": {
            "item_id": {"type": "string", "minLength": 1, "maxLength": 8},
            "result": {"enum": ["correct", "incorrect"]},
            "score": {"type": "number", "minimum": 0, "maximum": 1},
            "mode": {"const": "strict"},
            "quote": {"type": "string", "pattern": "^[a-z]+$"},
        },
    }
    validate_json_schema(
        {"item_id": "a1", "result": "correct", "score": 1, "mode": "strict", "quote": "abc"},
        schema,
    )
    cases = [
        {"result": "correct", "score": 1, "mode": "strict", "quote": "abc"},
        {"item_id": "a1", "result": "unknown", "score": 1, "mode": "strict", "quote": "abc"},
        {"item_id": "a1", "result": "correct", "score": 2, "mode": "strict", "quote": "abc"},
        {"item_id": "a1", "result": "correct", "score": 1, "mode": "other", "quote": "abc"},
        {"item_id": "a1", "result": "correct", "score": 1, "mode": "strict", "quote": "ABC"},
        {"item_id": "a1", "result": "correct", "score": 1, "mode": "strict", "quote": "abc", "extra": True},
    ]
    for value in cases:
        with pytest.raises(ContractValidationError):
            validate_json_schema(value, schema)


def test_legacy_example_schema_is_materialized_not_sent_as_placeholder_map():
    legacy = {"items": [{"item_id": "string", "result": "correct|incorrect", "optional?": "string"}]}
    schema = normalize_json_schema(legacy)
    assert schema["type"] == "object"
    assert schema["properties"]["items"]["type"] == "array"
    assert schema["properties"]["items"]["items"]["properties"]["result"] == {
        "enum": ["correct", "incorrect"]
    }
    assert "optional" not in schema["properties"]["items"]["items"].get("required", [])
    assert canonical_json(normalize_json_schema(legacy)) == canonical_json(schema)
    assert schema_hash(schema).startswith("sha256:")


def test_a1_and_correctness_contracts_schema_validate_outputs():
    a1 = compile_contract("a1.blueprint_planning.v1", provider_mode="json_object")
    assert "$defs" in a1.output_schema
    with pytest.raises(ContractValidationError, match="provider output"):
        a1.validate_output({"blueprint": {}})

    correctness = compile_contract("c.item_correctness.v1", provider_mode="json_object")
    correctness.validate_output({"items": []})
    correctness.validate_output({
        "items": [{
            "item_id": "item-1",
            "result": "incorrect",
            "field": "answer.final",
            "quote": "2",
            "claim": "the answer is 3",
            "required_change": "correct it to 3",
        }]
    })
    with pytest.raises(ContractValidationError) as error:
        correctness.validate_output({
            "items": [{
                "item_id": "item-1",
                "result": "maybe",
                "field": "",
                "quote": "",
                "claim": "",
                "required_change": "",
            }]
        })
    assert error.value.code == "OUTPUT_SCHEMA_MISMATCH"


def test_correctness_contract_preserves_request_bound_strict_identity_schema():
    from app.v2.identity_contract import build_id_keyed_schema

    dynamic = build_id_keyed_schema(
        ["item-a", "item-b"],
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["result", "field", "quote", "claim", "required_change"],
            "properties": {
                "result": {"enum": ["correct", "incorrect", "undecidable"]},
                "field": {"enum": ["", "stem_markdown", "answer.final", "answer.reasoning"]},
                "quote": {"type": "string"},
                "claim": {"type": "string"},
                "required_change": {"type": "string"},
            },
        },
    )
    contract = compile_contract(
        "c.item_correctness.v1",
        provider_mode="json_object",
        legacy_schema=dynamic,
    )
    assert contract.variant == "request_bound"
    assert set(contract.output_schema["properties"]["results"]["required"]) == {"item-a", "item-b"}
    contract.validate_output({"results": {
        "item-a": {"result": "correct", "field": "", "quote": "", "claim": "", "required_change": ""},
        "item-b": {"result": "undecidable", "field": "", "quote": "", "claim": "", "required_change": ""},
    }})
    with pytest.raises(ContractValidationError):
        contract.validate_output({"items": []})

def test_nested_schema_defs_are_lifted_for_root_refs():
    nested = {
        "type": "object",
        "additionalProperties": False,
        "required": ["node"],
        "properties": {"node": {"$ref": "#/$defs/Node"}},
        "$defs": {
            "Node": {
                "type": "object",
                "additionalProperties": False,
                "required": ["value"],
                "properties": {"value": {"type": "string", "minLength": 1}},
            }
        },
    }
    normalized = normalize_json_schema({"payload": nested})
    assert "$defs" in normalized
    assert "$defs" not in normalized["properties"]["payload"]
    validate_json_schema({"payload": {"node": {"value": "ok"}}}, normalized)
    with pytest.raises(ContractValidationError):
        validate_json_schema({"payload": {"node": {"value": ""}}}, normalized)


def test_nested_defs_are_lifted_from_an_already_recognized_schema():
    schema = {
        "type": "object",
        "additionalProperties": True,
        "properties": {
            "payload": {
                "type": "object",
                "additionalProperties": False,
                "required": ["node"],
                "properties": {"node": {"$ref": "#/$defs/Node"}},
                "$defs": {
                    "Node": {
                        "type": "object",
                        "required": ["value"],
                        "properties": {"value": {"type": "string"}},
                    }
                },
            }
        },
        "required": ["payload"],
    }
    normalized = normalize_json_schema(schema)
    assert set(normalized["$defs"]) == {"Node"}
    assert "$defs" not in normalized["properties"]["payload"]
    validate_json_schema({"payload": {"node": {"value": "ok"}}}, normalized)


def test_projection_removes_user_schema_keys_and_system_contains_schema_once():
    contract = compile_contract("c.item_correctness.v1", provider_mode="json_object")
    raw = {
        "items": [],
        "output_schema": {"must": "not reach model"},
        "nested": {"response_json_schema": {"x": 1}, "value": "kept"},
        "schema_note": "removed",
    }
    projected = project_user_data(raw)
    assert projected == {"items": [], "nested": {"value": "kept"}}
    system = append_schema_once("Return JSON only.", contract.output_schema)
    system = append_schema_once(system, contract.output_schema)
    assert system.count(canonical_json(contract.output_schema).decode("utf-8")) == 1
    manifest = contract.projection_manifest(system, projected)
    assert manifest["system_schema_occurrences"] == 1
    assert manifest["user_schema_keys"] == []
    assert manifest["contract_id"] == "c.item_correctness.v1"


def test_dynamic_criterion_and_difficulty_schemas_bind_supplied_ids():
    criterion = compile_contract(
        "c.criterion_assessing.v1",
        provider_mode="json_object",
        data={
            "requests": [{
                "request_id": "request-1",
                "item_id": "item-1",
                "check_id": "Q1.example",
                "criterion": {"clauses": {"clause-1": "the evidence must support the conclusion"}},
            }],
            "fields": {"unit:body": "body"},
        },
    )
    rendered = canonical_json(criterion.output_schema).decode("utf-8")
    assert "request-1" in rendered
    assert "clause-1" in rendered

    difficulty = compile_contract(
        "c.difficulty_reviewing.v1",
        provider_mode="json_object",
        data={"items": [{"item_id": "item-1", "fields": {"stem_markdown": "stem"}}]},
    )
    assert "item-1" in canonical_json(difficulty.output_schema).decode("utf-8")


def test_b_and_criterion_contracts_admit_only_the_bounded_tool_envelope():
    generated = compile_contract(
        "b.generating.v1",
        provider_mode="json_object",
        legacy_schema={"body": "string"},
    )
    generated.validate_output({"body": "candidate"})
    generated.validate_output({"tool_requests": [{
        "name": "search_sources", "query": "fractions", "index": "openalex",
        "reason": "need a public source",
    }]})
    with pytest.raises(ContractValidationError):
        generated.validate_output({"tool_requests": [{"kind": "search", "query": "fractions"}]})

    criterion = compile_contract(
        "c.criterion_assessing.v1",
        provider_mode="json_object",
        data={
            "requests": [{
                "request_id": "request-1",
                "item_id": "item-1",
                "check_id": "Q1.example",
                "criterion": {"clauses": {"clause-1": "must be supported"}},
            }],
            "fields": {"unit:body": "body"},
        },
    )
    criterion.validate_output({"tool_requests": [{
        "name": "read_source", "url": "https://example.test/source",
        "reason": "need to inspect a public source",
    }]})


def test_input_validation_is_typed_and_path_bearing():
    contract = compile_contract("c.item_correctness.v1", provider_mode="json_object")
    with pytest.raises(ContractValidationError) as error:
        contract.validate_input({})
    assert error.value.code == "CONTRACT_INPUT_INVALID"
    assert error.value.path == "$.items"


def test_stage_split_and_batch_correction_have_dedicated_contracts():
    assert stage_contract_id("task_intent") == "a.task_intent.v1"
    assert stage_contract_id("task_intent_contract_correcting") == "a.task_intent_contract_correction.v1"
    assert stage_contract_id("teaching_arrangement") == "a.teaching_arrangement.v1"
    assert (
        stage_contract_id("teaching_arrangement_contract_correcting")
        == "a.teaching_arrangement_contract_correction.v1"
    )
    assert (
        stage_contract_id("generating_batch_contract_correcting")
        == "b.generating_batch_correction.v1"
    )
    assert stage_contract_id("task_intent_json_contract_correcting") == "a.task_intent.v1"
    assert (
        stage_contract_id("generating_batch_contract_correcting_json_contract_correcting")
        == "b.generating_batch_correction.v1"
    )

    task_intent = compile_contract("a.task_intent.v1", provider_mode="json_object")
    assert task_intent.output_schema["title"] == "TaskIntentArtifact"
    teaching = compile_contract("a.teaching_arrangement.v1", provider_mode="json_object")
    assert "teaching_arrangement" in teaching.output_schema["properties"]
    batch_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {"items": {"type": "array", "items": {"type": "object"}}},
    }
    batch = compile_contract(
        "b.generating_batch_correction.v1",
        provider_mode="json_object",
        legacy_schema=batch_schema,
    )
    assert batch.output_schema["properties"]["items"]["type"] == "array"


def test_static_inventory_has_all_50_sites_and_no_unknowns():
    assert EXPECTED_INVOKE_SITE_COUNT == 50
    assert len(INVOKE_SITE_CONTRACTS) == 50
    assert set(INVOKE_SITE_CONTRACTS.values()) <= set(REGISTRY)
    assert {
        "worker.py::_resolve_a_stage_split::invoke#1": "a.task_intent.v1",
        "worker.py::_resolve_a_stage_split::invoke#2": "a.task_intent_contract_correction.v1",
        "worker.py::_resolve_a_stage_split::invoke#3": "a.teaching_arrangement.v1",
        "worker.py::_resolve_a_stage_split::invoke#4": "a.teaching_arrangement_contract_correction.v1",
        "worker.py::generate_batched_item_unit::invoke#1": "b.generating_batch_correction.v1",
    }.items() <= INVOKE_SITE_CONTRACTS.items()
    script = Path(__file__).resolve().parents[3] / "scripts" / "check_model_contracts.py"
    spec = importlib.util.spec_from_file_location("check_model_contracts_test", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    document = module.inventory()
    summary = document["summary"]
    assert summary["expected"] == EXPECTED_INVOKE_SITE_COUNT
    assert summary["discovered"] == EXPECTED_INVOKE_SITE_COUNT
    assert (
        summary["structured"] + summary["free_text"] + summary["unknown"]
        == EXPECTED_INVOKE_SITE_COUNT
    )
    assert summary["unknown"] == 0
    assert summary["stale_mappings"] == []
    assert summary["conflicting_mappings"] == []
    assert summary["missing_contracts"] == []
    assert summary["classification_bases"]["insufficient_static_evidence"] == 0
    assert summary["classification_bases"]["missing_contract_for_explicit_schema"] == 0
    assert summary["classification_bases"]["missing_contract_for_reviewed_json_consumer"] == 0
    assert summary["classification_bases"]["unregistered_contract"] == 0
    assert summary["classification_bases"]["conflicting_mappings"] == 0
    import ast
    from app.v2.model_contracts import stage_contract_id
    for row in document["sites"]:
        if row["stage_expression"] is None:
            assert row["site_key"] in {
                "synthesis.py::execute_synthesis.invoke_call::invoke#1",
                "worker.py::resolve_run_intent::invoke#1",
            }
        expression = ast.parse(row["stage_expression"] or "delegated", mode="eval").body
        if isinstance(expression, ast.Constant):
            assert row["contract_id"] == stage_contract_id(expression.value), row["site_key"]
        assert row["classification"] in {"structured", "free_text"}
        assert row["classification_basis"] in {
            "explicit_output_schema", "reviewed_json_consumer", "reviewed_text_consumer",
        }
        if row["classification"] == "structured":
            assert row["contract_id"] in REGISTRY


def test_static_check_fails_nonzero_for_an_unknown_site(monkeypatch, capsys):
    script = Path(__file__).resolve().parents[3] / "scripts" / "check_model_contracts.py"
    spec = importlib.util.spec_from_file_location("check_model_contracts_gate_test", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    document = module.inventory()
    document["summary"]["unknown"] = 1
    document["summary"]["unknown_sites"] = ["fixture::invoke#1"]
    failures = module.validation_failures(document)
    assert failures
    assert any("unknown" in failure for failure in failures)

    monkeypatch.setattr(module, "inventory", lambda: document)
    monkeypatch.setattr("sys.argv", ["check_model_contracts.py", "--check"])
    assert module.main() == 1
    captured = capsys.readouterr()
    assert "unknown call site" in captured.err
