"""WorkBuddy desktop's bundled CLI. One stdio process per request, no local server."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .provider import LLMError

# Operator-pinned WorkBuddy model set. The desktop CLI account catalog can return
# a different (or empty) model list; this workspace deliberately exposes and
# dispatches only these IDs. Their capacities are registered in
# v2/model_capacities.json under cli://workbuddy. Account initialization is still
# required below so unconfirmed desktop logins never reach inference.
# hy4std / hy4.1-flash come from the account's remote model catalog
# (workbuddy.cn product-config-v3), not the bundled product.json; the service
# rejects other hy4 aliases (hy4-preview / hy4-preview-x) with "service info not found".
VISIBLE_MODELS = ("deepseek-v4.1-flash", "hy4std", "hy4.1-flash", "glm-5.3-flash")


class LoginRequired(LLMError):
    def __init__(self):
        super().__init__("WorkBuddy CLI 未确认桌面账号登录。", http_status=401)


def installation():
    override = os.getenv("AIEDU_WORKBUDDY_HOME")
    if override:
        root = Path(override)
    elif os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"workbuddy\shell\open\command") as key:
            command = winreg.QueryValueEx(key, None)[0]
        match = re.match(r'^"([^"]+\\WorkBuddy\.exe)"', command, re.I)
        if not match:
            raise FileNotFoundError()
        root = Path(match[1]).parent
    else:
        raise FileNotFoundError()
    versions = [v for v in (root / "versions").glob("*") if re.fullmatch(r"\d+(\.\d+)+", v.name)]
    for version in sorted(versions, key=lambda v: tuple(map(int, v.name.split("."))), reverse=True):
        folder = version / "resources/app.asar.unpacked/cli"
        bundle = folder / "dist/codebuddy-lite-wb.mjs"
        product = folder / "product.json"
        if bundle.is_file() and product.is_file():
            config = json.loads(product.read_text(encoding="utf8"))
            if config.get("productName") == "WorkBuddy" and config.get("authentication", {}).get("id") == "workbuddy-desktop":
                return bundle, product, config
    raise FileNotFoundError()


def _send(proc, frame):
    proc.stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
    proc.stdin.flush()


def _frames(proc):
    for line in proc.stdout:
        if line.startswith("{"):
            frame = json.loads(line)
            if isinstance(frame, dict):
                yield frame
    raise EOFError()


def _initialize(proc, config):
    _send(proc, {"type": "control_request", "request_id": "catalog", "request": {"subtype": "initialize"}})
    for frame in _frames(proc):
        reply = frame.get("response") or {}
        if frame.get("type") != "control_response" or reply.get("request_id") != "catalog":
            continue
        info = reply.get("response") or {}
        account = info.get("account") or {}
        if not isinstance(account, dict) or not any(account.get(k) for k in
                ("email", "userId", "username", "userName", "accountId", "name", "id", "uin", "loggedIn")):
            raise LoginRequired()
        catalog = {row["id"]: row for row in config["models"]}
        offered = {row.get("id", ""): row for row in info.get("models", [])}
        models = []
        for model in VISIBLE_MODELS:
            opts = catalog.get(model)
            # Models from the account's remote catalog (e.g. hy4std/hy4.1-flash) are
            # not in the bundled product.json; allow them as long as the pinned set
            # lists them (their capacities are registered in v2/model_capacities.json).
            if opts and (not opts.get("maxInputTokens") or not opts.get("maxOutputTokens")):
                continue
            efforts = offered.get(model, {}).get("supportedReasoningEfforts") or []
            levels = [e.get("reasoningEffort") if isinstance(e, dict) else e for e in efforts]
            models.append((model, [e for e in levels if e in ("minimal", "low", "medium", "high", "xhigh", "max")]))
        return models


def _result(proc, started):
    for frame in _frames(proc):
        if frame.get("type") == "control_request":
            raise LLMError("WorkBuddy 请求额外权限，已停止。", outcome_unknown=True)
        if frame.get("type") != "result":
            continue
        if frame.get("is_error") or frame.get("subtype") != "success":
            raise LLMError("WorkBuddy 未完成请求。", outcome_unknown=True)
        content = frame.get("result")
        if not isinstance(content, str) or not content.strip():
            raise LLMError("WorkBuddy 返回空内容。")
        usage = frame.get("usage") or {}
        inp, out = usage.get("input_tokens"), usage.get("output_tokens")
        tokens = None
        if type(inp) is int and type(out) is int and min(inp, out) >= 0:
            inp += sum(v for v in [usage.get("cache_read_input_tokens"), usage.get("cache_creation_input_tokens")]
                       if type(v) is int and v > 0)
            tokens = dict(prompt_tokens=inp, completion_tokens=out, total_tokens=inp + out, usage_source="provider")
        return content, int((time.monotonic() - started) * 1000), tokens, "stop"


def _native_content(messages, config, model, render_prompt):
    if not any(isinstance(m.get("content"), list) for m in messages):
        return render_prompt(messages)
    spec = next((s for s in config["models"] if s["id"] == model), {})
    if not spec.get("supportsImages") or spec.get("disabledMultimodal"):
        raise LLMError("WorkBuddy 当前模型不支持图片。")
    texts, images = [], []
    for message in messages:
        parts = message["content"]
        if isinstance(parts, str):
            texts.append(message)
            continue
        for part in parts:
            if part["type"] == "text":
                texts.append({"role": message["role"], "content": part["text"]})
                continue
            url = part.get("image_url", {}).get("url", "")
            prefix = "data:image/jpeg;base64,"
            if not url.startswith(prefix):
                raise LLMError("WorkBuddy 只接收本地 JPEG。")
            images.append({"type":"image", "source":{"type":"base64", "media_type":"image/jpeg",
                                                     "data":url[len(prefix):]}})
    return [{"type":"text","text":render_prompt(texts)}, *images]


def run(provider=None, messages=None):
    from .transports import render_prompt
    started = time.monotonic()
    sent = False
    try:
        bundle, product, config = installation()
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
            ("CODEBUDDY_", "WORKBUDDY_", "OPENAI_", "ANTHROPIC_", "ACC_PRODUCT_", "LLM_"))}
        env["ACC_PRODUCT_CONFIG_PATH"] = str(product)
        args = ["node", str(bundle), "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose", "--no-session-persistence", "--tools", "", "--permission-mode", "dontAsk",
                "--strict-mcp-config", "--max-turns", "1"]
        if provider:
            args.extend(["--model", provider.model])
            if provider.reasoning_effort:
                args.extend(["--effort", provider.reasoning_effort])
        with tempfile.TemporaryDirectory(prefix="aiedu-wb-") as cwd, subprocess.Popen(
            args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ) as proc:
            timer = threading.Timer(provider.timeout if provider else 25, proc.kill)
            timer.start()
            try:
                catalog = _initialize(proc, config)
                if provider is None:
                    return catalog
                options = dict(catalog)
                if provider.model not in options or (provider.reasoning_effort and
                                                       provider.reasoning_effort not in options[provider.model]):
                    raise LLMError("WorkBuddy 模型或思考强度已不可用，请刷新模型。")
                content = _native_content(messages, config, provider.model, render_prompt)
                sent = True
                _send(proc, {"type": "user", "message": {"role": "user", "content": content},
                             "parent_tool_use_id": None, "session_id": ""})
                return _result(proc, started)
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
    except LLMError:
        raise
    except (OSError, ValueError, EOFError, AttributeError, KeyError, TypeError, subprocess.SubprocessError):
        raise LLMError("WorkBuddy CLI 连接中断。" if sent else "无法初始化 WorkBuddy CLI。",
                       outcome_unknown=sent) from None
