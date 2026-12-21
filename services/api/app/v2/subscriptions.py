"""Owner-initiated local subscription discovery. No browser-supplied commands or endpoints."""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .capacity import get_capacity
from .contracts import DomainError

CHANNELS = {"codex": ("cli://codex", "ChatGPT", "unknown"),
            "zcode": ("cli://zcode", "ZCode", "glm"),
            "workbuddy": ("http://127.0.0.1:8787/v1", "WorkBuddy", "workbuddy-bridge")}
EFFORTS = {"disabled", "enabled", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"}
_lock = threading.RLock()
_sessions = {}


def model_info(channel, model, efforts, context=None):
    registered = get_capacity(CHANNELS[channel][0], model) or {}
    return dict(id=model, efforts=[e for e in efforts if e in EFFORTS],
                context=registered.get("context_tokens") or context,
                output=registered.get("max_output_tokens"), registered=bool(registered))


def codex_models(rows):
    cache = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "models_cache.json"
    try:
        contexts = {m["slug"]: m.get("context_window") for m in
                    json.loads(cache.read_text(encoding="utf8"))["models"]}
    except (OSError, ValueError, TypeError, KeyError):
        contexts = {}
    result = []
    for row in rows:
        model = row.get("model") or row.get("id") or ""
        if row.get("hidden") or not re.fullmatch(r"[a-zA-Z0-9._-]{1,120}", model):
            continue
        efforts = [e.get("reasoningEffort") for e in row.get("supportedReasoningEfforts", [])]
        result.append(model_info("codex", model, efforts, contexts.get(model)))
    return result


def _codex(proc, session):
    def send(method, params, number=None):
        msg = dict(method=method, params=params)
        if number is not None:
            msg["id"] = number
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def receive(number):
        for line in proc.stdout:
            msg = json.loads(line)
            if number is None and msg.get("method") == "account/login/completed":
                if not msg["params"].get("success"):
                    raise ValueError()
                return
            if number is not None and msg.get("id") == number:
                if "error" in msg:
                    raise ValueError()
                return msg["result"]
        raise EOFError()

    send("initialize", {"clientInfo": {"name": "aiedu", "version": "1.0.0"}}, 1)
    receive(1)
    send("initialized", {})
    send("account/read", {"refreshToken": False}, 2)
    account = receive(2).get("account") or {}
    if account.get("type") != "chatgpt" or session["relogin"]:
        if account.get("type") and account.get("type") != "chatgpt" and not session["relogin"]:
            raise ValueError()
        send("account/login/start", {"type": "chatgpt"}, 3)
        url = receive(3)["authUrl"]
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname not in {"auth.openai.com", "chatgpt.com", "auth0.openai.com"}:
            raise ValueError()
        with _lock:
            session.update(state="login", url=url)
        receive(None)
        send("account/read", {"refreshToken": False}, 4)
        if (receive(4).get("account") or {}).get("type") != "chatgpt":
            raise ValueError()
    rows, cursor = [], None
    for number in range(5, 25):
        send("model/list", {"cursor": cursor, "limit": 100}, number)
        page = receive(number)
        rows.extend(page["data"])
        cursor = page.get("nextCursor")
        if not cursor:
            return codex_models(rows)
    raise ValueError()


def zcode_models(env):
    # Only expose builtin models enabled for this login route. These are client
    # declarations, not proof that a particular plan has credits remaining.
    path = env.get("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE")
    if not path:
        return [model_info("zcode", "GLM-5.3-Flash", [])]
    cfg = json.loads(Path(path).read_text(encoding="utf8"))["config"]["modelConfigRules"]
    models = []
    for item in cfg["builtinProviderModelRules"]:
        if item.get("providerId") != "account:bigmodel-start-plan" or item.get("config", {}).get("enabled") is not True:
            continue
        name = item.get("modelId", "")
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,120}", name):
            continue
        efforts, context, output = [], None, None
        for rule in cfg["modelRules"]:
            if not re.fullmatch(rule["modelMatch"], name, re.I):
                continue
            props = rule.get("config", {})
            context = props.get("properties", {}).get("contextWindow", context)
            opts = props.get("optionSpecs", {})
            efforts = opts.get("reasoningLevel", {}).get("values", efforts)
            output = opts.get("maxOutputTokens", {}).get("max", output)
        entry = model_info("zcode", name, efforts, context)
        entry["output"] = entry["output"] or output
        models.append(entry)
    return sorted(models, key=lambda m: (not m["registered"], m["id"] != "GLM-5.3-Flash"))


def discover(session):
    channel = session["channel"]
    if channel == "workbuddy":
        with httpx.Client(trust_env=False, timeout=4) as client:
            response = client.get(CHANNELS[channel][0] + "/models")
            response.raise_for_status()
            if any(m.get("id") == "wb-bridge" for m in response.json()["data"]):
                return [model_info(channel, "wb-bridge", [])]
        raise ValueError()
    from ..llm import transports
    env = os.environ.copy()
    if channel == "zcode":
        env.update(getattr(transports, "_zcode_provider_config_env", dict)())
        argv = [*transports._cli_prefix(None, channel), "login", "bigmodel"]
    else:
        from ..llm.provider import codex_executable
        argv = [codex_executable(), "-c", "model_provider=openai", "app-server"]
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf8",
                            errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    with proc:
        timer = threading.Timer(240, proc.kill)
        timer.start()
        try:
            if channel == "codex":
                return _codex(proc, session)
            proc.communicate()
            if proc.returncode:
                raise ValueError()
            return zcode_models(env)
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def _run(session):
    try:
        models = discover(session)
    except Exception:
        # Never expose CLI errors, callback parameters, credentials or raw model metadata.
        models = []
    with _lock:
        session.update(state="ready" if models else "failed", models=models, url=None)


def connect(channel, action, token):
    with _lock:
        now = time.monotonic()
        for key in list(_sessions):
            if _sessions[key]["expires"] < now:
                del _sessions[key]
        if not isinstance(channel, str) or channel not in CHANNELS:
            raise DomainError("MODEL_PROFILE_INVALID", 422)
        if action in ("start", "relogin"):
            session = _sessions.get(channel)
            if not session or session["state"] in ("ready", "failed"):
                session = dict(channel=channel, state="waiting", token=secrets.token_urlsafe(24),
                               expires=now + 600, relogin=action == "relogin")
                _sessions[channel] = session
                threading.Thread(target=_run, args=(session,), daemon=True).start()
        session = _sessions.get(channel)
        if not session or (action == "poll" and token != session["token"]):
            raise DomainError("ACCOUNT_SESSION_EXPIRED", 409)
        return {k: session[k] for k in ("state", "token", "models", "url") if k in session}


def apply_account(config, value):
    from .model_roles import WORKFLOW_ROLE_GROUPS
    from ..model_settings import ModelProfile
    channel = value.get("channel")
    session = connect(channel, "poll", value.get("token"))
    model = next((m for m in session.get("models", []) if m["id"] == value.get("model")), None)
    effort = value.get("effort")
    if not model or (effort is not None and effort not in model["efforts"]):
        raise DomainError("MODEL_PROFILE_INVALID", 422)
    if os.getenv("AIEDU_SCOPED_ROLE_PROFILE"):
        raise DomainError("ACCOUNT_OVERRIDE_CONFLICT", 409)
    base, label, family = CHANNELS[channel]
    profile_id = "subscription-" + secrets.token_hex(10)
    profile = ModelProfile(id=profile_id, name=label + " · " + model["id"][:60], model=model["id"],
                           base_url=base, api_key="", model_family=family, reasoning_effort=effort,
                           max_context_tokens=model["context"],
                           transport="http" if channel == "workbuddy" else "local_cli",
                           cli_provider_id="account:bigmodel-start-plan" if channel == "zcode" else None)
    saved = profile.model_dump()
    for previous in config["profiles"]:
        if (previous["id"].startswith("subscription-") and {**previous, "id": profile_id} == saved
                and not config.get("v2_profile_management", {}).get(previous["id"], {}).get("trashed")):
            profile_id = previous["id"]
            break
    else:
        config["profiles"].append(saved)
    config.setdefault("before_subscription", {k: config.get(k) for k in
                      ("active_id", "workflow_roles", "model_roles", "workflow_role_fallbacks")})
    config["subscription_id"] = config["active_id"] = profile_id
    config["workflow_role_fallbacks"] = {}
    config["workflow_roles"] = dict.fromkeys(WORKFLOW_ROLE_GROUPS, profile_id)
    members = {m for group in WORKFLOW_ROLE_GROUPS.values() for m in group}
    config["model_roles"] = dict.fromkeys(members | {"knowledge", "benchmark_panel", "benchmark_refiner"}, profile_id)


def restore(config):
    if not config.get("subscription_id"):
        raise DomainError("MODEL_CONFIG_ACTION_INVALID", 422)
    for key, value in config.pop("before_subscription").items():
        config[key] = value if key == "active_id" else value or {}
    config.pop("subscription_id")
