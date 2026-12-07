"""Lossless partition checks shared by Research, Review and Repair batches."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any, TypeVar

from .contracts import DomainError

T = TypeVar("T")


def validate_partition(
    requested_ids: Iterable[str],
    groups: Iterable[Iterable[T]],
    id_getter: Callable[[T], str],
    *,
    method: str,
) -> list[list[T]]:
    requested = [value for value in requested_ids if isinstance(value, str) and value]
    if len(requested) != len(set(requested)):
        raise DomainError("BATCH_PARTITION_REQUEST_DUPLICATE", 422, method=method)
    materialized = [list(group) for group in groups]
    observed = [id_getter(row) for group in materialized for row in group]
    counts = Counter(observed)
    missing = sorted(set(requested) - set(observed))
    extra = sorted(set(observed) - set(requested))
    duplicate = sorted(value for value, count in counts.items() if count != 1)
    if missing or extra or duplicate:
        raise DomainError(
            "BATCH_PARTITION_INVALID", 422, method=method,
            missing_ids=missing, extra_ids=extra, duplicate_ids=duplicate,
            requested_count=len(requested), observed_count=len(observed),
        )
    return materialized


__all__ = ["validate_partition"]
