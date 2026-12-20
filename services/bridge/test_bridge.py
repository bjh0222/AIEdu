"""bridge.py 协议自测（自足脚本，仅标准库）。

覆盖四条路径：/v1/models、/v1/health、超时无应答 → 504、人工应答 → 200 + usage 透传。
退出码 0 = 全部通过。运行目录全部落在系统临时目录的独立子目录内。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _request(url: str, payload: dict | None = None, timeout: float = 30) -> tuple[int, dict | str]:
    try:
        if payload is None:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                body = resp.read().decode("utf-8")
                return resp.status, body
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return exc.code, ""


def main() -> int:
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="aiedu-bridge-test-") as tmp:
        jobs = Path(tmp) / "jobs"
        jobs.mkdir()
        port = 18887
        proc = subprocess.Popen([sys.executable, str(HERE / "bridge.py"),
                                 "--port", str(port), "--timeout", "2", "--jobs-dir", str(jobs),
                                 "--quiet"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 10
            ready = False
            while time.monotonic() < deadline:
                try:
                    status, _ = _request(f"http://127.0.0.1:{port}/v1/health", timeout=2)
                    ready = status == 200
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.3)
            if not ready:
                failures.append("bridge 未在 10s 内就绪")
            else:
                status, body = _request(f"http://127.0.0.1:{port}/v1/models")
                if status != 200 or "wb-bridge" not in str(body):
                    failures.append(f"/v1/models 异常：{status} {str(body)[:120]}")

                # 超时无应答 → 504（AI Edu 记真实失败）
                status, body = _request(f"http://127.0.0.1:{port}/v1/chat/completions",
                                        {"model": "wb-bridge", "messages": [{"role": "user", "content": "hi"}]},
                                        timeout=15)
                if status != 504:
                    failures.append(f"超时路径应 504，实际 {status}")

                # 人工应答 → 200 + usage 透传（POST 阻塞等待，须并发写 result）
                import threading

                answer_box: dict = {}

                def _post_answer():
                    answer_box["resp"] = _request(
                        f"http://127.0.0.1:{port}/v1/chat/completions",
                        {"model": "wb-bridge", "messages": [{"role": "user", "content": "hi"}]},
                        timeout=15)

                poster = threading.Thread(target=_post_answer)
                before = {p.name for p in jobs.glob("*.request.json")}
                poster.start()
                new_job = None
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    fresh = [p for p in jobs.glob("*.request.json") if p.name not in before]
                    if fresh:
                        new_job = fresh[0]
                        break
                    time.sleep(0.1)
                if new_job is None:
                    failures.append("第二个作业文件未出现")
                else:
                    job_id = new_job.name.split(".request.json")[0]
                    result = {"content": "{\"ok\": true}", "finish_reason": "stop",
                              "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}}
                    (jobs / f"{job_id}.result.json").write_text(
                        json.dumps(result, ensure_ascii=False), encoding="utf-8")
                poster.join(timeout=20)
                status, body = answer_box.get("resp", (0, ""))
                content = (body or {}).get("choices", [{}])[0].get("message", {}).get("content", "") \
                    if isinstance(body, dict) else ""
                if status != 200 or content != "{\"ok\": true}":
                    failures.append(f"应答路径异常：{status} {str(body)[:160]}")
                elif (body or {}).get("usage", {}).get("total_tokens") != 8:
                    failures.append("usage 未透传")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:  # noqa: BLE001
                proc.kill()
    if failures:
        print("FAIL:", "; ".join(failures))
        return 1
    print("bridge protocol self-test: 4/4 passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
