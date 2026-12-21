"""LLM Provider：OpenAI 兼容接口封装。仅服务端调用。"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from ..config import Settings


class LLMError(Exception):
    """模型调用失败（网络 / 认证 / 解析）。

    ``outcome_unknown`` is reserved for transport failures where the provider
    may already have accepted and billed the request. Contract/format failures
    and explicit HTTP rejections are known failures.
    """

    def __init__(self, message: str, *, outcome_unknown: bool = False, retryable: bool = False,
                 usage: dict[str, Any] | None = None, latency_ms: int = 0,
                 finish_reason: str = "", http_status: int | None = None):
        super().__init__(message)
        self.outcome_unknown = outcome_unknown
        # Automatic retries are allowed only when the provider response makes
        # clear that no ambiguous transport outcome occurred.
        self.retryable = bool(retryable) and not outcome_unknown
        # A provider may bill a response even when its content is unusable.
        # Keep the observed usage/response facts on the error for accounting.
        self.usage = dict(usage) if isinstance(usage, dict) else None
        self.latency_ms = int(latency_ms or 0)
        self.finish_reason = finish_reason
        self.http_status = http_status


ProviderMode = Literal["strict_json_schema", "json_object", "text"]
_TRUE = {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class ProviderCapabilities:
    supports_json_schema: bool
    supports_strict_schema: bool
    supports_json_object: bool
    supports_id_keyed_map: bool
    source: str


class ProviderCapabilityError(LLMError):
    def __init__(self, code: str, message: str, **details: Any):
        super().__init__(message)
        self.code = code
        self.details = details


def _bool_attr(profile: Any, name: str) -> bool | None:
    value = getattr(profile, name, None)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in _TRUE
    return None


def provider_capabilities(profile: Any) -> ProviderCapabilities:
    """Read explicit profile capability declarations without inferring a model.

    ``llm_json_mode`` remains the legacy json_object declaration. Strict schema
    support is never inferred from a model name or endpoint. An operator may
    assert it explicitly with AIEDU_STRUCTURED_STRICT_SCHEMA_CAPABLE=1 while the
    private profile schema does not yet persist the capability fields.
    """
    json_object = _bool_attr(profile, "llm_supports_json_object")
    if json_object is None:
        json_object = bool(getattr(profile, "llm_json_mode", False))
    strict = _bool_attr(profile, "llm_supports_strict_schema")
    schema = _bool_attr(profile, "llm_supports_json_schema")
    env_strict = os.getenv("AIEDU_STRUCTURED_STRICT_SCHEMA_CAPABLE", "0").strip().lower() in _TRUE
    strict = env_strict if strict is None else strict
    schema = env_strict if schema is None else schema
    id_map = _bool_attr(profile, "llm_supports_id_keyed_map")
    return ProviderCapabilities(
        supports_json_schema=bool(schema),
        supports_strict_schema=bool(strict),
        supports_json_object=bool(json_object),
        supports_id_keyed_map=bool(id_map),
        source="profile_or_explicit_environment",
    )


def require_provider_mode(mode: ProviderMode, profile: Any) -> ProviderCapabilities:
    capabilities = provider_capabilities(profile)
    if mode == "strict_json_schema" and not (capabilities.supports_json_schema and capabilities.supports_strict_schema):
        raise ProviderCapabilityError(
            "CONTRACT_PROVIDER_CAPABILITY_UNSUPPORTED",
            "selected profile does not declare strict JSON Schema support",
            requested_mode=mode,
            capabilities=capabilities.__dict__,
        )
    if mode == "json_object" and not capabilities.supports_json_object:
        raise ProviderCapabilityError(
            "CONTRACT_PROVIDER_CAPABILITY_UNSUPPORTED",
            "selected profile does not declare JSON object support",
            requested_mode=mode,
            capabilities=capabilities.__dict__,
        )
    return capabilities


def response_format_for_mode(
    mode: ProviderMode,
    *,
    contract_id: str,
    schema: dict,
    profile: Any,
) -> dict | None:
    require_provider_mode(mode, profile)
    if mode == "text":
        return None
    if mode == "json_object":
        return {"type": "json_object"}
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", contract_id).strip("_")[:64] or "aiedu_contract"
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": schema,
        },
    }


def _escape_control_chars_in_strings(text: str) -> str:
    """把 JSON 字符串内部的裸控制字符（换行/制表符）转义。

    模型经常把 Markdown 代码块、Mermaid 图等多行内容以字面换行写进 JSON 字符串，
    这是非法 JSON；转义后即可解析，内容语义不变。
    """
    out: list[str] = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                out.append(ch)
                escaped = True
            elif ch == '"':
                out.append(ch)
                in_string = False
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            elif ch == "\b":
                out.append("\\b")
            elif ch == "\f":
                out.append("\\f")
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_string = True
            out.append(ch)
    return "".join(out)


_VALID_ESCAPES = set('"\\/bfnrt')
_HEX_DIGITS = set("0123456789abcdefABCDEF")


def _is_valid_unicode_escape(text: str, idx: int) -> bool:
    """text[idx] 为反斜杠且其后是合法 \\uXXXX 时成立。"""
    frag = text[idx + 2 : idx + 6]
    return text[idx + 1 : idx + 2] == "u" and len(frag) == 4 and all(c in _HEX_DIGITS for c in frag)


def _escape_invalid_backslashes(text: str) -> str:
    """把字符串内部的非法转义反斜杠转义掉（模型写 LaTeX 的高频毛病）。

    数学内容里 \\frac、\\cup、\\underline 极常见：模型把它们原样写进 JSON 字符串，
    其中 \\u 后跟非十六进制（\\underline / \\cup）同样是非法转义。整份输出可能
    完全写完（finish_reason=stop）却仍解析失败——截断重试对它无效，必须就地修复。
    修复语义不变：转义反斜杠后，字符串内容恰为模型想写的字面文本。
    """
    out: list[str] = []
    idx = 0
    total = len(text)
    in_string = False
    while idx < total:
        ch = text[idx]
        if not in_string:
            out.append(ch)
            if ch == '"':
                in_string = True
            idx += 1
            continue
        if ch == '"':
            out.append(ch)
            in_string = False
            idx += 1
            continue
        if ch != "\\":
            out.append(ch)
            idx += 1
            continue
        nxt = text[idx + 1 : idx + 2]
        if nxt in _VALID_ESCAPES:
            out.append(ch)
            out.append(nxt)
            idx += 2
            continue
        if _is_valid_unicode_escape(text, idx):
            out.append(text[idx : idx + 6])
            idx += 6
            continue
        out.append("\\\\")
        if nxt:
            out.append(nxt)
            idx += 2
        else:
            idx += 1
    return "".join(out)


def _strip_trailing_commas(text: str) -> str:
    """去掉对象/数组末尾的多余逗号（模型常见的小毛病）。"""
    previous = None
    current = text
    while previous != current:
        previous = current
        current = re.sub(r",(\s*[}\]])", r"\1", current)
    return current


def _tolerant_loads(text: str) -> Any:
    """容错解析：把「字符串内部的未转义引号 / 裸换行」按内容处理后再解析。

    判定规则：字符串中的 `"` 只有在其后紧跟 `, : } ]`（允许空白）或文本结束时
    才视为字符串结束，否则视为内容引号并转义。该规则对 Markdown 代码块、
    Mermaid 节点标签里的引号很有效。
    """
    out: list[str] = []
    idx = 0
    total = len(text)
    in_string = False
    while idx < total:
        ch = text[idx]
        if in_string:
            if ch == "\\":
                nxt = text[idx + 1 : idx + 2]
                if nxt in _VALID_ESCAPES:
                    out.append(ch)
                    out.append(nxt)
                    idx += 2
                    continue
                if _is_valid_unicode_escape(text, idx):
                    out.append(text[idx : idx + 6])
                    idx += 6
                    continue
                # 非法转义（LaTeX 反斜杠等）：转义反斜杠本身，保留其后字符
                out.append("\\\\")
                if nxt:
                    out.append(nxt)
                    idx += 2
                else:
                    idx += 1
                continue
            if ch == '"':
                nxt = idx + 1
                while nxt < total and text[nxt] in " \t\r\n":
                    nxt += 1
                if nxt >= total or text[nxt] in ",:}]":
                    out.append('"')
                    in_string = False
                else:
                    out.append('\\"')
                idx += 1
                continue
            if ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
            idx += 1
        else:
            out.append(ch)
            if ch == '"':
                in_string = True
            idx += 1
    return json.loads("".join(out))


def _repair_closing_delimiters(text: str) -> str | None:
    if not isinstance(text, str):
        return None
    raw = text.rstrip()
    if not raw:
        return None
    expected = {'{': '}', '[': ']'}
    out = []
    stack = []
    in_string = escaped = False
    changed = False
    last_significant = None
    for char in raw:
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == chr(92):
                escaped = True
            elif char == chr(34):
                in_string = False
            continue
        if char == chr(34):
            in_string = True
            out.append(char)
            last_significant = char
            continue
        if char in expected:
            stack.append(char)
            out.append(char)
            last_significant = char
            continue
        if char in '}]':
            if stack and expected[stack[-1]] == char:
                out.append(char)
                stack.pop()
                last_significant = char
                continue
            while stack and expected[stack[-1]] != char and len(stack) >= 2 and expected[stack[-2]] == char:
                out.append(expected[stack[-1]])
                stack.pop()
                changed = True
            if stack and expected[stack[-1]] == char:
                out.append(char)
                stack.pop()
                last_significant = char
            else:
                changed = True
            continue
        out.append(char)
        if not char.isspace():
            last_significant = char
    if in_string:
        return None
    if stack:
        if last_significant not in '}]':
            return None
        out.extend(expected[item] for item in reversed(stack))
        changed = True
    if not changed:
        return None
    candidate = ''.join(out)
    try:
        json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return candidate


def extract_json(text: str, finish_reason: str = "") -> dict:
    """从模型输出中提取 JSON（容忍围栏、前后缀、裸换行与未转义引号）。

    注意：不能先用 ``` 正则剥围栏——教程正文本身可能包含 ```mermaid / ```python
    代码块，剥围栏会把合法 JSON 剪碎。因此先按原文解析（含首尾大括号截取），
    只有原文确实无法解析时，才尝试把整体包裹在 ```json 围栏里的情况。

    解析策略（逐级放宽）：
    1. 原文直接解析；
    2. 截取首个 { 到末个 } 再解析；
    3. 转义字符串内部的裸换行/制表符（Markdown / Mermaid 场景最常见）；
    4. 转义字符串内部的非法转义反斜杠（LaTeX \\frac / \\underline 等）；
    5. 同时清理对象/数组末尾的多余逗号；
    6. 最后用容错扫描器处理未转义引号（其内部同样修复非法转义）；
    7. 修复已结束结构中的缺失/多余/错序闭合符（包括中间的 `]`/`}`）；字符串未闭合或正文其他语法错误仍失败。
    8. 仍失败时，尝试剥离整体 ```json 围栏后重试以上步骤。

    不做「截断 salvaging」：被截断的输出补全括号只会静默丢字段/丢章节，
    正确做法是把失败原因（含结尾与长度）暴露给上层触发重试或确定性兜底。
    """
    raw = text.strip()
    candidates = [raw]
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        candidates.append(raw[start : end + 1])
    # 整体被 ``` 围栏包裹（且围栏内只有一个对象）时的候选
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", raw, re.S)
    if fence:
        inner = fence.group(1).strip()
        candidates.append(inner)
        inner_start, inner_end = inner.find("{"), inner.rfind("}")
        if inner_start >= 0 and inner_end > inner_start:
            candidates.append(inner[inner_start : inner_end + 1])

    for candidate in candidates:
        attempts = [
            candidate,
            _escape_control_chars_in_strings(candidate),
            _escape_invalid_backslashes(candidate),
            _strip_trailing_commas(candidate),
            _strip_trailing_commas(_escape_control_chars_in_strings(candidate)),
            _strip_trailing_commas(_escape_invalid_backslashes(candidate)),
            _escape_control_chars_in_strings(_escape_invalid_backslashes(candidate)),
            _strip_trailing_commas(
                _escape_control_chars_in_strings(_escape_invalid_backslashes(candidate))
            ),
            _repair_closing_delimiters(candidate),
        ]
        for attempt in attempts:
            if attempt is None:
                continue
            try:
                return json.loads(attempt)
            except json.JSONDecodeError:
                continue
        try:
            return _tolerant_loads(_strip_trailing_commas(candidate))
        except json.JSONDecodeError:
            continue
    # 只给开头 200 字时，「输出在字符串中间戛然而止」这一最关键线索恰好被切掉
    # （真实故障：模型输出被截断，结尾停在半句话上）。结尾 + 长度 + finish_reason
    # 才能区分「截断」「围栏混入」「完全胡话」三类根因，供上层决定重试或兜底。
    tail = raw[-160:].replace("\n", "\\n")
    reason = f"（finish_reason={finish_reason}）" if finish_reason else ""
    raise LLMError(
        f"模型输出无法解析为 JSON{reason}：长度 {len(raw)} 字符；"
        f"开头：{raw[:120]}；结尾：{tail}",
        retryable=True,
    )


def parse_usage(data: dict[str, Any]) -> dict[str, Any] | None:
    """解析 OpenAI 兼容响应中的 usage；不同提供方字段名略有差异。

    返回 None 表示响应未提供 usage（由上层按字符估算并标记 estimated）。
    """
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
    completion = usage.get("completion_tokens", usage.get("output_tokens"))
    total = usage.get("total_tokens")
    if prompt is None and completion is None and total is None:
        return None

    def _int(value: Any) -> int | None:
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    prompt_i, completion_i, total_i = _int(prompt), _int(completion), _int(total)
    if total_i is None:
        total_i = (prompt_i or 0) + (completion_i or 0)
    return {
        "prompt_tokens": prompt_i or 0,
        "completion_tokens": completion_i or 0,
        "total_tokens": total_i or 0,
        "usage_source": "provider",
    }


def _error_detail(resp: httpx.Response) -> str:
    """从失败的响应里提取可读原因，便于前端直接展示与排查。"""
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200]
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)[:200]
        if err:
            return str(err)[:200]
        return str(body.get("message") or body)[:200]
    return str(body)[:200]


def codex_executable():
    """A Windows backend may have only the npm .cmd shim on PATH."""
    import shutil
    from pathlib import Path
    if os.name == "nt" and os.getenv("APPDATA"):
        package = Path(os.environ["APPDATA"]) / "npm/node_modules/@openai/codex/node_modules/@openai"
        binary = next(package.glob("codex-win32-*/vendor/*/bin/codex.exe"), None)
        if binary:
            return str(binary)
    return shutil.which("codex.exe" if os.name == "nt" else "codex") or "codex"


class OpenAICompatibleProvider:
    def __init__(self, settings: Settings):
        self.base_url = settings.llm_base_url.rstrip("/")
        self.api_key = settings.llm_api_key
        self.model = settings.llm_model
        self.timeout = settings.llm_timeout
        self.temperature = getattr(settings, "llm_temperature", 0.3)
        self.json_mode = getattr(settings, "llm_json_mode", True)
        # 0 / 未配置 = 不发送 max_tokens，沿用提供方默认上限
        self.max_tokens = int(getattr(settings, "llm_max_tokens", 0) or 0)
        self.thinking = getattr(settings, "llm_thinking", None)
        self.reasoning_effort = getattr(settings, "llm_reasoning_effort", None)
        # local_cli 传输（S12）：cli://<backend> 形态的 base_url 走本地账号 CLI。
        # 默认 http 时所有新属性为 None/缺省，行为与历史版本逐字节一致。
        self.transport = getattr(settings, "llm_transport", "http") or "http"
        self.cli_command = getattr(settings, "llm_cli_command", None)
        if self.transport == "local_cli" and self.base_url == "cli://codex" and not self.cli_command:
            self.cli_command = f'"{codex_executable()}" -c forced_login_method=chatgpt -c model_provider=openai'
        self.cli_provider_id = getattr(settings, "llm_cli_provider_id", None)
        self.cli_workspace_dir = getattr(settings, "llm_cli_workspace_dir", None)

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _detail(self, resp: httpx.Response) -> str:
        detail = _error_detail(resp)
        if not self.api_key:
            return detail
        if len(self.api_key) < 6:
            return re.sub(r"(?<!\w)" + re.escape(self.api_key) + r"(?!\w)", "[REDACTED]", detail)
        return detail.replace(self.api_key, "[REDACTED]")

    def list_models(self) -> list[str]:
        try:
            resp = httpx.get(f"{self.base_url}/models", headers=self._headers(), timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise LLMError(f"获取模型列表失败：{exc.__class__.__name__}") from exc
        if resp.status_code >= 300:
            raise LLMError(f"获取模型列表失败（HTTP {resp.status_code}）；可直接手填模型 ID")
        try:
            data = resp.json()["data"]
            if not isinstance(data, list):
                raise ValueError()
            return sorted({item["id"] for item in data if isinstance(item, dict) and isinstance(item.get("id"), str)})
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError("模型列表格式不兼容，请手填模型 ID") from exc

    def _post(
        self, messages: list[dict], json_mode: bool, response_format: dict | None = None
    ) -> tuple[str, int, dict[str, Any] | None, str]:
        if self.transport == "local_cli":
            # S12 零 key 订阅通道：本地账号 CLI 后端（zcode app-server / codex exec）。
            # 失败映射与 http 分支同语义（429/401/5xx/unknown），由 transports 统一实现。
            if self.base_url == "cli://workbuddy":
                from .workbuddy import run
                return run(self, messages)
            from .transports import local_cli_post

            return local_cli_post(self, messages, response_format)
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
        }
        if self.thinking is not None:
            payload["thinking"] = {"type": self.thinking}
        if self.reasoning_effort is not None:
            payload["reasoning_effort"] = self.reasoning_effort
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        if response_format is not None:
            payload["response_format"] = response_format
        elif json_mode and self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        started = time.monotonic()
        try:
            resp = httpx.post(
                url,
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
            )
        except httpx.TimeoutException as exc:
            raise LLMError(f"模型请求超时（>{self.timeout}s）", outcome_unknown=True) from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"模型请求失败：{exc.__class__.__name__}", outcome_unknown=True) from exc
        latency_ms = int((time.monotonic() - started) * 1000)
        if resp.status_code == 401:
            raise LLMError(f"模型认证失败（检查 API Key）：{self._detail(resp)}")
        if resp.status_code == 429:
            raise LLMError(f"模型限流（稍后重试）：{self._detail(resp)}", retryable=True)
        if resp.status_code >= 300:
            raise LLMError(
                f"模型请求被拒绝（HTTP {resp.status_code}）：{self._detail(resp)}",
                retryable=resp.status_code >= 500,
            )
        try:
            data = resp.json()
            choice = data["choices"][0]
            content = choice["message"].get("content") or ""
        except (KeyError, IndexError, ValueError, AttributeError, TypeError) as exc:
            raise LLMError(
                "模型响应格式异常：需要兼容 Chat Completions 的接口",
                retryable=True, latency_ms=latency_ms, http_status=resp.status_code,
            ) from exc
        if not isinstance(content, str):
            raise LLMError(
                "模型响应 content 必须为文本",
                retryable=True, latency_ms=latency_ms, http_status=resp.status_code,
            )
        finish_reason = str(choice.get("finish_reason") or "")
        observed_usage = parse_usage(data) if isinstance(data, dict) else None
        if not content.strip():
            raise LLMError(
                f"模型返回空内容（finish_reason={finish_reason or 'unknown'}）",
                retryable=True, usage=observed_usage, latency_ms=latency_ms,
                finish_reason=finish_reason, http_status=resp.status_code,
            )
        if finish_reason == "length":
            raise LLMError(
                "模型输出被截断（finish_reason=length）：单次输出超出上限，可重试或拆小章节",
                retryable=True, usage=observed_usage, latency_ms=latency_ms,
                finish_reason=finish_reason, http_status=resp.status_code,
            )
        return content, latency_ms, observed_usage, finish_reason

    def complete_json(self, system: str, user: str, *, response_format: dict | None = None) -> tuple[dict, int, dict[str, Any] | None]:
        content, latency, usage, _finish_reason = self._post(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            json_mode=True, response_format=response_format,
        )
        if len(self.api_key) >= 6:
            content = content.replace(self.api_key, "[REDACTED]")
        try:
            parsed = extract_json(content, _finish_reason)
        except LLMError as exc:
            exc.usage = dict(usage) if isinstance(usage, dict) else None
            exc.latency_ms = latency
            exc.finish_reason = _finish_reason
            exc.http_status = 200
            raise
        return parsed, latency, usage

    def complete_text(self, system: str, user: str) -> tuple[str, int, dict[str, Any] | None]:
        content, latency, usage, _finish_reason = self._post(
            [{"role": "system", "content": system}, {"role": "user", "content": user}], json_mode=False
        )
        return content.strip(), latency, usage
