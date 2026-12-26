"""Allowlisted stage projections with deterministic provenance manifests.

The projections are deliberately constructed from selected fields instead of
copying a whole task context and deleting fields.  A caller can therefore keep
A-only research material, source identities and audit records next to the
frozen plan without accidentally forwarding them to another stage.
"""
from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any

from .contracts import DomainError, digest


CONTEXT_PROJECTION_FLAG = "AIEDU_CONTEXT_PROJECTION_V1"
PROJECTION_VERSION = "aiedu.context-projection.v1"
B_MATERIAL_ACCESS_POLICY = "planning_only_full_text.v1"

_B_TRUE = {"1", "true", "yes", "on", "enabled"}
_B_FORBIDDEN_KEYS = {
    "import_understanding",
    "research_rubrics",
    "material_analysis",
    "material_injection",
    "material_mapping",
    "selected_materials",
    "material_chunks",
    "material_chunk_ids",
    "material_ids",
    "source_id",
    "source_ids",
    "chunk_id",
    "chunk_ids",
    "correction_audit",
    "contract_correction",
    "intent_call",
    "planning_normalizations",
    "planning_warnings",
    "worker_error_diagnostics",
}

_A_ONLY_KEYS = {
    "material_ids",
    "material_analysis",
    "material_injection",
    "material_mapping",
    "selected_materials",
    "material_chunks",
    "material_chunk_ids",
    "import_understanding",
    "research_rubrics",
    "correction_audit",
    "contract_correction",
    "intent_call",
    "planning_normalizations",
    "planning_warnings",
}


class ProjectionManifest(dict):
    """JSON-serialisable manifest returned alongside every projection."""

    @property
    def hash(self) -> str:
        return self.get("manifest_hash", "")


def context_projection_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Return whether the opt-in B projection is enabled."""

    from .feature_modes import feature_enabled
    return feature_enabled("projection", os.environ if environ is None else environ)


def _as_mapping(value: Any) -> dict:
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    return dict(value) if isinstance(value, Mapping) else {}


def _is_forbidden_key(key: str) -> bool:
    lowered = key.lower()
    return lowered in _B_FORBIDDEN_KEYS or lowered in _A_ONLY_KEYS or lowered.endswith("_audit")


def _scrub(value: Any, path: str = "", excluded: list[str] | None = None) -> Any:
    """Copy a selected value while removing A-only keys recursively."""

    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}" if path else key_text
            if _is_forbidden_key(key_text):
                if excluded is not None:
                    excluded.append(child_path)
                continue
            result[key_text] = _scrub(child, child_path, excluded)
        return result
    if isinstance(value, list):
        return [_scrub(child, f"{path}[{index}]", excluded) for index, child in enumerate(value)]
    if isinstance(value, tuple):
        return [_scrub(child, f"{path}[{index}]", excluded) for index, child in enumerate(value)]
    return deepcopy(value)


def _record(entries: list[dict], path: str, value: Any, source_artifact: str, stage: str) -> None:
    entries.append({
        "path": path,
        "source_artifact": source_artifact,
        "consumer_stage": stage,
        "value_hash": digest(value),
    })


def _select_mapping(
    source: Mapping,
    fields: Iterable[str],
    *,
    path_prefix: str,
    source_artifact: str,
    stage: str,
    entries: list[dict],
    excluded: list[str],
) -> dict:
    result: dict[str, Any] = {}
    for field in fields:
        if field not in source:
            continue
        path = f"{path_prefix}.{field}" if path_prefix else field
        value = _scrub(source[field], path, excluded)
        result[field] = value
        _record(entries, path, value, source_artifact, stage)
    return result


def _select_list(
    values: Any,
    fields: Iterable[str],
    *,
    path_prefix: str,
    source_artifact: str,
    stage: str,
    entries: list[dict],
    excluded: list[str],
) -> list[dict]:
    if not isinstance(values, list):
        return []
    result = []
    for index, row in enumerate(values):
        if not isinstance(row, Mapping):
            continue
        item_path = f"{path_prefix}[{index}]"
        projected = _select_mapping(
            row,
            fields,
            path_prefix=item_path,
            source_artifact=source_artifact,
            stage=stage,
            entries=entries,
            excluded=excluded,
        )
        if projected:
            result.append(projected)
    return result


def _manifest(
    projection_name: str,
    stage: str,
    payload: Mapping,
    entries: list[dict],
    source_artifacts: Mapping[str, Any],
    *,
    excluded: list[str] | None = None,
    allowlist: Iterable[str] = (),
) -> ProjectionManifest:
    manifest = ProjectionManifest({
        "schema_version": PROJECTION_VERSION,
        "projection": projection_name,
        "consumer_stage": stage,
        "feature_flag": CONTEXT_PROJECTION_FLAG,
        "payload_hash": digest(payload),
        "allowlist_hash": digest(sorted(allowlist)),
        "fields": sorted(entries, key=lambda row: (row["path"], row["value_hash"])),
        "source_artifacts": {
            str(name): {"value_hash": digest(value)}
            for name, value in sorted(source_artifacts.items())
        },
        "excluded_paths": sorted(set(excluded or [])),
    })
    manifest["manifest_hash"] = digest(manifest)
    return manifest

# B receives only the task contract, the current unit and the frozen plan.
B_CONTEXT_FIELDS = (
    "schema_version", "title", "raw_input", "domain_key", "branch", "runtime_target",
    "difficulty_mode", "difficulty_note", "generation_scope", "hard_constraints",
    "requested_artifacts", "spec_bindings", "subject_bindings",
    "quality_profiles", "output_design", "canonical_domain_key", "format_constraints",
    "safety_constraints",
)

B_UNIT_FIELDS = (
    "unit_id", "unit_key", "title", "artifact_role", "artifact_roles", "required",
    "depends_on", "source_sections", "format_contract", "section_number",
    "display_order", "subject_bindings", "origin", "teaching_arrangement",
    "output_design", "required_sections", "summary_heading", "slot_requirements",
)

B_ARRANGEMENT_CONTENT_FIELDS = (
    "goals", "learner_prerequisites", "scope", "quality_targets", "quality_target_refs",
    "unresolved_conflicts", "execution_contract", "generation_prompt", "output_design",
    "integration_plan",
)

B_ARRANGEMENT_UNIT_FIELDS = (
    "title", "concepts", "question_types", "difficulty_basis", "difficulty_target",
    "quantity", "generation_requirements", "acceptance_criteria", "depends_on_titles",
    "artifact_role", "required_sections", "summary_heading", "knowledge_chain",
    "misconceptions", "question_blueprint",
)

B_BLUEPRINT_FIELDS = (
    "method_version", "task_understanding", "research_summary", "structure", "design",
    "acceptance", "flexibility", "decisions",
)

B_BLUEPRINT_UNIT_FIELDS = (
    "blueprint_unit_id", "title", "purpose", "required_content", "depends_on_titles",
    "knowledge_relations",
)

B_BLUEPRINT_DECISION_FIELDS = (
    "decision_id", "statement", "requirement", "blueprint_unit_ids", "evidence_ids",
    "acceptance_method",
)

B_BLUEPRINT_EVIDENCE_FIELDS = (
    "evidence_id", "claim", "scope", "confidence", "limitation", "used_for",
)

B_TOP_LEVEL_ALLOWLIST = (
    "context", "task_intent", "execution_contract", "unit", "upstream",
    "knowledge_guidance", "teaching_arrangement", "blueprint", "integration_plan",
    "format_constraints", "safety_constraints", "material_access_policy",
    "plan_is_authoritative",
)


def _project_context_for_b(context: Mapping, unit: Mapping, entries: list[dict], excluded: list[str]) -> dict:
    projected = _select_mapping(
        context, B_CONTEXT_FIELDS, path_prefix="context", source_artifact="task_context",
        stage="B", entries=entries, excluded=excluded,
    )
    role = unit.get("artifact_role")
    if isinstance(projected.get("spec_bindings"), list):
        projected["spec_bindings"] = [
            row for row in projected["spec_bindings"]
            if isinstance(row, Mapping) and (
                row.get("artifact_role") == role
                or (role in {"cheatsheet", "book_level", "chapter"}
                    and row.get("artifact_role") == "tutorial")
            )
        ]
    if isinstance(projected.get("subject_bindings"), list):
        projected["subject_bindings"] = [
            row for row in projected["subject_bindings"]
            if isinstance(row, Mapping)
            and (not row.get("unit_keys") or unit.get("unit_key") in row.get("unit_keys", []))
        ]
    domains = {
        str(row.get("domain_key"))
        for row in (unit.get("subject_bindings") or context.get("subject_bindings") or [])
        if isinstance(row, Mapping) and row.get("domain_key")
    }
    if domains and isinstance(projected.get("quality_profiles"), list):
        projected["quality_profiles"] = [
            row for row in projected["quality_profiles"]
            if isinstance(row, Mapping) and str(row.get("domain_key")) in domains
        ]
    return projected


def _project_unit_for_b(unit: Mapping, entries: list[dict], excluded: list[str]) -> dict:
    return _select_mapping(
        unit, B_UNIT_FIELDS, path_prefix="unit", source_artifact="frozen_unit",
        stage="B", entries=entries, excluded=excluded,
    )


def _project_arrangement_for_b(
    arrangement: Any, unit: Mapping, entries: list[dict], excluded: list[str], *, source_artifact: str,
) -> tuple[dict | None, dict | None]:
    if not isinstance(arrangement, Mapping):
        return None, None
    content_value = arrangement.get("content")
    title = unit.get("title")
    if isinstance(content_value, Mapping) and title and isinstance(content_value.get("units"), list):
        matching = [row for row in content_value["units"] if isinstance(row, Mapping) and row.get("title") == title]
        if not matching:
            raise DomainError(
                "TEACHING_ARRANGEMENT_GENERATION_SCOPE_UNBOUND", 422,
                titles=[title],
                matches=[],
            )
        content_value = {**content_value, "units": matching}
    if not isinstance(content_value, Mapping):
        content_value = arrangement if any(key in arrangement for key in B_ARRANGEMENT_CONTENT_FIELDS) else {}
    content = _select_mapping(
        content_value, B_ARRANGEMENT_CONTENT_FIELDS, path_prefix="teaching_arrangement.content",
        source_artifact=source_artifact, stage="B", entries=entries, excluded=excluded,
    )
    content["units"] = _select_list(
        content_value.get("units") if isinstance(content_value, Mapping) else [],
        B_ARRANGEMENT_UNIT_FIELDS, path_prefix="teaching_arrangement.content.units",
        source_artifact=source_artifact, stage="B", entries=entries, excluded=excluded,
    )
    projected = {}
    for key in ("hash", "source_hash", "projection_hash", "method_version"):
        if key not in arrangement:
            continue
        path = f"teaching_arrangement.{key}"
        projected[key] = _scrub(arrangement[key], path, excluded)
        _record(entries, path, projected[key], source_artifact, "B")
    projected["content"] = content
    contract = content.get("execution_contract")
    if not isinstance(contract, Mapping):
        raw_contract = arrangement.get("execution_contract")
        contract = raw_contract if isinstance(raw_contract, Mapping) else None
    return projected, (dict(contract) if isinstance(contract, Mapping) else None)

def _project_blueprint_for_b(
    blueprint: Any, unit: Mapping, entries: list[dict], excluded: list[str],
) -> dict | None:
    if not isinstance(blueprint, Mapping):
        return None
    raw_content = blueprint.get("content")
    content = raw_content if isinstance(raw_content, Mapping) else blueprint
    title = unit.get("title")
    structure = content.get("structure")
    selected_decision_ids: set[str] = set()
    scoped_content = dict(content)
    if isinstance(structure, Mapping) and isinstance(structure.get("units"), list):
        structure_units = [
            row for row in structure["units"]
            if isinstance(row, Mapping) and row.get("title") == title
        ]
        if not structure_units:
            raise DomainError(
                "BLUEPRINT_GENERATION_SCOPE_UNBOUND", 422,
                titles=[title],
                matches=[],
            )
        selected_decision_ids = {
            str(row.get("blueprint_unit_id"))
            for row in structure_units
            if row.get("blueprint_unit_id")
        }
        scoped_content["structure"] = {**structure, "units": structure_units}
    if isinstance(content.get("decisions"), list):
        decisions = []
        for row in content["decisions"]:
            if not isinstance(row, Mapping):
                continue
            bound_ids = {str(value) for value in row.get("blueprint_unit_ids", [])}
            if bound_ids and not (bound_ids & selected_decision_ids):
                continue
            decisions.append(row)
        scoped_content["decisions"] = decisions
        selected_evidence_ids = {
            str(evidence_id)
            for row in decisions
            for evidence_id in row.get("evidence_ids", [])
        }
    else:
        selected_evidence_ids = set()

    projected_content = _select_mapping(
        scoped_content, B_BLUEPRINT_FIELDS, path_prefix="blueprint.content",
        source_artifact="a1_blueprint", stage="B", entries=entries, excluded=excluded,
    )
    projected_structure = projected_content.get("structure")
    if isinstance(projected_structure, Mapping):
        projected_content["structure"] = {
            "units": _select_list(
                projected_structure.get("units", []), B_BLUEPRINT_UNIT_FIELDS,
                path_prefix="blueprint.content.structure.units", source_artifact="a1_blueprint",
                stage="B", entries=entries, excluded=excluded,
            )
        }
    if isinstance(projected_content.get("decisions"), list):
        projected_content["decisions"] = _select_list(
            projected_content["decisions"], B_BLUEPRINT_DECISION_FIELDS,
            path_prefix="blueprint.content.decisions", source_artifact="a1_blueprint",
            stage="B", entries=entries, excluded=excluded,
        )
        selected_evidence_ids &= {
            str(evidence_id)
            for row in projected_content["decisions"]
            for evidence_id in row.get("evidence_ids", [])
        }
    research_summary = projected_content.get("research_summary")
    if isinstance(research_summary, Mapping):
        summary = _scrub(research_summary, "blueprint.content.research_summary", excluded)
        summary["evidence_ids"] = [
            evidence_id for evidence_id in summary.get("evidence_ids", [])
            if str(evidence_id) in selected_evidence_ids
        ]
        projected_content["research_summary"] = summary
    projected = {}
    for key in ("method_version", "hash", "source_hash", "projection_hash", "source_evidence_hash"):
        if key not in blueprint:
            continue
        path = f"blueprint.{key}"
        projected[key] = _scrub(blueprint[key], path, excluded)
        _record(entries, path, projected[key], "a1_blueprint", "B")
    projected["content"] = projected_content
    records = blueprint.get("evidence_records", blueprint.get("evidence"))
    if isinstance(records, list):
        selected_records = [
            row for row in records
            if isinstance(row, Mapping) and str(row.get("evidence_id")) in selected_evidence_ids
        ]
        projected["evidence_records"] = _select_list(
            selected_records, B_BLUEPRINT_EVIDENCE_FIELDS,
            path_prefix="blueprint.evidence_records", source_artifact="a1_blueprint",
            stage="B", entries=entries, excluded=excluded,
        )
    return projected


def _project_upstream_for_b(upstream: Any, entries: list[dict], excluded: list[str]) -> list[dict]:
    rows = []
    for index, row in enumerate(upstream if isinstance(upstream, list) else []):
        if not isinstance(row, Mapping):
            continue
        item = _select_mapping(
            row,
            ("unit_id", "title", "artifact_role", "content_hash", "source_hash",
             "summary_heading", "generation_state", "digest", "truncated", "summary_missing"),
            path_prefix=f"upstream[{index}]", source_artifact="frozen_upstream",
            stage="B", entries=entries, excluded=excluded,
        )
        if "digest" not in item and isinstance(row.get("body"), str):
            body = row["body"]
            item["digest"] = body[:1200]
            item["truncated"] = len(body) > 1200
            _record(entries, f"upstream[{index}].digest", item["digest"], "frozen_upstream", "B")
        rows.append(item)
    return rows


def _record_forbidden_paths(value: Any, path: str, excluded: list[str]) -> None:
    """Record A-only paths even when an allowlist never reads that branch."""

    if isinstance(value, Mapping):
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}" if path else key_text
            if _is_forbidden_key(key_text):
                excluded.append(child_path)
            _record_forbidden_paths(child, child_path, excluded)
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _record_forbidden_paths(child, f"{path}[{index}]", excluded)


def _find_forbidden(value: Any, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}" if path else key_text
            if _is_forbidden_key(key_text):
                found.append(child_path)
            found.extend(_find_forbidden(child, child_path))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            found.extend(_find_forbidden(child, f"{path}[{index}]"))
    return found


def validate_projection_allowlist(payload: Mapping, stage: str) -> bool:
    """Reject fields that escaped a stage allowlist."""

    if not isinstance(payload, Mapping):
        raise DomainError("PROJECTION_PAYLOAD_INVALID", 422, stage=stage)
    allowed = {
        "B": set(B_TOP_LEVEL_ALLOWLIST),
        "A": {"task_input", "context", "raw_request", "stage_artifacts"},
        "A1": {"task_intent", "teaching_arrangement", "blueprint", "research_view",
               "context", "stage_artifacts"},
        "C": {"version", "unit", "criteria"},
    }.get(str(stage).upper())
    if allowed is None:
        raise DomainError("PROJECTION_STAGE_UNKNOWN", 422, stage=stage)
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise DomainError("PROJECTION_UNKNOWN_FIELD", 422, stage=stage, paths=unknown)
    if str(stage).upper() == "C":
        unit = payload.get("unit")
        if isinstance(unit, Mapping):
            unknown_unit = sorted(set(unit) - set(C_UNIT_FIELDS))
            if unknown_unit:
                raise DomainError("PROJECTION_UNKNOWN_FIELD", 422, stage="C",
                                  paths=[f"unit.{key}" for key in unknown_unit])
    if str(stage).upper() == "B":
        forbidden = _find_forbidden(payload)
        if forbidden:
            raise DomainError("PROJECTION_FORBIDDEN_FIELD", 422, stage=stage, paths=forbidden)
        context = payload.get("context")
        if isinstance(context, Mapping):
            unknown_context = sorted(set(context) - set(B_CONTEXT_FIELDS))
            if unknown_context:
                raise DomainError("PROJECTION_UNKNOWN_FIELD", 422, stage="B",
                                  paths=[f"context.{key}" for key in unknown_context])
    return True


def b_projection(
    context: Mapping, plan: Mapping, unit: Mapping, upstream: Iterable[Mapping], knowledge_text: str = "",
) -> tuple[dict, ProjectionManifest]:
    """Build the only payload B may receive for one unit."""

    context = _as_mapping(context)
    plan = _as_mapping(plan)
    unit = _as_mapping(unit)
    entries: list[dict] = []
    excluded: list[str] = []
    upstream_values = list(upstream) if not isinstance(upstream, list) else upstream
    _record_forbidden_paths(context, "context", excluded)
    _record_forbidden_paths(plan, "plan", excluded)
    _record_forbidden_paths(unit, "unit", excluded)
    _record_forbidden_paths(upstream_values, "upstream", excluded)
    projected_context = _project_context_for_b(context, unit, entries, excluded)
    projected_unit = _project_unit_for_b(unit, entries, excluded)
    arrangement, contract = _project_arrangement_for_b(
        plan.get("teaching_arrangement"), unit, entries, excluded,
        source_artifact="a1_teaching_arrangement",
    )
    blueprint = _project_blueprint_for_b(plan.get("blueprint"), unit, entries, excluded)
    projected_upstream = _project_upstream_for_b(upstream_values, entries, excluded)
    intent = plan.get("task_intent", context.get("task_intent"))
    knowledge_guidance = _scrub(knowledge_text, "knowledge_guidance", excluded)
    _record(entries, "knowledge_guidance", knowledge_guidance, "selected_knowledge_guidance", "B")
    payload: dict[str, Any] = {
        "context": projected_context,
        "unit": projected_unit,
        "upstream": projected_upstream,
        "knowledge_guidance": knowledge_guidance,
        "material_access_policy": B_MATERIAL_ACCESS_POLICY,
        "plan_is_authoritative": True,
    }
    _record(entries, "material_access_policy", B_MATERIAL_ACCESS_POLICY,
            "projection_policy", "B")
    _record(entries, "plan_is_authoritative", True, "projection_policy", "B")
    if intent is not None:
        payload["task_intent"] = _scrub(intent, "task_intent", excluded)
        _record(entries, "task_intent", payload["task_intent"], "a_task_intent", "B")
    if contract is not None:
        payload["execution_contract"] = _scrub(contract, "execution_contract", excluded)
        _record(entries, "execution_contract", payload["execution_contract"],
                "a1_teaching_arrangement", "B")
    if arrangement is not None:
        payload["teaching_arrangement"] = arrangement
    if blueprint is not None:
        payload["blueprint"] = blueprint
    if plan.get("integration_plan") is not None:
        payload["integration_plan"] = _scrub(plan["integration_plan"], "integration_plan", excluded)
        _record(entries, "integration_plan", payload["integration_plan"], "a1_integration_plan", "B")
    if projected_context.get("format_constraints") is not None:
        payload["format_constraints"] = projected_context["format_constraints"]
    if projected_context.get("safety_constraints") is not None:
        payload["safety_constraints"] = projected_context["safety_constraints"]
    validate_projection_allowlist(payload, "B")
    manifest = _manifest(
        "b_projection", "B", payload, entries,
        {
            "task_context": context, "frozen_plan": plan, "frozen_unit": unit,
            "upstream": projected_upstream, "knowledge_guidance": knowledge_text,
        },
        excluded=excluded, allowlist=B_TOP_LEVEL_ALLOWLIST,
    )
    return payload, manifest

A_TASK_FIELDS = (
    "title", "raw_input", "domain_key", "branch", "runtime_target", "difficulty_mode",
    "difficulty_note", "generation_scope", "hard_constraints", "requested_artifacts",
    "spec_bindings", "subject_bindings", "execution_policy", "knowledge",
    "research_request", "import_profile_refs", "operation",
)

A_CONTEXT_FIELDS = A_TASK_FIELDS + (
    "knowledge_sources", "import_understanding", "research_rubrics",
    "subject_understanding", "evaluation_frameworks", "quality_profiles",
    "output_design", "planning_skill", "task_intent", "selected_materials",
)

A1_CONTEXT_FIELDS = (
    "spec_bindings", "subject_bindings", "quality_profiles", "knowledge_sources",
    "subject_understanding", "evaluation_frameworks", "output_design", "planning_skill",
)


def stage_artifact(artifact_type: str, content: Any) -> dict:
    """Bind one A-stage artifact to its own stable content hash."""

    value = deepcopy(content)
    artifact = {
        "schema_version": "aiedu.a-stage-artifact.v1",
        "artifact_type": artifact_type,
        "content": value,
        "content_hash": digest(value),
    }
    artifact["artifact_hash"] = digest({
        "artifact_type": artifact_type,
        "content_hash": artifact["content_hash"],
    })
    return artifact


def intent_artifact(content: Any) -> dict:
    return stage_artifact("task_intent", content)


def arrangement_artifact(content: Any) -> dict:
    return stage_artifact("teaching_arrangement", content)


def blueprint_artifact(content: Any) -> dict:
    return stage_artifact("blueprint", content)


def a_stage_artifacts(
    task_intent: Any = None, teaching_arrangement: Any = None, blueprint: Any = None,
) -> dict:
    return {
        "task_intent": intent_artifact(task_intent),
        "teaching_arrangement": arrangement_artifact(teaching_arrangement),
        "blueprint": blueprint_artifact(blueprint),
    }


def a_projection(context: Mapping, task_input: Mapping) -> tuple[dict, ProjectionManifest]:
    """Build an A-only projection; production A remains an explicit stage boundary."""

    context = _as_mapping(context)
    task_input = _as_mapping(task_input)
    entries: list[dict] = []
    excluded: list[str] = []
    task = _select_mapping(
        task_input, A_TASK_FIELDS, path_prefix="task_input", source_artifact="task_input",
        stage="A", entries=entries, excluded=excluded,
    )
    projected_context = _select_mapping(
        context, A_CONTEXT_FIELDS, path_prefix="context", source_artifact="task_context",
        stage="A", entries=entries, excluded=excluded,
    )
    payload = {
        "task_input": task,
        "context": projected_context,
        "raw_request": _scrub(context.get("raw_input", task_input.get("raw_input", "")),
                              "raw_request", excluded),
    }
    validate_projection_allowlist(payload, "A")
    return payload, _manifest(
        "a_projection", "A", payload, entries,
        {"task_context": context, "task_input": task_input}, excluded=excluded,
        allowlist=("task_input", "context", "raw_request", "stage_artifacts"),
    )


def a1_projection(
    context: Mapping, plan: Mapping, research_view: Mapping | None = None,
) -> tuple[dict, ProjectionManifest]:
    """Build a narrow A1 handoff with independent intent/arrangement/blueprint hashes.

    This is a stage-interface implementation. The current production worker
    still uses its historical composite A response; this is not claimed as a
    completed production stage split.
    """

    context = _as_mapping(context)
    plan = _as_mapping(plan)
    research_view = _as_mapping(research_view or {})
    entries: list[dict] = []
    excluded: list[str] = []
    projected_context = _select_mapping(
        context, A1_CONTEXT_FIELDS, path_prefix="context", source_artifact="task_context",
        stage="A1", entries=entries, excluded=excluded,
    )
    intent = plan.get("task_intent", context.get("task_intent"))
    arrangement = plan.get("teaching_arrangement")
    blueprint = plan.get("blueprint")
    payload: dict[str, Any] = {
        "context": projected_context,
        "research_view": _scrub(research_view, "research_view", excluded),
        "stage_artifacts": a_stage_artifacts(intent, arrangement, blueprint),
    }
    if intent is not None:
        payload["task_intent"] = _scrub(intent, "task_intent", excluded)
    if arrangement is not None:
        payload["teaching_arrangement"] = _scrub(arrangement, "teaching_arrangement", excluded)
    if blueprint is not None:
        payload["blueprint"] = _scrub(blueprint, "blueprint", excluded)
    validate_projection_allowlist(payload, "A1")
    return payload, _manifest(
        "a1_projection", "A1", payload, entries,
        {"task_context": context, "frozen_plan": plan, "research_view": research_view},
        excluded=excluded,
        allowlist=("task_intent", "teaching_arrangement", "blueprint", "research_view",
                   "context", "stage_artifacts"),
    )


C_VERSION_FIELDS = (
    "version_id", "id", "schema_version", "content_hash", "plan_hash", "context_hash",
    "quality_policy", "quality_layers", "created_at",
)

C_UNIT_FIELDS = B_UNIT_FIELDS + (
    "body", "items", "content_hash", "material_chunk_ids",
)


def c_projection(version: Mapping, unit: Mapping, criteria: Any) -> tuple[dict, ProjectionManifest]:
    """Build a C review payload from version, unit and frozen criteria only."""

    version = _as_mapping(version)
    unit = _as_mapping(unit)
    entries: list[dict] = []
    excluded: list[str] = []
    projected_version = _select_mapping(
        version, C_VERSION_FIELDS, path_prefix="version", source_artifact="frozen_version",
        stage="C", entries=entries, excluded=excluded,
    )
    projected_unit = _select_mapping(
        unit, C_UNIT_FIELDS, path_prefix="unit", source_artifact="frozen_unit",
        stage="C", entries=entries, excluded=excluded,
    )
    projected_criteria = _scrub(criteria, "criteria", excluded)
    _record(entries, "criteria", projected_criteria, "frozen_criteria", "C")
    payload = {"version": projected_version, "unit": projected_unit,
               "criteria": projected_criteria}
    validate_projection_allowlist(payload, "C")
    return payload, _manifest(
        "c_projection", "C", payload, entries,
        {"frozen_version": version, "frozen_unit": unit, "frozen_criteria": criteria},
        excluded=excluded, allowlist=("version", "unit", "criteria"),
    )


def _looks_like_sha(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdefABCDEF" for character in value)
    )


def validate_dispatch_binding(
    state: Mapping,
    unit: Mapping,
    *,
    expected_plan_hash: str | None = None,
    expected_unit_id: str | None = None,
    expected_context_hash: str | None = None,
    expected_version_id: str | None = None,
    expected_unit_hash: str | None = None,
    verify_plan_hash: bool = True,
) -> None:
    """Reject a stale plan/unit/context/version before dispatch."""

    state = _as_mapping(state)
    unit = _as_mapping(unit)
    plan = _as_mapping(state.get("plan"))
    context = _as_mapping(state.get("context"))
    actual_unit_id = unit.get("unit_id")
    if expected_unit_id is not None and actual_unit_id != expected_unit_id:
        raise DomainError("STALE_UNIT", 409, expected=expected_unit_id, actual=actual_unit_id)
    if expected_unit_hash is not None and digest(unit) != expected_unit_hash:
        raise DomainError("STALE_UNIT", 409, field="unit_hash",
                          expected=expected_unit_hash, actual=digest(unit))
    plan_units = plan.get("units")
    if isinstance(plan_units, list):
        matching_units = [
            row for row in plan_units
            if isinstance(row, Mapping) and row.get("unit_id") == actual_unit_id
        ]
        if len(matching_units) != 1:
            raise DomainError(
                "STALE_UNIT", 409, field="plan_unit_binding",
                unit_id=actual_unit_id, matches=len(matching_units),
            )
        frozen_unit_hash = digest(matching_units[0])
        actual_unit_hash = digest(unit)
        if frozen_unit_hash != actual_unit_hash:
            raise DomainError(
                "STALE_UNIT", 409, field="unit_hash",
                expected=frozen_unit_hash, actual=actual_unit_hash,
            )
    actual_context_hash = context.get("context_hash")
    if expected_context_hash is not None and actual_context_hash != expected_context_hash:
        raise DomainError("STALE_CONTEXT", 409, expected=expected_context_hash,
                          actual=actual_context_hash)
    actual_plan_hash = plan.get("plan_hash")
    if expected_plan_hash is not None and actual_plan_hash != expected_plan_hash:
        raise DomainError("STALE_PLAN", 409, expected=expected_plan_hash, actual=actual_plan_hash)
    if verify_plan_hash and _looks_like_sha(actual_plan_hash):
        computed = digest({key: value for key, value in plan.items() if key != "plan_hash"})
        if computed != actual_plan_hash:
            raise DomainError("STALE_PLAN", 409, field="plan_hash",
                              expected=computed, actual=actual_plan_hash)
    actual_version = state.get("version_id", plan.get("version_id"))
    if expected_version_id is not None and actual_version != expected_version_id:
        raise DomainError("STALE_VERSION", 409, expected=expected_version_id, actual=actual_version)
