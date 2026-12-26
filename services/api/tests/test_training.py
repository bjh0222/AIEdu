import io
import json
from time import monotonic, sleep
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

    pending = post(client, route+"/evaluations", {"action": "submit", "code": "print(x)"}, headers)
    assert pending.status_code == 202
    evaluation = "/api/v2"+route+"/evaluations/"+pending.json()["evaluation_id"]
    deadline = monotonic()+5
    while monotonic() < deadline:
        outcome = client.get(evaluation).json()
        if outcome["status"] == "completed":
            break
        sleep(0.02)
    assert outcome["status"] == "completed"
    assert all(row["status"] == "ok" for row in outcome["rows"])
    assert "output" not in outcome["rows"][-1]
    if photo:
        return

    downloaded = client.get("/api/v2"+route+"/export")
    assert downloaded.is_success and ".aiedu-training" in downloaded.headers["content-disposition"]

    def reimport(raw, key):
        return client.post("/api/v2/external-imports", files={"files": ("identity.aiedu-training", raw)},
                           headers=headers|{"Idempotency-Key": key})

    action_key = str(uuid4())
    copied = reimport(downloaded.content, action_key)
    assert copied.is_success, copied.text
    copy = copied.json()
    assert reimport(downloaded.content, action_key).json() == copy
    assert copy["source_format"] == "aiedu-training.v1" and copy["trainable"]
    copy_path = "/api/v2/tasks/"+copy["task_id"]
    assert client.get(copy_path+"/snapshot").json()["stop_reason"] == "training_ready"
    assert client.get(copy_path+"/training/"+copy["run_id"]).json() == problem
    assert len(calls) == 2

    from app.v2.contracts import digest
    record = downloaded.json()
    record["package"]["review"]["solution"] = "print(x + 0)"
    assert reimport(json.dumps(record), str(uuid4())).status_code == 422
    record["package_hash"] = digest(record["package"])
    foreign = reimport(json.dumps(record), str(uuid4())).json()
    assert foreign["run_id"] is None and not foreign["trainable"]
    foreign_path = "/tasks/"+foreign["task_id"]
    draft = client.get("/api/v2"+foreign_path+"/snapshot").json()
    assert draft["task"]["execution_policy"]["training_import"] == "aiedu-training.v1"
    start = post(client, foreign_path+"/runs", {
        "expected_revision": draft["input_revision"],
        "confirmed_context_hash": draft["task"]["context_hash"], "mode": "configured",
    }, headers)
    assert start.is_success, start.text
    assert client.get("/api/v2"+foreign_path+"/snapshot").json()["stop_reason"] == "training_ready"
    assert len(calls) == 3 and "reference" not in calls[2][1]["content"]

    record["package"]["checks"][1]["output"] = [99]
    record["package_hash"] = digest(record["package"])
    changed = reimport(json.dumps(record), str(uuid4())).json()
    changed_path = "/tasks/"+changed["task_id"]
    draft = client.get("/api/v2"+changed_path+"/snapshot").json()
    started = post(client, changed_path+"/runs", {
        "expected_revision": draft["input_revision"],
        "confirmed_context_hash": draft["task"]["context_hash"], "mode": "configured",
    }, headers)
    assert started.is_success
    failed = client.get("/api/v2"+changed_path+"/snapshot").json()
    assert failed["stop_reason"] == "TRAINING_IMPORT_REPLAY_FAILED"
    assert len(calls) == 3


@pytest.mark.parametrize("language,failure", [
    (None, None), (None, "planning"), (None, "review"), ("C17", None), ("C17", "count"),
])
def test_training_from_requirements(client, monkeypatch, language, failure):
    from app.config import settings
    from app.db import SessionLocal
    from app.v2.contracts import digest
    from app.v2.runtime import job, load

    monkeypatch.setattr(settings, "v2_allow_paid", True)
    roles, payloads = [], []
    blueprint = {"problems": [{"topic": "整数", "difficulty": "入门",
                              "requirements": "读入一个整数并输出，共 4 个测试点。"}]}
    generated, reviewed = dict(B, test_count=4), dict(correct=failure != "review", solution="print(x)")
    if language:
        blueprint["problems"].append({"topic": "整数取反", "difficulty": "入门",
                                     "requirements": "输出相反数，共 4 个测试点。"})
        identity = '#include <stdio.h>\nint main(void){int x;if(scanf("%d",&x)==1)printf("%d",x);}'
        negate = identity.replace('printf("%d",x)', 'printf("%d",-x)')
        validator = ('#include <stdio.h>\nint main(void){int x;char c;'
                     'printf("%d",scanf("%d %c",&x,&c)==1 && x>=-100 && x<=100);}')
        problem = dict(title="整数", statement="读入整数并输出", starter="int main(void){}",
                       validator=validator, reference=identity, checker="tokens",
                       inputs=["1", "2", "-5"], sample_outputs=["1"], test_count=4)
        generated = {"language": language, "problems": [problem]}
        if failure != "count":
            generated["problems"].append(dict(problem, title="整数取反", statement="读入整数并输出相反数",
                                               reference=negate, sample_outputs=["-1"]))
        reviewed = {"reviews": [{"correct": True, "solution": solution.replace('if(scanf', 'if (scanf')}
                                for solution in (identity, negate)]}

    def profile(role):
        roles.append(role)
        return [SimpleNamespace(llm_base_url="http://47.118.177.109:8080/v1", llm_api_key="fixture-only",
            llm_model="gpt-6.1-sol-medium", llm_model_family="openai", llm_timeout=10, llm_temperature=None,
            llm_json_mode=True, llm_thinking=None, llm_reasoning_effort="high", llm_max_tokens=0)]

    def fake(url, **kwargs):
        user_message = kwargs["json"]["messages"][1]["content"]
        payloads.append(user_message)
        result = [{"problems": []} if failure == "planning" else blueprint, generated, reviewed][len(payloads) - 1]
        return httpx.Response(200, json={"id": str(uuid4()),
            "choices": [{"message": {"content": json.dumps(result)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}})

    monkeypatch.setattr("app.v2.model_roles.for_role_candidates", profile)
    monkeypatch.setattr("app.v2.inference.httpx.post", fake)
    monkeypatch.setattr("app.model_settings.runtime_settings", lambda: SimpleNamespace(llm_configured=True))
    headers = owner(client)

    def start(budget):
        request = ("用 C17 生成两道整数入门训练题，每题 4 个测试点。" if language
                   else "生成一道整数入门训练题，共 4 个测试点。")
        if budget == 3 and not language and failure is None:
            response = post(client, "/task-starts", {"title": "原创训练", "mode": "configured",
                "raw_input": "编程仿真训练：" + request, "execution_policy": {"training_call_budget": budget}}, headers)
            assert response.is_success, response.text
            return "/tasks/" + response.json()["task_id"], response
        created = post(client, "/tasks", {"title": "原创训练", "raw_input": "编程仿真训练：" + request,
            "execution_policy": {"training_call_budget": budget}}, headers).json()
        path = "/tasks/" + created["task_id"]
        expected = {"expected_revision": 1, "context_hash": created["context_hash"]}
        assert post(client, path + "/confirm", expected, headers).is_success
        return path, post(client, path + "/runs", {"expected_revision": 1,
            "confirmed_context_hash": created["context_hash"], "mode": "configured"}, headers)

    assert start(2)[1].status_code == 422
    assert roles == []
    path, started = start(3)
    assert started.is_success, started.text
    run_id = started.json()["run_id"]
    snap = client.get("/api/v2" + path + "/snapshot").json()
    route = "/api/v2" + path + "/training/" + run_id
    expected_roles = {"planning": ["planning"], "count": ["planning", "generation"]}
    assert roles == expected_roles.get(failure, ["planning", "generation", "review"])
    if failure != "planning":
        assert "request" in payloads[0]
        assert "blueprint" in payloads[1] and "sources" not in payloads[1]
        if failure != "count":
            assert "blueprint" in payloads[2] and "reference" not in payloads[2]
        with SessionLocal() as db:
            plan = load(job(db, run_id).state_json)["plan"]
            assert plan["training_blueprint"] == blueprint
            assert plan["plan_hash"] == digest({k: v for k, v in plan.items() if k != "plan_hash"})
    if failure:
        assert snap["state"] == "failed"
        assert snap["stop_reason"] == {"planning": "TRAINING_PLAN_INVALID", "count": "TRAINING_PLAN_MISMATCH",
                                       "review": "TRAINING_CHECK_FAILED"}[failure]
        assert client.get(route).status_code == 409
        assert client.get(route + "/export").status_code == 409
    else:
        assert snap["stop_reason"] == "training_ready"
        assert snap["stages"] == {"training_a": "done", "training_b": "done", "training_c": "done"}
        assert [call["stage"] for call in snap["calls"]] == ["training_a", "training_b", "training_c"]
        assert client.get(route).is_success
        exported = client.get(route + "/export").json()["package"]
        assert exported["version"] == ("stdio.v1" if language else "integer-vm.v1")
        assert [len(p["checks"]) for p in exported.get("problems", [exported])] == ([4, 4] if language else [4])


def test_arrays():
    spec = dict(B, fields=[dict(name="n", min=1, max=7),dict(name="a", min=-5,max=9,length="n")],
                samples=[dict(input="1 3",output="3")],reference="print(sum(a))")
    p=build(spec,dict(correct=True,solution="x=0\nfor v in a: x+=v\nprint(x)"))
    assert all(len(c["values"]) == c["values"][0]+1 for c in p["checks"])
    with pytest.raises(ValueError):
        build(dict(spec,samples=[dict(input="2 3",output="3")]))


@pytest.mark.parametrize("text,language", [
    ("使用 C，逐题生成", "C17"), ("用Ｃ＋＋训练", "C++17"), ("使用 Python 3.12", "Python 3"),
    ("使用 Java 21，不用 C++", "Java 21"), ("不指定语言", None),
])
def test_requested_language(text, language):
    from app.v2.training_runner import requested_language
    assert requested_language(text) == language


def test_c17_real_judge_and_requested_count():
    from app.v2.training import requested_counts, verify_counts
    from app.v2.training_cpp import assess
    from app.v2.training_runner import prepare
    reference = '#include <stdio.h>\nint main(void){int x;if(scanf("%d",&x)==1)printf("%d",x);}'
    validator = ('#include <stdio.h>\nint main(void){int x;char c;'
                 'printf("%d",scanf("%d %c",&x,&c)==1 && x>=-100 && x<=100);}')
    result = assess(dict(title="identity", statement="Read and print x", starter="int main(void){}",
                         validator=validator, reference=reference, checker="tokens",
                         inputs=["1","2","-5"], sample_outputs=["1"], test_count=5),
                    "C17", legacy=False)
    verify_counts([result], requested_counts("每题5个测试点，3个隐藏测试点"))
    assert prepare("C17", reference)("10", result["budget"])["output"] == "10"


@pytest.mark.parametrize("language,variable,command", [
    ("Python 3", "AIEDU_TRAINING_PYTHON_IMAGE", "python3 -I -B main.py"),
    ("Java 21", "AIEDU_TRAINING_JAVA_IMAGE", "javac -proc:none --release 21"),
])
def test_container_contract(monkeypatch, language, variable, command):
    from app.v2 import training_runner
    from app.v2.contracts import DomainError
    source = "fixture source"
    monkeypatch.delenv(variable, raising=False)
    with pytest.raises(DomainError, match="TRAINING_RUNTIME_UNAVAILABLE"):
        training_runner.prepare(language, source)
    monkeypatch.setenv(variable, "sha256:" + "a" * 64)
    monkeypatch.setenv("DOCKER_HOST", "fixture remote")

    def spawn(args, **options):
        assert {"--network=none", "--cap-drop=ALL", "--read-only", "--pull=never"} <= set(args)
        assert "--user=65534:65534" in args and "--pids-limit=32" in args
        assert not any(item.startswith(("--volume", "--mount")) for item in args)
        assert command in " ".join(args) and source not in args
        assert "DOCKER_HOST" not in options["env"]
        return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(b"17\n"),
                               stderr=io.BytesIO(), wait=lambda **_: 0)

    monkeypatch.setattr(training_runner.subprocess, "Popen", spawn)
    assert training_runner.prepare(language, source)("17")["output"] == "17"


def test_stdio_package_has_no_15_problem_cap(monkeypatch):
    """标准输入输出题包的题量由需求决定，不再有 15 题硬上限。"""
    from contextlib import nullcontext
    from app.v2 import training, training_cpp, training_exchange
    from app.v2.contracts import DomainError, digest

    class _Stop(Exception):
        pass

    count = 20
    problems = [{"topic": f"t{i}", "difficulty": "low", "requirements": "r"} for i in range(count)]
    blueprint = {"problems": problems}

    # A 蓝图校验不拦截超过 15 题
    monkeypatch.setattr(training, "write", nullcontext)
    monkeypatch.setattr(training, "job", lambda *a: SimpleNamespace(state_json="{}", state_revision=0))
    monkeypatch.setattr(training, "fence", lambda *a: None)
    state = {"plan": {}, "stages": {}}
    context = {"raw_input": "编程仿真训练，Python 3，20 题"}
    fake_invoke = lambda *a, **kw: (blueprint, {})
    assert training.plan_training("r1", "w1", 1, state, fake_invoke, context, "Python 3", None, None) == blueprint

    # B 题包校验不拦截超过 15 题
    monkeypatch.setattr(training_cpp, "assess", lambda *a, **kw: (_ for _ in ()).throw(_Stop()))
    with pytest.raises(_Stop):
        training_cpp.deliver("r1", "w1", 1, {"stages": {}}, None,
                             {"language": "Python 3", "problems": [{}] * count}, {},
                             language="Python 3")

    # 导入解包校验不拦截超过 15 题
    package = {"version": "stdio.v1", "language": "Python 3", "problems": [{}] * count,
               "problem": {"language": "Python 3", "problems": [{}] * count}}
    record = {"format": "aiedu-training.v1", "title": "20 题训练包",
              "package_hash": digest(package), "package": package}
    assert training_exchange.unpack(json.dumps(record, ensure_ascii=False).encode("utf-8"))["title"] == "20 题训练包"

    # 空包仍被拒绝
    with pytest.raises(DomainError):
        training_cpp.deliver("r1", "w1", 1, {"stages": {}}, None,
                             {"language": "Python 3", "problems": []}, {},
                             language="Python 3")
