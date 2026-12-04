"""Identity-bound structured output contracts and correction guards.

This module is deliberately dependency-light. It gives the generation pipeline
one deterministic place to build ID-keyed response schemas, validate exact
identity sets, bind rows by ID rather than position, and separate structural,
identity, and semantic corrections.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
from typing import Any, Iterable, Mapping, Sequence


OUTPUT_IDENTITY_EMPTY = "OUTPUT_IDENTITY_EMPTY"
OUTPUT_IDENTITY_MISSING = "OUTPUT_IDENTITY_MISSING"
OUTPUT_IDENTITY_DUPLICATE = "OUTPUT_IDENTITY_DUPLICATE"
OUTPUT_IDENTITY_EXTRA = "OUTPUT_IDENTITY_EXTRA"
OUTPUT_IDENTITY_UNKNOWN = "OUTPUT_IDENTITY_UNKNOWN"
OUTPUT_IDENTITY_EMPTY_OBJECT = "OUTPUT_IDENTITY_EMPTY_OBJECT"
OUTPUT_IDENTITY_INVALID = "OUTPUT_IDENTITY_INVALID"
OUTPUT_IDENTITY_CONTAINER_INVALID = "OUTPUT_IDENTITY_CONTAINER_INVALID"

OUTPUT_CORRECTION_BOUNDARY_INVALID = "OUTPUT_CORRECTION_BOUNDARY_INVALID"
OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS = (
    "OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS"
)
OUTPUT_CORRECTION_SCHEMA_ONLY_UNIDENTIFIED = (
    "OUTPUT_CORRECTION_SCHEMA_ONLY_UNIDENTIFIED"
)
OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID = "OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID"
OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID = (
    "OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID"
)


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def content_hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class IdentityIssue:
    code: str
    message: str
    item_ids: tuple[str, ...] = ()
    positions: tuple[int, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "item_ids": list(self.item_ids),
            "positions": list(self.positions),
        }


@dataclass(frozen=True)
class IdentityValidationResult:
    valid: bool
    ordered_ids: tuple[str, ...]
    by_id: dict[str, Any]
    observed_ids: tuple[str, ...]
    issues: tuple[IdentityIssue, ...]
    missing_ids: tuple[str, ...] = ()
    duplicate_ids: tuple[str, ...] = ()
    extra_ids: tuple[str, ...] = ()
    unknown_ids: tuple[str, ...] = ()
    empty_positions: tuple[int, ...] = ()
    missing_id_positions: tuple[int, ...] = ()
    empty_object_ids: tuple[str, ...] = ()

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(issue.code for issue in self.issues))

    @property
    def primary_code(self) -> str | None:
        precedence = (
            OUTPUT_IDENTITY_CONTAINER_INVALID,
            OUTPUT_IDENTITY_EMPTY,
            OUTPUT_IDENTITY_DUPLICATE,
            OUTPUT_IDENTITY_INVALID,
            OUTPUT_IDENTITY_MISSING,
            OUTPUT_IDENTITY_UNKNOWN,
            OUTPUT_IDENTITY_EXTRA,
            OUTPUT_IDENTITY_EMPTY_OBJECT,
        )
        codes = set(self.codes)
        return next((code for code in precedence if code in codes), None)

    def require_valid(self) -> "IdentityValidationResult":
        if not self.valid:
            raise OutputIdentityError(
                self.primary_code or OUTPUT_IDENTITY_INVALID,
                "output identity does not match the allowed ID set",
                issues=self.issues,
                missing_ids=self.missing_ids,
                duplicate_ids=self.duplicate_ids,
                extra_ids=self.extra_ids,
                unknown_ids=self.unknown_ids,
                empty_positions=self.empty_positions,
                missing_id_positions=self.missing_id_positions,
                empty_object_ids=self.empty_object_ids,
            )
        return self

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "ordered_ids": list(self.ordered_ids),
            "observed_ids": list(self.observed_ids),
            "missing_ids": list(self.missing_ids),
            "duplicate_ids": list(self.duplicate_ids),
            "extra_ids": list(self.extra_ids),
            "unknown_ids": list(self.unknown_ids),
            "empty_positions": list(self.empty_positions),
            "missing_id_positions": list(self.missing_id_positions),
            "empty_object_ids": list(self.empty_object_ids),
            "issues": [issue.as_dict() for issue in self.issues],
        }


class OutputIdentityError(RuntimeError):
    def __init__(self, code: str, message: str, *, issues=(), **details):
        self.code = code
        self.message = message
        self.issues = tuple(issues)
        self.details = {"message": message, **details}
        super().__init__(code)


IdentityContractError = OutputIdentityError


def normalize_allowed_ids(allowed_ids: Iterable[str]) -> tuple[str, ...]:
    """Validate and preserve the caller-provided allowed-ID order."""
    try:
        ids = tuple(allowed_ids)
    except TypeError as exc:
        raise OutputIdentityError(
            OUTPUT_IDENTITY_CONTAINER_INVALID,
            "allowed_ids must be an iterable of non-empty strings",
        ) from exc
    empty_positions = tuple(
        index for index, item_id in enumerate(ids)
        if isinstance(item_id, str) and not item_id.strip()
    )
    invalid_positions = tuple(
        index for index, item_id in enumerate(ids)
        if not isinstance(item_id, str)
    )
    duplicates = tuple(
        item_id for item_id, count in Counter(
            item_id for item_id in ids if isinstance(item_id, str) and item_id.strip()
        ).items()
        if count > 1
    )
    if empty_positions or invalid_positions:
        raise OutputIdentityError(
            OUTPUT_IDENTITY_EMPTY if empty_positions else OUTPUT_IDENTITY_INVALID,
            "allowed IDs must be non-empty strings",
            empty_positions=empty_positions,
            invalid_positions=invalid_positions,
        )
    if duplicates:
        raise OutputIdentityError(
            OUTPUT_IDENTITY_DUPLICATE,
            "allowed IDs must be unique",
            duplicate_ids=duplicates,
        )
    return ids


def _row_schema(row_schema: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(row_schema, Mapping):
        raise ValueError("row_schema must be a mapping")
    return deepcopy(dict(row_schema))


def _object_row_schema(
    row_schema: Mapping[str, Any],
    *,
    item_key: str,
    item_id: str,
) -> dict[str, Any]:
    schema = _row_schema(row_schema)
    properties = deepcopy(schema.get("properties") or {})
    properties[item_key] = {"const": item_id}
    required = list(schema.get("required") or properties)
    if item_key not in required:
        required.insert(0, item_key)
    schema.update(
        type="object",
        additionalProperties=False,
        required=required,
        properties=properties,
    )
    return schema


def build_id_keyed_schema(
    allowed_ids: Iterable[str],
    row_schema: Mapping[str, Any],
    *,
    root_key: str = "results",
    item_key: str = "item_id",
) -> dict[str, Any]:
    """Build an exact ID-keyed object schema."""
    ids = normalize_allowed_ids(allowed_ids)
    if not _nonempty_string(root_key) or not _nonempty_string(item_key):
        raise ValueError("root_key and item_key must be non-empty strings")
    row = _row_schema(row_schema)
    properties = deepcopy(row.get("properties") or {})
    properties.pop(item_key, None)
    row["properties"] = properties
    if "required" in row:
        row["required"] = [name for name in row["required"] if name != item_key]
    row["additionalProperties"] = False
    keyed = {
        "type": "object",
        "additionalProperties": False,
        "properties": {item_id: deepcopy(row) for item_id in ids},
        "minProperties": len(ids),
        "maxProperties": len(ids),
    }
    if ids:
        keyed["required"] = list(ids)
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [root_key],
        "properties": {root_key: keyed},
    }


def build_allowed_id_array_schema(
    allowed_ids: Iterable[str],
    row_schema: Mapping[str, Any],
    *,
    root_key: str = "items",
    item_key: str = "item_id",
) -> dict[str, Any]:
    """Expand allowed IDs into a portable array-of-const schema."""
    ids = normalize_allowed_ids(allowed_ids)
    if not _nonempty_string(root_key) or not _nonempty_string(item_key):
        raise ValueError("root_key and item_key must be non-empty strings")
    alternatives = [
        _object_row_schema(row_schema, item_key=item_key, item_id=item_id)
        for item_id in ids
    ]
    item_contract: dict[str, Any]
    if alternatives:
        item_contract = {"anyOf": alternatives}
    else:
        item_contract = {"not": {}}
    items = {
        "type": "array",
        "minItems": len(ids),
        "maxItems": len(ids),
        "uniqueItems": True,
        "items": item_contract,
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [root_key],
        "properties": {root_key: items},
    }


def build_dynamic_id_schema(
    allowed_ids: Iterable[str],
    row_schema: Mapping[str, Any],
    *,
    mode: str = "keyed",
    root_key: str | None = None,
    item_key: str = "item_id",
) -> dict[str, Any]:
    if mode == "keyed":
        return build_id_keyed_schema(
            allowed_ids,
            row_schema,
            root_key=root_key or "results",
            item_key=item_key,
        )
    if mode == "array":
        return build_allowed_id_array_schema(
            allowed_ids,
            row_schema,
            root_key=root_key or "items",
            item_key=item_key,
        )
    raise ValueError("mode must be 'keyed' or 'array'")


build_allowed_id_schema = build_dynamic_id_schema


def _known_id_set(
    allowed_ids: Sequence[str],
    known_ids: Iterable[str] | None,
) -> set[str]:
    if known_ids is None:
        return set(allowed_ids)
    return set(normalize_allowed_ids(known_ids)) | set(allowed_ids)


def _finish_validation(
    *,
    allowed_ids: Sequence[str],
    known_ids: Iterable[str] | None,
    observed_ids: Sequence[str],
    unique_rows: Mapping[str, Any],
    issues: list[IdentityIssue],
    empty_positions: Sequence[int] = (),
    missing_id_positions: Sequence[int] = (),
    empty_object_ids: Sequence[str] = (),
) -> IdentityValidationResult:
    counts = Counter(observed_ids)
    duplicate_ids = tuple(sorted(item_id for item_id, count in counts.items() if count > 1))
    observed_set = set(observed_ids)
    allowed_set = set(allowed_ids)
    missing_ids = tuple(item_id for item_id in allowed_ids if item_id not in observed_set)
    invalid_ids = tuple(item_id for item_id in observed_ids if item_id not in allowed_set)
    known = _known_id_set(allowed_ids, known_ids)
    unknown_ids = tuple(item_id for item_id in invalid_ids if item_id not in known)
    extra_ids = tuple(item_id for item_id in invalid_ids if item_id in known)

    if duplicate_ids:
        issues.append(IdentityIssue(
            OUTPUT_IDENTITY_DUPLICATE,
            "IDs must occur exactly once",
            item_ids=duplicate_ids,
        ))
    if missing_ids:
        issues.append(IdentityIssue(
            OUTPUT_IDENTITY_MISSING,
            "allowed IDs are missing from the output",
            item_ids=missing_ids,
        ))
    if unknown_ids:
        issues.append(IdentityIssue(
            OUTPUT_IDENTITY_UNKNOWN,
            "output contains IDs unknown to the frozen request",
            item_ids=unknown_ids,
        ))
    if extra_ids:
        issues.append(IdentityIssue(
            OUTPUT_IDENTITY_EXTRA,
            "output contains known IDs outside this stage's allowed set",
            item_ids=extra_ids,
        ))
    if empty_object_ids:
        issues.append(IdentityIssue(
            OUTPUT_IDENTITY_EMPTY_OBJECT,
            "each identified row must contain a non-empty object",
            item_ids=tuple(empty_object_ids),
        ))

    valid = not issues and set(observed_ids) == allowed_set and len(observed_ids) == len(allowed_ids)
    ordered = tuple(allowed_ids) if valid else tuple()
    by_id = {item_id: unique_rows[item_id] for item_id in allowed_ids} if valid else {}
    return IdentityValidationResult(
        valid=valid,
        ordered_ids=ordered,
        by_id=by_id,
        observed_ids=tuple(observed_ids),
        issues=tuple(issues),
        missing_ids=missing_ids,
        duplicate_ids=duplicate_ids,
        extra_ids=extra_ids,
        unknown_ids=unknown_ids,
        empty_positions=tuple(empty_positions),
        missing_id_positions=tuple(missing_id_positions),
        empty_object_ids=tuple(empty_object_ids),
    )


def _validate_array_identity(
    values: Any,
    allowed_ids: Sequence[str],
    *,
    known_ids: Iterable[str] | None,
    item_key: str,
) -> IdentityValidationResult:
    issues: list[IdentityIssue] = []
    if not isinstance(values, list):
        return _finish_validation(
            allowed_ids=allowed_ids,
            known_ids=known_ids,
            observed_ids=(),
            unique_rows={},
            issues=[IdentityIssue(
                OUTPUT_IDENTITY_CONTAINER_INVALID,
                "identity array is missing or is not a list",
            )],
        )
    observed: list[str] = []
    rows_by_id: dict[str, Any] = {}
    empty_positions: list[int] = []
    missing_positions: list[int] = []
    empty_object_ids: list[str] = []
    for position, row in enumerate(values):
        if not isinstance(row, dict):
            issues.append(IdentityIssue(
                OUTPUT_IDENTITY_INVALID,
                "each identity row must be an object",
                positions=(position,),
            ))
            continue
        if item_key not in row or row.get(item_key) is None:
            missing_positions.append(position)
            issues.append(IdentityIssue(
                OUTPUT_IDENTITY_MISSING,
                "identity row is missing its ID",
                positions=(position,),
            ))
            continue
        item_id = row.get(item_key)
        if not isinstance(item_id, str):
            issues.append(IdentityIssue(
                OUTPUT_IDENTITY_INVALID,
                "row ID must be a string",
                positions=(position,),
            ))
            continue
        if not item_id.strip():
            empty_positions.append(position)
            issues.append(IdentityIssue(
                OUTPUT_IDENTITY_EMPTY,
                "row ID must not be empty",
                positions=(position,),
            ))
            continue
        observed.append(item_id)
        rows_by_id.setdefault(item_id, row)
        payload = {key: value for key, value in row.items() if key != item_key}
        if not payload:
            empty_object_ids.append(item_id)
    return _finish_validation(
        allowed_ids=allowed_ids,
        known_ids=known_ids,
        observed_ids=observed,
        unique_rows=rows_by_id,
        issues=issues,
        empty_positions=empty_positions,
        missing_id_positions=missing_positions,
        empty_object_ids=empty_object_ids,
    )


def _validate_keyed_identity(
    values: Any,
    allowed_ids: Sequence[str],
    *,
    known_ids: Iterable[str] | None,
    item_key: str,
) -> IdentityValidationResult:
    if not isinstance(values, Mapping):
        return _finish_validation(
            allowed_ids=allowed_ids,
            known_ids=known_ids,
            observed_ids=(),
            unique_rows={},
            issues=[IdentityIssue(
                OUTPUT_IDENTITY_CONTAINER_INVALID,
                "identity object is missing or is not an object",
            )],
        )
    issues: list[IdentityIssue] = []
    observed: list[str] = []
    rows_by_id: dict[str, Any] = {}
    empty_positions: list[int] = []
    empty_object_ids: list[str] = []
    for position, (item_id, row) in enumerate(values.items()):
        if not isinstance(item_id, str):
            issues.append(IdentityIssue(
                OUTPUT_IDENTITY_INVALID,
                "object key IDs must be strings",
                positions=(position,),
            ))
            continue
        if not item_id.strip():
            empty_positions.append(position)
            issues.append(IdentityIssue(
                OUTPUT_IDENTITY_EMPTY,
                "object key ID must not be empty",
                positions=(position,),
            ))
            continue
        if not isinstance(row, dict):
            issues.append(IdentityIssue(
                OUTPUT_IDENTITY_INVALID,
                "each keyed ID value must be an object",
                item_ids=(item_id,),
                positions=(position,),
            ))
            continue
        declared_id = row.get(item_key)
        if declared_id is not None and declared_id != item_id:
            issues.append(IdentityIssue(
                OUTPUT_IDENTITY_INVALID,
                "row item_id conflicts with its object key",
                item_ids=(item_id,),
                positions=(position,),
            ))
            continue
        observed.append(item_id)
        rows_by_id[item_id] = row
        payload = {key: value for key, value in row.items() if key != item_key}
        if not payload:
            empty_object_ids.append(item_id)
    return _finish_validation(
        allowed_ids=allowed_ids,
        known_ids=known_ids,
        observed_ids=observed,
        unique_rows=rows_by_id,
        issues=issues,
        empty_positions=empty_positions,
        empty_object_ids=empty_object_ids,
    )


def validate_identity(
    output: Any,
    allowed_ids: Iterable[str],
    *,
    known_ids: Iterable[str] | None = None,
    mode: str = "auto",
    root_key: str = "results",
    array_key: str = "items",
    item_key: str = "item_id",
) -> IdentityValidationResult:
    """Validate an exact identity set and bind rows by ID, never position."""
    ids = normalize_allowed_ids(allowed_ids)
    if mode == "keyed":
        if not isinstance(output, Mapping):
            values = None
        elif root_key in output:
            values = output.get(root_key)
        elif all(isinstance(value, dict) for value in output.values()):
            values = output
        else:
            values = None
        return _validate_keyed_identity(
            values, ids, known_ids=known_ids, item_key=item_key
        )
    if mode == "array":
        if isinstance(output, list):
            values = output
        elif isinstance(output, Mapping):
            values = output.get(array_key)
        else:
            values = None
        return _validate_array_identity(
            values, ids, known_ids=known_ids, item_key=item_key
        )
    if mode != "auto":
        raise ValueError("mode must be auto, keyed, or array")
    if isinstance(output, list):
        return _validate_array_identity(
            output, ids, known_ids=known_ids, item_key=item_key
        )
    if not isinstance(output, Mapping):
        return _finish_validation(
            allowed_ids=ids,
            known_ids=known_ids,
            observed_ids=(),
            unique_rows={},
            issues=[IdentityIssue(
                OUTPUT_IDENTITY_CONTAINER_INVALID,
                "identity output must be an object or list",
            )],
        )
    if array_key in output:
        return _validate_array_identity(
            output.get(array_key), ids, known_ids=known_ids, item_key=item_key
        )
    if root_key in output:
        return _validate_keyed_identity(
            output.get(root_key), ids, known_ids=known_ids, item_key=item_key
        )
    if all(isinstance(value, dict) for value in output.values()):
        return _validate_keyed_identity(
            output, ids, known_ids=known_ids, item_key=item_key
        )
    return _finish_validation(
        allowed_ids=ids,
        known_ids=known_ids,
        observed_ids=(),
        unique_rows={},
        issues=[IdentityIssue(
            OUTPUT_IDENTITY_CONTAINER_INVALID,
            "no recognised identity container was found",
        )],
    )


validate_output_identity = validate_identity


def validate_array_identity(
    output: Any,
    allowed_ids: Iterable[str],
    *,
    known_ids: Iterable[str] | None = None,
    root_key: str = "items",
    item_key: str = "item_id",
) -> IdentityValidationResult:
    return validate_identity(
        output,
        allowed_ids,
        known_ids=known_ids,
        mode="array",
        array_key=root_key,
        item_key=item_key,
    )


def validate_keyed_identity(
    output: Any,
    allowed_ids: Iterable[str],
    *,
    known_ids: Iterable[str] | None = None,
    root_key: str = "results",
    item_key: str = "item_id",
) -> IdentityValidationResult:
    return validate_identity(
        output,
        allowed_ids,
        known_ids=known_ids,
        mode="keyed",
        root_key=root_key,
        item_key=item_key,
    )


def bind_by_id(
    output: Any,
    allowed_ids: Iterable[str],
    **kwargs: Any,
) -> dict[str, Any]:
    return validate_identity(output, allowed_ids, **kwargs).require_valid().by_id


class CorrectionKind(str, Enum):
    SCHEMA_ONLY_REPAIR = "schema_only_repair"
    IDENTITY_REPAIR = "identity_repair"
    SEMANTIC_REPAIR = "semantic_repair"


class CorrectionBoundaryError(RuntimeError):
    def __init__(self, code: str, message: str, **details):
        self.code = code
        self.message = message
        self.details = {"message": message, **details}
        super().__init__(code)


@dataclass(frozen=True)
class IdentityRepairProof:
    source_hash: str
    # semantic row hash -> exact allowed item_id
    assignments: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RepairTarget:
    unit_id: str
    item_id: str
    field: str
    quote: str
    unit_hash: str
    field_hash: str = ""
    item_hash: str = ""

    def require_precise(self) -> "RepairTarget":
        missing = [
            name for name in ("unit_id", "item_id", "field", "quote", "unit_hash")
            if not _nonempty_string(getattr(self, name))
        ]
        if missing:
            raise CorrectionBoundaryError(
                OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
                "semantic repair target is incomplete",
                missing_fields=missing,
            )
        if not any(_nonempty_string(value) for value in (self.unit_hash, self.field_hash, self.item_hash)):
            raise CorrectionBoundaryError(
                OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
                "semantic repair target must bind a content hash",
            )
        return self


def _extract_identity_rows(
    value: Any,
    *,
    item_key: str = "item_id",
    root_key: str | None = None,
    array_key: str = "items",
) -> list[dict[str, Any]]:
    if isinstance(value, list):
        rows = value
    elif isinstance(value, Mapping) and array_key in value:
        rows = value[array_key]
    elif isinstance(value, Mapping):
        keyed_root = value.get(root_key or "results")
        if isinstance(keyed_root, Mapping):
            rows = [
                {item_key: item_id, **deepcopy(dict(row))}
                for item_id, row in keyed_root.items()
                if isinstance(row, Mapping)
            ]
        elif all(isinstance(row, Mapping) for row in value.values()):
            rows = [
                {item_key: item_id, **deepcopy(dict(row))}
                for item_id, row in value.items()
            ]
        else:
            rows = []
    else:
        raise CorrectionBoundaryError(
            OUTPUT_IDENTITY_CONTAINER_INVALID,
            "correction comparison requires identified rows",
        )
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise CorrectionBoundaryError(
            OUTPUT_IDENTITY_INVALID,
            "correction rows must be objects",
        )
    return [deepcopy(row) for row in rows]


def _ids_from_rows(value: Any, *, item_key: str) -> tuple[str, ...]:
    rows = _extract_identity_rows(value, item_key=item_key)
    ids: list[str] = []
    for position, row in enumerate(rows):
        item_id = row.get(item_key)
        if not isinstance(item_id, str) or not item_id.strip():
            raise CorrectionBoundaryError(
                OUTPUT_CORRECTION_SCHEMA_ONLY_UNIDENTIFIED,
                "correction rows must be ID-identified before comparison",
                positions=[position],
            )
        ids.append(item_id)
    if len(set(ids)) != len(ids):
        raise CorrectionBoundaryError(
            OUTPUT_IDENTITY_DUPLICATE,
            "correction rows contain duplicate IDs",
        )
    return tuple(ids)


def semantic_projection(
    value: Any,
    *,
    allowed_ids: Iterable[str] | None = None,
    item_key: str = "item_id",
) -> dict[str, dict[str, Any]]:
    requested = (
        normalize_allowed_ids(allowed_ids)
        if allowed_ids is not None
        else _ids_from_rows(value, item_key=item_key)
    )
    observed = validate_identity(
        value,
        requested,
        known_ids=requested,
        mode="auto",
        item_key=item_key,
    ).require_valid()
    return {
        item_id: {
            key: deepcopy(field_value)
            for key, field_value in row.items()
            if key != item_key
        }
        for item_id, row in observed.by_id.items()
    }


def validate_schema_only_repair(
    original: Any,
    corrected: Any,
    *,
    allowed_ids: Iterable[str] | None = None,
    item_key: str = "item_id",
) -> None:
    """Reject schema-only corrections that change any identified row payload."""
    original_ids = _ids_from_rows(original, item_key=item_key)
    corrected_ids = _ids_from_rows(corrected, item_key=item_key)
    if Counter(original_ids) != Counter(corrected_ids):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS,
            "schema-only repair changed row identity",
            item_ids=sorted(set(original_ids) ^ set(corrected_ids)),
        )
    ids = normalize_allowed_ids(allowed_ids) if allowed_ids is not None else original_ids
    if set(ids) != set(original_ids):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS,
            "schema-only repair allowed IDs do not match the original rows",
            item_ids=sorted(set(ids) ^ set(original_ids)),
        )
    before = semantic_projection(original, allowed_ids=ids, item_key=item_key)
    after = semantic_projection(corrected, allowed_ids=ids, item_key=item_key)
    if before != after:
        changed = tuple(sorted(
            item_id for item_id in set(before) | set(after)
            if before.get(item_id) != after.get(item_id)
        ))
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS,
            "schema-only repair changed semantic row content",
            item_ids=changed,
        )


def _row_without_identity(row: Mapping[str, Any], item_key: str) -> dict[str, Any]:
    return {
        key: deepcopy(value) for key, value in row.items()
        if key != item_key
    }


def validate_identity_repair(
    original: Any,
    corrected: Any,
    *,
    allowed_ids: Iterable[str],
    proof: IdentityRepairProof,
    item_key: str = "item_id",
) -> None:
    """Allow only ID changes proven by unique semantic-row hashes."""
    ids = normalize_allowed_ids(allowed_ids)
    if not isinstance(proof, IdentityRepairProof) or not _nonempty_string(proof.source_hash):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID,
            "identity repair requires a source-bound proof",
        )
    before_rows = _extract_identity_rows(original, item_key=item_key)
    after_rows = _extract_identity_rows(corrected, item_key=item_key)
    if len(before_rows) != len(after_rows):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID,
            "identity repair cannot add or remove rows",
        )
    before_hashes = [
        content_hash(_row_without_identity(row, item_key)) for row in before_rows
    ]
    after_hashes = [
        content_hash(_row_without_identity(row, item_key)) for row in after_rows
    ]
    if Counter(before_hashes) != Counter(after_hashes):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID,
            "identity repair changed row semantics",
        )
    if any(count != 1 for count in Counter(before_hashes).values()):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID,
            "identity repair is ambiguous because row semantics repeat",
        )
    assignments = dict(proof.assignments)
    if len(set(assignments.values())) != len(assignments):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID,
            "identity proof assigns one ID more than once",
        )
    if set(assignments.values()) != set(ids):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID,
            "identity proof must cover the exact allowed ID set",
        )
    result = validate_identity(
        corrected,
        ids,
        known_ids=ids,
        mode="auto",
        item_key=item_key,
    ).require_valid()
    for item_id, row in result.by_id.items():
        row_hash = content_hash(_row_without_identity(row, item_key))
        if assignments.get(row_hash) != item_id:
            raise CorrectionBoundaryError(
                OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID,
                "identity proof does not bind this row and ID",
                item_id=item_id,
                row_hash=row_hash,
            )


def _read_identifier(value: Any, name: str) -> str:
    if isinstance(value, Mapping):
        candidate = value.get(name) or value.get("id")
    else:
        candidate = getattr(value, name, None) or getattr(value, "id", None)
    if not _nonempty_string(candidate):
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
            f"semantic repair requires {name}",
            field=name,
        )
    return candidate


def _replace_path(value: Any, path: str, replacement: Any) -> Any:
    parts = [part for part in path.split(".") if part]
    if not parts:
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
            "semantic repair target field is empty",
        )
    result = deepcopy(value)
    cursor = result
    for part in parts[:-1]:
        if not isinstance(cursor, dict) or not isinstance(cursor.get(part), dict):
            raise CorrectionBoundaryError(
                OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
                "semantic repair target field does not exist",
                field=path,
            )
        cursor = cursor[part]
    if not isinstance(cursor, dict) or parts[-1] not in cursor:
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
            "semantic repair target field does not exist",
            field=path,
        )
    cursor[parts[-1]] = replacement
    return result


def _read_path(value: Any, path: str) -> Any:
    cursor = value
    for part in [part for part in path.split(".") if part]:
        if not isinstance(cursor, dict) or part not in cursor:
            raise CorrectionBoundaryError(
                OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
                "semantic repair target field does not exist",
                field=path,
            )
        cursor = cursor[part]
    return cursor


def validate_semantic_repair(
    original: Any,
    corrected: Any,
    *,
    finding: Any,
    directive: Any,
    target: RepairTarget,
    item_key: str = "item_id",
) -> None:
    """Require finding/directive authorization and an exact content target."""
    finding_id = _read_identifier(finding, "finding_id")
    directive_id = _read_identifier(directive, "directive_id")
    target.require_precise()
    directive_finding_id = (
        directive.get("finding_id")
        if isinstance(directive, Mapping)
        else getattr(directive, "finding_id", None)
    )
    if directive_finding_id is not None and directive_finding_id != finding_id:
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
            "semantic directive is bound to a different finding",
            finding_id=finding_id,
            directive_id=directive_id,
            directive_finding_id=directive_finding_id,
        )
    try:
        before = semantic_projection(original, item_key=item_key)
        after = semantic_projection(corrected, item_key=item_key)
    except (OutputIdentityError, CorrectionBoundaryError):
        return
    if set(before) != set(after) or target.item_id not in before:
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
            "semantic repair cannot change identity or add rows",
        )
    target_text = _read_path(before[target.item_id], target.field)
    if not isinstance(target_text, str) or target_text.count(target.quote) != 1:
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
            "semantic repair quote is not unique in the exact target field",
            item_id=target.item_id,
            field=target.field,
        )
    masked_before = deepcopy(before)
    masked_after = deepcopy(after)
    sentinel = {"__aiedu_semantic_repair_target__": directive_id}
    masked_before[target.item_id] = _replace_path(
        masked_before[target.item_id], target.field, sentinel
    )
    masked_after[target.item_id] = _replace_path(
        masked_after[target.item_id], target.field, sentinel
    )
    if masked_before != masked_after:
        changed = tuple(sorted(
            item_id for item_id in set(masked_before) | set(masked_after)
            if masked_before.get(item_id) != masked_after.get(item_id)
        ))
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
            "semantic repair changed content outside its exact target",
            item_ids=changed,
        )


def validate_correction_boundary(
    kind: CorrectionKind | str,
    original: Any,
    corrected: Any,
    *,
    allowed_ids: Iterable[str] | None = None,
    identity_proof: IdentityRepairProof | None = None,
    finding: Any = None,
    directive: Any = None,
    target: RepairTarget | None = None,
    item_key: str = "item_id",
) -> None:
    try:
        policy = kind if isinstance(kind, CorrectionKind) else CorrectionKind(kind)
    except ValueError as exc:
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_BOUNDARY_INVALID,
            "unknown correction kind",
            kind=str(kind),
        ) from exc
    if policy is CorrectionKind.SCHEMA_ONLY_REPAIR:
        validate_schema_only_repair(
            original, corrected, allowed_ids=allowed_ids, item_key=item_key
        )
        return
    if policy is CorrectionKind.IDENTITY_REPAIR:
        if allowed_ids is None or identity_proof is None:
            raise CorrectionBoundaryError(
                OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID,
                "identity repair requires allowed_ids and identity_proof",
            )
        validate_identity_repair(
            original,
            corrected,
            allowed_ids=allowed_ids,
            proof=identity_proof,
            item_key=item_key,
        )
        return
    if finding is None or directive is None or target is None:
        raise CorrectionBoundaryError(
            OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID,
            "semantic repair requires finding, directive, and target",
        )
    validate_semantic_repair(
        original,
        corrected,
        finding=finding,
        directive=directive,
        target=target,
        item_key=item_key,
    )


__all__ = [
    "CorrectionBoundaryError",
    "CorrectionKind",
    "IdentityContractError",
    "IdentityIssue",
    "IdentityRepairProof",
    "IdentityValidationResult",
    "OUTPUT_CORRECTION_BOUNDARY_INVALID",
    "OUTPUT_CORRECTION_IDENTITY_PROOF_INVALID",
    "OUTPUT_CORRECTION_SCHEMA_ONLY_CHANGED_SEMANTICS",
    "OUTPUT_CORRECTION_SCHEMA_ONLY_UNIDENTIFIED",
    "OUTPUT_CORRECTION_SEMANTIC_TARGET_INVALID",
    "OUTPUT_IDENTITY_CONTAINER_INVALID",
    "OUTPUT_IDENTITY_DUPLICATE",
    "OUTPUT_IDENTITY_EMPTY",
    "OUTPUT_IDENTITY_EMPTY_OBJECT",
    "OUTPUT_IDENTITY_EXTRA",
    "OUTPUT_IDENTITY_INVALID",
    "OUTPUT_IDENTITY_MISSING",
    "OUTPUT_IDENTITY_UNKNOWN",
    "OutputIdentityError",
    "RepairTarget",
    "bind_by_id",
    "build_allowed_id_array_schema",
    "build_allowed_id_schema",
    "build_dynamic_id_schema",
    "build_id_keyed_schema",
    "content_hash",
    "normalize_allowed_ids",
    "semantic_projection",
    "validate_array_identity",
    "validate_correction_boundary",
    "validate_identity",
    "validate_identity_repair",
    "validate_keyed_identity",
    "validate_output_identity",
    "validate_schema_only_repair",
    "validate_semantic_repair",
]
