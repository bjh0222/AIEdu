import io
import json
import time

import pytest

from test_task_run_v2 import owner
from app.v2 import subscriptions as sub


def test_codex_auth_and_catalog(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "models_cache.json").write_text(json.dumps({"models": [{"slug":"fixture","context_window":98765}]}))
    frames = [
        {"id":1,"result":{}}, {"id":2,"result":{"account":None}},
        {"id":3,"result":{"authUrl":"https://auth.openai.com/login"}},
        {"method":"account/login/completed","params":{"success":True}},
        {"id":4,"result":{"account":{"type":"chatgpt","email":"private"}}},
        {"id":5,"result":{"data":[{"model":"fixture","supportedReasoningEfforts":[{"reasoningEffort":"high"}]}]}},
    ]
    proc = type("Mock", (), {"stdin":io.StringIO(),"stdout":map(json.dumps,frames)})()
    result = sub._codex(proc, {"relogin":False})
    fixture = dict(id="fixture", efforts=["high"], context=98765, output=None, registered=False)
    # Registered-but-omitted models are pinned so they stay selectable.
    assert result[0] == fixture
    assert {row["id"] for row in result} == {"fixture", "gpt-6.2-sol", "gpt-6.3-astra"}
    assert "account/login/start" in proc.stdin.getvalue()


@pytest.mark.parametrize("channel", ["codex","zcode","workbuddy"])
def test_global_account(client, monkeypatch, channel):
    from app.v2.model_roles import for_role_candidates, public_roles
    from app.model_settings import read_config, runtime_settings
    monkeypatch.setattr(sub, "_sessions", {})
    monkeypatch.setattr(sub, "discover", lambda session: [sub.model_info(channel,"fixture",["high"])])
    headers = owner(client)
    url = "/api/v2/model-settings"
    before = read_config()
    result = client.post(url+"/subscription", json=dict(action="start",channel=channel),headers=headers)
    assert result.status_code == 200, result.text
    token = result.json()["token"]
    for _ in range(10):
        status = client.post(url+"/subscription",json=dict(action="poll",channel=channel,token=token),headers=headers)
        if status.json()["state"] == "ready":
            break
        time.sleep(.01)
    def write(action, value, key):
        body = dict(action=action, value=value, expected_config_hash=client.get(url).json()["config_hash"])
        return client.put(url, json=body, headers=headers | {"Idempotency-Key":key})
    value = dict(channel=channel, token=token, model="fixture", effort="high")
    assert write("subscription",value | {"model":"bogus"},"invalid").status_code == 422
    response = write("subscription",value,"enable")
    assert response.status_code == 200, response.text
    identity = read_config()["subscription_id"]
    assert runtime_settings().llm_model == "fixture"
    for role in [*public_roles(),"knowledge"]:
        p, = for_role_candidates(role)
        assert p.llm_profile_id == identity and p.llm_reasoning_effort == "high" and not p.llm_api_key
    assert write("workflow_roles",{},"change").status_code == 409
    assert write("restore_roles",{},"restore").status_code == 200
    for key in ("workflow_roles","active_id","model_roles","workflow_role_fallbacks"):
        assert read_config().get(key) == (before.get(key) if key == "active_id" else before.get(key) or {})


def test_audited_cli(monkeypatch):
    from app.v2.inference import AuditedProvider, AttemptFailure
    from app.model_settings import profile_settings
    from app.llm import transports
    from app.llm.provider import LLMError
    provider = AuditedProvider(profile_settings(dict(base_url="cli://codex", model="fixture", timeout=60, transport="local_cli")))
    monkeypatch.setattr(transports,"local_cli_post",lambda *args: ('{"ok":true}', 8, None, "stop"))
    data, _, usage = provider.complete_json("system","input")
    assert data == {"ok":True}
    assert usage["usage_source"] == "estimated"
    def fail(*args):
        raise LLMError("lost", outcome_unknown=True)
    monkeypatch.setattr(transports,"local_cli_post",fail)
    with pytest.raises(AttemptFailure) as exc:
        provider.complete_json("system","input")
    assert exc.value.outcome == "unknown"


def test_zcode_model_rules(tmp_path):
    rules = dict(builtinProviderModelRules=[
        dict(providerId="account:bigmodel-start-plan", modelId="GLM-5.2", config=dict(enabled=True)),
        dict(providerId="other", modelId="other", config=dict(enabled=True))],
        modelRules=[dict(modelMatch=".*", config=dict(
            optionSpecs=dict(reasoningLevel=dict(values=["high", "max"]))))])
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(dict(config=dict(modelConfigRules=rules))))
    row, = sub.zcode_models({"ZCODE_BUILTIN_PROVIDER_CONFIG_FILE":str(path)})
    assert row["id"] == "GLM-5.2" and row["registered"] and row["efforts"] == ["high", "max"]


def test_exact_subscription_capacity():
    from app.v2.capacity import get_capacity, request_capacity
    cap = get_capacity("cli://codex", "gpt-6.3-astra")
    assert cap["context_tokens"] == 272000
    assert request_capacity([], cap)["reserved_output_tokens"] == 128000
    assert get_capacity("cli://codex", "gpt-6.3-astra-unknown") is None
    assert get_capacity("https://fixture.invalid", "gpt-6.3-astra") is None


def test_codex_pins_registered_models_absent_from_catalog(monkeypatch, tmp_path):
    # gpt-6.2-sol and gpt-6.3-astra are capacity-registered but this CLI build's
    # model/list omits them; they must still appear as selectable, with sourced capacity.
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "models_cache.json").write_text(json.dumps({"models": []}))
    rows = sub.codex_models([])
    ids = [row["id"] for row in rows]
    assert "gpt-6.2-sol" in ids and "gpt-6.3-astra" in ids
    by_id = {row["id"]: row for row in rows}
    assert by_id["gpt-6.2-sol"]["registered"] and by_id["gpt-6.2-sol"]["context"] == 500000
    assert by_id["gpt-6.3-astra"]["registered"] and by_id["gpt-6.3-astra"]["context"] == 272000
    # No duplication when the CLI does return them.
    both = sub.codex_models([{"model": "gpt-6.2-sol"}, {"model": "gpt-6.3-astra"}])
    assert [row["id"] for row in both].count("gpt-6.2-sol") == 1
    assert [row["id"] for row in both].count("gpt-6.3-astra") == 1
