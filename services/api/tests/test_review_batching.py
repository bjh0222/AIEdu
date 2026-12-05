"""Research, Review and Repair use lossless batch partitions."""
from __future__ import annotations

import pytest

from app.v2.contracts import DomainError
from app.v2.review_batching import validate_partition


def test_lossless_partition_is_returned_in_order():
    groups = validate_partition(
        ["a", "b", "c"], [["a"], ["b", "c"]], lambda value: value, method="synthetic",
    )
    assert groups == [["a"], ["b", "c"]]


@pytest.mark.parametrize(
    ("groups", "detail"),
    [
        ([["a"], ["b"]], "missing_ids"),
        ([["a"], ["b"], ["c"], ["d"]], "extra_ids"),
        ([["a"], ["b"], ["b", "c"]], "duplicate_ids"),
    ],
)
def test_partition_loss_is_typed(groups, detail):
    with pytest.raises(DomainError) as exc:
        validate_partition(["a", "b", "c"], groups, lambda value: value, method="synthetic")
    assert exc.value.code == "BATCH_PARTITION_INVALID"
    assert exc.value.details[detail]


def test_criterion_batches_preserve_exact_request_set():
    from app.v2.criterion_batches import batches
    requests = [
        {"request_id": f"r{i}", "item_id": f"i{i // 2}",
         "criterion": {"clauses": {f"c{i}": "criterion"}}}
        for i in range(5)
    ]
    parts = batches(requests)
    assert sorted(row["request_id"] for part in parts for row in part) == [row["request_id"] for row in requests]


def test_difficulty_batches_preserve_exact_item_set():
    from app.v2.difficulty_batches import select_batches
    data = {"items": [{"item_id": "a"}, {"item_id": "b"}]}
    parts = select_batches(data, [], {})
    assert sorted(row["item_id"] for part, _ in parts for row in part["items"]) == ["a", "b"]
