import io
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from PIL import Image

from app.v2.training_vm import parse, run
from app.v2.training import build, inputs
from test_task_run_v2 import owner, post

B = dict(title="fixture", statement="identity", complete=True, output="integer_tokens",
         fields=[dict(name="x", min=-3, max=7)], samples=[dict(input="0", output="0")],
         reference="print(x)")


def test_replay():
    p = build(B, dict(correct=True, solution="print(0+x)"))
    assert p == build(B)
    assert {-3,-2,-1,0,1,6,7} <= {c["values"][0] for c in p["checks"]}
    with pytest.raises(ValueError):
        build(B, dict(correct=True, solution="print(0)"))
    with pytest.raises(ValueError):
        build(B, dict(correct=False, solution="print(x)"))
    for bad in ([], [8], [-4], [1,2]):
        with pytest.raises(ValueError):
            inputs(B["fields"], bad)
    assert run(parse("while 1: x=1"), {}, 30)["status"] == "limit"
    for code in ("import os", "print(x.__class__)", "print(open(0))", "print(2**999999)"):
        assert run(parse(code), {"x":1}, 30)["status"] == "error"


@pytest.mark.parametrize("photo,accepted", [(True,True),(False,True),(False,False)])
def test_training(client,monkeypatch,photo,accepted):
    from app.config import settings
    from app.v2 import materials
    from test_external_import_convert import POLICY
    monkeypatch.setattr(materials, "resource_policy", lambda: POLICY)
    monkeypatch.setattr(settings,"v2_allow_paid",True)
    profile = SimpleNamespace(llm_base_url="http://47.118.177.109:8080/v1",llm_api_key="fixture-only",
        llm_model="gpt-6.1-sol-medium",llm_model_family="openai",llm_timeout=10,llm_temperature=None,
        llm_json_mode=True,llm_thinking=None,llm_reasoning_effort="high",llm_max_tokens=0)
    monkeypatch.setattr("app.v2.model_roles.for_role_candidates",lambda role:[profile])
    calls = []

    def fake(url,**kwargs):
        calls.append(kwargs["json"]["messages"])
        result = B if len(calls)==1 else dict(correct=accepted,solution="print(x)")
        return httpx.Response(200,json={"id":str(uuid4()),"choices":[{
            "message":{"content":json.dumps(result)},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":10,"completion_tokens":20,"total_tokens":30}})

    monkeypatch.setattr("app.v2.inference.httpx.post",fake)
    headers = owner(client)
    data = dict(title="fixture", raw_input="fixture" if photo else "编程仿真训练",
                execution_policy=dict(training=photo,kb_promotion=False,quality_profile="correctness_only.v1",training_call_budget=2))
    if photo:
        data["spec_bindings"]=[{"artifact_role":"training","scene":"training"}]
    created = post(client,"/tasks",data,headers).json()
    path = "/tasks/"+created["task_id"]

    def start(rev,ctx):
        assert post(client,path+"/confirm",dict(expected_revision=rev,context_hash=ctx),headers).is_success
        return post(client,path+"/runs",dict(expected_revision=rev,confirmed_context_hash=ctx,mode="configured"),headers)

    assert start(1,created["context_hash"]).status_code == 422
    buf = io.BytesIO()
    Image.new("RGB",(64,64)).save(buf,"PNG")
    upload = client.post("/api/v2"+path+"/materials",content=buf.getvalue() if photo else b"fixture",
        headers=headers|{"X-Filename":"x.png" if photo else "x.txt","X-Expected-Revision":"1","Idempotency-Key":str(uuid4())})
    assert upload.is_success, upload.text
    data["material_ids"]=[upload.json()["source_id"]]
    updated=client.patch("/api/v2"+path+"/input",json={"expected_revision":1,"input":data},
                         headers=headers|{"Idempotency-Key":str(uuid4())})
    result=start(2,updated.json()["context_hash"])
    snap=client.get("/api/v2"+path+"/snapshot").json()
    if not accepted:
        assert snap["state"]=="failed" and snap["stop_reason"]=="TRAINING_CHECK_FAILED"
        assert not client.get("/api/v2/tasks").json()["items"][0].get("trainable")
        assert client.get("/api/v2"+path+"/training/"+result.json()["run_id"]).status_code==409
        return
    assert snap["state"]=="completed", (snap.get("error_code"),snap.get("stop_reason"),len(calls))
    assert snap["quality"]["package_hash"] and snap["quality"]["verdict"] == "pass" and not snap["quality"]["model_family_independent"]
    assert client.get("/api/v2/tasks").json()["items"][0]["trainable"]
    assert len(calls)==2 and isinstance(calls[0][1]["content"],list)==photo
    if photo:
        assert calls[0][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,/9j/")
    assert "reference" not in calls[1][1]["content"]
    route=path+"/training/"+result.json()["run_id"]
    problem=client.get("/api/v2"+route).json()
    assert "reference" not in problem and problem["fields"]==B["fields"]
    for action,code,status in (("run","print(0)","ok"),("submit","print(0)","wrong"),
                               ("submit","print(x)","ok"),("run","while 1: x=1","limit")):
        rows=client.post("/api/v2"+route,json=dict(action=action,code=code),headers=headers).json()
        assert rows[-1]["status"]==status
        assert (len(rows)==1)==(action=="run")


def test_arrays():
    spec = dict(B, fields=[dict(name="n", min=1, max=7),dict(name="a", min=-5,max=9,length="n")],
                samples=[dict(input="1 3",output="3")],reference="print(sum(a))")
    p=build(spec,dict(correct=True,solution="x=0\nfor v in a: x+=v\nprint(x)"))
    assert all(len(c["values"]) == c["values"][0]+1 for c in p["checks"])
    with pytest.raises(ValueError):
        build(dict(spec,samples=[dict(input="2 3",output="3")]))
