"""Offline regression for the distinction between paid responses and accepted candidates."""
from __future__ import annotations

import os
import socket
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_task_run_v2 import owner, post


@pytest.fixture
def offline_provider(monkeypatch):
    from app.config import settings
    from app.db import engine
    from app.v2 import worker

    db = Path(engine.url.database).resolve()
    assert db == Path(__file__).parent / f"test_aiedu{os.environ['AIEDU_TEST_SUFFIX']}.db"
    assert not settings.v2_allow_paid

    def deny_external(*args, **kwargs):
        pytest.fail("Unexpected network connection")

    creating_socket_pair = ContextVar("creating_socket_pair", default=False)
    socket_pair, connect = socket.socketpair, socket.socket.connect

    def local_socket_pair(*args, **kwargs):
        token = creating_socket_pair.set(True)
        try:
            return socket_pair(*args, **kwargs)
        finally:
            creating_socket_pair.reset(token)

    def guard_connect(sock, address):
        if creating_socket_pair.get() and address[0] in {"127.0.0.1", "::1"}:
            return connect(sock, address)
        deny_external()

    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex",
                 "gethostbyaddr"):
        monkeypatch.setattr(socket, name, deny_external)
    for name in ("connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, deny_external)
    monkeypatch.setattr(socket, "socketpair", local_socket_pair)
    monkeypatch.setattr(socket.socket, "connect", guard_connect)
    profile = SimpleNamespace(
        llm_base_url="https://api.deepseek.com/v1", llm_model="deepseek-flash",
        llm_model_family="deepseek", llm_thinking="enabled",
        llm_reasoning_effort="high", llm_json_mode=True, llm_max_tokens=0,
    )
    monkeypatch.setattr(worker, "runtime_settings", lambda: profile)
    # Allow the actual billing and dispatch code to run with the injected provider only.
    monkeypatch.setattr(settings, "v2_allow_paid", True)
    return profile


@pytest.mark.parametrize(("adaptive", "fault"), [
    (False, "double-rejection"),
    (True, "double-rejection"),
    (True, "before-commit"),
    (True, "before-validation"),
])
def test_b_recovery_uses_consumer_decision(client, offline_provider, monkeypatch, adaptive, fault):
    import json

    from app.v2 import model_roles
    from test_planning_source_tools import proposal
    from test_s11_research_blueprint import _blueprint

    from app.v2 import planning, worker
    from app.v2.contracts import Resume, StartRun, sha
    from app.v2.tasks import resume, snapshot, start_run

    monkeypatch.setattr(model_roles, "for_role_candidates", lambda *args, **kwargs: [offline_provider])
    headers = owner(client)
    creation = post(client, "/tasks", {
        "title": "软件教程",
        "raw_input": "只编写一章软件版本管理教程。",
        "domain_key": "cs_it",
        "generation_scope": "focused",
        "research_request": {"enabled": False},
        "execution_policy": {"task_adaptive_format": adaptive, "quality_loop": False,
                             "criterion_assessment": False, "kb_promotion": False,
                             "quality_profile": "correctness_only.v1"},
    }, headers)
    assert creation.status_code == 201, creation.text
    created = creation.json()
    task_id = created["task_id"]
    confirmed = post(client, f"/tasks/{task_id}/confirm", {
        "expected_revision": 1, "context_hash": created["context_hash"],
    }, headers)
    assert confirmed.status_code == 200, confirmed.text
    run = start_run(task_id, StartRun(expected_revision=1,
        confirmed_context_hash=created["context_hash"], mode="configured"), "t23a-run")

    # Supply a synthetic binding at the prompt boundary. The validator,
    # correction, call ledger, run service and version store are real.
    generation_user_payload = worker.generation_user_payload

    def with_binding(*args, **kwargs):
        result = generation_user_payload(*args, **kwargs)
        payload = result[0] if isinstance(result, tuple) else result
        payload["material_claim_bindings"] = [{
            "claim_id": "chapter-evidence", "document_title": "合成参考资料",
            "heading_title": "变更记录",
        }]
        return result

    monkeypatch.setattr(worker, "generation_user_payload", with_binding)

    title = "记录版本变更"

    class Provider:
        calls = []

        def complete_json(self, system, user):
            data = json.loads(user)
            self.calls.append(sha(user))
            if "Infer ONLY the task intent" in system:
                binding = data["bound_assets"]["spec_bindings"][0]["binding_id"]
                return {
                    "domain_key": "cs_it", "scene": "knowledge_tutorial", "artifact_role": "tutorial",
                    "generation_scope": "focused", "outline": [{"title": title}],
                    "artifact_contracts": [{
                        "binding_id": binding,
                        "fields": {"knowledge_units": [], "difficulty_target": {}, "acceptance_criteria": []},
                        "field_resolution": [{"field_path": "fields.source_basis", "basis": "unknown"}],
                    }],
                    "knowledge_need_map": [{
                        "need_id": "versioning-source-gap", "binding_id": binding,
                        "field_path": "fields.source_basis", "need_kind": "fact",
                        "question": "本地材料中有哪些可核对的变更记录要求？", "scope": "版本记录",
                        "public_query_hint": "documentation of change histories",
                    }],
                }, 1, {"total_tokens": 4}
            if "task_intent" in data and "research_bundle" in data:
                assert data["research_bundle"]["gaps"]
                planned = proposal({"context": {"quality_profiles": data["bound_assets"]["quality_profiles"]},
                                 "plan": {"units": [{"title": title, "artifact_role": "tutorial"}]}})
                return {"teaching_arrangement": planned["teaching_arrangement"]}, 1, {"total_tokens": 5}
            if "A1-blueprint.v1" in system and "Material facts must end" not in system:
                blueprint = _blueprint()
                blueprint["structure"]["units"][0]["title"] = title
                blueprint["research_summary"]["evidence_ids"] = []
                blueprint["decisions"][0]["evidence_ids"] = []
                return {"blueprint": blueprint, "evidence_records": []}, 1, {"total_tokens": 6}
            body = "版本管理应记录变更。"
            if "Correct ONLY the B generation" in system:
                claim_id = "chapter-evidence" if fault == "before-commit" else "nonexistent-source"
                body += f"[[claim:{claim_id}]]"
            else:
                assert "Material facts must end" in system
            response = {"body": body}
            if adaptive:
                response["blueprint_execution"] = {"status": "compliant", "deviations": []}
            return response, 1, {"total_tokens": 9 if "previous_output_untrusted" in data else 7}

    provider = Provider()
    if fault != "double-rejection":
        def interrupt(*args, **kwargs):
            raise RuntimeError("synthetic crash while finishing the candidate")

        with monkeypatch.context() as crash:
            if fault == "before-commit":
                crash.setattr(worker, "publish", interrupt)
            else:
                crash.setattr(planning, "validate_blueprint_execution", interrupt)
            worker.execute_run(run["run_id"], lambda _: provider)
    else:
        worker.execute_run(run["run_id"], lambda _: provider)
    failed = snapshot(task_id, run["run_id"])
    expected_stop = "GENERATION_CONTRACT_CORRECTION_INVALID" if fault == "double-rejection" else "WORKER_ERROR"
    assert failed["stop_reason"] == expected_stop, failed["stop_reason"]
    b_stages = ["generating"] if fault == "before-validation" else ["generating", "generating_contract_correcting"]
    b_count = len(b_stages)
    b_calls = failed["calls"][-b_count:]
    assert [call["stage"] for call in b_calls] == b_stages
    assert all(call["outcome"] == "success" for call in failed["calls"])
    if adaptive:
        assert failed["research_status"] == "partial"
        assert failed["research_bundle"]["gap_count"] > 0
        assert [call["stage"] for call in failed["calls"][:-b_count]] == [
            "task_intent", "teaching_arrangement", "blueprint_planning"]
    assert failed["version_id"] is None
    recovered = resume(run["run_id"], Resume(expected_revision=failed["state_revision"],
        checkpoint_hash=failed["checkpoint_hash"]), str(uuid4()))
    worker.execute_run(recovered["run_id"], lambda _: provider)
    current = snapshot(task_id, recovered["run_id"])
    assert len(provider.calls) == len(current["calls"]) == b_count + (3 if adaptive else 0)
    rejections = failed["run_metrics"]["business_rejections"]
    if fault == "before-validation":
        assert current["version_id"] is None
        assert current["stop_reason"] == "RECOVERY_CANDIDATE_REJECTED"
        assert not rejections
        replay_rejection = current["run_metrics"]["business_rejections"][b_calls[0]["call_id"]]
        assert replay_rejection["error"]["code"] == "MATERIAL_CITATION_REQUIRED"
        return
    if fault == "before-commit":
        assert current["state"] == "completed", current["stop_reason"]
        assert current["version_id"]
        assert current["units"][0]["recovered_from_call_id"] == b_calls[1]["call_id"]
        assert "〔材料事实｜合成参考资料 > 变更记录〕" in current["units"][0]["body"]
        assert set(rejections) == {b_calls[0]["call_id"]}
        return
    assert current["version_id"] is None
    assert current["stop_reason"] == "CANDIDATE_PREVIOUSLY_REJECTED"
    initial, correction = [rejections[call["call_id"]] for call in b_calls]
    assert initial["error"]["code"] == "MATERIAL_CITATION_REQUIRED"
    assert correction["error"]["code"] == "MATERIAL_CLAIM_UNBOUND"
    assert correction["initial_call_id"] == b_calls[0]["call_id"]
    assert "nonexistent-source" not in repr(rejections)


def test_arrangement_revalidation_keeps_both_safe_errors(client, offline_provider, monkeypatch):
    from app.db import SessionLocal
    from app.v2 import model_roles
    from app.v2.contracts import DomainError
    from app.v2.runtime import job, load
    from app.v2.tasks import snapshot
    from app.v2.worker import _resolve_a_stage_split
    from test_a_stage_split import arrangement_output, intent_output, intent_request
    from test_correctness_repair_loop import configured_item_run

    run_id, base_version_id, _ = configured_item_run(client, monkeypatch)
    monkeypatch.setattr(model_roles, "for_role", lambda *args, **kwargs: offline_provider)
    monkeypatch.setattr(model_roles, "for_role_candidates", lambda *args, **kwargs: [offline_provider])
    with SessionLocal() as db:
        obj = job(db, run_id)
        state, task_id = load(obj.state_json), obj.goal_id

    class Provider:
        def complete_json(self, system, user):
            candidate = arrangement_output()
            candidate["teaching_arrangement"]["units"][0]["quantity"] = "untrusted-content"
            return candidate, 1, {"total_tokens": 5}

    with pytest.raises(DomainError, match="TEACHING_ARRANGEMENT_CORRECTION_INVALID") as caught:
        _resolve_a_stage_split(run_id, "fixture", 1, state, lambda _: Provider(),
                               intent_request(), {}, False, intent_result=intent_output(),
                               force_split=True)
    assert "untrusted-content" not in repr(caught.value.details)
    expected_path = ["teaching_arrangement", "units", 0, "quantity"]
    for stage in ("initial_error", "corrected_error"):
        assert {"path": expected_path, "type": "int_parsing"} in caught.value.details[stage]["issues"]
    result = snapshot(task_id, run_id)
    assert result["version_id"] == base_version_id
    assert [call["outcome"] for call in result["calls"]] == ["success", "success"]
    assert len(result["run_metrics"]["business_rejections"]) == 2


def test_c_missing_row_stays_rejected_and_preserves_base(client, offline_provider, monkeypatch):
    from app.db import SessionLocal
    from app.v2.contracts import DomainError
    from app.v2.quality_suite import correctness_only_v1
    from app.v2.runtime import job, load
    from app.v2.tasks import snapshot
    from test_correctness_repair_loop import configured_item_run

    run_id, base_version_id, unit = configured_item_run(client, monkeypatch)
    monkeypatch.setattr(correctness_only_v1, "for_role", lambda *args, **kwargs: offline_provider)
    with SessionLocal() as db:
        obj = job(db, run_id)
        state, task_id = load(obj.state_json), obj.goal_id

    before = snapshot(task_id, run_id)

    class Provider:
        def complete_json(self, system, user):
            return {"items": []}, 1, {"total_tokens": 3}

    with pytest.raises(DomainError, match="ITEM_CORRECTNESS_CORRECTION_INVALID"):
        correctness_only_v1.evaluate(run_id, "fixture", 1, state, [unit],
                                     base_version_id, lambda _: Provider())
    result = snapshot(task_id, run_id)
    assert result["version_id"] == base_version_id
    assert result["content_hash"] == before["content_hash"]
    assert [call["outcome"] for call in result["calls"]] == ["success", "success"]
    rejections = result["run_metrics"]["business_rejections"]
    assert rejections[result["calls"][1]["call_id"]]["initial_call_id"] == result["calls"][0]["call_id"]


def test_optimization_out_of_scope_keeps_base_and_successful_call(client, offline_provider, monkeypatch):
    import json

    from app.db import SessionLocal
    from app.v2 import model_roles
    from app.v2.contracts import digest
    from app.v2.optimization import CANDIDATE_SCHEMA_VERSION, execute_optimization
    from app.v2.runtime import job, load
    from app.v2.tasks import snapshot
    from test_correctness_repair_loop import configured_item_run

    run_id, base_version_id, unit = configured_item_run(client, monkeypatch)
    monkeypatch.setattr(model_roles, "for_role", lambda *args, **kwargs: offline_provider)
    monkeypatch.setattr(model_roles, "for_role_candidates", lambda *args, **kwargs: [offline_provider])
    with SessionLocal() as db:
        task_id = job(db, run_id).goal_id
    before = snapshot(task_id, run_id)

    class Provider:
        def complete_json(self, system, user):
            data = json.loads(user)
            package = data["optimization_package"]
            directive_id = package["directives"][0]["directive_id"]
            return {
                "schema_version": CANDIDATE_SCHEMA_VERSION,
                "base_version": base_version_id,
                "base_content_hash": before["content_hash"],
                "package_hash": digest(package),
                "strategy": "whole_item",
                "directive_ids": [directive_id],
                "units": [{
                    "unit_id": f"outside-{unit['unit_id']}", "directive_ids": [directive_id],
                    "items": unit["items"],
                }],
            }, 1, {"total_tokens": 6}

    execute_optimization(run_id, "fixture", 1, lambda _: Provider())
    result = snapshot(task_id, run_id)
    assert result["version_id"] == base_version_id
    assert result["content_hash"] == before["content_hash"]
    assert [call["outcome"] for call in result["calls"]] == ["success"]
    call_id = result["calls"][0]["call_id"]
    evidence = result["run_metrics"]["business_rejections"][call_id]
    with SessionLocal() as db:
        stop_reason = load(job(db, run_id).state_json)["optimization_stop_reason"]
    assert evidence["error"]["code"] == stop_reason
    assert stop_reason in {"OPTIMIZATION_UNIT_INVALID", "OPTIMIZATION_SCOPE_UNIT_INVALID"}


@pytest.mark.parametrize("normalization", ["exact", "json_object_order_v1", "output_ceiling_raise_v1"])
def test_grandparent_rejection_blocks_all_cache_matches(client, offline_provider, normalization):
    import json

    from app.db import SessionLocal
    from app.v2.candidate_rejections import record_rejection
    from app.v2.contracts import Confirmation, DomainError, Resume, StartRun, TaskInput, request_hash
    from app.v2.inference import invoke
    from app.v2.runtime import claim_root, dump, job, load, write
    from app.v2.storage import CallDispatch
    from app.v2.tasks import create_task, mutate_input, resume, snapshot, start_run

    created = create_task(TaskInput(title="Cache identity fixture", raw_input="Synthetic text"),
                          str(uuid4()))
    mutate_input(created["task_id"], Confirmation(expected_revision=1,
        context_hash=created["context_hash"]), str(uuid4()), True)
    root = start_run(created["task_id"], StartRun(expected_revision=1,
        confirmed_context_hash=created["context_hash"], mode="configured"), str(uuid4()))
    rid = root["run_id"]
    owner_id = "cache-test"
    first_lease = claim_root(rid, owner_id)["epoch"]
    with SessionLocal() as db:
        state = load(job(db, rid).state_json)

    class Provider:
        sent = 0

        def complete_json(self, system, user):
            self.sent += 1
            return {"items": []}, 1, {"total_tokens": 3}

    provider = Provider()
    data = {"z_field": "two", "a_field": "one"}
    request = dict(stage="item_correctness", unit_id="fixture-unit", data=data, system="fixture",
                   profile=offline_provider, provider_factory=lambda _: provider, output_tokens=1024)
    _, original_audit = invoke(rid, owner_id, first_lease, state, **request)

    if normalization != "exact":
        # Legacy receipts can differ in JSON order or their output allowance.
        with write() as db:
            call = db.get(CallDispatch, original_audit["call_id"])
            saved, manifest = load(call.request_json), load(call.manifest_json)
            if normalization == "json_object_order_v1":
                saved["messages"][1]["content"] = json.dumps(data)
            else:
                limit_key = offline_provider.llm_output_limit_parameter
                saved["parameters"][limit_key] //= 2
            call.request_json = dump(saved)
            call.request_hash = request_hash(manifest, saved["messages"], call.provider, call.model,
                                             saved["parameters"], saved.get("output_schema", {}))
            original_audit["request_hash"] = call.request_hash
    _, sibling = invoke(rid, owner_id, first_lease, state, **{**request, "unit_id": "sibling-unit"})

    # Control: prove this request really goes through the intended cache branch.
    _, matched = invoke(rid, owner_id, first_lease, state, **request)
    assert matched["call_id"] == original_audit["call_id"]
    assert (matched["identity_normalization"] or "exact") == normalization
    assert provider.sent == 2

    evidence = {"code": "ITEM_CORRECTNESS_COVERAGE_INCOMPLETE"}
    for _ in range(2):
        record_rejection(rid, owner_id, first_lease, original_audit,
                         consumer="c.item_correctness.v1", error=evidence)
    with SessionLocal() as db:
        state = load(job(db, rid).state_json)
    assert set(state["business_rejections"]) == {original_audit["call_id"]}

    def child_of(parent):
        with write() as db:
            job(db, parent).status = "failed"
        checkpoint = snapshot(created["task_id"], parent)
        return resume(parent, Resume(expected_revision=checkpoint["state_revision"],
            checkpoint_hash=checkpoint["checkpoint_hash"]), str(uuid4()))["run_id"]

    parent_id = child_of(rid)
    grandchild_id = child_of(parent_id)
    epoch = claim_root(grandchild_id, owner_id)["epoch"]
    with SessionLocal() as db:
        state = load(job(db, grandchild_id).state_json)

    with pytest.raises(DomainError, match="CANDIDATE_PREVIOUSLY_REJECTED"):
        invoke(grandchild_id, owner_id, epoch, state, **request)
    _, reused_sibling = invoke(grandchild_id, owner_id, epoch, state,
                                **{**request, "unit_id": "sibling-unit"})
    assert reused_sibling["call_id"] == sibling["call_id"]
    assert provider.sent == 2
