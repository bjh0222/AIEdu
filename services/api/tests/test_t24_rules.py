"""Frozen source, quantified scope and stable unit binding."""

import pytest

from app.v2.contracts import DomainError
from test_batched_generation import planned_item, item_for


def grouped(paper=False):
    unit = planned_item(7)
    if paper:
        unit["artifact_role"] = "paper"
    unit["output_design"]["difficulty_target"] = {
        "minimum_nonroutine_operations": 3, "minimum_dependency_depth": 1, "minimum_concept_interactions": 1}
    unit["teaching_arrangement"]["question_blueprint"] = [
        {"group": str(level), "quantity": count, "question_form": "constructed_response",
         "difficulty_basis": {"nonroutine_operations": level}}
        for level, count in [(1, 2), (2, 3), (3, 2)]
    ]
    return unit


def test_preflight_stable_bindings_and_infeasible_intersection():
    from app.v2.plan_rules import compile_rules
    unit = grouped()
    plan = {"units": [unit]}
    rules = compile_rules(plan)
    assert len(rules["units"][unit["unit_id"]]["slots"]) == 7
    unit["title"] = "renamed"
    assert compile_rules(plan) == rules
    unit["teaching_arrangement"]["quantity"] = 6
    with pytest.raises(DomainError, match="PLAN_QUANTITY_CONFLICT"):
        compile_rules(plan)


@pytest.mark.parametrize("paper,explicit", [(False, 0), (False, 2), (True, 0)])
def test_rule_scope_by_frozen_slot(paper, explicit):
    from app.v2.plan_rules import compile_rules
    unit = grouped(paper)
    if explicit:
        unit["teaching_arrangement"]["difficulty_basis"] = {
            "each_item": {"minimum_nonroutine_operations": explicit}}
    result = compile_rules({"units": [unit]})["units"][unit["unit_id"]]
    expected = [0] * 7 if paper else [max(n, explicit) for n in [1, 1, 2, 2, 2, 3, 3]]
    assert [row["minima"].get("nonroutine_operations", 0) for row in result["slots"]] == expected
    assert all(set(rule) >= {"source_ref", "target", "quantifier", "threshold", "unit", "hard", "stage"}
               for rule in result["rules"])
    assert any(rule["quantifier"] == ("aggregate" if paper else "group") for rule in result["rules"])


@pytest.mark.parametrize("fault", ["valid", "six", "identities"])
def test_slot_groups_use_absolute_thresholds(monkeypatch, fault):
    from dataclasses import replace
    from types import SimpleNamespace
    from app.v2 import batching, generation_tools, inference, worker
    from app.v2.plan_rules import compile_rules
    from test_batched_generation import messages, output_schema
    original = batching.plan_batches
    unit = grouped()
    unit["slot_requirements"] = compile_rules({"units": [unit]})["units"][unit["unit_id"]]["slots"]
    monkeypatch.setenv("AIEDU_BATCH_MAX_SLOTS", "4")

    def shuffled(slots, **kw):
        plan = original(slots, **kw)
        batches = [replace(batch, slot_ids=tuple(slots[i-1].slot_id for i in order))
                   for batch, order in zip(plan.batches, [[6, 2, 4], [7, 1, 5, 3]], strict=True)]
        return replace(plan, batches=tuple(batches))

    seen = []
    def respond(*args, **kw):
        slots = kw["data"]["output_batch"]["slots"]
        rows = []
        for slot in reversed(slots):
            pos = int(slot["slot_id"].split(":")[-1])
            minimum = [1, 1, 2, 2, 2, 3, 3][pos-1]
            assert slot["minima"]["nonroutine_operations"] == minimum
            ops = minimum - int(fault == "six" and pos == 6)
            row = item_for(slot, pos)
            row["difficulty_basis"] = {
                "nonroutine_operations": [str(i) for i in range(ops)], "cognitive_operations": ["reason"],
                "prerequisites": ["base"], "concept_interactions": ["combine"],
                "dependency_depth": 1, "rationale": "synthetic"}
            if pos == 5 and fault == "identities":
                row["slot_id"] = slot["slot_id"].replace("0005", "0004")
            rows.append(row)
        seen.append(rows)
        return {"items": rows}, {"call_id": str(len(seen))}, {}

    def correction(*args, **kw):
        err = kw["data"]["validation_error"]
        raise DomainError("FIXTURE_CORRECTION", 422, original=err)

    monkeypatch.setattr(batching, "plan_batches", shuffled)
    monkeypatch.setattr(generation_tools, "generation_with_sources", respond)
    monkeypatch.setattr(inference, "invoke", correction)
    def generate():
        return worker.generate_batched_item_unit("run", "fixture", 1, {"plan": {}}, unit, messages(),
                                                  output_schema(), {"entries": []}, SimpleNamespace(), None)
    if fault == "valid":
        items = generate()[0]
        assert [i["item_id"] for i in items] == [row["slot_id"] for row in unit["slot_requirements"]]
        return
    with pytest.raises(DomainError, match="FIXTURE_CORRECTION") as caught:
        generate()
    error = caught.value.details["original"]
    if fault == "six":
        assert error["details"]["ordinal"] == 6 and error["details"]["slot_id"].endswith(":0006")
    else:
        assert error["details"]["missing_ids"] == ["unit-batch:item:0005"]
        assert "unit-batch:item:0004" in error["details"]["duplicate_ids"]
