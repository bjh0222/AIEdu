"""Real isolated routes. Exercise a lost reply, stale input and conflicting export."""
import pytest

from app.v2.contracts import sha, digest
from test_task_run_v2 import owner, post


@pytest.mark.parametrize("scene,role", [("knowledge_tutorial","tutorial"),("reading_guide","tutorial"),
    ("exercise","exercise"),("exam_paper","paper"),("default_tutorial","tutorial")])
@pytest.mark.parametrize("fault", ["clean","stale","lost"])
def test_delivery_chain(client, scene, role, fault):
    headers = owner(client)
    data = {"title":"软件版本", "raw_input":"软件发布流程与回滚", "domain_key":"cs_it",
            "requested_artifacts":[role], "spec_bindings":[{"scene":scene,"artifact_role":role}]}
    created = post(client, "/tasks", data, headers)
    assert created.status_code == 201, created.text
    obj = created.json()
    path = "/tasks/" + obj["task_id"]
    confirm = {"expected_revision":1,"context_hash":obj["context_hash"]}
    if fault == "stale":
        assert post(client, path+"/confirm", dict(confirm, expected_revision=2), headers).status_code == 409
    assert post(client,path+"/confirm",confirm,headers).is_success
    params = {"mode":"demo","expected_revision":1,"confirmed_context_hash":obj["context_hash"]}
    start = post(client,path+"/runs",params,headers,"matrix-run")
    assert start.status_code == 202, start.text
    if fault == "lost":
        assert post(client,path+"/runs",params,headers,"matrix-run").json()["run_id"] == start.json()["run_id"]
    def read():
        return client.get("/api/v2"+path+"/snapshot").json()
    snap = read()
    assert snap["state"] == "completed", snap.get("stop_reason")
    assert snap["quality"]["quality_status"] != "passed"
    assert snap["run_id"] == start.json()["run_id"]
    original = digest(snap["units"])
    if role == "tutorial":
        assert not any(u.get("items") for u in snap["units"])
    else:
        assert any(u["items"] for u in snap["units"])
    route = "/artifacts/"+snap["artifact_id"]+"/export-sets"
    args = dict(expected_revision=snap["state_revision"], version_id=snap["version_id"], kind="available_draft")
    result = post(client,route,args,headers,"matrix-export")
    assert result.status_code == 201, result.text
    manifest = result.json()
    if fault != "clean":
        assert post(client,route,dict(args,version_id="foreign"),headers,"matrix-export").status_code in (404,409,422)
        assert post(client,route,args,headers,"matrix-export").json()["bundle_id"] == manifest["bundle_id"]
    main = next(f for f in manifest["files"] if f["file_id"] == "main")
    body = client.get("/api/v2/export-sets/"+manifest["bundle_id"]+"/files/main").content
    assert sha(body) == main["sha256"] and b"blueprint_id" not in body
    assert digest(read()["units"]) == original and read()["calls"] == snap["calls"]


@pytest.mark.parametrize("fault", ["clean","stale","lost"])
def test_fixed_import(client, fault):
    headers = owner(client) | {"Idempotency-Key":"matrix-import"}
    def upload(body):
        return client.post("/api/v2/external-imports", files={"files":("guide.md",body,"text/markdown")},headers=headers)
    content = b"# Software\n\nRelease and rollback.\n"
    saved = upload(content)
    assert saved.status_code == 201, saved.text
    if fault == "stale":
        assert upload(content+b"change").status_code == 409
    if fault != "clean":
        assert upload(content).json()["version_id"] == saved.json()["version_id"]
    snap = client.get("/api/v2/tasks/"+saved.json()["task_id"]+"/snapshot").json()
    assert not snap["calls"] and snap["units"][0]["body"].encode() == content
