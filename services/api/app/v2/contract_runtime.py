"""Compile, project and validate versioned model contracts at runtime."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from .model_contracts import (
    BuiltSchema,
    ContractRef,
    ProviderMode,
    build_contract,
    canonical_json,
    stage_contract_id,
)

_TRUE = {"1", "true", "yes", "on"}


class ContractRuntimeError(ValueError):
    def __init__(self, code: str, message: str, **details: Any):
        super().__init__(message)
        self.code = code
        self.details = details


class ContractValidationError(ContractRuntimeError):
    def __init__(self, code: str, path: str, message: str, **details: Any):
        super().__init__(code, message, path=path, **details)
        self.path = path


def contract_enabled() -> bool:
    from .feature_modes import feature_enabled
    return feature_enabled("contract")


def provider_mode_override() -> ProviderMode | None:
    raw = os.getenv("AIEDU_STRUCTURED_CONTRACT_MODE", "").strip()
    if not raw:
        return None
    if raw not in {"strict_json_schema", "json_object", "text"}:
        raise ContractRuntimeError(
            "CONTRACT_PROVIDER_MODE_INVALID",
            "AIEDU_STRUCTURED_CONTRACT_MODE must be strict_json_schema, json_object or text",
            configured_mode=raw,
        )
    return raw  # type: ignore[return-value]


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _matches_type(value: Any, expected: str) -> bool:
    actual = _json_type(value)
    if expected == "number":
        return actual in {"number", "integer"}
    return actual == expected


def _resolve_pointer(schema: dict, ref: str) -> dict:
    if not ref.startswith("#/"):
        raise ContractValidationError("CONTRACT_SCHEMA_REF_UNSUPPORTED", "$", f"unsupported schema reference {ref}")
    current: Any = schema
    for part in ref[2:].split("/"):
        token = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, dict) or token not in current:
            raise ContractValidationError("CONTRACT_SCHEMA_REF_UNRESOLVED", "$", f"unresolved schema reference {ref}")
        current = current[token]
    if not isinstance(current, dict):
        raise ContractValidationError("CONTRACT_SCHEMA_REF_INVALID", "$", f"non-object schema reference {ref}")
    return current


def _validate(value: Any, schema: Any, root: dict, path: str) -> None:
    if not isinstance(schema, dict) or not schema:
        return
    if "$ref" in schema:
        _validate(value, _resolve_pointer(root, str(schema["$ref"])), root, path)
        return
    if "allOf" in schema:
        for index, child in enumerate(schema["allOf"]):
            _validate(value, child, root, path)
    if "anyOf" in schema:
        failures = []
        for child in schema["anyOf"]:
            try:
                _validate(value, child, root, path)
                break
            except ContractValidationError as exc:
                failures.append(exc)
        else:
            raise ContractValidationError("CONTRACT_ANY_OF_MISMATCH", path, "value matches no anyOf branch")
    if "oneOf" in schema:
        successes = 0
        for child in schema["oneOf"]:
            try:
                _validate(value, child, root, path)
                successes += 1
            except ContractValidationError:
                pass
        if successes != 1:
            raise ContractValidationError("CONTRACT_ONE_OF_MISMATCH", path, f"value matches {successes} oneOf branches")
    if "not" in schema:
        try:
            _validate(value, schema["not"], root, path)
        except ContractValidationError:
            pass
        else:
            raise ContractValidationError("CONTRACT_NOT_MISMATCH", path, "value matches forbidden schema")
    if "const" in schema and value != schema["const"]:
        raise ContractValidationError("CONTRACT_CONST_MISMATCH", path, "value does not equal const")
    if "enum" in schema and value not in schema["enum"]:
        raise ContractValidationError("CONTRACT_ENUM_MISMATCH", path, "value is outside enum")
    expected = schema.get("type")
    if expected is not None:
        choices = expected if isinstance(expected, list) else [expected]
        if not any(isinstance(choice, str) and _matches_type(value, choice) for choice in choices):
            raise ContractValidationError("CONTRACT_TYPE_MISMATCH", path, f"expected {choices}, got {_json_type(value)}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < int(schema["minLength"]):
            raise ContractValidationError("CONTRACT_MIN_LENGTH", path, f"string shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > int(schema["maxLength"]):
            raise ContractValidationError("CONTRACT_MAX_LENGTH", path, f"string longer than {schema['maxLength']}")
        if "pattern" in schema and re.search(str(schema["pattern"]), value) is None:
            raise ContractValidationError("CONTRACT_PATTERN_MISMATCH", path, "string does not match pattern")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ContractValidationError("CONTRACT_MINIMUM", path, f"number below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise ContractValidationError("CONTRACT_MAXIMUM", path, f"number above {schema['maximum']}")
    if isinstance(value, dict):
        properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        for key in required:
            if key not in value:
                raise ContractValidationError("CONTRACT_REQUIRED", f"{path}.{key}", "required property is missing")
        additional = schema.get("additionalProperties", True)
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key in properties:
                _validate(child, properties[key], root, child_path)
            elif additional is False:
                raise ContractValidationError("CONTRACT_EXTRA_PROPERTY", child_path, "additional property is forbidden")
            elif isinstance(additional, dict):
                _validate(child, additional, root, child_path)
    if isinstance(value, list):
        if "minItems" in schema and len(value) < int(schema["minItems"]):
            raise ContractValidationError("CONTRACT_MIN_ITEMS", path, f"array has fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > int(schema["maxItems"]):
            raise ContractValidationError("CONTRACT_MAX_ITEMS", path, f"array has more than {schema['maxItems']} items")
        if schema.get("uniqueItems") is True:
            rendered = [canonical_json(item) for item in value]
            if len(set(rendered)) != len(rendered):
                raise ContractValidationError("CONTRACT_UNIQUE_ITEMS", path, "array items are not unique")
        child = schema.get("items")
        if isinstance(child, dict):
            for index, item in enumerate(value):
                _validate(item, child, root, f"{path}[{index}]")


def validate_json_schema(value: Any, schema: dict) -> None:
    _validate(value, schema, schema, "$")


def _pydantic_path(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "$"
    loc = errors[0].get("loc", ())
    path = "$"
    for part in loc:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path


def _schema_keys(value: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            lowered = key.lower()
            if lowered == "schema" or lowered.endswith("_schema") or lowered.startswith("schema_") or "json_schema" in lowered:
                found.append(child_path)
            found.extend(_schema_keys(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_schema_keys(child, f"{path}[{index}]"))
    return found


def project_user_data(value: Any) -> Any:
    """Remove contract metadata from user data without touching values/strings."""
    if isinstance(value, dict):
        projected = {}
        for key, child in value.items():
            lowered = str(key).lower()
            if lowered == "schema" or lowered.endswith("_schema") or lowered.startswith("schema_") or "json_schema" in lowered:
                continue
            projected[key] = project_user_data(child)
        return projected
    if isinstance(value, list):
        return [project_user_data(item) for item in value]
    return value


def schema_text(schema: dict) -> str:
    return canonical_json(schema).decode("utf-8")


def append_schema_once(system: str, schema: dict) -> str:
    rendered = schema_text(schema)
    if rendered in system:
        return system
    return (
        system
        + "\nOUTPUT RESPONSE CONTRACT (not an input/output envelope):\n"
        + rendered
        + "\nReturn ONLY the response VALUE described above at the JSON root. Do not echo the "
          "schema or wrap it in an input/output envelope. Supplied IDs and task requirements remain authoritative."
    )


@dataclass(frozen=True)
class CompiledContract:
    ref: ContractRef
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    input_model: type | None
    output_model: type | None
    variant: str

    def validate_input(self, value: Any) -> Any:
        if self.input_model is not None:
            try:
                return self.input_model.model_validate(value)
            except ValidationError as exc:
                raise ContractValidationError(
                    "CONTRACT_INPUT_INVALID", _pydantic_path(exc), "input does not match contract",
                    validation_errors=exc.errors(include_url=False, include_input=False),
                ) from None
        validate_json_schema(value, self.input_schema)
        return value

    def validate_output(self, value: Any) -> Any:
        if self.output_model is not None:
            try:
                return self.output_model.model_validate(value)
            except ValidationError as exc:
                raise ContractValidationError(
                    "OUTPUT_SCHEMA_MISMATCH", _pydantic_path(exc), "provider output does not match contract",
                    validation_errors=exc.errors(include_url=False, include_input=False),
                ) from None
        try:
            validate_json_schema(value, self.output_schema)
        except ContractValidationError as exc:
            if exc.code in {"CONTRACT_TYPE_MISMATCH", "CONTRACT_REQUIRED", "CONTRACT_EXTRA_PROPERTY", "CONTRACT_ENUM_MISMATCH",
                            "CONTRACT_CONST_MISMATCH", "CONTRACT_MIN_ITEMS", "CONTRACT_MAX_ITEMS", "CONTRACT_MIN_LENGTH",
                            "CONTRACT_MAX_LENGTH", "CONTRACT_PATTERN_MISMATCH", "CONTRACT_ANY_OF_MISMATCH", "CONTRACT_ONE_OF_MISMATCH"}:
                details = {key: value for key, value in exc.details.items() if key != "path"}
                raise ContractValidationError(
                    "OUTPUT_SCHEMA_MISMATCH", exc.path, str(exc), schema_code=exc.code, **details
                ) from None
            raise
        return value

    def identity(self) -> dict[str, Any]:
        return self.ref.identity()

    def projection_manifest(self, system: str, user_data: Any) -> dict[str, Any]:
        output_fields = sorted(((self.output_schema.get("properties") or {}).keys()))
        input_fields = sorted(((self.input_schema.get("properties") or {}).keys()))
        rendered = schema_text(self.output_schema)
        return {
            "contract_id": self.ref.contract_id,
            "contract_version": self.ref.version,
            "contract_hash": self.ref.schema_hash,
            "provider_mode": self.ref.provider_mode,
            "variant": self.variant,
            "system_schema_occurrences": system.count(rendered),
            "user_schema_keys": _schema_keys(user_data),
            "input_fields": input_fields,
            "output_fields": output_fields,
            "identity_policy": self.ref.identity_policy,
            "batch_policy": self.ref.batch_policy,
            "correction_policy": self.ref.correction_policy,
        }


def compile_contract(
    contract_id: str,
    *,
    data: dict[str, Any] | None = None,
    legacy_schema: dict[str, Any] | None = None,
    provider_mode: ProviderMode | None = None,
) -> CompiledContract:
    mode = provider_mode or provider_mode_override()
    ref, built = build_contract(
        contract_id, data=data, legacy_schema=legacy_schema, provider_mode=mode
    )
    if ref.provider_mode == "text":
        raise ContractRuntimeError(
            "STRUCTURED_CONTRACT_TEXT_MODE_FORBIDDEN",
            "text mode cannot authorize a structured contract",
            contract_id=contract_id,
        )
    return CompiledContract(
        ref=ref,
        input_schema=built.input_schema,
        output_schema=built.output_schema,
        input_model=built.input_model,
        output_model=built.output_model,
        variant=built.variant,
    )


def resolve_contract_for_stage(
    stage: str | None,
    *,
    data: dict[str, Any] | None,
    legacy_schema: dict[str, Any] | None,
) -> CompiledContract | None:
    if not contract_enabled():
        return None
    if stage == "item_correctness_contract_correcting" and not (isinstance(data, dict) and "original_task" in data):
        raise ContractRuntimeError("PROMPT_INPUT_CONTRACT_INVALID", "missing original task")
    if stage == "item_correctness" and isinstance(data, dict) and "original_task" in data:
        raise ContractRuntimeError("PROMPT_INPUT_CONTRACT_INVALID", "unexpected correction envelope")
    return compile_contract(stage_contract_id(stage), data=data, legacy_schema=legacy_schema)
