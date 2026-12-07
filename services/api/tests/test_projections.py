from __future__ import annotations

import json
from copy import deepcopy

import pytest


A_ONLY_SENTINEL = "A_ONLY_SENTINEL_8f1"
SOURCE_SENTINEL = "SOURCE_SENTINEL_8f1"
CHUNK_SENTINEL = "CHUNK_SENTINEL_8f1"
MATERIAL_SENTINEL = "MATERIAL_SENTINEL_8f1"
UNIT2_SENTINEL = "UNIT2_SENTINEL_8f1"
AUDIT_SENTINEL = "AUDIT_SENTINEL_8f1"


def _context():
    return {
        "schema_version": "aiedu.task-run.v2",
        "title": "Unit 1 practice",
        "raw_input": "Create a four-item exercise for Unit 1.",
        "domain_key": "math_logic",
        "branch": "algebra",
        "runtime_target": "",
        "difficulty_mode": "challenge",
        "difficulty_note": "Require transfer.",
        "generation_scope": "focused",
        "hard_constraints": ["Use exactly four items."],
        "requested_artifacts": ["exercise"],
        "spec_bindings": [{
            "artifact_role": "exercise",
            "snapshot": {"scene": "exercise", "material_mapping": [SOURCE_SENTINEL]},
        }],
        "subject_bindings": [{"domain_key": "math_logic", "unit_keys": ["exercise:0:0"]}],
        "execution_policy": {"material_injection_policy": "full_text_planning_only.v1"},
        "quality_profiles": [
            {"domain_key": "math_logic", "profile_id": "q-math", "rules": []},
            {"domain_key": "general", "profile_id": "q-general", "rules": []},
        ],
        "output_design": {"mode": "exercise"},
        "canonical_domain_key": "math_logic",
        "format_constraints": ["Use GFM checkboxes only."],
        "safety_constraints": ["Never claim verification."],
        "import_understanding": [{"profile": {"id": "import-1"}, "text": A_ONLY_SENTINEL}],
        "research_rubrics": [{"id": "rubric-1", "text": A_ONLY_SENTINEL}],
        "material_analysis": {"decisions": [{"source_id": SOURCE_SENTINEL}]},
        "selected_materials": [{"source_id": SOURCE_SENTINEL, "text": MATERIAL_SENTINEL}],
        "material_chunks": [{"source_id": SOURCE_SENTINEL,
                              "chunk_id": CHUNK_SENTINEL, "text": MATERIAL_SENTINEL}],
        "material_ids": [SOURCE_SENTINEL],
        "source_id": SOURCE_SENTINEL,
        "chunk_id": CHUNK_SENTINEL,
        "agent_audit": {"detail": AUDIT_SENTINEL},
        "context_hash": "c" * 64,
    }


def _unit():
    return {
        "unit_id": "u1",
        "unit_key": "exercise:0:0",
        "title": "Unit 1",
        "artifact_role": "exercise",
        "artifact_roles": ["exercise", "answer"],
        "required": True,
        "depends_on": [],
        "source_sections": ["Practice"],
        "format_contract": "exercise.chapter.v1",
        "section_number": 1,
        "display_order": 0,
        "subject_bindings": [{"domain_key": "math_logic", "unit_keys": ["exercise:0:0"]}],
        "origin": "generated",
        "teaching_arrangement": {"quantity": 4},
        "output_design": {"mode": "exercise"},
        "required_sections": [],
        "summary_heading": None,
        "material_chunk_ids": [CHUNK_SENTINEL],
        "body": "C unit body",
        "items": [{"item_id": "i1", "stem_markdown": "C item", "answer": {"final": "2", "reasoning": "1+1=2"}}],
        "content_hash": "unit-content-hash",
        "material_mapping": [SOURCE_SENTINEL],
    }


def _plan():
    unit_1 = {
        "title": "Unit 1",
        "concepts": ["function"],
        "question_types": ["constructed_response"],
        "difficulty_basis": {"nonroutine": True},
        "difficulty_target": {"level": "hard"},
        "quantity": 4,
        "material_mapping": [],
        "generation_requirements": ["Ask for transfer, not a numeric clone."],
        "acceptance_criteria": ["Four explicit constructed responses."],
        "depends_on_titles": [],
        "artifact_role": "exercise",
        "required_sections": [],
        "summary_heading": None,
        "knowledge_chain": [],
        "misconceptions": [],
        "question_blueprint": [{
            "group": "transfer",
            "target": "concept interaction",
            "question_form": "constructed_response",
            "quantity": 4,
            "answer_requirement": "Show the reasoning.",
            "difficulty_basis": {"nonroutine": True},
        }],
    }
    unit_2 = {"title": UNIT2_SENTINEL, "quantity": 99}
    return {
        "plan_hash": "p" * 64,
        "task_intent": {
            "task_type": "exercise",
            "goal": "four transfer items",
            "conflicts": [],
        },
        "teaching_arrangement": {
            "hash": "a" * 64,
            "content": {
                "goals": ["Make the concept usable."],
                "learner_prerequisites": ["function notation"],
                "scope": "focused",
                "units": [unit_1, unit_2],
                "quality_targets": ["Use transfer-level items."],
                "quality_target_refs": [],
                "unresolved_conflicts": [],
                "execution_contract": {
                    "must_follow": ["Produce exactly four items."],
                    "must_not": ["Do not mention source files."],
                    "completion_checks": ["Count all four items."],
                },
                "generation_prompt": "Generate the requested exercise.",
                "output_design": {"mode": "exercise"},
                "integration_plan": None,
            },
            "audit_log": AUDIT_SENTINEL,
        },
        "blueprint": {
            "hash": "b" * 64,
            "content": {
                "method_version": "A1-blueprint.v1",
                "task_understanding": {"task_type": "exercise", "audience": "",
                                       "goals": ["transfer"], "constraints": []},
                "research_summary": {"key_findings": [], "evidence_ids": ["e1", "e2"],
                                     "unresolved_questions": []},
                "structure": {"units": [
                    {"blueprint_unit_id": "bu1", "title": "Unit 1", "purpose": "Practice",
                     "required_content": ["transfer"], "depends_on_titles": [],
                     "knowledge_relations": []},
                    {"blueprint_unit_id": "bu2", "title": UNIT2_SENTINEL, "purpose": "Other",
                     "required_content": ["other"], "depends_on_titles": [],
                     "knowledge_relations": []},
                ]},
                "design": {"difficulty_strategy": ["transfer"], "teaching_or_assessment_strategy": [],
                           "required_methods": [], "avoid": []},
                "acceptance": {"hard_requirements": [], "quality_requirements": [],
                               "verification_methods": []},
                "flexibility": {"b_may_decide": [], "must_return_to_a_if_changed": []},
                "decisions": [
                    {"decision_id": "d1", "statement": "Keep four items.",
                     "requirement": "must_follow", "blueprint_unit_ids": ["bu1"],
                     "evidence_ids": ["e1"], "acceptance_method": "Count."},
                    {"decision_id": "d2", "statement": UNIT2_SENTINEL,
                     "requirement": "must_follow", "blueprint_unit_ids": ["bu2"],
                     "evidence_ids": ["e2"], "acceptance_method": "Other."},
                ],
            },
            "evidence_records": [
                {"evidence_id": "e1", "source": {"source_id": SOURCE_SENTINEL,
                                                  "title": A_ONLY_SENTINEL},
                 "claim": "Useful transfer evidence.", "location": {},
                 "scope": "unit", "confidence": "high", "limitation": "",
                 "used_for": ["arrangement"]},
                {"evidence_id": "e2", "source": {"source_id": SOURCE_SENTINEL},
                 "claim": UNIT2_SENTINEL, "location": {}, "scope": "unit",
                 "confidence": "low", "limitation": "", "used_for": ["other"]},
            ],
        },
        "material_analysis": {"decisions": [{"source_id": SOURCE_SENTINEL}]},
        "import_understanding": [{"text": A_ONLY_SENTINEL}],
    }


def _upstream():
    return [{
        "unit_id": "u0",
        "title": "Prior unit",
        "body": "A bounded prior summary.",
        "source_id": SOURCE_SENTINEL,
        "chunk_id": CHUNK_SENTINEL,
    }]


def _collect_keys(value, prefix=""):
    keys = set()
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else key
            keys.add(path)
            keys.update(_collect_keys(child, path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            keys.update(_collect_keys(child, f"{prefix}[{index}]"))
    return keys


def test_b_projection_allowlist_excludes_a_only_fields_and_values():
    from app.v2.projections import B_CONTEXT_FIELDS, b_projection

    payload, manifest = b_projection(
        _context(), _plan(), _unit(), _upstream(), "selected guidance")

    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for sentinel in (A_ONLY_SENTINEL, SOURCE_SENTINEL, CHUNK_SENTINEL,
                     MATERIAL_SENTINEL, UNIT2_SENTINEL, AUDIT_SENTINEL):
        assert sentinel not in serialized
    assert set(payload["context"]) <= set(B_CONTEXT_FIELDS)
    assert "material_chunks" not in payload
    assert "material_ids" not in payload["context"]
    assert "material_mapping" not in payload["context"]["spec_bindings"][0]["snapshot"]
    assert payload["material_access_policy"] == "planning_only_full_text.v1"
    assert payload["plan_is_authoritative"] is True
    assert payload["unit"]["unit_id"] == "u1"
    assert payload["context"]["quality_profiles"] == [{
        "domain_key": "math_logic", "profile_id": "q-math", "rules": []}]
    assert payload["teaching_arrangement"]["content"]["units"][0]["title"] == "Unit 1"
    assert payload["blueprint"]["content"]["structure"]["units"][0]["title"] == "Unit 1"
    assert [row["decision_id"] for row in payload["blueprint"]["content"]["decisions"]] == ["d1"]
    assert payload["knowledge_guidance"] == "selected guidance"
    assert payload["execution_contract"]["must_follow"] == ["Produce exactly four items."]
    assert manifest["projection"] == "b_projection"
    assert manifest["consumer_stage"] == "B"
    assert manifest["manifest_hash"]
    assert manifest["fields"]
    assert all({"path", "source_artifact", "consumer_stage", "value_hash"} <= set(row)
               for row in manifest["fields"])
    assert "context.import_understanding" in manifest["excluded_paths"]
    assert "context.spec_bindings[0].snapshot.material_mapping" in manifest["excluded_paths"]
    assert manifest["excluded_paths"] == sorted(set(manifest["excluded_paths"]))


def test_projection_hash_is_stable_and_tracks_only_selected_fields():
    from app.v2.contracts import digest
    from app.v2.projections import b_projection

    first, first_manifest = b_projection(
        _context(), _plan(), _unit(), _upstream(), "guidance")
    second, second_manifest = b_projection(
        _context(), _plan(), _unit(), _upstream(), "guidance")
    assert first == second
    assert first_manifest["payload_hash"] == digest(first)
    assert first_manifest["manifest_hash"] == second_manifest["manifest_hash"]

    changed_a_only = _context()
    changed_a_only["import_understanding"][0]["text"] = "different A-only text"
    same_payload, _ = b_projection(
        changed_a_only, _plan(), _unit(), _upstream(), "guidance")
    assert same_payload == first

    changed_unit = _unit()
    changed_unit["teaching_arrangement"]["quantity"] = 5
    changed_payload, _ = b_projection(
        _context(), _plan(), changed_unit, _upstream(), "guidance")
    assert changed_payload != first
    assert changed_payload["unit"]["teaching_arrangement"]["quantity"] == 5


def test_projection_allowlist_rejects_unknown_or_forbidden_fields():
    from app.v2.contracts import DomainError
    from app.v2.projections import b_projection, validate_projection_allowlist

    payload, _ = b_projection(_context(), _plan(), _unit(), _upstream(), "guidance")
    with pytest.raises(DomainError) as unknown:
        validate_projection_allowlist({**payload, "unexpected": True}, "B")
    assert unknown.value.code == "PROJECTION_UNKNOWN_FIELD"

    with pytest.raises(DomainError) as forbidden:
        validate_projection_allowlist({
            **payload,
            "context": {**payload["context"], "source_id": SOURCE_SENTINEL},
        }, "B")
    assert forbidden.value.code == "PROJECTION_FORBIDDEN_FIELD"


def test_flag_off_keeps_legacy_payload_and_flag_on_uses_projection(monkeypatch):
    from app.v2 import worker
    from app.v2.projections import CONTEXT_PROJECTION_FLAG

    state = {"context": _context(), "plan": _plan()}
    planned = _unit()
    legacy_chunks = [{"source_id": SOURCE_SENTINEL, "chunk_id": CHUNK_SENTINEL,
                      "text": MATERIAL_SENTINEL, "sha256": "0" * 64}]

    monkeypatch.delenv(CONTEXT_PROJECTION_FLAG, raising=False)
    legacy = worker.generation_user_payload(
        state, planned, _upstream(), legacy_chunks, "guidance")
    assert "material_chunks" in legacy
    assert "import_understanding" in legacy["context"]
    assert "material_access_policy" not in legacy

    monkeypatch.setenv(CONTEXT_PROJECTION_FLAG, "1")
    projected, manifest = worker.generation_user_payload(
        state, planned, _upstream(), legacy_chunks, "guidance", return_manifest=True)
    text = json.dumps(projected, ensure_ascii=False, sort_keys=True)
    assert manifest["projection"] == "b_projection"
    assert "material_chunks" not in projected
    assert "import_understanding" not in text
    assert MATERIAL_SENTINEL not in text
    assert projected["material_access_policy"] == "planning_only_full_text.v1"
    assert projected["plan_is_authoritative"] is True


def test_stage_artifacts_have_independent_hashes():
    from app.v2.projections import a_stage_artifacts

    first = a_stage_artifacts({"intent": "A"}, {"units": ["one"]}, {"decisions": ["d"]})
    second = a_stage_artifacts({"intent": "A"}, {"units": ["one"]}, {"decisions": ["d"]})
    assert first["task_intent"]["artifact_hash"] == second["task_intent"]["artifact_hash"]
    assert first["teaching_arrangement"]["artifact_hash"] == second["teaching_arrangement"]["artifact_hash"]
    assert first["blueprint"]["artifact_hash"] == second["blueprint"]["artifact_hash"]
    assert len({row["artifact_hash"] for row in first.values()}) == 3
    changed = a_stage_artifacts({"intent": "B"}, {"units": ["one"]}, {"decisions": ["d"]})
    assert changed["task_intent"]["artifact_hash"] != first["task_intent"]["artifact_hash"]
    assert changed["teaching_arrangement"]["artifact_hash"] == first["teaching_arrangement"]["artifact_hash"]


def test_stale_plan_unit_and_version_are_rejected_before_dispatch():
    from app.v2.contracts import DomainError, digest
    from app.v2.projections import validate_dispatch_binding

    unit = _unit()
    state = {"context": _context(), "plan": _plan(), "version_id": "v1"}
    state["plan"]["units"] = [deepcopy(unit)]
    state["plan"].pop("plan_hash", None)
    state["plan"]["plan_hash"] = digest(state["plan"])
    validate_dispatch_binding(
        state, unit,
        expected_plan_hash=state["plan"]["plan_hash"],
        expected_unit_id="u1",
        expected_context_hash="c" * 64,
        expected_version_id="v1",
    )

    stale_plan = deepcopy(state)
    stale_plan["plan"]["teaching_arrangement"]["content"]["units"][0]["quantity"] = 5
    with pytest.raises(DomainError) as plan_error:
        validate_dispatch_binding(
            stale_plan, unit,
            expected_plan_hash=state["plan"]["plan_hash"],
            expected_unit_id="u1",
            expected_context_hash="c" * 64,
        )
    assert plan_error.value.code == "STALE_PLAN"

    with pytest.raises(DomainError) as unit_error:
        validate_dispatch_binding(state, unit, expected_unit_id="u2")
    assert unit_error.value.code == "STALE_UNIT"

    stale_unit = deepcopy(unit)
    stale_unit["title"] = "mutated unit"
    with pytest.raises(DomainError) as mutated_unit_error:
        validate_dispatch_binding(
            state, stale_unit,
            expected_plan_hash=state["plan"]["plan_hash"],
            expected_unit_id="u1",
            expected_context_hash="c" * 64,
        )
    assert mutated_unit_error.value.code == "STALE_UNIT"
    assert mutated_unit_error.value.details["field"] == "unit_hash"

    with pytest.raises(DomainError) as version_error:
        validate_dispatch_binding(state, unit, expected_version_id="v2")
    assert version_error.value.code == "STALE_VERSION"


def test_c_projection_does_not_carry_a_only_values():
    from app.v2.projections import c_projection

    version = {"version_id": "v1", "content_hash": "vhash",
               "source_id": SOURCE_SENTINEL, "body": MATERIAL_SENTINEL}
    unit = _unit()
    criteria = {"item_correctness": "required", "source_id": SOURCE_SENTINEL}
    payload, _ = c_projection(version, unit, criteria)
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    assert SOURCE_SENTINEL not in text
    assert MATERIAL_SENTINEL not in text
    assert payload["version"]["version_id"] == "v1"
    assert payload["unit"]["unit_id"] == "u1"
    assert payload["unit"]["body"] == "C unit body"
    assert payload["unit"]["items"][0]["item_id"] == "i1"
    assert payload["unit"]["content_hash"] == "unit-content-hash"
    assert payload["criteria"]["item_correctness"] == "required"
