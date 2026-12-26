from test_external_import import import_files
from test_task_run_v2 import owner
from test_task_run_v2 import post
from app.v2.contracts import digest


def test_targeted_revision(client, monkeypatch):
    snap = import_files(client, [("example.md", b"# Intro\nRead.\n\n# Next\nKeep.\n")]).json()
    headers = owner(client)
    root = "/artifacts/"+snap["artifact_id"]
    def read(vid):
        res = client.get("/api/v2"+root+"/versions/"+vid)
        assert res.status_code == 200, res.text
        return res.json()
    base = read(snap["version_id"])
    units = base["content"]["units"]
    assert len(units) > 1
    def seal(unit):
        return digest({k:v for k,v in unit.items() if k != "blob_hash"})
    key = units[0]["unit_id"]
    protected = {u["unit_id"]:seal(u) for u in units[1:]}
    body = dict(base_version_id=base["version_id"], expected_revision=base["export_binding"]["state_revision"],
                target_unit_ids=[key], protected_hashes=protected, instruction="clarify", materials=[],
                plan_hash=base["content"]["plan_hash"])
    path = root+"/revisions"
    assert post(client,path,body,headers).status_code == 422
    calls = []
    def generate(selected, instruction):
        calls.append(list(selected))
        return {key:selected[key]+"\nClarification."}
    monkeypatch.setattr(client.app.state, "revision_generator", generate, raising=False)
    assert post(client,path,body | {"expected_revision":9999},headers).status_code == 409
    assert post(client,path,body | {"protected_hashes":{}},headers).status_code == 409
    assert not calls
    client.app.state.revision_generator = lambda selected, instruction: {key:"ok",next(iter(protected)):"bad"}
    assert post(client,path,body,headers).status_code == 409
    client.app.state.revision_generator = generate
    response = post(client,path,body,headers,"revision-key")
    assert response.status_code == 202,response.text
    result = response.json()
    assert post(client,path,body,headers,"revision-key").json() == result
    assert calls == [[key]]
    assert post(client,path,body | {"instruction":"other"},headers,"revision-key").status_code == 409
    child = read(result["version_id"])
    def current():
        value = client.get("/api/v2/tasks/"+snap["task_id"]+"/snapshot")
        assert value.status_code == 200, value.text
        return value.json()["version_id"]
    assert current() == base["version_id"]
    assert child["export_binding"]["run_id"] == result["revision_run_id"]
    assert not child["export_binding"]["is_current"]
    assert {u["unit_id"]:seal(u) for u in child["content"]["units"][1:]} == protected
    assert child["content"]["units"][0]["body"].endswith("Clarification.")
    assert read(base["version_id"])["content"] == base["content"]
    choose = path+"/"+result["version_id"]+"/selection"
    for action, expected in [("adopt",child),("restore",base)]:
        selected = post(client,choose,{"action":action, "expected_revision":result["revision"]},headers)
        assert selected.status_code == 200,selected.text
        result["revision"] = selected.json()["revision"]
        assert current() == expected["version_id"]
        assert read(expected["version_id"])["export_binding"]["is_current"]
        if action == "adopt":
            assert post(client,path,body,headers).status_code == 409
    assert read(base["version_id"])["content"] == base["content"]
