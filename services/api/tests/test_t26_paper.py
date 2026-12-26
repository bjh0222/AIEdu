"""Configured product chain with a fixed local provider and actual export bytes."""
import pytest
from test_task_run_v2 import owner, post
from test_t23_recovery import offline_provider
from app.v2.contracts import sha, StartRun
from app.v2.tasks import start_run, snapshot


@pytest.mark.parametrize("fault", ["clean", "bad", "recover"])
def test_mixed_paper(client, offline_provider, monkeypatch, fault):
    from app.v2 import worker, model_roles
    from app.v2.quality_suite import correctness_only_v1 as review
    monkeypatch.setattr(model_roles, "for_role_candidates", lambda *a, **kw: [offline_provider])
    monkeypatch.setattr(review, "for_role", lambda *a, **kw: offline_provider)
    headers = owner(client)
    created = post(client,"/tasks",{"title":"发布流程","raw_input":"软件发布流程混合试卷",
        "domain_key":"cs_it","requested_artifacts":["paper","answer"],
        "spec_bindings":[{"scene":"exam_paper","artifact_role":"paper"}],
        "execution_policy":{"task_adaptive_format":False,"quality_loop":False,
            "criterion_assessment":False,"kb_promotion":False,"quality_profile":"correctness_only.v1"}},headers).json()
    task = created["task_id"]
    confirm = post(client,f"/tasks/{task}/confirm",{"expected_revision":1,"context_hash":created["context_hash"]},headers)
    assert confirm.status_code == 200
    root = start_run(task,StartRun(expected_revision=1,confirmed_context_hash=created["context_hash"],
                                   mode="configured"),"paper")
    class Provider:
        def complete_json(self, system, user, **kwargs):
            import json
            data = json.loads(user)
            if "items" in data and all("item_id" in i for i in data["items"]):
                return {"items":[dict(item_id=i["item_id"],result="correct",field="",quote="",claim="",
                    required_change="") for i in reversed(data["items"])]},1,{}
            good = fault == "clean" or (fault == "recover" and "Correct ONLY" in system)
            return {"items":[dict(stem_markdown="判断题：发布需要记录版本。",score=2,
                answer=dict(final="正确",reasoning="必须能追溯版本。")),
                dict(stem_markdown="简答题：如何撤回？",score=3 if good else -3,
                answer=dict(final="回滚",reasoning="恢复到上一个可用版本。"))]},1,{}
    worker.execute_run(root["run_id"],lambda _:Provider())
    snap = snapshot(task)
    if fault == "bad":
        assert not snap["version_id"] and len(snap["run_metrics"]["business_rejections"]) == 2, snap["stop_reason"]
        return
    assert snap["state"] == "completed", (snap["stop_reason"],snap["run_metrics"].get("business_rejections"))
    assert [i["score"] for i in snap["units"][0]["items"]] == [2,3]
    export = post(client,f"/artifacts/{snap['artifact_id']}/export-sets",dict(expected_revision=snap["state_revision"],
        version_id=snap["version_id"],kind="available_draft"),headers)
    assert export.is_success, export.text
    manifest = export.json()
    docs = {}
    for row in manifest["files"]:
        if row["file_id"] in {"main","answers"}:
            data = client.get(f"/api/v2/export-sets/{manifest['bundle_id']}/files/{row['file_id']}").content
            assert sha(data) == row["sha256"]
            docs[row["file_id"]] = data.decode()
    assert "满分：5" in docs["main"] and "回滚" not in docs["main"]
    assert docs["answers"].count("回滚") == 1
