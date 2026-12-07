import pytest

from app.v2.identity_contract import (
    CorrectionBoundaryError,
    CorrectionKind,
    IdentityRepairProof,
    OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS,
    OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
    OUTPUT_IDENTITY_DUPLICATE,
    OUTPUT_IDENTITY_EMPTY,
    OUTPUT_IDENTITY_EXTRA,
    OUTPUT_IDENTITY_MISSING,
    OUTPUT_IDENTITY_UNKNOWN,
    OutputIdentityError,
    RepairTarget,
    bind_by_id,
    build_allowed_id_array_schema,
    build_id_keyed_schema,
    content_hash,
    validate_correction_boundary,
    validate_identity,
    validate_schema_only_repair,
)


def row(result="correct", final="2"):
    return {
        "result": result,
        "field": "" if result != "incorrect" else "answer.final",
        "quote": "" if result != "incorrect" else final,
        "claim": "" if result != "incorrect" else "wrong final answer",
        "required_change": "" if result != "incorrect" else f"replace with {final}",
    }


ROW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["result", "field", "quote", "claim", "required_change"],
    "properties": {
        "result": {"enum": ["correct", "incorrect", "undecidable"]},
        "field": {"type": "string"},
        "quote": {"type": "string"},
        "claim": {"type": "string"},
        "required_change": {"type": "string"},
    },
}


def test_id_keyed_schema_expands_exact_allowed_ids():
    schema = build_id_keyed_schema(["a", "b"], ROW_SCHEMA)
    results = schema["properties"]["results"]
    assert schema["required"] == ["results"]
    assert schema["additionalProperties"] is False
    assert results["required"] == ["a", "b"]
    assert results["minProperties"] == results["maxProperties"] == 2
    assert results["additionalProperties"] is False
    assert set(results["properties"]) == {"a", "b"}

    with_identity = build_id_keyed_schema(
        ["a"],
        {
            **ROW_SCHEMA,
            "required": ["item_id", "result"],
            "properties": {
                **ROW_SCHEMA["properties"],
                "item_id": {"type": "string"},
            },
        },
    )
    keyed_row = with_identity["properties"]["results"]["properties"]["a"]
    assert "item_id" not in keyed_row["properties"]
    assert keyed_row["required"] == ["result"]


def test_allowed_id_array_schema_uses_const_and_exact_cardinality():
    schema = build_allowed_id_array_schema(["a", "b"], ROW_SCHEMA)
    items = schema["properties"]["items"]
    assert items["minItems"] == items["maxItems"] == 2
    assert items["uniqueItems"] is True
    alternatives = items["items"]["anyOf"]
    assert [entry["properties"]["item_id"] for entry in alternatives] == [
        {"const": "a"},
        {"const": "b"},
    ]
    assert all(entry["required"][0] == "item_id" for entry in alternatives)


def test_reordered_rows_bind_by_id_not_position():
    output = {
        "items": [
            {"item_id": "b", **row("incorrect", "5")},
            {"item_id": "a", **row("correct")},
        ]
    }
    bound = bind_by_id(output, ["a", "b"])
    assert bound["a"]["result"] == "correct"
    assert bound["b"]["result"] == "incorrect"


def test_missing_duplicate_extra_unknown_and_empty_are_typed():
    missing = validate_identity(
        {"items": [{"item_id": "a", **row()}]},
        ["a", "b"],
    )
    assert not missing.valid
    assert missing.primary_code == OUTPUT_IDENTITY_MISSING

    duplicate = validate_identity(
        {"items": [
            {"item_id": "a", **row()},
            {"item_id": "a", **row()},
            {"item_id": "b", **row()},
        ]},
        ["a", "b"],
    )
    assert not duplicate.valid
    assert duplicate.primary_code == OUTPUT_IDENTITY_DUPLICATE

    extra = validate_identity(
        {"items": [
            {"item_id": "a", **row()},
            {"item_id": "b", **row()},
            {"item_id": "c", **row()},
        ]},
        ["a", "b"],
        known_ids=["a", "b", "c"],
    )
    assert not extra.valid
    assert extra.primary_code == OUTPUT_IDENTITY_EXTRA

    unknown = validate_identity(
        {"items": [
            {"item_id": "a", **row()},
            {"item_id": "b", **row()},
            {"item_id": "z", **row()},
        ]},
        ["a", "b"],
        known_ids=["a", "b"],
    )
    assert not unknown.valid
    assert unknown.primary_code == OUTPUT_IDENTITY_UNKNOWN

    empty = validate_identity(
        {"items": [{"item_id": " ", **row()}]},
        ["a"],
    )
    assert not empty.valid
    assert empty.primary_code == OUTPUT_IDENTITY_EMPTY


def test_require_valid_raises_machine_readable_code():
    result = validate_identity({"items": [{"result": "correct"}]}, ["a"])
    with pytest.raises(OutputIdentityError) as exc:
        result.require_valid()
    assert exc.value.code == OUTPUT_IDENTITY_MISSING
    assert exc.value.details["missing_ids"] == ("a",)


def test_schema_only_repair_allows_wrapper_change_but_not_semantics():
    original = {"items": [{"item_id": "a", **row()}]}
    wrapped = {"results": {"a": row()}}
    validate_schema_only_repair(original, wrapped, allowed_ids=["a"])

    changed = {"results": {"a": row("undecidable")}}
    with pytest.raises(CorrectionBoundaryError) as exc:
        validate_correction_boundary(
            CorrectionKind.SCHEMA_ONLY_REPAIR,
            original,
            changed,
            allowed_ids=["a"],
        )
    assert exc.value.code == OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS

    changed_identity = {"results": {"b": row()}}
    with pytest.raises(CorrectionBoundaryError) as exc:
        validate_schema_only_repair(
            {"results": {"a": row()}},
            changed_identity,
        )
    assert exc.value.code == OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS


def test_identity_repair_requires_unique_semantic_proof_and_cannot_add_rows():
    semantic_a = row("correct")
    semantic_b = row("incorrect", "5")
    original = {"items": [{**semantic_a}, {**semantic_b}]}
    corrected = {"items": [
        {"item_id": "a", **semantic_a},
        {"item_id": "b", **semantic_b},
    ]}
    proof = IdentityRepairProof(
        source_hash="request-hash",
        assignments={
            content_hash(semantic_a): "a",
            content_hash(semantic_b): "b",
        },
    )
    validate_correction_boundary(
        CorrectionKind.IDENTITY_REPAIR,
        original,
        corrected,
        allowed_ids=["a", "b"],
        identity_proof=proof,
    )

    added = {"items": [
        {"item_id": "a", **semantic_a},
        {"item_id": "b", **semantic_b},
        {"item_id": "c", **row()},
    ]}
    with pytest.raises(CorrectionBoundaryError):
        validate_correction_boundary(
            CorrectionKind.IDENTITY_REPAIR,
            original,
            added,
            allowed_ids=["a", "b"],
            identity_proof=proof,
        )


def test_semantic_repair_requires_finding_directive_and_exact_target():
    original = {"items": [{
        "item_id": "a",
        "stem": "2+2?",
        "answer": {"final": "5", "reasoning": "2+2=5"},
    }]}
    corrected = {"items": [{
        "item_id": "a",
        "stem": "2+2?",
        "answer": {"final": "4", "reasoning": "2+2=5"},
    }]}
    target = RepairTarget(
        unit_id="u1",
        item_id="a",
        field="answer.final",
        quote="5",
        unit_hash="unit-hash",
        field_hash="field-hash",
    )
    validate_correction_boundary(
        "semantic_repair",
        original,
        corrected,
        finding={"finding_id": "f1"},
        directive={"directive_id": "d1", "finding_id": "f1"},
        target=target,
    )

    outside_target = {"items": [{
        "item_id": "a",
        "stem": "2+3?",
        "answer": {"final": "4", "reasoning": "2+2=5"},
    }]}
    with pytest.raises(CorrectionBoundaryError) as exc:
        validate_correction_boundary(
            "semantic_repair",
            original,
            outside_target,
            finding={"finding_id": "f1"},
            directive={"directive_id": "d1", "finding_id": "f1"},
            target=target,
        )
    assert exc.value.code == OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID


def test_semantic_repair_without_finding_is_rejected_before_comparison():
    with pytest.raises(CorrectionBoundaryError) as exc:
        validate_correction_boundary(
            "semantic_repair",
            {"items": []},
            {"items": []},
            target=RepairTarget("u", "a", "answer.final", "5", "h"),
        )
    assert exc.value.code == OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID
