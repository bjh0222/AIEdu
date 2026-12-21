"""local_cli 传输层测试：全部使用假 CLI / 假 app-server fixture，绝不调用真实账号。

覆盖（S12 方案 §4 验收）：
- cli:// base_url 校验与 slug 解析；
- codex 后端：成功（-o 末条消息 + JSONL usage）、空输出、限流、认证、崩溃、超时 kill、大 prompt 保真；
- zcode 后端：workspace/generateText 协议往返、provider_not_found → 401、协议参数错误、超时 unknown、usage 透传；
- profile 校验与 profile_settings 快照注入；
- provider._post 分流与 transport_meta 诚实标注。
"""
from __future__ import annotations

import json
import sys
import textwrap

import pytest

from app.llm.provider import LLMError, OpenAICompatibleProvider
from app.llm.transports import (
    cli_backend_slug,
    local_cli_post,
    render_prompt,
    transport_meta,
)
from app.model_settings import ModelProfile, profile_settings


# ---------------------------------------------------------------- fixtures

FAKE_CLI = textwrap.dedent(r'''
    import json, os, sys, time
    mode = os.environ.get("FAKE_MODE", "ok")
    args = sys.argv[1:]
    payload = sys.stdin.read()
    if mode == "echo-length":
        sys.stdout.write(json.dumps({"type": "token_count", "info": {"usage": {
            "input_token_count": 11, "output_token_count": 7, "total_token_count": 18}}}))
        out_file = None
        if "-o" in args:
            out_file = args[args.index("-o") + 1]
        if out_file:
            with open(out_file, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"chars": len(payload), "head": payload[:20]}))
        sys.exit(0)
    if mode == "empty":
        sys.exit(0)
    if mode == "rate":
        sys.stderr.write("rate limit exceeded for this account"); sys.exit(1)
    if mode == "auth":
        sys.stderr.write("not logged in"); sys.exit(1)
    if mode == "crash":
        sys.stderr.write("segmentation fault in backend"); sys.exit(1)
    if mode == "slow":
        time.sleep(30); sys.exit(0)
    raise SystemExit("unknown FAKE_MODE")
''')

FAKE_ZCODE_SERVER = textwrap.dedent(r'''
    import json, os, sys, time
    mode = os.environ.get("FAKE_ZCODE_MODE", "ok")
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            frame = json.loads(line)
        except json.JSONDecodeError:
            continue
        frame_id = frame.get("id")
        if frame_id is None:
            continue  # 通知流
        if mode == "slow":
            time.sleep(30)
        if frame.get("method") == "workspace/generateText":
            params = frame.get("params") or {}
            selection = (params.get("selection") or {})
            if mode == "echo-selection":
                print(json.dumps({"id": frame_id, "result": {
                    "text": json.dumps({"modelId": selection.get("modelId")})}}), flush=True)
                continue
            if selection.get("providerId") == "missing":
                print(json.dumps({"id": frame_id, "error": {
                    "code": -32603, "message": "Provider Registry 中不存在 Provider: missing",
                    "data": {"code": "provider_not_found"}}}), flush=True)
                continue
            if not selection.get("providerId") or not selection.get("modelId"):
                print(json.dumps({"id": frame_id, "error": {
                    "code": -32602, "message": "Invalid params — selection"}}), flush=True)
                continue
            usage = {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12} \
                if os.environ.get("FAKE_ZCODE_USAGE") == "1" else None
            result = {"text": "正常", "querySource": params.get("querySource")}
            if usage:
                result["usage"] = usage
            print(json.dumps({"id": frame_id, "result": result}), flush=True)
            continue
        print(json.dumps({"id": frame_id, "error": {
            "code": -32601, "message": f"Method not found: {frame.get('method')}"}}), flush=True)
''')


def _fake_command(tmp_path, script_name: str, body: str) -> str:
    script = tmp_path / script_name
    script.write_text(body, encoding="utf-8")
    # shlex posix=False 解析：带引号的 Windows 路径必须整体引住。
    return f'"{sys.executable}" "{script}"'


def _provider(tmp_path, *, slug: str, mode_env: dict, timeout: int = 20, **extra) -> OpenAICompatibleProvider:
    if slug == "codex":
        base_url, command, script = "cli://codex", _fake_command(tmp_path, "fake_cli.py", FAKE_CLI), {"FAKE_MODE": "ok"}
    else:
        base_url, command, script = "cli://zcode", _fake_command(tmp_path, "fake_zcode.py", FAKE_ZCODE_SERVER), {"FAKE_ZCODE_MODE": "ok"}
    env = {**script, **mode_env}
    profile = {
        "id": f"acc-{slug}", "name": f"acc-{slug}", "base_url": base_url,
        "model": "GLM-5.3-Flash", "api_key": "", "timeout": timeout,
        "transport": "local_cli", "cli_command": command,
        "cli_provider_id": extra.get("cli_provider_id", "account:bigmodel-start-plan"),
        "json_mode": True, "model_family": "glm",
    }
    # CLI 工作目录沙箱必须落在测试临时目录内（工作区写入边界），绝不写 private_root。
    import os as _os
    _os.environ["AIEDU_CLI_WORKSPACE_DIR"] = str(tmp_path / "cli-sandbox")
    snapshot = profile_settings(profile)
    for key, value in env.items():
        _os.environ[key] = value
    return OpenAICompatibleProvider(snapshot)


@pytest.fixture()
def _fake_env_cleanup(monkeypatch):
    yield
    for key in list(__import__("os").environ):
        if key.startswith("FAKE_MODE") or key.startswith("FAKE_ZCODE"):
            monkeypatch.delenv(key, raising=False)


# ---------------------------------------------------------------- base_url/slug

def test_cli_slug_parse_valid_and_invalid():
    assert cli_backend_slug("cli://zcode") == "zcode"
    assert cli_backend_slug("cli://codex") == "codex"
    with pytest.raises(LLMError):
        cli_backend_slug("cli://Bad_Name")
    with pytest.raises(LLMError):
        cli_backend_slug("https://api.example.com/v1")


def test_profile_accepts_cli_base_url_and_rejects_malformed():
    ok = ModelProfile(id="zcode-account", name="zcode", base_url="cli://zcode",
                      model="GLM-5.3-Flash", transport="local_cli")
    assert ok.base_url == "cli://zcode"
    with pytest.raises(ValueError):
        ModelProfile(id="bad", name="bad", base_url="cli://Bad_Name")
    with pytest.raises(ValueError):
        ModelProfile(id="bad2", name="bad2", base_url="cli://zcode?query=1")


def test_render_prompt_joins_roles():
    prompt = render_prompt([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}])
    assert prompt == "[system]\nS\n\n[user]\nU"


# ---------------------------------------------------------------- codex backend

def test_codex_success_with_usage_and_large_prompt(tmp_path, _fake_env_cleanup):
    provider = _provider(tmp_path, slug="codex", mode_env={"FAKE_MODE": "echo-length"})
    big = "甲" * 40000 + "…" * 3
    content, latency, usage, finish = local_cli_post(
        provider, [{"role": "system", "content": "s"}, {"role": "user", "content": big}], None)
    data = json.loads(content)
    assert data["chars"] == len("[system]\ns\n\n[user]\n" + big)
    assert data["head"].startswith("[system]")
    assert usage == {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18,
                     "usage_source": "provider"}
    assert finish == "stop" and latency >= 0


def test_codex_failure_mapping(tmp_path, _fake_env_cleanup):
    provider = _provider(tmp_path, slug="codex", mode_env={"FAKE_MODE": "rate"})
    with pytest.raises(LLMError) as exc:
        local_cli_post(provider, [{"role": "user", "content": "x"}], None)
    assert exc.value.http_status == 429 and not exc.value.retryable

    provider = _provider(tmp_path, slug="codex", mode_env={"FAKE_MODE": "auth"})
    with pytest.raises(LLMError) as exc:
        local_cli_post(provider, [{"role": "user", "content": "x"}], None)
    assert exc.value.http_status == 401

    provider = _provider(tmp_path, slug="codex", mode_env={"FAKE_MODE": "crash"})
    with pytest.raises(LLMError) as exc:
        local_cli_post(provider, [{"role": "user", "content": "x"}], None)
    assert exc.value.retryable and exc.value.http_status is None

    provider = _provider(tmp_path, slug="codex", mode_env={"FAKE_MODE": "empty"})
    with pytest.raises(LLMError) as exc:
        local_cli_post(provider, [{"role": "user", "content": "x"}], None)
    assert exc.value.retryable


def test_codex_timeout_is_unknown(tmp_path, _fake_env_cleanup):
    provider = _provider(tmp_path, slug="codex", mode_env={"FAKE_MODE": "slow"}, timeout=3)
    with pytest.raises(LLMError) as exc:
        local_cli_post(provider, [{"role": "user", "content": "x"}], None)
    assert exc.value.outcome_unknown and not exc.value.retryable


# ---------------------------------------------------------------- zcode backend

def test_zcode_roundtrip_with_usage(tmp_path, _fake_env_cleanup):
    provider = _provider(tmp_path, slug="zcode", mode_env={"FAKE_ZCODE_MODE": "ok", "FAKE_ZCODE_USAGE": "1"})
    content, latency, usage, finish = local_cli_post(
        provider, [{"role": "system", "content": "s"}, {"role": "user", "content": "你好"}], None)
    assert content == "正常" and finish == "stop"
    assert usage == {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12,
                     "usage_source": "provider"}


def test_zcode_provider_not_found_maps_to_auth(tmp_path, _fake_env_cleanup):
    provider = _provider(tmp_path, slug="zcode", mode_env={"FAKE_ZCODE_MODE": "ok"})
    import os
    os.environ["FAKE_ZCODE_MODE"] = "ok"
    provider.cli_provider_id = "missing"
    with pytest.raises(LLMError) as exc:
        local_cli_post(provider, [{"role": "user", "content": "x"}], None)
    assert exc.value.http_status == 401 and "zcode login" in str(exc.value)


def test_zcode_missing_selection_is_config_error(tmp_path, _fake_env_cleanup):
    profile = {
        "id": "zcode-account", "name": "zcode", "base_url": "cli://zcode",
        "model": "", "api_key": "", "timeout": 20, "transport": "local_cli",
        "cli_provider_id": "", "cli_command": _fake_command(tmp_path, "fake_zcode2.py", FAKE_ZCODE_SERVER),
        "json_mode": True, "model_family": "glm",
    }
    provider = OpenAICompatibleProvider(profile_settings(profile))
    with pytest.raises(LLMError) as exc:
        local_cli_post(provider, [{"role": "user", "content": "x"}], None)
    assert "cli_provider_id" in str(exc.value)


def test_zcode_timeout_is_unknown(tmp_path, _fake_env_cleanup):
    provider = _provider(tmp_path, slug="zcode", mode_env={"FAKE_ZCODE_MODE": "slow"}, timeout=3)
    with pytest.raises(LLMError) as exc:
        local_cli_post(provider, [{"role": "user", "content": "x"}], None)
    assert exc.value.outcome_unknown


# ---------------------------------------------------------------- zcode provider 配置注入

def _make_desktop_layout(home):
    endpoint = (home / ".zcode" / "v2" / "runtime" / "provider"
                / "windows-x86_64" / "4.2.1" / "endpoint-abc")
    endpoint.mkdir(parents=True)
    (endpoint / "zcode-builtin.json").write_text("{}", encoding="utf-8")
    (home / ".zcode" / "v2" / "provider_config.json").write_text("{}", encoding="utf-8")
    return endpoint


def test_zcode_config_env_injects_paired_paths(tmp_path):
    from app.llm import transports as tr
    home = tmp_path / "home"
    endpoint = _make_desktop_layout(home)
    injected = tr._zcode_provider_config_env(environ={}, home=home)
    assert injected[tr._ZCODE_BUILTIN_CONFIG_ENV] == str(endpoint / "zcode-builtin.json")
    assert injected[tr._ZCODE_PERSONAL_CONFIG_ENV] == str(home / ".zcode" / "v2" / "provider_config.json")


def test_zcode_config_env_respects_explicit_pair(tmp_path):
    from app.llm import transports as tr
    env = {tr._ZCODE_BUILTIN_CONFIG_ENV: "C:/custom/builtin.json",
           tr._ZCODE_PERSONAL_CONFIG_ENV: "C:/custom/personal.json"}
    assert tr._zcode_provider_config_env(environ=env, home=tmp_path) == {}


def test_zcode_config_env_requires_personal_side(tmp_path):
    """personal 缺失时不注入任何变量（CLI 要求成对提供，缺一反而触发 release 解析报错）。"""
    from app.llm import transports as tr
    home = tmp_path / "home"
    endpoint = (home / ".zcode" / "v2" / "runtime" / "provider"
                / "windows-x86_64" / "4.2.1" / "endpoint-abc")
    endpoint.mkdir(parents=True)
    (endpoint / "zcode-builtin.json").write_text("{}", encoding="utf-8")
    assert tr._zcode_provider_config_env(environ={}, home=home) == {}


def test_zcode_generate_passes_extra_env_to_spawn(tmp_path, _fake_env_cleanup, monkeypatch):
    from app.llm import transports as tr
    captured: dict = {}
    real = tr._CliProcess

    class Spy(real):
        def __init__(self, *args, **kwargs):
            captured["extra_env"] = kwargs.get("extra_env")
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(tr, "_CliProcess", Spy)
    provider = _provider(tmp_path, slug="zcode", mode_env={"FAKE_ZCODE_MODE": "ok"})
    content, _latency, _usage, _finish = tr._zcode_generate(
        provider, [{"role": "user", "content": "你好"}], None)
    assert content == "正常"
    assert isinstance(captured["extra_env"], dict)


def test_zcode_reasoning_effort_maps_to_model_suffix(tmp_path, _fake_env_cleanup):
    """思考强度唯一入口是 modelId 的 $<level> 后缀（2026-12-20 Zod 探针实测）。"""
    provider = _provider(tmp_path, slug="zcode", mode_env={"FAKE_ZCODE_MODE": "echo-selection"})
    provider.reasoning_effort = "high"
    content, *_ = local_cli_post(provider, [{"role": "user", "content": "你好"}], None)
    assert json.loads(content)["modelId"] == "GLM-5.3-Flash$high"


def test_zcode_reasoning_effort_unset_keeps_plain_model(tmp_path, _fake_env_cleanup):
    provider = _provider(tmp_path, slug="zcode", mode_env={"FAKE_ZCODE_MODE": "echo-selection"})
    provider.reasoning_effort = None
    content, *_ = local_cli_post(provider, [{"role": "user", "content": "你好"}], None)
    assert json.loads(content)["modelId"] == "GLM-5.3-Flash"


# ---------------------------------------------------------------- dispatch/meta

def test_transport_meta_honest_flags(tmp_path):
    provider = OpenAICompatibleProvider(profile_settings({
        "id": "zcode-account", "name": "zcode", "base_url": "cli://zcode",
        "model": "GLM-5.3-Flash", "api_key": "", "timeout": 20,
        "transport": "local_cli", "cli_provider_id": "account:bigmodel-start-plan",
        "json_mode": True, "model_family": "glm",
    }))
    meta = transport_meta(provider)
    assert meta["mode"] == "local_cli" and meta["backend"] == "zcode"
    assert meta["harness_wrapped"] is True
    assert meta["upstream_identity_not_verified"] is True
    assert meta["provider_id"] == "account:bigmodel-start-plan"


def test_transport_meta_http_has_no_cli_flags(tmp_path):
    """http 传输的 transport_meta 只含 mode=http（与 v2 call_request 内联语义一致）。"""
    provider = OpenAICompatibleProvider(profile_settings({
        "id": "http-profile", "name": "http", "base_url": "http://127.0.0.1:9/v1",
        "model": "m", "api_key": "", "timeout": 5, "json_mode": True, "model_family": "x",
    }))
    assert transport_meta(provider) == {"mode": "http"}


def test_provider_dispatches_local_cli_without_http(tmp_path, _fake_env_cleanup, monkeypatch):
    """transport=local_cli 时 _post 走 CLI 分支，不发 HTTP。"""
    provider = _provider(tmp_path, slug="codex", mode_env={"FAKE_MODE": "echo-length"})
    assert provider.transport == "local_cli"
    data, latency, usage = provider.complete_json("system", "返回 JSON")
    assert data["head"].startswith("[system]")
    assert usage["usage_source"] == "provider"


def test_http_transport_unchanged(tmp_path):
    """transport 缺省（http）时 provider 行为与历史一致：不发 CLI 子进程。"""
    snapshot = profile_settings({
        "id": "http-profile", "name": "http", "base_url": "http://127.0.0.1:9/v1",
        "model": "m", "api_key": "", "timeout": 5, "json_mode": True, "model_family": "x",
    })
    provider = OpenAICompatibleProvider(snapshot)
    assert provider.transport == "http"
    with pytest.raises(LLMError):
        # 本地 9 端口无监听 → 连接失败 → outcome_unknown（既有 http 语义）。
        provider.complete_json("s", "u")
