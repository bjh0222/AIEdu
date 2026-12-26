"""Contract tests for the AI Edu MCP stdio adapter.

The real paid provider is never called. The dispatcher test injects a tiny
fenced worker that uses the production claim_root/write path without invoking a
model. External import is deterministic and no-model by design.
"""

from __future__ import annotations

import json
import time

import anyio
import pytest
from mcp.client.session import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from app.db import SessionLocal
from app.models import GenerationJob, LearningGoal
from test_task_run_v2 import owner


@pytest.fixture()
def mcp_module(client, monkeypatch):
    monkeypatch.setenv("AIEDU_MCP_AUTOSTART_WORKER", "0")
    monkeypatch.setenv("AIEDU_LAB_ISOLATED_DB", "1")
    monkeypatch.setenv("AIEDU_INSTANCE_ID", "mcp-test-instance")
    from app.config import settings

    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    import integrations.mcp.server as module

    module.stop_background_worker()
    yield module
    module.stop_background_worker()


def test_mcp_autostart_can_be_disabled_for_external_worker_owner(mcp_module):
    assert mcp_module._autostart_worker() is False
    assert mcp_module._maybe_start_background_worker() == {
        "started": False,
        "state": "disabled",
        "thread": None,
    }


def _run_mcp_session(module, callback):
    async def run():
        lowlevel = module.server._lowlevel_server
        init = lowlevel.create_initialization_options()
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            async with ClientSession(*client_streams) as session:
                async with anyio.create_task_group() as task_group:
                    task_group.start_soon(
                        lowlevel.run,
                        server_streams[0],
                        server_streams[1],
                        init,
                        True,
                    )
                    try:
                        await session.initialize()
                        return await callback(session)
                    finally:
                        task_group.cancel_scope.cancel()

    return anyio.run(run)


def _resource_json(result):
    return json.loads(result.contents[0].text)


def test_mcp_protocol_exposes_tools_and_resources(mcp_module):
    async def exercise(session):
        tools = await session.list_tools()
        tool_by_name = {tool.name: tool for tool in tools.tools}
        names = set(tool_by_name)
        assert {
            "create_task",
            "start_task",
            "research_and_import",
            "get_research_result",
            "import_research_report",
            "import_knowledge_batch",
            "get_knowledge_batch",
            "list_knowledge_assets",
            "search_knowledge",
            "knowledge_summary",
            "create_generation",
            "get_generation_status",
            "get_generation_result",
            "get_generation_logs",
            "cancel_generation",
            "list_generations",
            "import_external",
        } <= names
        for tool in tools.tools:
            assert tool.input_schema
            assert tool.output_schema
            assert tool.output_schema["additionalProperties"] is False
            assert tool.output_schema["properties"]["ok"]["type"] == "boolean"

        idempotency_schema = tool_by_name["import_external"].input_schema["properties"]["idempotency_key"]
        content_schema = tool_by_name["import_external"].input_schema["properties"]["content"]
        assert idempotency_schema["maxLength"] == 128
        assert content_schema["minLength"] == 1
        create_task_schema = tool_by_name["create_task"].input_schema
        knowledge_schema = create_task_schema["properties"]["knowledge"]
        knowledge_object = knowledge_schema["anyOf"][0]
        if "$ref" in knowledge_object:
            definition = knowledge_object["$ref"].rsplit("/", 1)[-1]
            knowledge_object = create_task_schema["$defs"][definition]
        assert knowledge_object["additionalProperties"] is False

        resources = await session.list_resources()
        uris = {str(item.uri) for item in resources.resources}
        assert {
            "ai-edu://capabilities",
            "ai-edu://build-info",
            "ai-edu://generation-modes",
            "ai-edu://tutorial-rubric",
            "ai-edu://exercise-rubric",
            "ai-edu://task-schema",
            "ai-edu://research-schema",
        } <= uris

        capabilities = _resource_json(await session.read_resource("ai-edu://capabilities"))
        build = _resource_json(await session.read_resource("ai-edu://build-info"))
        rubric = _resource_json(await session.read_resource("ai-edu://tutorial-rubric"))
        research = _resource_json(await session.read_resource("ai-edu://research-schema"))
        assert capabilities["mcp_sdk_version"] == "2.3.0"
        assert "create_generation" in capabilities["tools"]
        assert "research_and_import" in capabilities["tools"]
        assert capabilities["isolated_database_required"] is True
        assert build["instance_id"] == "mcp-test-instance"
        assert build["schema"]["task_run"] == "aiedu.task-run.v2"
        assert build["database"]["isolated"] is True
        assert build["storage"]["blob"]["isolated"] is True
        assert build["storage"]["export"]["isolated"] is True
        assert build["isolation"]["explicit_instance_id_required"] is True
        assert build["isolation"]["explicit_storage_required"] is True
        assert build["isolation"]["production_default_database_rejected"] is True
        assert build["active_root_limit"] == 1
        assert build["provider_concurrency"] >= 1
        assert rubric["check_plan"]["check_items"]
        assert research["research_report_version"] == "research-report.v1"

        uploaded = await session.call_tool("import_knowledge_batch", {
            "idempotency_key": "mcp-session-knowledge-batch",
            "filename": "session-topic.md",
            "markdown": r"""## 会话级上传

**1.** 证明题。
""",
            "domain_key": "math_logic",
            "source_identity": {"title": "session fixture"},
        })
        assert uploaded.is_error is False, uploaded
        assert uploaded.structured_content["ok"] is True, uploaded.structured_content
        assert uploaded.structured_content["id"]
        readback = await session.call_tool("get_knowledge_batch", {
            "batch_id": uploaded.structured_content["id"],
        })
        assert readback.is_error is False, readback
        assert readback.structured_content["batch"]["id"] == uploaded.structured_content["id"]

        missing = await session.call_tool("get_generation_status", {"run_id": "missing"})
        assert missing.structured_content["error"]["category"] == "NOT_FOUND"
        assert missing.structured_content["error"]["retryable"] is False
        return True

    assert _run_mcp_session(mcp_module, exercise) is True


def test_create_task_then_start_task_is_staged_and_idempotent(mcp_module):
    args = {
        "idempotency_key": "mcp-task-create-once",
        "raw_input": "生成一个关于 Python 循环的短教程",
        "title": "Python 循环教程",
        "domain_key": "cs_it",
        "requested_artifacts": ["tutorial"],
    }
    created = mcp_module.create_task(**args)
    assert created["ok"] is True, created
    assert created["task_id"]
    assert created["input_revision"] == 1
    assert created["context_hash"]
    assert created["task_state"] in {"draft", "awaiting_input"}

    repeated = mcp_module.create_task(**args)
    assert repeated["ok"] is True, repeated
    assert repeated["task_id"] == created["task_id"]
    assert repeated["context_hash"] == created["context_hash"]

    conflict = mcp_module.create_task(**{**args, "raw_input": "同一个键但不同请求"})
    assert conflict["ok"] is False
    assert conflict["error"]["category"] == "IDEMPOTENCY_CONFLICT"

    started = mcp_module.start_task(
        idempotency_key="mcp-task-start-once",
        task_id=created["task_id"],
        expected_revision=created["input_revision"],
        context_hash=created["context_hash"],
        mode="demo",
    )
    assert started["ok"] is True, started
    assert started["task_id"] == created["task_id"]
    assert started["run_id"]
    assert started["status"] in {"queued", "running"}

    started_again = mcp_module.start_task(
        idempotency_key="mcp-task-start-once",
        task_id=created["task_id"],
        expected_revision=created["input_revision"],
        context_hash=created["context_hash"],
        mode="demo",
    )
    assert started_again["ok"] is True, started_again
    assert started_again["run_id"] == started["run_id"]


def test_research_tool_starts_research_enabled_run(mcp_module):
    started = mcp_module.research_and_import(
        idempotency_key="mcp-research-once",
        raw_input="研究循环不变式并生成学习材料",
        title="循环不变式研究",
        mode="demo",
        domain_key="cs_it",
        research_requirements=["traceable sources"],
        public_topic={"topic": "loop invariant"},
    )
    assert started["ok"] is True, started
    assert started["task_id"] and started["run_id"]
    assert started["research_request"]["enabled"] is True

    result = mcp_module.get_research_result(run_id=started["run_id"])
    assert result["ok"] is True, result
    assert result["run_id"] == started["run_id"]
    assert isinstance(result["research_reports"], list)
    assert isinstance(result["research_artifacts"], dict)


def test_import_knowledge_batch_is_idempotent_and_readable(mcp_module):
    markdown = r"""## 微积分小专题

**1.** 设 $f$ 在 $[a,b]$ 上连续、在 $(a,b)$ 内可导，且 $f(a)=f(b)$。证明存在 $\xi\in(a,b)$ 使 $f'(\xi)=0$。

### 参考答案

**1.** 由罗尔定理直接得证。
"""
    source_identity = {
        "title": "微积分（第3版·上）定理与例题",
        "attribution": "user-provided reference",
        "license": "user-provided",
        "verification_level": "user_supplied",
    }
    args = {
        "idempotency_key": "knowledge-batch-once",
        "filename": "calculus-topic.md",
        "markdown": markdown,
        "domain_key": "math_logic",
        "branch": "微分中值定理",
        "learner": "大学一年级",
        "source_identity": source_identity,
    }
    first = mcp_module.import_knowledge_batch(**args)
    assert first["ok"] is True, first
    assert first["id"]
    assert first["counts"]["parsed"] >= 1
    assert first["source_identity"]["license"] == "user-provided"
    assert first["analysis"].startswith("not_started")

    repeated = mcp_module.import_knowledge_batch(**args)
    assert repeated["ok"] is True, repeated
    assert repeated["id"] == first["id"]
    assert repeated["source_hash"] == first["source_hash"]

    conflict = mcp_module.import_knowledge_batch(**{**args, "markdown": markdown + "\n变更"})
    assert conflict["ok"] is False
    assert conflict["error"]["category"] == "IDEMPOTENCY_CONFLICT"

    readback = mcp_module.get_knowledge_batch(batch_id=first["id"])
    assert readback["ok"] is True, readback
    assert readback["batch"]["source_identity"]["title"] == source_identity["title"]
    assert readback["batch"]["questions"]


def test_import_research_report_is_idempotent_and_searchable(mcp_module):
    report = {
        "contract_version": "research-report.v1",
        "report_id": "report:loops",
        "task_id": "task:loops",
        "run_id": "run:loops",
        "need_id": "need:loops",
        "binding_id": "binding:loops",
        "field_path": "content.loop",
        "question": "循环如何执行？",
        "scope": "cs_it",
        "answer": "循环会按照给定条件反复执行同一代码块，直到条件不再成立。",
        "answer_status": "answered",
        "claims": [{
            "claim_id": "claim:loops",
            "statement": "循环会按照给定条件反复执行同一代码块，直到条件不再成立。",
            "claim_type": "method",
            "field_paths": ["content.loop"],
            "evidence_level": "full_text",
            "source_refs": [{
                "source_id": "source:loops",
                "source_kind": "user_file",
                "title": "循环学习材料",
                "text_hash": "a" * 64,
            }],
            "evidence_refs": [{
                "evidence_id": "evidence:loops",
                "source_id": "source:loops",
                "quote": "循环会按照给定条件反复执行同一代码块，直到条件不再成立。",
                "evidence_level": "full_text",
                "status": "supported",
            }],
            "scope": "cs_it",
            "confidence": "high",
        }],
        "search_trace": {
            "local_queried": True,
            "external_enabled": False,
            "external_attempted": False,
            "indexes": ["task_materials"],
        },
    }
    first = mcp_module.import_research_report(
        idempotency_key="mcp-research-import-once",
        report=report,
        domain_keys=["cs_it"],
    )
    assert first["ok"] is True, first
    assert first["report_ids"] == ["report:loops"]
    assert first["idempotency_basis"] == "research_report_content_hash_with_report_id_conflict"
    assert first["source_ids"], first
    assert first["evidence_ids"], first
    assert first["asset_ids"], first

    second = mcp_module.import_research_report(
        idempotency_key="mcp-research-import-once",
        report=report,
        domain_keys=["cs_it"],
    )
    assert second["ok"] is True, second
    assert second["report_ids"] == first["report_ids"]
    assert second["reports"][0]["reused"] is True

    tampered = dict(report)
    tampered["answer"] = "同一报告标识被改写后的内容。"
    conflict = mcp_module.import_research_report(
        idempotency_key="mcp-research-import-once",
        report=tampered,
        domain_keys=["cs_it"],
    )
    assert conflict["ok"] is False
    assert conflict["error"]["code"] == "RESEARCH_REPORT_ID_CONFLICT"
    assert conflict["error"]["category"] == "CONFLICT"

    search = mcp_module.search_knowledge(query="循环", limit=10, include_legacy=False)
    assert search["ok"] is True, search
    assert search["total"] >= 1
    assets = mcp_module.list_knowledge_assets(limit=10, include_legacy=False)
    assert assets["ok"] is True, assets
    assert assets["total"] >= 1
    summary = mcp_module.knowledge_summary(include_legacy=False)
    assert summary["ok"] is True
    assert summary["reports"] >= 1
    assert summary["assets"] >= 1


def test_mcp_refuses_non_isolated_production_or_mismatched_state(mcp_module, monkeypatch):
    from app.config import settings

    isolated_url = str(settings.database_url)
    production_url = f"sqlite:///{(settings.private_root / 'aiedu.db').as_posix()}"

    monkeypatch.setenv("AIEDU_LAB_ISOLATED_DB", "0")
    rejected = mcp_module.knowledge_summary(include_legacy=False)
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "LAB_ISOLATION_REQUIRED"

    monkeypatch.setenv("AIEDU_LAB_ISOLATED_DB", "1")
    monkeypatch.delenv("AIEDU_INSTANCE_ID", raising=False)
    rejected = mcp_module.knowledge_summary(include_legacy=False)
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "LAB_ISOLATION_INSTANCE_ID_REQUIRED"
    monkeypatch.setenv("AIEDU_INSTANCE_ID", "mcp-test-instance")

    monkeypatch.delenv("DATABASE_URL", raising=False)
    rejected = mcp_module.knowledge_summary(include_legacy=False)
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "LAB_ISOLATION_DATABASE_URL_REQUIRED"

    mismatch_url = f"sqlite:///{(settings.private_root / 'not-the-active-lab.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", mismatch_url)
    rejected = mcp_module.knowledge_summary(include_legacy=False)
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "LAB_ISOLATION_DATABASE_URL_MISMATCH"

    monkeypatch.setenv("DATABASE_URL", production_url)
    monkeypatch.setattr(settings, "database_url", production_url)
    rejected = mcp_module.knowledge_summary(include_legacy=False)
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "LAB_ISOLATION_PRODUCTION_DB_FORBIDDEN"

    monkeypatch.setenv("DATABASE_URL", isolated_url)
    monkeypatch.setattr(settings, "database_url", isolated_url)
    monkeypatch.setattr(settings, "v2_blob_dir", str(settings.private_root / "blobs"))
    monkeypatch.setenv("AIEDU_BLOB_DIR", str(settings.private_root / "blobs"))
    rejected = mcp_module.knowledge_summary(include_legacy=False)
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "LAB_ISOLATION_BLOB_DIR_PRODUCTION_DIR_FORBIDDEN"


def test_error_contract_distinguishes_internal_and_transient_upstream_failures(mcp_module):
    internal = mcp_module._error_payload("INTERNAL", status=500)
    assert internal["error"]["category"] == "INTERNAL"
    assert internal["error"]["retryable"] is False

    timeout = mcp_module._error_payload("UPSTREAM_TIMEOUT", status=504)
    assert timeout["error"]["category"] == "UPSTREAM_TIMEOUT"
    assert timeout["error"]["retryable"] is True

    too_large = mcp_module._error_payload("EXTERNAL_MARKDOWN_TOO_LARGE", status=413)
    assert too_large["error"]["category"] == "INVALID_ARGUMENT"
    assert too_large["error"]["retryable"] is False


def test_create_generation_is_idempotent_and_dispatches_in_background(mcp_module, monkeypatch):
    from app.v2 import worker as worker_module
    from app.v2.contracts import DomainError
    from app.v2.runtime import claim_root, dump, job, load, write

    calls = []

    def fake_execute_run(run_id, provider_factory=None):
        calls.append(run_id)
        worker = "mcp-test-worker"
        try:
            lease = claim_root(run_id, worker)
        except DomainError:
            return
        with write() as db:
            obj = job(db, run_id)
            if obj.cancel_epoch != lease["epoch"] or obj.status != "running":
                return
            state = load(obj.state_json)
            state["stages"] = {
                "planning": "done",
                "generating": "done",
                "checking": "not_run",
                "repairing": "not_run",
                "verifying": "not_run",
            }
            state["stop_reason"] = "mcp_test_complete"
            obj.status = "completed"
            obj.stage = "done"
            obj.error_code = ""
            obj.state_json = dump(state)
            obj.state_revision += 1

    monkeypatch.setattr(worker_module, "execute_run", fake_execute_run)
    monkeypatch.setenv("AIEDU_MCP_AUTOSTART_WORKER", "1")
    mcp_module.start_background_worker()

    args = {
        "idempotency_key": "mcp-create-once",
        "raw_input": "生成一个关于 Python 循环的短教程",
        "title": "Python 循环教程",
        "mode": "demo",
        "domain_key": "cs_it",
        "requested_artifacts": ["tutorial"],
    }
    first = mcp_module.create_generation(**args)
    assert first["ok"] is True, first
    assert first["task_id"] and first["run_id"]
    assert first["background_dispatch"]["state"] == "running"

    second = mcp_module.create_generation(**args)
    assert second["ok"] is True, second
    assert second["task_id"] == first["task_id"]
    assert second["run_id"] == first["run_id"]

    conflict = mcp_module.create_generation(**{**args, "raw_input": "同一个键但不同请求"})
    assert conflict["ok"] is False
    assert conflict["error"]["category"] == "IDEMPOTENCY_CONFLICT"

    deadline = time.monotonic() + 8
    status = None
    while time.monotonic() < deadline:
        status = mcp_module.get_generation_status(run_id=first["run_id"])
        if status.get("status") == "completed":
            break
        time.sleep(0.05)
    assert status and status["status"] == "completed", status
    assert status["stage"] == "generating"
    assert calls.count(first["run_id"]) == 1

    with SessionLocal() as db:
        assert db.query(LearningGoal).count() == 1
        assert db.query(GenerationJob).filter_by(job_type="task_v2").count() == 1


def test_cancel_generation_uses_cancel_epoch_fencing(mcp_module):
    created = mcp_module.create_generation(
        idempotency_key="mcp-cancel-create",
        raw_input="生成一个稍后暂停的演示任务",
        title="取消测试",
        mode="demo",
    )
    assert created["ok"] is True, created
    assert created["status"] in {"queued", "running"}

    cancelled = mcp_module.cancel_generation(
        run_id=created["run_id"],
        idempotency_key="mcp-cancel-action",
    )
    assert cancelled["ok"] is True, cancelled
    assert cancelled["status"] == "paused"
    assert cancelled["cancel_epoch"] == 1
    assert cancelled["cancel_propagation"]["method"] == "cancel_epoch_fencing"
    assert cancelled["cancel_propagation"]["provider_calls_fenced"] is True

    repeated = mcp_module.cancel_generation(
        run_id=created["run_id"],
        idempotency_key="mcp-cancel-action",
    )
    assert repeated["ok"] is True
    assert repeated["status"] == "paused"


def test_import_external_result_logs_listing_and_frontend_visibility(mcp_module, client):
    markdown = "# 外部教程\n\n这是导入的正文。\n\n## 第一节\n\n循环的基础内容。\n"
    first = mcp_module.import_external(
        idempotency_key="mcp-import-once",
        filename="external-tutorial.md",
        content=markdown,
    )
    assert first["ok"] is True, first
    assert first["status"] == "completed"
    assert first["task_id"] and first["run_id"] and first["version_id"]
    assert first["content_hash"]

    second = mcp_module.import_external(
        idempotency_key="mcp-import-once",
        filename="external-tutorial.md",
        content=markdown,
    )
    assert second["ok"] is True, second
    assert second["task_id"] == first["task_id"]
    assert second["run_id"] == first["run_id"]
    assert second["version_id"] == first["version_id"]

    conflict = mcp_module.import_external(
        idempotency_key="mcp-import-once",
        filename="external-tutorial.md",
        content=markdown + "tampered\n",
    )
    assert conflict["ok"] is False
    assert conflict["error"]["category"] == "IDEMPOTENCY_CONFLICT"

    result = mcp_module.get_generation_result(run_id=first["run_id"])
    assert result["ok"] is True, result
    assert result["available"] is True
    assert "第一节" in result["markdown"]
    assert result["metadata"]["content_hash"] == first["content_hash"]
    assert result["documents"][0]["sha256"]

    logs = mcp_module.get_generation_logs(run_id=first["run_id"])
    assert logs["ok"] is True
    assert any(event["type"] == "stage" and event["stage"] == "importing" for event in logs["events"])

    listing = mcp_module.list_generations(status="completed", limit=10)
    assert listing["ok"] is True
    assert listing["total"] >= 1
    assert any(item["run_id"] == first["run_id"] for item in listing["items"])

    headers = owner(client)
    frontend_read = client.get(
        f"/api/v2/artifacts/{first['artifact_id']}/versions/{first['version_id']}",
        headers=headers,
    )
    assert frontend_read.status_code == 200, frontend_read.text
    units = frontend_read.json()["content"]["units"]
    assert "".join(unit["body"] for unit in units) == markdown
    task_page = client.get("/api/v2/tasks", headers=headers)
    assert task_page.status_code == 200, task_page.text
    visible = next(item for item in task_page.json()["items"] if item["task_id"] == first["task_id"])
    assert visible["version_id"] == first["version_id"]


def test_upload_after_lost_reply_reconciles_old_revision(mcp_module, monkeypatch):
    from test_external_import_convert import POLICY
    monkeypatch.setattr("app.v2.materials.resource_policy", lambda: POLICY)
    import base64
    from app.models import GoalMaterial
    from app.v2.contracts import sha
    server = mcp_module
    created = server.create_task(idempotency_key="c", title="Guide", raw_input="Version control")
    task = created["task_id"]
    args = dict(task_id=task, expected_revision=1, idempotency_key="a"*64, filename="guide.md")
    raw = b"# release\n"
    payload = dict(args,content_base64=base64.b64encode(raw).decode())
    first = server.upload_task_material(**payload)
    assert first.get("source_id"), first
    updated = server.update_task_input("u", task, 1, {"title":"Guide","raw_input":"Version control",
                                                       "material_ids":[first["source_id"]]})
    assert updated["input_revision"] == 2, updated
    assert server.upload_task_material(**payload) == first
    changed = server.upload_task_material(**dict(payload,content_base64="YmFk"))
    assert changed["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    query = dict(args, raw_hash=sha(raw), instance_id="mcp-test-instance")
    saved = server.get_action_receipt(**query)
    assert saved["found"] and saved["source_id"] == first["source_id"] and "chunks" not in saved
    assert not server.get_action_receipt(**dict(query, instance_id="other"))["ok"]
    assert not server.get_action_receipt(**dict(query, idempotency_key="absent"))["found"]
    with SessionLocal() as db:
        assert db.query(GoalMaterial).filter_by(goal_id=task).count() == 1


@pytest.mark.parametrize("channel", ["codex", "workbuddy", "zcode"])
def test_describe_is_read_only_and_never_discloses_content(mcp_module, monkeypatch, channel):
    from app.v2 import subscriptions
    def forbidden(*args):
        pytest.fail("no discovery or login")
    monkeypatch.setattr(subscriptions, "connect", forbidden)
    monkeypatch.setattr(subscriptions, "discover", forbidden)
    private = {"state":"ready","token":"secret","url":"private","models":[{"id":"private"}],
               "observation_id":"a"*32, "expires":time.monotonic()+300}
    monkeypatch.setattr(subscriptions, "_sessions", {channel:private})
    assert not mcp_module.describe_executor("wrong",channel)["ok"]
    def read():
        row = mcp_module.describe_executor("mcp-test-instance",channel)["descriptor"]
        assert all(x not in json.dumps(row) for x in ("secret","private","token","url"))
        assert row["auth_state"] != "verified" and row["limits"]["active_slot"] is None
        return row
    old = read()
    private["observation_id"] = "b"*32
    current = read()
    if channel == "zcode":
        assert current["capabilities"]["submit"] == "unsupported"
    else:
        assert current["account_ref"] != old["account_ref"]
        private["expires"] = time.monotonic()-1
        assert read()["auth_state"] == "expired"
