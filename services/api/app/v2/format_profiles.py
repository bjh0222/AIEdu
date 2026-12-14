"""Versioned, code-owned extraction profiles for the five artifact scenes.

Profiles are data-only contracts. They describe which A fields may be derived
from the final request, which fields may become knowledge needs, and the
deterministic sufficiency rule attached to each researchable field. A model
never supplies or owns the profile identity or hash.
"""
from __future__ import annotations

from copy import deepcopy
import re

from .contracts import DomainError, digest


SPEC_PROFILE_VERSION = "spec-extraction.v1"
PROFILE_SCENE_ALIASES = {
    "default_tutorial": "knowledge_tutorial",
    "tutorial": "knowledge_tutorial",
    "exam": "exam_paper",
}
PROFILE_SCENES = (
    "knowledge_tutorial",
    "practical_tutorial",
    "exercise",
    "exam_paper",
    "reading_guide",
)
SUFFICIENCY_RULES = {
    "one_official",
    "one_primary",
    "one_primary_or_two_secondary",
    "two_independent",
    "best_available",
}
EVIDENCE_LEVELS = {
    "metadata", "abstract", "full_text", "official_document", "partial_text",
}
NEED_KINDS = {
    "definition", "fact", "theorem_rule", "official_behavior",
    "curriculum_scope", "assessment_rule", "pedagogy", "context",
    "version_difference",
}


def _field(
    path: str,
    *,
    required: bool = False,
    value_type: str = "object",
    researchable: bool = False,
    need_kind: str | None = None,
    required_evidence_level: str = "full_text",
    sufficiency_rule: str = "one_primary_or_two_secondary",
) -> dict:
    row = {
        "field_path": path,
        "required": required,
        "value_type": value_type,
        "researchable": researchable,
    }
    if researchable:
        row.update(
            need_kind=need_kind or "fact",
            required_evidence_level=required_evidence_level,
            sufficiency_rule=sufficiency_rule,
        )
    return row


def _template(
    profile_id: str,
    artifact_role: str,
    field_specs: list[dict],
    degradation_rules: list[str],
) -> dict:
    researchable = [
        {
            "field_path": row["field_path"],
            "need_kind": row["need_kind"],
            "required_evidence_level": row["required_evidence_level"],
            "sufficiency_rule": row["sufficiency_rule"],
        }
        for row in field_specs
        if row.get("researchable")
    ]
    return {
        "profile_id": profile_id,
        "artifact_role": artifact_role,
        "field_specs": field_specs,
        "researchable_fields": researchable,
        "degradation_rules": degradation_rules,
    }


TEMPLATES = {
    "knowledge_tutorial": _template(
        "knowledge_tutorial.extract.v1",
        "tutorial",
        [
            _field("fields.knowledge_units", required=True, value_type="array"),
            _field("fields.knowledge_units[].core_concepts", value_type="array"),
            _field("fields.knowledge_units[].prerequisites", value_type="array"),
            _field("fields.knowledge_units[].knowledge_relations", value_type="array", researchable=True,
                   need_kind="theorem_rule", sufficiency_rule="one_primary_or_two_secondary"),
            _field("fields.knowledge_units[].required_explanations", value_type="array"),
            _field("fields.knowledge_units[].examples", value_type="array"),
            _field("fields.knowledge_units[].misconceptions", value_type="array"),
            _field("fields.knowledge_units[].counterexamples", value_type="array"),
            _field("fields.knowledge_units[].synthesis_requirements", value_type="array"),
            _field("fields.difficulty_target", required=True, value_type="object"),
            _field("fields.required_sections", value_type="array"),
            _field("fields.source_basis", value_type="array", researchable=True,
                   need_kind="fact", sufficiency_rule="one_primary_or_two_secondary"),
            _field("fields.acceptance_criteria", required=True, value_type="array"),
        ],
        [
            "unknown_context_becomes_assumption_not_conflict",
            "missing_teaching_method_evidence_uses_task_specific_best_available_plan",
        ],
    ),
    "practical_tutorial": _template(
        "practical_tutorial.extract.v1",
        "tutorial",
        [
            _field("fields.tool_or_skill", required=True, value_type="string"),
            _field("fields.target_environment", required=True, value_type="string", researchable=True,
                   need_kind="official_behavior", required_evidence_level="official_document",
                   sufficiency_rule="one_official"),
            _field("fields.product_or_api_version", required=True, value_type="string", researchable=True,
                   need_kind="version_difference", required_evidence_level="official_document",
                   sufficiency_rule="one_official"),
            _field("fields.capabilities", value_type="array", researchable=True,
                   need_kind="official_behavior", required_evidence_level="official_document",
                   sufficiency_rule="one_official"),
            _field("fields.workflow_units", required=True, value_type="array"),
            _field("fields.workflow_units[].entrypoints", value_type="array", researchable=True,
                   need_kind="official_behavior", required_evidence_level="official_document",
                   sufficiency_rule="one_official"),
            _field("fields.workflow_units[].parameters", value_type="array", researchable=True,
                   need_kind="official_behavior", required_evidence_level="official_document",
                   sufficiency_rule="one_official"),
            _field("fields.workflow_units[].failure_modes", value_type="array", researchable=True,
                   need_kind="official_behavior", required_evidence_level="official_document",
                   sufficiency_rule="one_official"),
            _field("fields.workflow_units[].troubleshooting", value_type="array"),
            _field("fields.workflow_units[].risks", value_type="array"),
            _field("fields.scenario_examples", value_type="array"),
            _field("fields.quick_reference_requirements", value_type="array"),
            _field("fields.practice_requirements", value_type="array"),
            _field("fields.version_constraints", value_type="array", researchable=True,
                   need_kind="version_difference", required_evidence_level="official_document",
                   sufficiency_rule="one_official"),
            _field("fields.acceptance_criteria", required=True, value_type="array"),
        ],
        [
            "official_document_unavailable_uses_declared_version_and_limitations",
            "never_claim_runtime_execution_without_actual_execution_evidence",
        ],
    ),
    "exercise": _template(
        "exercise.extract.v1",
        "exercise",
        [
            _field("fields.practice_groups", required=True, value_type="array"),
            _field("fields.practice_groups[].concepts", value_type="array"),
            _field("fields.practice_groups[].question_forms", value_type="array"),
            _field("fields.practice_groups[].difficulty_basis", value_type="object", researchable=True,
                   need_kind="assessment_rule", sufficiency_rule="one_primary_or_two_secondary"),
            _field("fields.practice_groups[].difficulty_target", value_type="object"),
            _field("fields.practice_groups[].answer_requirement", value_type="string"),
            _field("fields.practice_groups[].reasoning_requirement", value_type="string"),
            _field("fields.practice_groups[].misconceptions", value_type="array"),
            _field("fields.practice_groups[].question_blueprint", required=True, value_type="array",
                   researchable=True, need_kind="assessment_rule",
                   sufficiency_rule="best_available"),
            _field("fields.coverage_requirements", required=True, value_type="array"),
            _field("fields.answer_placement", required=True, value_type="string"),
            _field("fields.answer_projection", required=True, value_type="object"),
            _field("fields.grouping_policy", required=True, value_type="string"),
            _field("fields.forbidden_question_patterns", required=True, value_type="array"),
            _field("fields.acceptance_criteria", required=True, value_type="array"),
        ],
        [
            "insufficient_difficulty_evidence_uses_prior_not_measured_claim",
            "missing_source_never_creates_fake_answer_or_reasoning",
        ],
    ),
    "exam_paper": _template(
        "exam_paper.extract.v1",
        "paper",
        [
            _field("fields.paper_definitions", required=True, value_type="array"),
            _field("fields.paper_definitions[].question_type_table", required=True, value_type="array"),
            _field("fields.paper_definitions[].question_groups", required=True, value_type="array"),
            _field("fields.paper_definitions[].question_blueprint", required=True, value_type="array",
                   researchable=True, need_kind="assessment_rule",
                   sufficiency_rule="best_available"),
            _field("fields.paper_definitions[].chapter_or_material_scope", value_type="array"),
            _field("fields.paper_definitions[].answer_section_requirements", value_type="object"),
            _field("fields.paper_definitions[].blank_lines_before_answers", value_type="integer"),
            _field("fields.paper_definitions[].difficulty_target", value_type="object"),
            _field("fields.paper_definitions[].selection_policy", value_type="array", researchable=True,
                   need_kind="assessment_rule", sufficiency_rule="best_available"),
            _field("fields.paper_definitions[].forbidden_sections", value_type="array"),
            _field("fields.scoring_rules", required=True, value_type="array"),
            _field("fields.acceptance_criteria", required=True, value_type="array"),
        ],
        [
            "question_type_table_and_question_blueprint_are_both_required",
            "unknown_total_score_remains_unknown_until_deterministic_scoring_fills_it",
        ],
    ),
    "reading_guide": _template(
        "reading_guide.extract.v1",
        "tutorial",
        [
            _field("fields.document_identity", required=True, value_type="object"),
            _field("fields.chapter_scope", value_type="array"),
            _field("fields.chapter_count", value_type="integer"),
            _field("fields.chapter_count_basis", value_type="string"),
            _field("fields.whole_book_sections", value_type="array"),
            _field("fields.chapter_sections", required=True, value_type="array"),
            _field("fields.chapter_sections[].summary_fields", value_type="object"),
            _field("fields.chapter_sections[].deep_reading_requirements", value_type="object"),
            _field("fields.chapter_sections[].required_quotes", value_type="array"),
            _field("fields.chapter_sections[].cross_references", value_type="array"),
            _field("fields.concept_index_requirements", value_type="array"),
            _field("fields.argument_review_requirements", value_type="array"),
            _field("fields.background_and_debate_requirements", value_type="array", researchable=True,
                   need_kind="context", sufficiency_rule="one_primary_or_two_secondary"),
            _field("fields.self_check_requirements", value_type="array"),
            _field("fields.source_fidelity_rules", required=True, value_type="array"),
            _field("fields.degradation_rules", value_type="array"),
            _field("fields.acceptance_criteria", required=True, value_type="array"),
        ],
        [
            "unrecognized_chapter_structure_degrades_to_single_section",
            "material_text_is_primary_and_external_background_is_additive",
        ],
    ),
}


def canonical_profile_scene(scene: str | None) -> str:
    value = str(scene or "").strip().lower()
    value = PROFILE_SCENE_ALIASES.get(value, value)
    if value not in TEMPLATES:
        raise DomainError(
            "SPEC_PROFILE_UNSUPPORTED",
            422,
            scene=str(scene or ""),
            supported=list(PROFILE_SCENES),
        )
    return value


def _normalize_field_path(path: str) -> str:
    return re.sub(r"\[\d+\]", "[]", str(path or "").strip())


_EXAM_QUESTION_BLUEPRINT_ROW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["item_number"],
    "properties": {
        "item_number": {"type": "integer", "minimum": 1},
        "item_no": {"type": "integer", "minimum": 1},
        "number": {"type": "integer", "minimum": 1},
        "group": {"type": "string"},
        "group_id": {"type": "string"},
        "blueprint_id": {"type": "string"},
        "question_type": {"type": "string"},
        "question_form": {"type": "string"},
        "target": {"type": "string"},
        "quantity": {"type": "integer", "minimum": 0},
        "score": {"type": "number", "minimum": 0},
        "difficulty": {"type": "string"},
        "difficulty_basis": {"type": "object"},
        "source_scope": {"type": "array", "items": {"type": "string"}},
        "concepts": {"type": "array", "items": {"type": "string"}},
        "knowledge_points": {"type": "array", "items": {"type": "string"}},
        "answer_requirement": {"type": "string"},
        "reasoning_requirement": {"type": "string"},
        "required_sections": {"type": "array", "items": {"type": "string"}},
        "material_mapping": {"type": "array", "items": {"type": "string"}},
    },
}


def _contract_schema(field_specs: list[dict]) -> dict:
    properties: dict[str, dict] = {}
    required: list[str] = []
    for row in field_specs:
        direct = row["field_path"]
        if not direct.startswith("fields."):
            continue
        remainder = direct[len("fields."):]
        top, _, nested = remainder.partition(".")
        if not nested:
            properties[top] = {"type": row["value_type"]}
            if row.get("required"):
                required.append(top)
        else:
            item_top = top[:-2] if top.endswith("[]") else top
            if row.get("required") and item_top not in required:
                required.append(item_top)
            if direct == "fields.paper_definitions[].question_blueprint":
                properties[item_top] = {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["question_blueprint"],
                        "properties": {
                            "question_blueprint": {
                                "type": "array",
                                "minItems": 1,
                                "items": deepcopy(_EXAM_QUESTION_BLUEPRINT_ROW_SCHEMA),
                            },
                        },
                    },
                }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(set(required)),
        "properties": properties,
        "field_paths": [row["field_path"] for row in field_specs],
    }


def build_extraction_profile(
    *,
    scene: str,
    artifact_role: str | None = None,
    spec_id: str | None = None,
    spec_version: int | None = None,
    spec_snapshot_hash: str,
) -> dict:
    """Build and hash one profile from immutable code templates and spec identity."""
    profile_scene = canonical_profile_scene(scene)
    template = deepcopy(TEMPLATES[profile_scene])
    snapshot_hash = str(spec_snapshot_hash or "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", snapshot_hash):
        raise DomainError("SPEC_PROFILE_SNAPSHOT_HASH_INVALID", 422, hash=snapshot_hash)
    value = {
        "profile_version": SPEC_PROFILE_VERSION,
        "profile_id": template["profile_id"],
        "spec_id": str(spec_id or ""),
        "spec_version": spec_version,
        "spec_snapshot_hash": snapshot_hash,
        "scene": profile_scene,
        "artifact_role": template["artifact_role"],
        "field_specs": template["field_specs"],
        "researchable_fields": template["researchable_fields"],
        "degradation_rules": template["degradation_rules"],
        "contract_schema": _contract_schema(template["field_specs"]),
    }
    value["profile_hash"] = digest(value)
    validate_extraction_profile(value)
    return value


def validate_extraction_profile(profile: dict) -> dict:
    if not isinstance(profile, dict):
        raise DomainError("SPEC_PROFILE_INVALID", 422, reason="profile_must_be_object")
    if profile.get("profile_version") != SPEC_PROFILE_VERSION:
        raise DomainError("SPEC_PROFILE_VERSION_UNSUPPORTED", 422, version=profile.get("profile_version"))
    scene = canonical_profile_scene(profile.get("scene"))
    expected = TEMPLATES[scene]
    if profile.get("profile_id") != expected["profile_id"]:
        raise DomainError("SPEC_PROFILE_ID_INVALID", 422, profile_id=profile.get("profile_id"))
    if profile.get("artifact_role") != expected["artifact_role"]:
        raise DomainError("SPEC_PROFILE_ROLE_INVALID", 422, artifact_role=profile.get("artifact_role"))
    field_specs = profile.get("field_specs")
    if not isinstance(field_specs, list) or not field_specs:
        raise DomainError("SPEC_PROFILE_FIELDS_INVALID", 422)
    paths: set[str] = set()
    for row in field_specs:
        if not isinstance(row, dict) or not str(row.get("field_path") or "").startswith("fields."):
            raise DomainError("SPEC_PROFILE_FIELDS_INVALID", 422, row=row)
        path = _normalize_field_path(row["field_path"])
        if path in paths:
            raise DomainError("SPEC_PROFILE_FIELD_DUPLICATE", 422, field_path=row["field_path"])
        paths.add(path)
        if row.get("researchable"):
            if row.get("need_kind") not in NEED_KINDS:
                raise DomainError("SPEC_PROFILE_RESEARCH_FIELD_INVALID", 422, field_path=row["field_path"])
            if row.get("required_evidence_level") not in EVIDENCE_LEVELS:
                raise DomainError("SPEC_PROFILE_RESEARCH_FIELD_INVALID", 422, field_path=row["field_path"])
            if row.get("sufficiency_rule") not in SUFFICIENCY_RULES:
                raise DomainError("SPEC_PROFILE_RESEARCH_FIELD_INVALID", 422, field_path=row["field_path"])
    researchable = profile.get("researchable_fields")
    if not isinstance(researchable, list):
        raise DomainError("SPEC_PROFILE_RESEARCH_FIELDS_INVALID", 422)
    for row in researchable:
        if not isinstance(row, dict) or not row.get("field_path") or not row.get("sufficiency_rule"):
            raise DomainError("SPEC_PROFILE_RESEARCH_FIELDS_INVALID", 422, row=row)
        if _normalize_field_path(row["field_path"]) not in paths:
            raise DomainError("SPEC_PROFILE_RESEARCH_FIELDS_INVALID", 422, field_path=row["field_path"])
        if row["sufficiency_rule"] not in SUFFICIENCY_RULES:
            raise DomainError("SPEC_PROFILE_RESEARCH_FIELDS_INVALID", 422, field_path=row["field_path"])
    expected_hash = digest({k: v for k, v in profile.items() if k != "profile_hash"})
    if profile.get("profile_hash") != expected_hash:
        raise DomainError("SPEC_PROFILE_HASH_INVALID", 422, expected=expected_hash, actual=profile.get("profile_hash"))
    return profile


def binding_id_for(binding: dict, *, position: int = 0) -> str:
    return "spec-" + digest({
        "position": position,
        "scene": str((binding or {}).get("scene") or ""),
        "artifact_role": str((binding or {}).get("artifact_role") or ""),
        "spec_id": str((binding or {}).get("spec_id") or ""),
        "spec_version": (binding or {}).get("spec_version"),
        "snapshot_hash": str((binding or {}).get("snapshot_hash") or ""),
    })[:24]


def freeze_binding_extraction_profile(binding: dict, *, position: int = 0) -> dict:
    """Return a binding copy with a stable binding id and frozen profile.

    Existing profiles are preserved only when their identity still matches the
    current snapshot. This prevents deployment drift from silently changing a
    historical task while still allowing legacy bindings to be upgraded before
    they are frozen.
    """
    value = deepcopy(binding or {})
    snapshot_hash = str(value.get("snapshot_hash") or digest(value.get("snapshot") or {}))
    existing = value.get("extraction_profile")
    if existing is not None:
        validate_extraction_profile(existing)
        identity_changed = (
            existing.get("spec_snapshot_hash") != snapshot_hash
            or str(existing.get("spec_id") or "") != str(value.get("spec_id") or "")
            or existing.get("spec_version") != value.get("spec_version")
        )
        if identity_changed:
            raise DomainError("SPEC_PROFILE_STALE", 409, binding_id=value.get("binding_id"))
        value.setdefault("binding_id", binding_id_for(value, position=position))
        return value
    value["binding_id"] = value.get("binding_id") or binding_id_for(value, position=position)
    value["extraction_profile"] = build_extraction_profile(
        scene=value.get("scene"),
        artifact_role=value.get("artifact_role"),
        spec_id=value.get("spec_id"),
        spec_version=value.get("spec_version"),
        spec_snapshot_hash=snapshot_hash,
    )
    return value


def field_spec_for_path(profile: dict, field_path: str) -> dict | None:
    normalized = _normalize_field_path(field_path)
    for row in profile.get("field_specs", []):
        if _normalize_field_path(row.get("field_path", "")) == normalized:
            return row
    return None


def researchable_field_for_path(profile: dict, field_path: str) -> dict | None:
    normalized = _normalize_field_path(field_path)
    for row in profile.get("researchable_fields", []):
        if _normalize_field_path(row.get("field_path", "")) == normalized:
            return row
    return None


def top_level_field_names(profile: dict) -> set[str]:
    names = set()
    for row in profile.get("field_specs", []):
        path = str(row.get("field_path") or "")
        if path.startswith("fields."):
            names.add(path[len("fields."):].split(".", 1)[0].split("[", 1)[0])
    return names


def required_top_level_fields(profile: dict) -> set[str]:
    names = set()
    for row in profile.get("field_specs", []):
        if not row.get("required"):
            continue
        path = str(row.get("field_path") or "")
        if path.startswith("fields."):
            names.add(path[len("fields."):].split(".", 1)[0].split("[", 1)[0])
    return names


def profile_public_summary(profile: dict) -> dict:
    """Small audit projection safe to include in A input."""
    return {
        "profile_id": profile.get("profile_id"),
        "profile_version": profile.get("profile_version"),
        "profile_hash": profile.get("profile_hash"),
        "scene": profile.get("scene"),
        "artifact_role": profile.get("artifact_role"),
        "field_paths": [row.get("field_path") for row in profile.get("field_specs", [])],
        "researchable_fields": deepcopy(profile.get("researchable_fields", [])),
        "degradation_rules": deepcopy(profile.get("degradation_rules", [])),
    }
