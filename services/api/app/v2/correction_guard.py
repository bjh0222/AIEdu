"""Production guards for bounded corrections.

The full correction-boundary module also models semantic repair with explicit
finding/directive targets. Provider-output contract corrections are narrower:
rows already accepted by the checker must survive byte-for-byte after removing
only their identity field. Invalid target rows may be repaired by the domain
consumer, but a correction may not rewrite an accepted sibling.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from .contracts import DomainError

GUARD_VERSION = "aiedu.correction-protected-rows.v1"


def _rows(value: Any, array_key: str) -> list[dict]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    if isinstance(value, dict):
        rows = value.get(array_key)
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
        if isinstance(value.get("results"), dict):
            return [row for row in value["results"].values() if isinstance(row, dict)]
    return []


def _semantic(row: dict, item_key: str, compared_fields: tuple[str, ...] | None = None) -> dict:
    if compared_fields is not None:
        return {key: deepcopy(row.get(key)) for key in compared_fields}
    return {key: deepcopy(value) for key, value in row.items() if key != item_key}


def validate_protected_rows(
    original: Any,
    corrected: Any,
    protected_ids: list[str] | tuple[str, ...],
    *,
    item_key: str = "item_id",
    array_key: str = "items",
    compared_fields: tuple[str, ...] | None = None,
) -> None:
    """Reject any correction that changes an already accepted identified row."""

    ids = [value for value in protected_ids if isinstance(value, str) and value]
    if not ids:
        return
    before_rows = _rows(original, array_key)
    after_rows = _rows(corrected, array_key)
    before = {}
    after = {}
    for row in before_rows:
        identity = row.get(item_key)
        if isinstance(identity, str):
            before.setdefault(identity, []).append(_semantic(row, item_key, compared_fields))
    for row in after_rows:
        identity = row.get(item_key)
        if isinstance(identity, str):
            after.setdefault(identity, []).append(_semantic(row, item_key, compared_fields))
    changed = []
    missing = []
    duplicate = []
    for identity in ids:
        old = before.get(identity, [])
        new = after.get(identity, [])
        if len(old) != 1 or len(new) != 1:
            if not new:
                missing.append(identity)
            elif len(new) > 1 or len(old) > 1:
                duplicate.append(identity)
            continue
        if old[0] != new[0]:
            changed.append(identity)
    if missing or duplicate or changed:
        raise DomainError(
            "OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS",
            422,
            guard_version=GUARD_VERSION,
            item_key=item_key,
            protected_ids=list(ids),
            missing_ids=missing,
            duplicate_ids=duplicate,
            changed_ids=changed,
        )


__all__ = ["GUARD_VERSION", "validate_protected_rows"]
