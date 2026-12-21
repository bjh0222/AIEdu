"""Local model profiles. Secrets stay on the server; each call uses a snapshot."""
from __future__ import annotations

import copy
import json
import os
import re
import threading
from pathlib import Path
from urllib.parse import urlsplit
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .config import BACKEND_ROOT, GENERATION_TIMEOUT_SECONDS, settings

_lock = threading.RLock()
DEFAULT_DELIVERY_POLICY = {"auto_waiver_enabled": True}


class ModelProfile(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(max_length=2048)
    model: str = Field(default="", max_length=200)
    api_key: str | None = Field(default=None, max_length=8192)
    timeout: int = Field(default=GENERATION_TIMEOUT_SECONDS, ge=5, le=GENERATION_TIMEOUT_SECONDS)
    read_timeout: int | None = Field(default=GENERATION_TIMEOUT_SECONDS, ge=5, le=GENERATION_TIMEOUT_SECONDS)
    temperature: float | None = Field(default=0.3, ge=0, le=2)
    json_mode: bool = True
    thinking: Literal["enabled", "disabled"] | None = None
    reasoning_effort: Literal["enabled", "disabled", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"] | None = None
    model_family: str = "unknown"
    output_limit_tokens: int | None = Field(default=None, ge=1)
    max_context_tokens: int | None = Field(default=None, ge=1)
    max_input_tokens: int | None = Field(default=None, ge=1)
    provider_concurrency: int | None = Field(default=None, ge=1)
    # S12 零 key 订阅通道：local_cli 传输（cli://zcode、cli://codex 等）。
    # transport 之外的三个字段仅 local_cli 使用；http 传输忽略它们。
    transport: Literal["http", "local_cli"] = "http"
    cli_command: str | None = Field(default=None, max_length=2048)
    cli_provider_id: str | None = Field(default=None, max_length=200)

    @field_validator("base_url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        for suffix in ("/chat/completions", "/models"):
            if value.endswith(suffix):
                value = value[:-len(suffix)]
        parsed = urlsplit(value)
        if parsed.scheme == "cli":
            # 本地账号 CLI 通道：cli://<backend slug>，无端口/路径语义。
            if not re.fullmatch(r"cli://[a-z0-9][a-z0-9_-]{0,40}", value):
                raise ValueError("cli:// 通道格式为 cli://<backend>（小写字母/数字/连字符，如 cli://zcode）")
            return value
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("请填写 http/https API 根地址或 cli://<backend> 本地命令通道，不含账号、查询参数或片段")
        return value

    @field_validator("name", "model", mode="before")
    @classmethod
    def trim(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value


def config_path() -> Path:
    """模型配置文件路径。

    相对路径锚定到后端目录，而不是进程工作目录：config.py 已经把数据库、材料、备份
    目录都锚定了，唯独这里漏了。从仓库根启动后端时，已保存的模型配置会「凭空消失」
    （read_config 读不到文件 → 回落到 .env 里那一组 → 用户在网页上配的其它 profile
    连同用户画像一起看不到），而 write_config 又会把新文件写到仓库根，配置就此分裂成两份。
    """
    raw = os.getenv("MODEL_SETTINGS_FILE", str(settings.private_root / "model-settings.json"))
    path = Path(raw)
    return (path if path.is_absolute() else BACKEND_ROOT / path).resolve()


def read_config() -> dict:
    with _lock:
        path = config_path()
        if path.exists():
            config = json.loads(path.read_text(encoding="utf-8"))
            config.setdefault("user_profile", "")
            eval_cfg = config.setdefault("independent_eval", {})
            eval_cfg.setdefault("enabled", settings.independent_eval_enabled)
            eval_cfg.setdefault("api_key", "")
            config.setdefault("delivery_policy", dict(DEFAULT_DELIVERY_POLICY))
            return config
        profiles = []
        if settings.llm_configured:
            profiles.append(dict(id="environment", name="环境变量配置", base_url=settings.llm_base_url,
                                 model=settings.llm_model, api_key=settings.llm_api_key,
                                 timeout=settings.llm_timeout, temperature=0.3, json_mode=True))
        return {
            "active_id": "environment" if profiles else None,
            "profiles": profiles,
            "user_profile": "",
            "independent_eval": {
                "enabled": settings.independent_eval_enabled,
                "api_key": "",
            },
            "delivery_policy": dict(DEFAULT_DELIVERY_POLICY),
        }


def write_config(config: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with _lock:
        try:
            with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
                json.dump(config, file, ensure_ascii=False, indent=2)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def public_config() -> dict:
    config = read_config()
    eval_cfg = config.get("independent_eval") or {}
    key = str(eval_cfg.get("api_key") or "")
    masked_key = ""
    if key:
        masked_key = f"...{key[-4:]}" if len(key) > 8 else "..."
    capacity = concurrency_capacity(config)
    return {
        "active_id": config["active_id"],
        "subscription_id": config.get("subscription_id"),
        "user_profile": config.get("user_profile", ""),
        "profiles": [
            {**{k: v for k, v in p.items() if k != "api_key"}, "has_key": bool(p.get("api_key"))}
            for p in config["profiles"]
            if not config.get("v2_profile_management", {}).get(p["id"], {}).get("trashed")
        ],
        "independent_eval": {
            "enabled": bool(eval_cfg.get("enabled", settings.independent_eval_enabled)),
            "has_key": bool(key),
            "masked_key": masked_key,
            "active_model": next(
                (
                    f"{p.get('name', '')} · {p.get('model', '')}"
                    for p in config.get("profiles", [])
                    if p.get("id") == config.get("active_id")
                ),
                "",
            ),
        },
        "delivery_policy": delivery_policy(config),
        "max_concurrency": capacity["provider_concurrency"],
        "max_active_roots": capacity["max_active_roots"],
        "capacity": capacity,
    }


def delivery_policy(config: dict | None = None) -> dict:
    value = config if config is not None else read_config()
    configured = value.get("delivery_policy") or {}
    enabled = bool(configured.get("auto_waiver_enabled", True))
    env_value = str(os.getenv("AIEDU_DELIVERY_WAIVER", "")).strip().lower()
    env_disabled = env_value in {"0", "false", "no", "off"}
    return {
        "auto_waiver_enabled": False if env_disabled else enabled,
        "source": "environment_disabled" if env_disabled else "config_default",
    }


def concurrency_capacity(config: dict | None = None) -> dict:
    """Return the resolved dynamic provider/root capacity contract.

    The resolver is imported lazily so model settings remain usable during
    application startup without creating an import cycle through v2 contracts.
    """
    from .v2.capacity import concurrency_capacity as resolve

    return resolve(config if config is not None else read_config())


def configured_concurrency(config: dict | None = None) -> int:
    """Effective provider-call capacity; never a guessed business ceiling."""
    return concurrency_capacity(config)["provider_concurrency"]


def save_independent_eval(enabled: bool, api_key: str | None = None) -> dict:
    """保存评估开关与专用密钥；api_key=None 表示保留已有密钥，空串表示清除。"""
    with _lock:
        config = read_config()
        eval_cfg = config.setdefault("independent_eval", {})
        eval_cfg["enabled"] = bool(enabled)
        if api_key is not None:
            eval_cfg["api_key"] = api_key.strip()[:8192]
        write_config(config)
    return public_config()


def save_user_profile(content: str) -> dict:
    with _lock:
        config = read_config()
        config["user_profile"] = content.strip()[:4000]
        write_config(config)
    return public_config()


def resolve_profile(profile: ModelProfile) -> dict:
    result = profile.model_dump()
    previous = next((p for p in read_config()["profiles"] if p["id"] == profile.id), None)
    if "read_timeout" not in profile.model_fields_set and previous:
        result["read_timeout"] = previous.get("read_timeout")
    for field_name in ("output_limit_tokens", "max_context_tokens", "max_input_tokens",
                       "provider_concurrency", "transport", "cli_command", "cli_provider_id"):
        if field_name not in profile.model_fields_set and previous:
            result[field_name] = previous.get(field_name)
    if profile.api_key is None:
        # Never forward a retained credential to a newly typed endpoint.
        result["api_key"] = previous.get("api_key", "") if previous and previous["base_url"] == profile.base_url else ""
    else:
        result["api_key"] = profile.api_key.strip()
    return result


def save_profile(profile: ModelProfile) -> dict:
    with _lock:
        config = read_config()
        resolved = resolve_profile(profile)
        config["profiles"] = [p for p in config["profiles"] if p["id"] != profile.id] + [resolved]
        write_config(config)
    return public_config()


def save_chat_role(profile_id: str | None) -> dict:
    """Persist only the reader-chat role. Empty value restores the generation fallback."""
    with _lock:
        config = read_config()
        if profile_id is None:
            config.setdefault("model_roles", {}).pop("chat", None)
        else:
            profile = next((p for p in config["profiles"] if p["id"] == profile_id), None)
            if not profile or config.get("v2_profile_management", {}).get(profile_id, {}).get("trashed"):
                raise ValueError("请先保存有效的模型配置")
            config.setdefault("model_roles", {})["chat"] = profile_id
        write_config(config)
    return public_config()

def select_profile(profile_id: str | None) -> dict:
    with _lock:
        config = read_config()
        if profile_id is not None:
            profile = next((p for p in config["profiles"] if p["id"] == profile_id), None)
            if not profile or not profile["model"]:
                raise ValueError("请先保存配置并填写模型 ID")
        config["active_id"] = profile_id
        write_config(config)
    return public_config()


def delete_profile(profile_id: str) -> dict:
    with _lock:
        config = read_config()
        if config["active_id"] == profile_id:
            raise ValueError("请先切换到其他模型或演示模式，再删除当前模型")
        config["profiles"] = [p for p in config["profiles"] if p["id"] != profile_id]
        write_config(config)
    return public_config()


def profile_settings(profile: dict):
    snapshot = copy.copy(settings)
    snapshot.llm_base_url = profile["base_url"]
    snapshot.llm_api_key = profile.get("api_key", "")
    snapshot.llm_model = profile["model"]
    snapshot.llm_timeout = profile["timeout"]
    snapshot.llm_read_timeout = profile.get("read_timeout")
    snapshot.llm_temperature = profile.get("temperature", 0.3)
    snapshot.llm_json_mode = profile.get("json_mode", True)
    snapshot.llm_thinking = profile.get("thinking")
    snapshot.llm_reasoning_effort = profile.get("reasoning_effort")
    snapshot.llm_model_family = profile.get("model_family", "unknown")
    snapshot.llm_output_limit_tokens = profile.get("output_limit_tokens")
    # These are operator-declared display/audit fields. Runtime capacity still
    # comes exclusively from model_capacities.json via get_capacity().
    snapshot.llm_max_context_tokens = profile.get("max_context_tokens")
    snapshot.llm_max_input_tokens = profile.get("max_input_tokens")
    snapshot.allow_no_key = True  # Local endpoints may not require authentication.
    # S12 零 key 订阅通道：local_cli 传输快照（http 传输时全部缺省、行为不变）。
    snapshot.llm_transport = profile.get("transport", "http")
    snapshot.llm_cli_command = profile.get("cli_command")
    snapshot.llm_cli_provider_id = profile.get("cli_provider_id")
    snapshot.llm_cli_workspace_dir = os.getenv("AIEDU_CLI_WORKSPACE_DIR", "").strip() or None
    return snapshot


def runtime_settings():
    config = read_config()
    active = next((p for p in config["profiles"] if p["id"] == config["active_id"]), None)
    if active:
        return profile_settings(active)
    snapshot = copy.copy(settings)
    snapshot.llm_base_url = snapshot.llm_api_key = snapshot.llm_model = ""
    return snapshot


def mark_profile_suggestion_seen(completed_count: int) -> None:
    """记录已提醒到的完成数，避免同一轮学习重复弹出建议。"""
    with _lock:
        config = read_config()
        config["profile_suggestion_seen_count"] = max(0, int(completed_count))
        write_config(config)

