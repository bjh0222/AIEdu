"""Deterministic planning checks before a B dispatch."""
import pytest

from app.v2.contracts import DomainError
from test_t23_recovery import offline_provider


@pytest.mark.parametrize("defect", ["duplicate", "cycle", "unbound", "forward", "valid"])
def test_blueprint_prerequisite_graph(defect):
    from test_s11_research_blueprint import _blueprint
    from app.v2.planning import a1_blueprint
    payload = _blueprint()
    rows = payload["structure"]["units"]
    rows.append(rows[0] | {"title": "Practice", "blueprint_unit_id": "practice",
                          "depends_on_titles": ["Unit 1"]})
    if defect == "valid":
        assert a1_blueprint(payload)["structure"]["units"][1]["depends_on_titles"] == ["Unit 1"]
        return
    if defect == "duplicate":
        rows[1]["title"] = "Unit 1"
    elif defect == "unbound":
        rows[1]["depends_on_titles"] = ["missing"]
    else:
        rows[0]["depends_on_titles"] = ["Practice"]
        if defect == "forward":
            rows[1]["depends_on_titles"] = []
    with pytest.raises(DomainError, match={
        "duplicate": "BLUEPRINT_UNIT_DUPLICATE", "cycle": "BLUEPRINT_DEPENDENCY_CYCLE",
        "unbound": "BLUEPRINT_DEPENDENCY_INVALID", "forward": "BLUEPRINT_DEPENDENCY_ORDER",
    }[defect]):
        a1_blueprint(payload)


@pytest.mark.parametrize("omit", [None, "导读", "方法比较"])
def test_summary_includes_orientation_and_partial_summary(omit):
    from test_task_adaptive_format import context, tutorial_evaluation
    from app.v2.adaptive_format import apply_design
    ctx = context() | {"raw_input": "写三种方法的教程，最后比较三种方法并总结全书",
                       "requested_artifacts": ["tutorial"]}
    value = tutorial_evaluation()
    content = value["content"]
    rows = content["units"]
    rows.insert(0, rows[1] | {"title": "导读", "artifact_role": "book_level", "depends_on_titles": []})
    sections = content["integration_plan"]["sections"]
    sections[0].update(kind="part_summary", covers_titles=["方法甲", "方法乙"])
    rows[-2]["depends_on_titles"] = sections[0]["covers_titles"]
    targets = [u["title"] for u in rows[:-1] if u["title"] != omit]
    sections[1]["covers_titles"] = rows[-1]["depends_on_titles"] = targets
    if omit:
        with pytest.raises(DomainError, match="INTEGRATION_WHOLE_SUMMARY_COVERAGE"):
            apply_design(ctx, {}, value, [])
        return
    units = apply_design(ctx, {}, value, [])["units"]
    assert units[-1]["depends_on"] == [u["unit_id"] for u in units[:-1]]
    assert units[-2]["depends_on"] == [u["unit_id"] for u in units[1:3]]


@pytest.mark.parametrize("stage", ["intent", "blueprint"])
def test_both_validation_failures_are_safe_and_durable(client, monkeypatch, stage, offline_provider):
    from types import SimpleNamespace
    from app.v2 import model_roles, worker
    from app.v2.runtime import job, load, write
    from app.v2.tasks import snapshot
    from test_a_stage_split import intent_request
    from test_correctness_repair_loop import configured_item_run

    run, base, _ = configured_item_run(client, monkeypatch)
    with write() as db:
        obj = job(db, run)
        state, task = load(obj.state_json), obj.goal_id
    profile = SimpleNamespace(llm_base_url="https://api.deepseek.com/v1", llm_model="deepseek-flash",
                              llm_model_family="deepseek", llm_json_mode=True)
    monkeypatch.setattr(model_roles, "for_role_candidates", lambda *args: [profile])

    class Provider:
        def complete_json(self, system, user, **kw):
            return {"untrusted-content": "secret"}, 1, {"total_tokens": 5}

    with pytest.raises(DomainError, match="CORRECTION_INVALID") as caught:
        if stage == "intent":
            worker._resolve_a_stage_split(run, "fixture", 1, state, lambda _: Provider(),
                                          intent_request(), {}, False, force_split=True)
        else:
            worker.ensure_a1_blueprint(
                run, "fixture", 1, state | {"research_bundle": {"gaps": []}}, {}, {"content": {}},
                context=state["context"], provider_factory=lambda _: Provider(), entries=[],
                planning_skill={"skill_id": "example", "version": "1", "hash": "fixture"})
    result = snapshot(task, run)
    assert result["version_id"] == base
    first, second = result["calls"]
    rejected = result["run_metrics"]["business_rejections"]
    assert rejected[second["call_id"]]["initial_call_id"] == first["call_id"]
    assert "untrusted-content" not in repr((rejected, caught.value.details))
    for key in ("initial_error", "corrected_error"):
        assert caught.value.details[key]["issues"]
