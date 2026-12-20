from test_task_run_v2_guards import queued


def test_worker_entry_freezes_partial_bundle_and_registers_report(client):
    from app.v2.research_pipeline import run_knowledge_research
    from app.v2.runtime import claim_root, dump, job, load, write

    created, run = queued(client)
    lease = claim_root(run["run_id"], "worker-research")
    need = {
        "need_id": "need-worker-1",
        "binding_id": "binding-worker-1",
        "field_path": "fields.knowledge_units[].source_basis",
        "need_kind": "fact",
        "question": "离线测试知识缺口",
        "scope": "general",
        "required_evidence_level": "full_text",
        "sufficiency_rule": "one_primary",
        "public_query_hint": "offline test knowledge gap",
        "priority": "useful",
    }
    with write() as db:
        obj = job(db, run["run_id"])
        state = load(obj.state_json)
        state["context"]["research_request"] = {"enabled": False}
        state["task_contract"] = {
            "contract_version": "A-task-contract.v1",
            "domain_key": "general",
            "branch": "",
            "scene": "knowledge_tutorial",
            "artifact_role": "tutorial",
            "generation_scope": "focused",
            "task_common": {"user_goal": "离线测试"},
            "artifact_contracts": [{
                "binding_id": "binding-worker-1",
                "spec_id": "",
                "spec_version": None,
                "spec_snapshot_hash": "a" * 64,
                "profile_id": "knowledge_tutorial.extract.v1",
                "profile_version": "spec-extraction.v1",
                "profile_hash": "b" * 64,
                "scene": "knowledge_tutorial",
                "artifact_role": "tutorial",
                "fields": {},
                "field_resolution": [],
                "assumptions": [],
                "unresolved": [],
            }],
            "knowledge_need_map": [need],
            "assumptions": [],
            "unresolved": [],
            "conflicts": [],
        }
        obj.state_json = dump(state)
        obj.state_revision += 1

    result = run_knowledge_research(run["run_id"], "worker-research", lease["epoch"])
    assert result["bundle"]["contract_version"] == "A1-research-bundle.v1"
    assert result["bundle"]["has_raw_web_text"] is False
    assert result["reports"][0]["answer_status"] in {"insufficient", "no_relevant_evidence"}
    assert result["reports"][0]["registration"]["status"] == "registered"

    with write() as db:
        state = load(job(db, run["run_id"]).state_json)
    assert state["research_bundle"]["contract_version"] == "A1-research-bundle.v1"
    assert state["research_reports"][0]["need_id"] == "need-worker-1"
    assert state["stages"]["researching"] == "done"