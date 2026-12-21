"""local_cli 传输层：把订阅账号型本地 CLI（zcode app-server / codex exec）接成
OpenAI 兼容 `_post` 同构返回。仅服务端使用。

设计约束（S12 方案 §4，与 provider.py 真实链路对齐）：

- 返回签名与 ``OpenAICompatibleProvider._post`` 完全一致：
  ``(content, latency_ms, usage|None, finish_reason)``；
- 失败映射对齐 v2 重试语义（app/v2/inference.py TRANSIENT_PROVIDER_RETRY_CODES）：
  * 明确限流/配额退出 → ``http_status=429``（进持久冷却，不自动重试）；
  * 认证/登录失效     → ``http_status=401``（仅显式 fallback 链会转移）；
  * 其他崩溃/空输出   → retryable（5xx 自动重试档）；
  * 进程超时被杀/连接断 → ``outcome_unknown=True``（后端可能已消耗配额，永不自动重试）；
- 大 prompt 一律走 stdin / 协议帧，不进命令行参数（Windows ~32K 参数上限）；
- usage 只有后端真实上报才返回，否则返回 None（上层按字符估算并标 estimated）；
- 不编造 token 计量、不伪造 finish_reason；上游模型身份始终 operator-declared。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from .provider import LLMError

# CLI 传输的进程等待略长于 profile 读超时的兜底；真正的 deadline 来自 provider.timeout。
_KILL_GRACE_SECONDS = 5


def cli_backend_slug(base_url: str) -> str:
    """从 ``cli://<slug>`` 形态的 base_url 提取后端 slug；非法形态抛配置错误。"""
    raw = (base_url or "").strip().rstrip("/")
    match = re.fullmatch(r"cli://([a-z0-9][a-z0-9_-]{0,40})", raw)
    if not match:
        raise LLMError(
            f"local_cli 传输的 base_url 必须是 cli://<backend> 形态（实际：{base_url[:120]}）"
        )
    return match.group(1)


def render_prompt(messages: list[dict]) -> str:
    """把 chat-completions messages 渲染成单一文本 prompt。

    AI Edu 的调用是自包含的单轮 prompt（system + user）；按角色标注拼接，
    保证模型看到的语义与原生 http 传输一致。
    """
    parts: list[str] = []
    for message in messages or []:
        role = str(message.get("role") or "user")
        content = message.get("content")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        parts.append(f"[{role}]\n{text}")
    return "\n\n".join(parts)


def _map_exit_failure(stderr_tail: str, returncode: int) -> LLMError:
    """把非零退出的 stderr 关键词映射为与 HTTP 语义等价的 LLMError。"""
    lowered = (stderr_tail or "").lower()
    tail = (stderr_tail or "").strip().replace("\n", " ")[:400]
    if any(k in lowered for k in ("rate limit", "usage limit", "quota", "配额", "限流")):
        return LLMError(f"CLI 后端限流/配额（exit={returncode}）：{tail}", http_status=429)
    if any(k in lowered for k in ("not logged in", "unauthorized", "login required",
                                  "auth", "401", "未登录", "登录")):
        return LLMError(f"CLI 后端认证/登录失效（exit={returncode}）：{tail}", http_status=401)
    return LLMError(f"CLI 后端执行失败（exit={returncode}）：{tail}", retryable=True)


class _CliProcess:
    """带写线程与 deadline 的子进程封装；超时 kill 并升级为 outcome_unknown。"""

    def __init__(self, argv: list[str], *, cwd: Path, payload: str, timeout: float,
                 extra_env: dict[str, str] | None = None, keep_stdin: bool = False):
        self.started = time.monotonic()
        self.timeout = max(1.0, float(timeout))
        env = dict(os.environ)
        if extra_env:
            env.update(extra_env)
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=str(cwd), env=env,
            )
        except FileNotFoundError as exc:
            raise LLMError(f"CLI 后端可执行文件不存在：{argv[0]}（{exc.__class__.__name__}）",
                           http_status=503) from exc
        if keep_stdin:
            # 协议型后端（app-server）：stdin 必须保持打开供后续帧写入。
            return
        # 写线程：大 prompt 写入时读端可能同时有输出，必须并行防死锁。
        import threading

        def _write():
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.write(payload.encode("utf-8"))
                self.proc.stdin.close()
            except Exception:  # noqa: BLE001  写失败由返回码/超时路径兜底
                pass

        self._writer = threading.Thread(target=_write, daemon=True)
        self._writer.start()

    def kill_quiet(self) -> None:
        try:
            self.proc.kill()
        except OSError:
            pass

    def communicate(self) -> tuple[str, str, int]:
        """返回 (stdout, stderr, returncode)；超时 kill → outcome_unknown。"""
        try:
            stdout, stderr = self.proc.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            try:
                self.proc.communicate(timeout=_KILL_GRACE_SECONDS)
            except subprocess.TimeoutExpired:  # noqa: BLE001  极端僵死：放弃回收
                pass
            raise LLMError(
                f"CLI 后端超时被杀（>{int(self.timeout)}s），结果未知（配额可能已消耗）",
                outcome_unknown=True,
            ) from None
        return (
            (stdout or b"").decode("utf-8", "replace"),
            (stderr or b"").decode("utf-8", "replace"),
            int(self.proc.returncode or 0),
        )

    @property
    def latency_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)


# --------------------------------------------------------------------------
# codex exec 后端（--json JSONL 事件 + -o 末条消息文件 + 可选 --output-schema）
# --------------------------------------------------------------------------

def _codex_extract_usage(events_stdout: str) -> dict[str, Any] | None:
    """从 codex --json 事件流里防御性提取 token usage；找不到不编造。"""
    for line in reversed(events_stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        info = event.get("info") if isinstance(event.get("info"), dict) else event
        usage = info.get("usage") if isinstance(info.get("usage"), dict) else None
        if usage and "input_tokens" in usage and "output_tokens" in usage:
            prompt, completion = int(usage["input_tokens"]), int(usage["output_tokens"])
            return dict(prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt+completion,
                        cached_input_tokens=int(usage.get("cached_input_tokens", 0)), usage_source="provider")
        if usage and ("total_token_count" in usage or "total_tokens" in usage):
            prompt = int(usage.get("input_token_count") or usage.get("prompt_tokens") or 0)
            completion = int(usage.get("output_token_count") or usage.get("completion_tokens") or 0)
            total = int(usage.get("total_token_count") or usage.get("total_tokens") or prompt + completion)
            return {"prompt_tokens": prompt, "completion_tokens": completion,
                    "total_tokens": total, "usage_source": "provider"}
    return None


def _codex_post(provider: Any, messages: list[dict], response_format: dict | None) -> tuple[str, int, dict | None, str]:
    import base64
    import tempfile
    sandbox = _workspace_dir(provider)
    if not getattr(provider, "training_request", False) and all(isinstance(m.get("content"), str) for m in messages):
        argv = [*_cli_prefix(provider, "codex"), "exec", "--json", "--skip-git-repo-check"]
        return _codex_request(provider, argv, sandbox, render_prompt(messages), response_format)
    with tempfile.TemporaryDirectory(prefix="request-", dir=sandbox) as folder:
        argv = [*_cli_prefix(provider, "codex"), "exec", "--json", "--skip-git-repo-check",
                "--ephemeral", "--sandbox", "read-only", "-c", "features.shell_tool=false",
                "-c", "mcp_servers={}", "-c", "project_doc_max_bytes=0"]
        text_messages = []
        for message in messages:
            if isinstance(message.get("content"), str):
                text_messages.append(message)
                continue
            for part in message["content"]:
                if part["type"] == "text":
                    text_messages.append({"role":message["role"],"content":part["text"]})
                    continue
                url = part.get("image_url", {}).get("url", "")
                prefix = "data:image/jpeg;base64,"
                if not url.startswith(prefix):
                    raise LLMError("Codex 图片必须是本地 JPEG。")
                image = Path(folder) / f"image-{len(argv)}.jpg"
                image.write_bytes(base64.b64decode(url[len(prefix):], validate=True))
                argv.extend(["--image", str(image)])
        return _codex_request(provider, argv, Path(folder), render_prompt(text_messages), response_format)


def _codex_request(provider, argv, sandbox, prompt, response_format):
    if getattr(provider, "model", ""):
        argv += ["-c", f'model="{provider.model}"']
    effort = getattr(provider, "reasoning_effort", None)
    if effort:
        argv += ["-c", f'model_reasoning_effort="{effort}"']
    schema_file: Path | None = None
    last_message_file = sandbox / f"codex-last-{os.getpid()}-{int(time.monotonic()*1000)}.txt"
    if isinstance(response_format, dict) and response_format.get("type") == "json_schema":
        schema = (response_format.get("json_schema") or {}).get("schema")
        if isinstance(schema, dict):
            schema_file = sandbox / f"codex-schema-{os.getpid()}-{int(time.monotonic()*1000)}.json"
            schema_file.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
            argv += ["--output-schema", str(schema_file)]
    argv += ["-o", str(last_message_file), "-"]
    process = _CliProcess(argv, cwd=sandbox, payload=prompt, timeout=float(provider.timeout or 600))
    try:
        stdout, stderr, code = process.communicate()
    except LLMError as exc:
        _cleanup(schema_file, last_message_file)
        exc.latency_ms = process.latency_ms
        raise
    if code != 0:
        _cleanup(schema_file, last_message_file)
        raise _map_exit_failure(stderr, code)
    content = ""
    if last_message_file.exists():
        content = last_message_file.read_text(encoding="utf-8").strip()
    if not content:
        # -o 文件缺失时才回退扫描事件流；仍无内容按真实失败处理。
        for line in reversed(stdout.splitlines()):
            try:
                event = json.loads(line.strip())
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(event, dict):
                item = event.get("item") if isinstance(event.get("item"), dict) else event
                text = item.get("text") or item.get("message")
                if isinstance(text, str) and text.strip():
                    content = text.strip()
                    break
    _cleanup(schema_file, last_message_file)
    if not content:
        raise LLMError("CLI 后端返回空内容", retryable=True,
                       latency_ms=process.latency_ms)
    usage = _codex_extract_usage(stdout)
    return content, process.latency_ms, usage, "stop"


# --------------------------------------------------------------------------
# zcode app-server 后端（workspace/generateText 原语，协议形状经 2026-12-20 探针验证）
# --------------------------------------------------------------------------

# zcode CLI 的 provider 配置注入（2026-12-20 桌面端实测结论）：
# - CLI 自带的装目录查找路径（resources/glm/provider/ 与 ~config/provider/）在桌面端
#   安装布局下不存在，login / app-server 启动即报"无法定位 CLI ZCode Built-in Provider
#   Config"；桌面端把真实配置放在 ~/.zcode/v2/runtime/provider/<platform>/<version>/
#   endpoint-*/zcode-builtin.json（builtin）与 ~/.zcode/v2/provider_config.json（personal）。
# - CLI 要求 builtin 与 personal 两个路径成对提供；只给其一时改走按 CLI 版本号解析
#   active release 的路径，独立 CLI 版本没有对应 release，报"Bundled 与 Active … 均不可用"。
# - 已显式设置的变量一律不覆盖；两路径不齐备时不注入任何变量，保持 CLI 原生报错语义。
# - 账号 provider（account:*）不在环境变量能力内：它依赖桌面端桥接会话的运行时账号
#   状态（entitled/current），独立 CLI 必须自身 zcode login 一次后才可用。
_ZCODE_BUILTIN_CONFIG_ENV = "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"
_ZCODE_PERSONAL_CONFIG_ENV = "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"


def _zcode_builtin_config_candidates(home: Path, local_app: str) -> list[Path]:
    """builtin 配置候选：装目录打包路径优先，其次桌面端 v2 运行时目录（新 mtime 优先）。"""
    candidates: list[Path] = []
    if local_app:
        candidates.append(
            Path(local_app) / "Programs" / "ZCode" / "resources" / "glm" / "provider" / "zcode-builtin.json")
    runtime_root = home / ".zcode" / "v2" / "runtime" / "provider"
    if runtime_root.is_dir():
        # 真实布局为 <platform>/<version>/endpoint-<hash>/zcode-builtin.json（三层）；
        # rglob 兜底层级变化，按 mtime 新者优先。
        matches = list(runtime_root.rglob("zcode-builtin.json"))
        try:
            matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:  # noqa: BLE001  探测期间文件被移动/删除：跳过排序细节
            pass
        candidates.extend(matches)
    return candidates


def _zcode_provider_config_env(*, environ: dict[str, str] | None = None,
                               home: Path | None = None) -> dict[str, str]:
    """spawn zcode CLI 时注入桌面端 provider 配置路径；不成对或已显式设置时不注入。"""
    env = os.environ if environ is None else environ
    home = home if home is not None else Path.home()
    if env.get(_ZCODE_BUILTIN_CONFIG_ENV, "").strip() and env.get(_ZCODE_PERSONAL_CONFIG_ENV, "").strip():
        return {}
    local_app = (env.get("LOCALAPPDATA", "") or "").strip()
    builtin = next(
        (c for c in _zcode_builtin_config_candidates(home, local_app) if c.is_file()), None)
    personal = home / ".zcode" / "v2" / "provider_config.json"
    if builtin is not None and personal.is_file():
        return {_ZCODE_BUILTIN_CONFIG_ENV: str(builtin),
                _ZCODE_PERSONAL_CONFIG_ENV: str(personal)}
    return {}


def _zcode_generate(provider: Any, messages: list[dict], response_format: dict | None) -> tuple[str, int, dict | None, str]:
    prompt = render_prompt(messages)
    provider_id = getattr(provider, "cli_provider_id", "") or ""
    model_id = getattr(provider, "model", "") or ""
    if not provider_id or not model_id:
        raise LLMError(
            "cli://zcode 需要在 profile 中同时配置 providerId（cli_provider_id，如 "
            "account:bigmodel-start-plan）与模型 ID（model，如 GLM-5.3-Flash）"
        )
    # 思考强度（2026-12-20 Zod 探针实测）：generateText 的 selection 不接受
    # thoughtLevel/reasoningEffort 键，唯一入口是 modelId 的 $<level> 后缀
    # （如 GLM-5.3-Flash$high）。profile.reasoning_effort 直接映射为后缀。
    effort = str(getattr(provider, "reasoning_effort", "") or "").strip()
    if effort and "$" not in model_id:
        model_id = f"{model_id}${effort}"
    sandbox = _workspace_dir(provider)
    argv = [*_cli_prefix(provider, "zcode"), "app-server", "--stdio"]
    process = _CliProcess(argv, cwd=sandbox, payload="", timeout=float(provider.timeout or 600),
                          keep_stdin=True, extra_env=_zcode_provider_config_env())
    request_id = f"aiedu-{int(time.monotonic()*1000)}"
    frame = {"id": request_id, "method": "workspace/generateText", "params": {
        "workspace": {"workspacePath": str(sandbox), "workspaceKey": "aiedu"},
        "selection": {"providerId": provider_id, "modelId": model_id},
        "querySource": "aiedu",
        "prompt": prompt,
    }}
    try:
        result, latency = _zcode_roundtrip(process, frame, timeout=float(provider.timeout or 600))
    except LLMError as exc:
        exc.latency_ms = process.latency_ms
        process.kill_quiet()
        raise
    process.kill_quiet()  # 一次性调用：拿到结果立即回收 app-server 子进程。
    content = _extract_text(result)
    if not content:
        raise LLMError("CLI 后端响应缺少可提取文本", retryable=True, latency_ms=latency)
    usage_raw = result.get("usage") if isinstance(result, dict) else None
    usage = None
    if isinstance(usage_raw, dict) and (usage_raw.get("prompt_tokens") or usage_raw.get("total_tokens")):
        usage = {"prompt_tokens": int(usage_raw.get("prompt_tokens") or 0),
                 "completion_tokens": int(usage_raw.get("completion_tokens") or 0),
                 "total_tokens": int(usage_raw.get("total_tokens") or 0),
                 "usage_source": "provider"}
    return content, latency, usage, "stop"


def _zcode_roundtrip(process: _CliProcess, frame: dict, *, timeout: float) -> tuple[dict, int]:
    """向 app-server 发一帧请求并等待同 id 响应；startup 通知流被跳过。

    stdout 用读线程 + 队列消费：Windows 管道不支持 select，阻塞 readline 会让
    deadline 失效（服务器长时间不输出时永远等不到超时判定）。
    """
    import queue
    import threading

    assert process.proc.stdout is not None and process.proc.stdin is not None
    deadline = time.monotonic() + timeout
    process.proc.stdin.write((json.dumps(frame, ensure_ascii=False) + "\n").encode("utf-8"))
    try:
        process.proc.stdin.flush()
        # 注意：不关闭 stdin——app-server 可能将 EOF 视为停机；进程由 kill/超时路径回收。
    except Exception:  # noqa: BLE001  写失败走超时/EOF 路径
        pass
    lines: queue.Queue = queue.Queue()

    def _read() -> None:
        try:
            for raw in iter(process.proc.stdout.readline, b""):
                lines.put(raw.decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001  读端异常按 EOF 收尾
            pass
        finally:
            lines.put(None)

    reader = threading.Thread(target=_read, daemon=True)
    reader.start()
    while True:
        remain = deadline - time.monotonic()
        if remain <= 0:
            process.kill_quiet()
            raise LLMError(
                f"CLI 后端超时（>{int(timeout)}s），结果未知（配额可能已消耗）", outcome_unknown=True)
        try:
            text = lines.get(timeout=min(remain, 1.0))
        except queue.Empty:
            continue
        if text is None:
            # 进程 EOF：等待退出码归类为已知失败。
            try:
                code = process.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:  # noqa: BLE001  僵死进程按超时语义处理
                process.kill_quiet()
                raise LLMError("CLI 后端进程僵死（EOF 后未退出）", outcome_unknown=True) from None
            stderr_tail = (process.proc.stderr.read() or b"").decode("utf-8", "replace")[:400] \
                if process.proc.stderr else ""
            raise _map_exit_failure(stderr_tail, int(code or 0))
        text = text.strip()
        if not text.startswith("{"):
            continue
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            continue
        if not isinstance(message, dict):
            continue
        if message.get("id") != frame["id"]:
            continue  # startup/* 等通知流
        if "error" in message:
            error = message.get("error") or {}
            code_text = str((error.get("data") or {}).get("code") or "")
            message_text = str(error.get("message") or "")[:400]
            process.kill_quiet()
            if code_text == "provider_not_found" or "不存在 Provider" in message_text:
                raise LLMError(
                    f"CLI 后端缺少登录态/账号供给（provider_not_found）：{message_text}。"
                    "账号 provider 仅存在于桌面端桥接会话；独立 CLI 需自行执行一次 "
                    "zcode login bigmodel 完成浏览器授权（与桌面端登录态不共享）",
                    http_status=401,
                )
            if "Invalid params" in message_text or "ZodError" in str(error.get("data") or ""):
                raise LLMError(f"CLI 后端协议参数被拒绝（本端配置错误）：{message_text}")
            raise LLMError(f"CLI 后端协议错误：{message_text}", retryable=True)
        return (message.get("result") or {}), process.latency_ms


def _extract_text(result: Any) -> str:
    """从 generateText 结果里防御性提取末条文本；形状变化时显式失败不猜测。"""
    if isinstance(result, str):
        return result.strip()
    if not isinstance(result, dict):
        return ""
    for key in ("text", "content", "message", "output", "reply"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            nested = value.get("text") or value.get("content")
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
    return ""


# --------------------------------------------------------------------------
# 公共入口与杂项
# --------------------------------------------------------------------------

def _workspace_dir(provider: Any) -> Path:
    """CLI 子进程的工作目录沙箱：优先 profile 显式配置，否则 private_root 下固定目录。"""
    explicit = getattr(provider, "cli_workspace_dir", None)
    base = Path(explicit) if explicit else Path(getattr(provider, "private_root", Path.cwd())) / "cli-sandbox"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LLMError(f"CLI 工作目录沙箱不可创建：{base}（{exc.__class__.__name__}）") from exc
    return base


def _cleanup(*paths: Path | None) -> None:
    for path in paths:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _cli_prefix(provider: Any, slug: str) -> list[str]:
    """解析 CLI 启动命令前缀：profile.cli_command 优先，否则按后端默认探测。

    zcode 默认探测顺序：环境变量 ZCODE_CLI_CJS → %LOCALAPPDATA%/Programs/ZCode
    安装目录内的 resources/glm/zcode.cjs。都找不到时显式失败并指引配置
    cli_command，不猜测路径。
    """
    command = (getattr(provider, "cli_command", "") or "").strip()
    if command:
        import shlex

        parts = shlex.split(command, posix=False)
        parts = [p.strip('"') for p in parts if p.strip()]
        if parts:
            return parts
    if slug == "codex":
        return ["codex"]
    if slug == "zcode":
        candidates = []
        env_path = os.getenv("ZCODE_CLI_CJS", "").strip()
        if env_path:
            candidates.append(Path(env_path))
        local_app = os.getenv("LOCALAPPDATA", "").strip()
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "ZCode" / "resources" / "glm" / "zcode.cjs")
        for candidate in candidates:
            if candidate.is_file():
                return ["node", str(candidate)]
        raise LLMError(
            "cli://zcode 未找到 zcode.cjs（已探测 ZCODE_CLI_CJS 与 "
            "%LOCALAPPDATA%/Programs/ZCode 安装目录）。请在 profile 的 cli_command 填入"
            "完整启动命令，例如：node C:\\...\\zcode.cjs"
        )
    raise LLMError(f"未知 local_cli 后端：cli://{slug}", retryable=False)


def local_cli_post(provider: Any, messages: list[dict], response_format: dict | None = None) \
        -> tuple[str, int, dict[str, Any] | None, str]:
    """local_cli 传输统一入口。返回与 ``_post`` 同构的四元组。"""
    slug = cli_backend_slug(provider.base_url)
    if slug == "codex":
        return _codex_post(provider, messages, response_format)
    if slug == "zcode":
        return _zcode_generate(provider, messages, response_format)
    raise LLMError(
        f"未知 local_cli 后端：cli://{slug}（当前支持 zcode / codex）",
        retryable=False,
    )


def transport_meta(provider: Any) -> dict[str, Any]:
    """随 call_request["transport"] 落库的传输元数据（诚实标注，F4 落点）。

    http 传输沿用既有语义（无 CLI 标注）；local_cli 才携带后端与诚实标志。
    """
    if (getattr(provider, "transport", "http") or "http") != "local_cli":
        return {"mode": "http"}
    slug = cli_backend_slug(provider.base_url)
    meta = {
        "mode": "local_cli",
        "backend": slug,
        "harness_wrapped": True,
        "upstream_identity_not_verified": True,
    }
    provider_id = getattr(provider, "cli_provider_id", None)
    if provider_id:
        meta["provider_id"] = provider_id
    return meta

