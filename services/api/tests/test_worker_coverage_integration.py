"""Production-facing coverage validation for generated item units."""
from __future__ import annotations

import pytest

from app.v2.contracts import DomainError
from app.v2.format_runtime import EXERCISE_LAYOUT
from app.v2.worker import generated_unit_coverage


def planned():
    return {
        "unit_id": "unit-1",
        "format_contract": EXERCISE_LAYOUT,
        "source_sections": ["section-a", "section-b"],
        "teaching_arrangement": {"quantity": 2},
    }


def items(*, second_sections=("section-b",)):
    return [
        {"item_id": "item-a", "source_sections": ["section-a"]},
        {"item_id": "item-b", "source_sections": list(second_sections)},
    ]


def test_generated_unit_coverage_accepts_exact_quantity_and_sections():
    audit = generated_unit_coverage(planned(), items(), "call-1")
    assert audit["ledger"]["accepted"] is True
    assert audit["assembly"]["status"] == "accepted"
    assert audit["assembly"]["final"] is False
    assert audit["ledger"]["missing"] == []
    assert audit["ledger"]["unknown"] == []


def test_generated_unit_coverage_rejects_missing_section_before_publication():
    with pytest.raises(DomainError) as exc:
        generated_unit_coverage(
            planned(), items(second_sections=()), "call-2"
        )
    assert exc.value.code == "OUTPUT_COVERAGE_INCOMPLETE"
    assert exc.value.status == 422
    assert exc.value.details["assembly"]["final"] is False


def test_generated_unit_coverage_rejects_missing_item_identity():
    values = items()
    values[1]["item_id"] = values[0]["item_id"]
    with pytest.raises(DomainError) as exc:
        generated_unit_coverage(planned(), values, "call-3")
    assert exc.value.code == "OUTPUT_IDENTITY_REJECTED"
    assert exc.value.details["assembly"]["final"] is False
