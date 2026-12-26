"""Versioned contracts for every structured provider call surface.

The registry is deliberately data-only. It does not authorize calls, inspect a
user database, or decide quality. ``contract_runtime`` compiles and validates
these definitions at the inference boundary.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

ProviderMode = Literal["strict_json_schema", "json_object", "text"]


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def schema_hash(schema: dict) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(schema)).hexdigest()


class GenericContractInput(BaseModel):
    model_config = ConfigDict(extra="allow")


class CriterionContractInput(BaseModel):
    model_config = ConfigDict(extra="allow")
    requests: list[dict]
    fields: dict[str, str]


class DifficultyContractInput(BaseModel):
    model_config = ConfigDict(extra="allow")
    items: list[dict]


class CorrectnessContractInput(BaseModel):
    model_config = ConfigDict(extra="allow")
    items: list[dict]


class CorrectnessCorrectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    original_task: CorrectnessContractInput
    previous_output_untrusted: dict
    validation_error: dict
    output_schema: dict
    method_version: Literal["correctness-only-contract-correction.v1"]
    maximum_calls: Literal[1]


class CorrectnessRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1)
    result: Literal["correct", "incorrect", "undecidable"]
    field: Literal["", "stem_markdown", "answer.final", "answer.reasoning"]
    quote: str
    claim: str
    required_change: str


class CorrectnessOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[CorrectnessRow]


@dataclass(frozen=True)
class ContractRef:
    contract_id: str
    version: int
    schema_hash: str
    input_model: str
    output_model: str
    provider_mode: ProviderMode
    identity_policy: str
    batch_policy: str
    correction_policy: str

    def identity(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "contract_version": self.version,
            "contract_hash": self.schema_hash,
            "provider_mode": self.provider_mode,
        }


@dataclass(frozen=True)
class ContractBuildContext:
    data: dict[str, Any]
    legacy_schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class BuiltSchema:
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    input_model: type[BaseModel] | None
    output_model: type[BaseModel] | None
    variant: str = "default"


@dataclass(frozen=True)
class ContractDefinition:
    contract_id: str
    version: int
    preferred_provider_mode: ProviderMode
    identity_policy: str
    batch_policy: str
    correction_policy: str
    builder: Callable[[ContractBuildContext], BuiltSchema]
    dynamic_schema: bool = False


def _is_json_schema(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    if any(key in value for key in ("$schema", "$defs", "definitions", "properties", "anyOf", "oneOf", "allOf", "not")):
        return True
    return "type" in value and value.get("type") in {
        "object", "array", "string", "integer", "number", "boolean", "null",
    }


def _collect_defs(value: Any, definitions: dict[str, Any]) -> None:
    """Lift nested Pydantic $defs so root-level #/$defs refs remain resolvable."""
    if isinstance(value, dict):
        local = value.pop("$defs", None)
        if local is not None:
            if not isinstance(local, dict):
                raise ValueError("$defs must be an object")
            for name, definition in local.items():
                if not isinstance(name, str) or not name:
                    raise ValueError("$defs names must be non-empty strings")
                existing = definitions.get(name)
                if existing is not None and canonical_json(existing) != canonical_json(definition):
                    raise ValueError(f"conflicting $defs definition: {name}")
                definitions[name] = definition
        for child in value.values():
            _collect_defs(child, definitions)
    elif isinstance(value, list):
        for child in value:
            _collect_defs(child, definitions)


def _lift_nested_defs(schema: dict[str, Any]) -> dict[str, Any]:
    """Copy a recognized schema and lift nested $defs to its root."""
    result = deepcopy(schema)
    definitions = dict(result.get("$defs") or {})
    collected: dict[str, Any] = {}
    for key, child in result.items():
        if key == "$defs":
            continue
        _collect_defs(child, collected)
    for name, definition in collected.items():
        if name in definitions and canonical_json(definitions[name]) != canonical_json(definition):
            raise ValueError(f"conflicting $defs definition: {name}")
        definitions[name] = definition
    if definitions:
        result["$defs"] = definitions
    return result


def _example_string_schema(value: str) -> dict[str, Any]:
    if value in {"string", "integer", "number", "boolean", "null"}:
        return {"type": value}
    if "|" in value:
        choices = [part.strip() for part in value.split("|")]
        if len(choices) > 1 and all(part and " " not in part and len(part) <= 80 for part in choices):
            return {"enum": choices}
    return {"type": "string"}


def normalize_json_schema(value: Any) -> dict[str, Any]:
    """Turn a real JSON Schema or the historical example shape into one schema.

    Historical contracts mix literal example maps with schema fragments. The
    conversion is structural, not semantic: optional keys ending in ``?`` are
    omitted from ``required`` and unknown legacy fields remain allowed so an
    existing valid response is not rejected merely because its example was
    incomplete.
    """
    if _is_json_schema(value):
        return _lift_nested_defs(value)
    if isinstance(value, dict):
        properties: dict[str, Any] = {}
        required: list[str] = []
        definitions: dict[str, Any] = {}
        for raw_key, child in value.items():
            key = raw_key[:-1] if isinstance(raw_key, str) and raw_key.endswith("?") else raw_key
            if not isinstance(key, str) or not key:
                raise ValueError("JSON object keys must be non-empty strings")
            child_schema = normalize_json_schema(child)
            _collect_defs(child_schema, definitions)
            properties[key] = child_schema
            if not (isinstance(raw_key, str) and raw_key.endswith("?")):
                required.append(key)
        schema: dict[str, Any] = {
            "type": "object",
            "properties": properties,
            "additionalProperties": True,
        }
        if required:
            schema["required"] = required
        if definitions:
            schema["$defs"] = definitions
        return schema
    if isinstance(value, list):
        item_schema = normalize_json_schema(value[0]) if value else {}
        # Examples describe element shape. Only an explicit schema fixes cardinality.
        return {"type": "array", "items": item_schema}
    if isinstance(value, str):
        return _example_string_schema(value)
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if value is None:
        return {"type": "null"}
    raise ValueError(f"unsupported legacy schema value: {type(value).__name__}")


def _with_tool_requests(schema: dict[str, Any]) -> dict[str, Any]:
    """Allow the existing, explicitly bounded public-source tool envelope.

    generation_with_sources consumes a tool_requests-only object before it
    exposes a final answer. The contract must admit that intermediate shape or
    a correct tool decision would be rejected before the wrapper can handle it.
    """
    search_request = {
        "type": "object",
        "additionalProperties": False,
        "required": ["name", "query", "index", "reason"],
        "properties": {
            "name": {"const": "search_sources"},
            "query": {"type": "string", "minLength": 1, "maxLength": 400},
            "index": {"enum": ["crossref", "openalex", "europepmc"]},
            "reason": {"type": "string", "minLength": 1, "maxLength": 1000},
        },
    }
    read_request = {
        "type": "object",
        "additionalProperties": False,
        "required": ["name", "url", "reason"],
        "properties": {
            "name": {"const": "read_source"},
            "url": {"type": "string", "pattern": "^https://"},
            "reason": {"type": "string", "minLength": 1, "maxLength": 1000},
        },
    }
    return {
        "anyOf": [
            schema,
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["tool_requests"],
                "properties": {
                    "tool_requests": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"anyOf": [search_request, read_request]},
                    }
                },
            },
        ]
    }


def _generic_input_schema() -> dict[str, Any]:
    return GenericContractInput.model_json_schema()


def _generic_output_schema(legacy_schema: dict[str, Any] | None) -> dict[str, Any]:
    if legacy_schema:
        return normalize_json_schema(legacy_schema)
    return {"type": "object", "properties": {}, "additionalProperties": True}


def _build_generic(context: ContractBuildContext) -> BuiltSchema:
    return BuiltSchema(
        input_schema=_generic_input_schema(),
        output_schema=_generic_output_schema(context.legacy_schema),
        input_model=GenericContractInput,
        output_model=None,
        variant="legacy_schema" if context.legacy_schema else "open_object",
    )


def _build_a1(context: ContractBuildContext) -> BuiltSchema:
    from .planning import BlueprintContractOutput

    return BuiltSchema(
        input_schema=_generic_input_schema(),
        output_schema=BlueprintContractOutput.model_json_schema(),
        input_model=GenericContractInput,
        output_model=BlueprintContractOutput,
        variant="a1-blueprint",
    )


def _build_task_intent(context: ContractBuildContext) -> BuiltSchema:
    from .planning import TaskIntentArtifact

    return BuiltSchema(
        input_schema=_generic_input_schema(),
        output_schema=TaskIntentArtifact.model_json_schema(),
        input_model=GenericContractInput,
        output_model=TaskIntentArtifact,
        variant="a-task-intent",
    )


def _build_teaching_arrangement(context: ContractBuildContext) -> BuiltSchema:
    from .planning import TeachingArrangementArtifact

    return BuiltSchema(
        input_schema=_generic_input_schema(),
        output_schema=TeachingArrangementArtifact.model_json_schema(),
        input_model=GenericContractInput,
        output_model=TeachingArrangementArtifact,
        variant="a-teaching-arrangement",
    )


def _build_b(context: ContractBuildContext) -> BuiltSchema:
    return BuiltSchema(
        input_schema=_generic_input_schema(),
        output_schema=_with_tool_requests(_generic_output_schema(context.legacy_schema)),
        input_model=GenericContractInput,
        output_model=None,
        variant="artifact_role_schema",
    )


def _build_batch_correction(context: ContractBuildContext) -> BuiltSchema:
    return BuiltSchema(
        input_schema=_generic_input_schema(),
        output_schema=_generic_output_schema(context.legacy_schema),
        input_model=GenericContractInput,
        output_model=None,
        variant="bounded_batch_correction_schema",
    )


def _build_correctness(context: ContractBuildContext) -> BuiltSchema:
    """Preserve a request-bound correctness schema when one was supplied.

    The strict identity path expands the allowed item IDs into a dynamic object
    schema. The registry must not replace that request-bound shape with its own
    generic array schema, or the provider contract and the identity consumer
    would validate different wire formats.
    """
    input_type = (CorrectnessCorrectionInput if "original_task" in context.data
                  else CorrectnessContractInput)
    legacy = context.legacy_schema or {}
    properties = legacy.get("properties") if isinstance(legacy, dict) else None
    request_bound = (
        isinstance(properties, dict)
        and isinstance(properties.get("results"), dict)
        and isinstance(properties["results"].get("properties"), dict)
    )
    if request_bound:
        return BuiltSchema(
            input_schema=input_type.model_json_schema(),
            output_schema=normalize_json_schema(context.legacy_schema),
            input_model=input_type,
            output_model=None,
            variant="request_bound",
        )
    return BuiltSchema(
        input_schema=input_type.model_json_schema(),
        output_schema=CorrectnessOutput.model_json_schema(),
        input_model=input_type,
        output_model=CorrectnessOutput,
        variant="item_correctness",
    )


def _build_criterion(context: ContractBuildContext) -> BuiltSchema:
    requests = context.data.get("requests")
    fields = context.data.get("fields")
    if isinstance(requests, list) and isinstance(fields, dict):
        from .criterion_protocol import response_contract
        output_schema = _with_tool_requests(response_contract(requests, fields))
        variant = "request_bound"
    else:
        output_schema = _with_tool_requests(_generic_output_schema(context.legacy_schema))
        variant = "legacy_fallback"
    return BuiltSchema(
        input_schema=CriterionContractInput.model_json_schema(),
        output_schema=output_schema,
        input_model=CriterionContractInput,
        output_model=None,
        variant=variant,
    )


def _build_difficulty(context: ContractBuildContext) -> BuiltSchema:
    rows = context.data.get("items")
    if isinstance(rows, list):
        locks = ((context.data.get("execution_correction") or {}).get("locks") or []
                 if isinstance(context.data.get("execution_correction"), dict) else [])
        from .difficulty_protocol import response_contract
        output_schema = response_contract(rows, locks)
        variant = "request_bound"
    else:
        output_schema = _generic_output_schema(context.legacy_schema)
        variant = "legacy_fallback"
    return BuiltSchema(
        input_schema=DifficultyContractInput.model_json_schema(),
        output_schema=output_schema,
        input_model=DifficultyContractInput,
        output_model=None,
        variant=variant,
    )


REGISTRY: dict[str, ContractDefinition] = {
    "a1.blueprint_planning.v1": ContractDefinition(
        contract_id="a1.blueprint_planning.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="ordered_object_v1",
        batch_policy="single_request",
        correction_policy="bounded_schema_correction",
        builder=_build_a1,
    ),
    "a.task_intent.v1": ContractDefinition(
        contract_id="a.task_intent.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="ordered_object_v1",
        batch_policy="single_request",
        correction_policy="one_bounded_contract_correction",
        builder=_build_task_intent,
    ),
    "a.task_intent_contract_correction.v1": ContractDefinition(
        contract_id="a.task_intent_contract_correction.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="ordered_object_v1",
        batch_policy="single_correction",
        correction_policy="no_second_content_correction",
        builder=_build_task_intent,
    ),
    "a.teaching_arrangement.v1": ContractDefinition(
        contract_id="a.teaching_arrangement.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="ordered_object_v1",
        batch_policy="single_request",
        correction_policy="one_bounded_contract_correction",
        builder=_build_teaching_arrangement,
    ),
    "a.teaching_arrangement_contract_correction.v1": ContractDefinition(
        contract_id="a.teaching_arrangement_contract_correction.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="ordered_object_v1",
        batch_policy="single_correction",
        correction_policy="no_second_content_correction",
        builder=_build_teaching_arrangement,
    ),
    "b.generating.v1": ContractDefinition(
        contract_id="b.generating.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="ordered_object_v1",
        batch_policy="artifact_role_schema",
        correction_policy="bounded_schema_correction",
        builder=_build_b,
        dynamic_schema=True,
    ),
    "b.generating_batch_correction.v1": ContractDefinition(
        contract_id="b.generating_batch_correction.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="slot_id_batch",
        batch_policy="bounded_slot_batch",
        correction_policy="one_bounded_batch_correction",
        builder=_build_batch_correction,
        dynamic_schema=True,
    ),
    "c.item_correctness.v1": ContractDefinition(
        contract_id="c.item_correctness.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="id_keyed_map_v1",
        batch_policy="bounded_groups",
        correction_policy="one_bounded_schema_correction",
        builder=_build_correctness,
    ),
    "c.criterion_assessing.v1": ContractDefinition(
        contract_id="c.criterion_assessing.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="request_id_and_clause_id",
        batch_policy="complete_target_batches",
        correction_policy="bounded_criterion_correction",
        builder=_build_criterion,
        dynamic_schema=True,
    ),
    "c.difficulty_reviewing.v1": ContractDefinition(
        contract_id="c.difficulty_reviewing.v1",
        version=1,
        preferred_provider_mode="strict_json_schema",
        identity_policy="item_id",
        batch_policy="bounded_item_batches",
        correction_policy="one_bounded_difficulty_correction",
        builder=_build_difficulty,
        dynamic_schema=True,
    ),
    "dynamic.stage_dispatch.v1": ContractDefinition(
        contract_id="dynamic.stage_dispatch.v1",
        version=1,
        preferred_provider_mode="json_object",
        identity_policy="forwarded_stage_contract",
        batch_policy="caller_defined",
        correction_policy="caller_defined",
        builder=_build_generic,
        dynamic_schema=True,
    ),
    "legacy.structured_json.v1": ContractDefinition(
        contract_id="legacy.structured_json.v1",
        version=1,
        preferred_provider_mode="json_object",
        identity_policy="ordered_object_v1",
        batch_policy="caller_defined",
        correction_policy="caller_defined",
        builder=_build_generic,
        dynamic_schema=True,
    ),
}


STAGE_CONTRACTS: dict[str, str] = {
    "blueprint_planning": "a1.blueprint_planning.v1",
    "blueprint_contract_correcting": "a1.blueprint_planning.v1",
    "task_intent": "a.task_intent.v1",
    "task_intent_contract_correcting": "a.task_intent_contract_correction.v1",
    "teaching_arrangement": "a.teaching_arrangement.v1",
    "teaching_arrangement_contract_correcting": "a.teaching_arrangement_contract_correction.v1",
    "generating": "b.generating.v1",
    "generating_content_block": "b.generating.v1",
    "generating_source_continuation": "b.generating.v1",
    "generating_contract_correcting": "b.generating.v1",
    "generating_batch_contract_correcting": "b.generating_batch_correction.v1",
    "item_correctness": "c.item_correctness.v1",
    "item_correctness_contract_correcting": "c.item_correctness.v1",
    "criterion_assessing": "c.criterion_assessing.v1",
    "criterion_assessing_source_continuation": "c.criterion_assessing.v1",
    "criterion_contract_correcting": "c.criterion_assessing.v1",
    "difficulty_reviewing": "c.difficulty_reviewing.v1",
    "difficulty_contract_correcting": "c.difficulty_reviewing.v1",
}


def stage_contract_id(stage: str | None) -> str:
    value = stage or ""
    if value.endswith("_json_contract_correcting"):
        value = value[:-len("_json_contract_correcting")]
    return STAGE_CONTRACTS.get(value, "legacy.structured_json.v1")


def build_contract(
    contract_id: str,
    *,
    data: dict[str, Any] | None = None,
    legacy_schema: dict[str, Any] | None = None,
    provider_mode: ProviderMode | None = None,
) -> tuple[ContractRef, BuiltSchema]:
    try:
        definition = REGISTRY[contract_id]
    except KeyError as exc:
        raise KeyError(f"unregistered model contract: {contract_id}") from exc
    built = definition.builder(ContractBuildContext(data=data or {}, legacy_schema=legacy_schema))
    ref = ContractRef(
        contract_id=definition.contract_id,
        version=definition.version,
        schema_hash=schema_hash(built.output_schema),
        input_model=built.input_model.__name__ if built.input_model else "JsonObject",
        output_model=built.output_model.__name__ if built.output_model else built.variant,
        provider_mode=provider_mode or definition.preferred_provider_mode,
        identity_policy=definition.identity_policy,
        batch_policy=definition.batch_policy,
        correction_policy=definition.correction_policy,
    )
    return ref, built


def registry_inventory() -> list[dict[str, Any]]:
    rows = []
    for contract_id, definition in sorted(REGISTRY.items()):
        ref, _ = build_contract(contract_id)
        rows.append({
            "contract_id": contract_id,
            "version": definition.version,
            "schema_hash": ref.schema_hash,
            "preferred_provider_mode": definition.preferred_provider_mode,
            "input_model": ref.input_model,
            "output_model": ref.output_model,
            "dynamic_schema": definition.dynamic_schema,
            "identity_policy": definition.identity_policy,
            "batch_policy": definition.batch_policy,
            "correction_policy": definition.correction_policy,
        })
    return rows


EXPECTED_INVOKE_SITE_COUNT = 50

# Stable site keys are ``<path under app/v2>::<qualname>::invoke#<ordinal>``.
# They ignore line drift. Every syntax-reachable call is JSON-consuming in the
# current code base; none is labelled free text merely to make the inventory pass.
INVOKE_SITE_CONTRACTS: dict[str, str] = {
    "benchmark.py::compile_semantic::invoke#1": "legacy.structured_json.v1",
    "benchmark.py::compile_semantic::invoke#2": "legacy.structured_json.v1",
    "benchmark.py::compile_semantic::invoke#3": "legacy.structured_json.v1",
    "benchmark.py::compile_semantic::invoke#4": "legacy.structured_json.v1",
    "checker.py::_evaluate_core::invoke#1": "legacy.structured_json.v1",
    "checker.py::_evaluate_core::invoke#2": "legacy.structured_json.v1",
    "checker.py::_evaluate_core::invoke#3": "legacy.structured_json.v1",
    "checker.py::l4_review.review_one::invoke#1": "legacy.structured_json.v1",
    "checker_batch.py::invoke_checklists::invoke#1": "legacy.structured_json.v1",
    "checker_batch.py::evaluate_batch::invoke#1": "legacy.structured_json.v1",
    "checker_batch.py::evaluate_batch::invoke#2": "legacy.structured_json.v1",
    "difficulty_review.py::evaluate_difficulty.evaluate_batch::invoke#1": "c.difficulty_reviewing.v1",
    "difficulty_review.py::evaluate_difficulty.evaluate_batch.invoke_correction::invoke#1": "c.difficulty_reviewing.v1",
    "generation_tools.py::generation_with_sources::invoke#1": "dynamic.stage_dispatch.v1",
    "worker.py::generate_batched_item_unit::invoke#1": "b.generating_batch_correction.v1",
    "import_profiles.py::review_bound_profiles::invoke#1": "legacy.structured_json.v1",
    "import_profiles.py::review_research_rubrics::invoke#1": "legacy.structured_json.v1",
    "import_profiles.py::review_research_rubrics.invoke_correction::invoke#1": "legacy.structured_json.v1",
    "inference.py::_invoke_once::invoke#1": "legacy.structured_json.v1",
    "insights.py::execute_cards::invoke#1": "legacy.structured_json.v1",
    "knowledge.py::run_analysis::invoke#1": "legacy.structured_json.v1",
    "knowledge.py::run_analysis::invoke#2": "legacy.structured_json.v1",
    "optimization.py::execute_optimization::invoke#1": "legacy.structured_json.v1",
    "optimization_acceptance.py::verify::invoke#1": "legacy.structured_json.v1",
    "planning.py::bind_legacy_optimization_plan::invoke#1": "legacy.structured_json.v1",
    "planning.py::bind_legacy_optimization_plan::invoke#2": "legacy.structured_json.v1",
    "quality_suite/correctness_only_v1.py::evaluate::invoke#1": "c.item_correctness.v1",
    "quality_suite/correctness_only_v1.py::evaluate::invoke#2": "c.item_correctness.v1",
    "repairs.py::auto_repair::invoke#1": "legacy.structured_json.v1",
    "rubric_research.py::_call::invoke#1": "dynamic.stage_dispatch.v1",
    "synthesis.py::execute_synthesis.invoke_call::invoke#1": "dynamic.stage_dispatch.v1",
    "worker.py::generate_planned_unit::invoke#1": "b.generating.v1",
    "worker.py::ensure_a1_blueprint::invoke#1": "a1.blueprint_planning.v1",
    "worker.py::ensure_a1_blueprint::invoke#2": "a1.blueprint_planning.v1",
    "worker.py::_resolve_a_stage_split::invoke#1": "a.task_intent.v1",
    "worker.py::_resolve_a_stage_split::invoke#2": "a.task_intent_contract_correction.v1",
    "worker.py::_resolve_a_stage_split::invoke#3": "a.teaching_arrangement.v1",
    "worker.py::_resolve_a_stage_split::invoke#4": "a.teaching_arrangement_contract_correction.v1",
    "worker.py::resolve_run_intent::invoke#1": "legacy.structured_json.v1",
    "worker.py::resolve_run_intent::invoke#2": "legacy.structured_json.v1",
    "training.py::plan_training::invoke#1": "legacy.structured_json.v1",
    "training.py::execute.call::invoke#1": "legacy.structured_json.v1",
    "worker.py::resolve_run_intent::invoke#3": "a.teaching_arrangement_contract_correction.v1",
    "worker.py::resolve_run_intent::invoke#8": "a.teaching_arrangement_contract_correction.v1",
    "worker.py::resolve_run_intent::invoke#4": "legacy.structured_json.v1",
    "worker.py::resolve_run_intent::invoke#5": "legacy.structured_json.v1",
    "worker.py::resolve_run_intent::invoke#6": "legacy.structured_json.v1",
    "worker.py::resolve_run_intent::invoke#7": "legacy.structured_json.v1",
    "worker.py::ensure_research_strategy::invoke#1": "legacy.structured_json.v1",
    "worker.py::ensure_research_strategy::invoke#2": "legacy.structured_json.v1",
}

# Explicit free-text classifications are allowed, but the current inventory has
# none: every call either has an output schema or has its returned object/fields
# consumed by JSON-aware code and instructs the model to return JSON.
FREE_TEXT_INVOKE_SITES: set[str] = set()

# Every call site without an explicit output_schema needs concrete, reviewed
# consumer evidence. A system instruction saying "return JSON" is not enough:
# the evidence names the actual key/shape access or the forwarding contract.
INVOKE_SITE_EVIDENCE: dict[str, str] = {
    "benchmark.py::compile_semantic::invoke#1": "output.get(\"label\") is compared with the local control label; no text path consumes it",
    "benchmark.py::compile_semantic::invoke#2": "proposal.get(\"criterion\"/\"search\"/\"replacement\"/\"harmless_replacement\") feeds controlled_pair",
    "benchmark.py::compile_semantic::invoke#3": "refined.get(\"decision_type\"/\"criterion\") gates and supplies the semantic rubric",
    "benchmark.py::compile_semantic::invoke#4": "output.get(\"label\") is appended to panel labels and aggregate_panel consumes it",
    "checker.py::_evaluate_core::invoke#1": "blind.get(\"solutions\") is filtered by item_id and attached as solution rows",
    "checker.py::_evaluate_core::invoke#3": "prepare_review_output and normalized_observations consume the review object",
    "checker.py::l4_review.review_one::invoke#1": "output.get(\"result\") is validated against supported/disagreed/undecidable",
    "checker_batch.py::invoke_checklists::invoke#1": "prepare_review_output/indexed_checks consume reply objects keyed by supplied item IDs",
    "checker_batch.py::evaluate_batch::invoke#1": "blind.get(\"solutions\") is filtered and bound to item audits",
    "checker_batch.py::evaluate_batch::invoke#2": "bind_item_reviews consumes reviewed item objects and their dimensions",
    "import_profiles.py::review_bound_profiles::invoke#1": "output.get(\"dimensions\") is filtered by target dimension IDs and bound",
    "import_profiles.py::review_research_rubrics::invoke#1": "correct_batch consumes dimensions/coverage JSON fields",
    "import_profiles.py::review_research_rubrics.invoke_correction::invoke#1": "correct_batch consumes corrected dimension/coverage JSON fields",
    "insights.py::execute_cards::invoke#1": "output.get(\"cards\") is validated and bound as card rows",
    "knowledge.py::run_analysis::invoke#1": "the returned solution object is passed as blind_solution and later serialized with its audit",
    "knowledge.py::run_analysis::invoke#2": "the returned report object is serialized as the evaluation report and later read by object fields",
    "optimization_acceptance.py::verify::invoke#1": "output.get(\"criteria\") is filtered by requested item IDs and row.get(\"evidence\"/\"result\") is consumed",
    "planning.py::bind_legacy_optimization_plan::invoke#1": "arrangement() parses the returned teaching_arrangement object",
    "planning.py::bind_legacy_optimization_plan::invoke#2": "arrangement() parses the returned realignment object",
    "rubric_research.py::_call::invoke#1": "all callers consume structured fields and retain the returned object",
    "synthesis.py::execute_synthesis.invoke_call::invoke#1": "run_loop invokes this forwarding wrapper only with output_schema and bind_proposal/bind_review consume proposal/review objects",
    "worker.py::resolve_run_intent::invoke#1": "resolve_run_intent parses intent fields, outline, conflicts and nested teaching_arrangement from the result",
    "worker.py::resolve_run_intent::invoke#2": "understanding correction parses the corrected intent/teaching_arrangement object",
    "training.py::plan_training::invoke#1": "plan_training checks blueprint.problems and verifies keys per problem",
    "training.py::execute.call::invoke#1": "complete_integer and training_cpp.deliver validate B packages and C review objects",
    "worker.py::resolve_run_intent::invoke#7": "arrangement(aligned) parses the returned teaching_arrangement object",
}

# Explicit pure-text consumers, if any, belong here and must not also have a
# contract mapping. The current call-site audit found none.
FREE_TEXT_INVOKE_SITES: set[str] = set()
