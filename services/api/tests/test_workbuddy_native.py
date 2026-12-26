"""WorkBuddy desktop CLI regression without account login or billable traffic."""
import io
import json

import pytest

from app.llm import workbuddy as wb
from app.llm.provider import OpenAICompatibleProvider
from app.model_settings import profile_settings
from app.v2 import subscriptions
from app.v2.inference import AuditedProvider, AttemptFailure

WB_MODELS = ("deepseek-v4.1-flash", "hy4std", "hy4.1-flash", "glm-5.3-flash")


class Process:
    def __init__(self, account, result):
        self.stdin = io.StringIO()
        # The CLI account may still return legacy models; the pinned whitelist must ignore them.
        info = dict(models=[{"id": "auto"}, {"id": "glm-5.1"}] + [{"id": m} for m in WB_MODELS], account=account)
        init = dict(type="control_response", response=dict(request_id="catalog", response=info))
        self.stdout = io.StringIO(json.dumps(init) + "\n" + (json.dumps(result) if result else ""))

    def kill(self):
        raise AssertionError('unexpected kill')

    def poll(self):
        return 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def setup_native(monkeypatch, tmp_path, account, result=None):
    # hy4std/hy4.1-flash come from the account remote catalog and are absent from
    # the bundled product.json; include only the bundled members here.
    bundled = [dict(id=m, maxInputTokens=1000000, maxOutputTokens=128000)
               for m in ("deepseek-v4.1-flash", "glm-5.3-flash")]
    config = dict(models=bundled + [dict(id="glm-5.1", maxInputTokens=200000, maxOutputTokens=48000)])
    monkeypatch.setattr(wb, "installation", lambda: (tmp_path / "cli.mjs", tmp_path / "product.json", config))
    process = Process(account, result)

    def launch(args, **kwargs):
        assert "stream-json" in args and "--no-session-persistence" in args
        assert args[args.index("--tools") + 1] == ""
        assert not any("8787" in arg or "bridge" in arg for arg in args)
        assert "OPENAI_API_KEY" not in kwargs["env"]
        return process
    monkeypatch.setattr(wb.subprocess, "Popen", launch)
    return process


def provider(cls):
    return cls(profile_settings(dict(base_url="cli://workbuddy", transport="local_cli", model="glm-5.3-flash", timeout=10)))


def test_catalog_without_login_never_sends_prompt(monkeypatch, tmp_path):
    process = setup_native(monkeypatch, tmp_path, {})
    with pytest.raises(wb.LoginRequired):
        provider(OpenAICompatibleProvider).complete_text("system", "private")
    assert "private" not in process.stdin.getvalue()
    assert not wb.LoginRequired().outcome_unknown


def test_catalog_is_private_and_exact(monkeypatch, tmp_path):
    setup_native(monkeypatch, tmp_path, {"userId":"redacted-id"})
    rows = subscriptions.discover({"channel":"workbuddy"})
    assert [row["id"] for row in rows] == list(WB_MODELS)
    assert all(row["registered"] for row in rows)
    assert "glm-5.1" not in [row["id"] for row in rows]
    by_id = {row["id"]: row for row in rows}
    assert by_id["deepseek-v4.1-flash"]["context"] == 1000000
    assert by_id["glm-5.3-flash"]["context"] == 1000000
    assert by_id["hy4std"]["context"] == 960000 and by_id["hy4.1-flash"]["context"] == 960000
    assert by_id["hy4.1-flash"]["output"] == 64000
    assert "redacted-id" not in json.dumps(rows)


@pytest.mark.parametrize("cls", [OpenAICompatibleProvider, AuditedProvider])
def test_direct_json_and_usage(monkeypatch, tmp_path, cls):
    result = dict(type="result", subtype="success", result='{"ok":true}', usage=dict(input_tokens=9, output_tokens=5))
    proc = setup_native(monkeypatch, tmp_path, {"email":"user@example.invalid"}, result)
    value, _, usage = provider(cls).complete_json("system", "目标")
    assert value == {"ok": True} and usage["total_tokens"] == 14
    frames = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
    assert [frame["type"] for frame in frames] == ["control_request", "user"]
    assert "目标" in frames[-1]["message"]["content"]


def test_lost_after_send_is_unknown(monkeypatch, tmp_path):
    setup_native(monkeypatch, tmp_path, {"id":"fixture"})
    with pytest.raises(AttemptFailure) as exc:
        provider(AuditedProvider).complete_json("system", "input")
    assert exc.value.outcome == "unknown"
