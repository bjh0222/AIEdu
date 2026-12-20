"""A-only full-text material binding and self-contained downstream plans."""
from copy import deepcopy

import pytest


def test_full_text_material_manifest_has_no_slice_inventory():
    from app.v2.materials import full_text_coverage

    text = "完整资料\n" * 1000
    coverage = full_text_coverage(text)
    assert coverage["complete"] is True
    assert coverage["mode"] == "full_text"
    assert coverage["chunks"] == 0
    assert coverage["text_sha256"]


def test_material_analysis_requires_every_source_and_existing_units():
    from app.v2.contracts import DomainError
    from app.v2.planning import validate_material_analysis

    analysis = {
        "method_version": "A-material-analysis.v1",
        "decisions": [{
            "source_id": "source-a",
            "detected_role": "task pattern and constraints",
            "applicability": "supporting",
            "assessment": "Useful structure and thresholds were extracted.",
            "utilized_value": ["three grouped categories", "two required review modes"],
            "applied_to_units": ["Unit 1"],
            "limitations": [],
        }],
        "cross_material_findings": [],
        "unresolved": [],
    }
    validated = validate_material_analysis(analysis, ["source-a"], ["Unit 1"])
    assert validated["decisions"][0]["detected_role"] == "task pattern and constraints"
    with pytest.raises(DomainError, match="MATERIAL_ANALYSIS_COVERAGE_INVALID"):
        validate_material_analysis(analysis, ["source-a", "source-b"], ["Unit 1"])
    broken = deepcopy(analysis)
    broken["decisions"][0]["applied_to_units"] = ["Missing unit"]
    with pytest.raises(DomainError, match="MATERIAL_ANALYSIS_UNIT_UNBOUND"):
        validate_material_analysis(broken, ["source-a"], ["Unit 1"])
    salvageable = deepcopy(analysis)
    salvageable["method_version"] = "legacy-material-analysis"
    salvageable.pop("cross_material_findings")
    salvageable.pop("unresolved")
    salvageable["decisions"][0].pop("utilized_value")
    salvageable["decisions"][0].pop("applied_to_units")
    salvageable["decisions"][0].pop("limitations")
    salvageable["decisions"][0]["applicability"] = "insufficient"
    salvageable["decisions"][0]["unexpected_provider_note"] = "drop only this extra key"
    normalized = validate_material_analysis(salvageable, ["source-a"], ["Unit 1"])
    assert normalized["method_version"] == "A-material-analysis.v1"
    assert normalized["decisions"][0]["utilized_value"] == []
    assert normalized["decisions"][0]["applied_to_units"] == []


def test_self_contained_plan_requires_executable_contract_and_forbids_source_ids():
    from app.v2.contracts import DomainError
    from app.v2.planning import validate_self_contained_plan

    content = {
        "execution_contract": {
            "must_follow": ["Produce exactly 4 constructed-response tasks."],
            "must_not": ["Do not add true/false items."],
            "completion_checks": ["Count the four tasks and inspect their form."],
        },
        "units": [{
            "title": "Practice",
            "artifact_role": "exercise",
            "material_mapping": [],
            "generation_requirements": ["Each task requires two concept interactions."],
            "difficulty_target": {
                "level": "hard",
                "minimum_nonroutine_operations": 2,
                "minimum_concept_interactions": 2,
                "minimum_dependency_depth": 2,
                "rationale": "Requires transfer across two concepts.",
                "empirical_status": "not_measured",
            },
            "knowledge_chain": [],
        }],
    }
    validate_self_contained_plan(content, ["source-a"])
    leaked = deepcopy(content)
    leaked["execution_contract"]["must_follow"].append("Follow source-a")
    with pytest.raises(DomainError, match="PLAN_MATERIAL_REFERENCE_FORBIDDEN"):
        validate_self_contained_plan(leaked, ["source-a"])
    missing_contract = deepcopy(content)
    missing_contract.pop("execution_contract")
    with pytest.raises(DomainError, match="B_EXECUTION_CONTRACT_REQUIRED"):
        validate_self_contained_plan(missing_contract, ["source-a"])


def test_B_payload_omits_material_text_and_identity_but_keeps_plan_contract():
    from app.v2.worker import generation_user_payload

    arrangement = {
        "hash": "a" * 64,
        "content": {
            "execution_contract": {
                "must_follow": ["Produce two evidence-based comparisons."],
                "must_not": ["Do not refer to an attachment."],
                "completion_checks": ["Both comparisons are explicit."],
            },
            "units": [{"title": "Unit 1", "generation_requirements": ["Use two comparisons."]}],
        },
    }
    state = {
        "context": {
            "material_ids": ["source-a"],
            "raw_input": "Use the supplied example.",
            "hard_constraints": [],
            "domain_key": "general",
            "branch": "",
            "runtime_target": "",
            "spec_bindings": [],
            "subject_bindings": [],
        },
        "plan": {"teaching_arrangement": arrangement},
    }
    payload = generation_user_payload(
        state,
        {"title": "Unit 1", "artifact_role": "tutorial", "teaching_arrangement": {},
         "subject_bindings": []},
        upstream=[],
        knowledge_text="",
        material_policy="full_text_planning_only.v1",
    )
    assert "material_chunks" not in payload
    assert "material_ids" not in payload["context"]
    assert payload["material_access_policy"] == "planning_only_full_text.v1"
    assert payload["plan_is_authoritative"] is True
    assert payload["teaching_arrangement"]["content"]["execution_contract"]["must_follow"]


def test_post_planning_material_evidence_is_not_reopened_for_new_runs():
    from app.v2.material_evidence import selected_material_evidence

    state = {
        "execution_policy": {"material_injection_policy": "full_text_planning_only.v1"},
        "context": {"material_ids": ["source-a"]},
        "plan": {"units": []},
    }
    assert selected_material_evidence(state) is None

def test_task_wide_difficulty_target_is_bound_to_item_unit():
    from app.v2.contracts import DomainError, digest
    from app.v2.planning import bind_unit_difficulty_targets, validate_self_contained_plan

    target = {
        "level": "high-difficulty comprehensive",
        "minimum_nonroutine_operations": 1,
        "minimum_concept_interactions": 2,
        "minimum_dependency_depth": 2,
        "rationale": "Requires a proof or construction across two prerequisite concepts.",
        "empirical_status": "not_measured",
    }
    content = {
        "output_design": {"difficulty_target": target},
        "execution_contract": {
            "must_follow": ["Produce one constructed-response task."],
            "must_not": ["Do not add a true/false item."],
            "completion_checks": ["Check the one task against the frozen target."],
        },
        "units": [{
            "title": "Linear-space practice",
            "artifact_role": "exercise",
            "material_mapping": [],
            "generation_requirements": ["Use two concept interactions."],
            "knowledge_chain": [],
        }],
    }

    bindings = bind_unit_difficulty_targets(content)

    assert bindings == [{
        "unit": "Linear-space practice",
        "source": "output_design.difficulty_target",
        "target_hash": digest(target),
    }]
    assert content["units"][0]["difficulty_target"] == target
    validate_self_contained_plan(content, ["source-a"])

    unbound = deepcopy(content)
    unbound["units"][0].pop("difficulty_target")
    unbound.pop("output_design")
    assert bind_unit_difficulty_targets(unbound) == []
    with pytest.raises(DomainError, match="UNIT_DIFFICULTY_TARGET_REQUIRED"):
        validate_self_contained_plan(unbound, ["source-a"])
