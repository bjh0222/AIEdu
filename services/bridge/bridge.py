"""WorkBuddy 本地桥接器：把 AI Edu 的 OpenAI 兼容调用转成可人工/Agent 应答的作业队列。

设计约束（与 AI Edu 真实链路对齐）：
- AI Edu 的 provider 只会 POST {base_url}/chat/completions，且要求非流式 Chat Completions 响应；
  因此这里只实现非流式，返回标准 choices[0].message.content。
- 未收到结果时返回非 2xx，让 AI Edu 记为真实的调用失败；绝不伪造成功内容。
- 不返回 usage 时，AI Edu 会按字符估算并标 estimated；这里不编造 token 计量。
- 只绑定 127.0.0.1，不做任何跨机暴露。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MODEL_ID = "wb-bridge"
POLL_INTERVAL = 0.4


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Bridge:
    def __init__(self, jobs_dir: Path, timeout: float) -> None:
        self.jobs = jobs_dir
        self.timeout = timeout
        self.jobs.mkdir(parents=True, exist_ok=True)

    def jobs_dir(self) -> Path:
        return self.jobs

    def submit(self, body: dict) -> dict:
        job_id = uuid.uuid4().hex[:12]
        messages = body.get("messages") or []
        response_format = body.get("response_format") or {}
        request = {
            "job_id": job_id,
            "created_at": now_iso(),
            "requested_model": body.get("model") or MODEL_ID,
            "json_mode": bool(isinstance(response_format, dict) and response_format.get("type") == "json_object"),
            "max_tokens": body.get("max_tokens") or body.get("max_completion_tokens"),
            "temperature": body.get("temperature"),
            "message_count": len(messages),
            "messages": messages,
        }
        tmp = self.jobs / f"{job_id}.request.json.tmp"
        tmp.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.jobs / f"{job_id}.request.json")
        return {"job_id": job_id, "request": request}

    def wait(self, job_id: str) -> dict | None:
        result_path = self.jobs / f"{job_id}.result.json"
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if result_path.is_file():
                try:
                    data = json.loads(result_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    time.sleep(POLL_INTERVAL)
                    continue
                if isinstance(data, dict) and isinstance(data.get("content"), str):
                    return data
            time.sleep(POLL_INTERVAL)
        return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    bridge: Bridge
    verbose = True

    def log_message(self, fmt: str, *args) -> None:
        if self.verbose:
            sys.stderr.write(f"[bridge] {self.address_string()} {fmt % args}\n")

    def _send(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _error(self, status: int, message: str, code: str) -> None:
        self._send(status, {"error": {"message": message, "type": "bridge_error", "code": code}})

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/")
        if path.endswith("/models"):
            self._send(200, {"object": "list", "data": [{"id": MODEL_ID, "object": "model", "owned_by": "workbuddy-bridge"}]})
        elif path.endswith("/health"):
            pending = len(list(self.bridge.jobs_dir().glob("*.request.json")))
            done = len(list(self.bridge.jobs_dir().glob("*.result.json")))
            self._send(200, {"ok": True, "model": MODEL_ID, "pending_requests": pending, "results": done})
        else:
            self._error(404, "not found", "not_found")

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/")
        if not path.endswith("/chat/completions"):
            self._error(404, "not found", "not_found")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError) as exc:
            self._error(400, f"invalid json body: {exc}", "invalid_request")
            return
        if not isinstance(body, dict):
            self._error(400, "body must be an object", "invalid_request")
            return

        submitted = self.bridge.submit(body)
        job_id = submitted["job_id"]
        sys.stderr.write(f"[bridge] job {job_id} queued ({submitted['request']['message_count']} messages, "
                         f"json_mode={submitted['request']['json_mode']})\n")
        result = self.bridge.wait(job_id)
        if result is None:
            sys.stderr.write(f"[bridge] job {job_id} TIMEOUT after {self.bridge.timeout}s\n")
            self._error(504, f"bridge timeout: no answer for job {job_id} within {int(self.bridge.timeout)}s",
                        "bridge_timeout")
            return

        content = result["content"]
        finish_reason = str(result.get("finish_reason") or "stop")
        payload = {
            "id": f"chatcmpl-{job_id}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": body.get("model") or MODEL_ID,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }],
        }
        usage = result.get("usage")
        if isinstance(usage, dict) and all(k in usage for k in ("prompt_tokens", "completion_tokens", "total_tokens")):
            payload["usage"] = usage
        sys.stderr.write(f"[bridge] job {job_id} answered ({len(content)} chars, finish={finish_reason})\n")
        self._send(200, payload)


def main() -> int:
    parser = argparse.ArgumentParser(description="WorkBuddy ↔ AI Edu bridge")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--jobs-dir", default=str(Path(__file__).with_name("jobs")))
    parser.add_argument("--timeout", type=float, default=560.0, help="单次等待上限（秒），需小于 AI Edu profile timeout")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    bridge = Bridge(Path(args.jobs_dir).resolve(), args.timeout)
    Handler.bridge = bridge
    Handler.verbose = not args.quiet
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    sys.stderr.write(f"[bridge] listening on http://127.0.0.1:{args.port}/v1  jobs={bridge.jobs_dir()}  "
                     f"timeout={int(args.timeout)}s\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("[bridge] stopping\n")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
