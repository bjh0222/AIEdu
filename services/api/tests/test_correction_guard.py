"""Accepted correction rows cannot be rewritten by a structural retry."""
from __future__ import annotations

import pytest

from app.v2.contracts import DomainError
from app.v2.correction_guard import validate_protected_rows


def row(item_id, result="correct", quote=""):
    return {"item_id": item_id, "result": result, "field": "answer.final" if quote else "",
            "quote": quote, "claim": "synthetic finding" if quote else "",
            "required_change": "fix" if quote else ""}


def test_protected_row_must_survive_byte_for_byte():
    original = {"items": [row("a"), row("b", "incorrect", "wrong")]}
    corrected = {"items": [row("a"), row("b", "undecidable")]}
    validate_protected_rows(original, corrected, ["a"])
    with pytest.raises(DomainError) as exc:
        validate_protected_rows(original, corrected, ["a", "b"])
    assert exc.value.code == "OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS"
    assert exc.value.details["changed_ids"] == ["b"]


def test_protected_row_cannot_disappear_or_duplicate():
    original = {"items": [row("a"), row("b")]}
    with pytest.raises(DomainError) as exc:
        validate_protected_rows(original, {"items": [row("b")]}, ["a"])
    assert exc.value.details["missing_ids"] == ["a"]
    with pytest.raises(DomainError) as exc:
        validate_protected_rows(original, {"items": [row("a"), row("a"), row("b")]}, ["a"])
    assert exc.value.details["duplicate_ids"] == ["a"]


def test_selected_semantic_fields_can_ignore_new_call_audit():
    before = {"rows": [{"request_id": "r", "processing_status": "complete",
                        "result": "satisfied", "rating": 2, "clauses": [{"clause_id": "c"}],
                        "audit": {"call_id": "old"}}]}
    after = {"rows": [{"request_id": "r", "processing_status": "complete",
                       "result": "satisfied", "rating": 2, "clauses": [{"clause_id": "c"}],
                       "audit": {"call_id": "new"}}]}
    validate_protected_rows(
        before, after, ["r"], item_key="request_id", array_key="rows",
        compared_fields=("processing_status", "result", "rating", "clauses"),
    )
