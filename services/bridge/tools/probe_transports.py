"""单调用验证工装：对同一条真实 prompt 分别经 zcode / wb-bridge 通道各发一次。

证据（jsonl 行）：channel、prompt_chars、latency_ms、content_chars、usage、outcome、
error（如有）。用途：S12 任务二验收与任务三效率对比基线。绝不编造 usage 与结果。

用法（需 services/api 在 sys.path，从该目录运行）：
  python ../bridge/tools/probe_transports.py --channel zcode \
      --provider-id "account:bigmodel-start-plan" --model "GLM-5.3-Flash" \
      --prompt-file prompt.txt --out evidence.jsonl
  python ../bridge/tools/probe_transports.py --channel wb-bridge \
      --base-url http://127.0.0.1:8787/v1 --prompt-file prompt.txt --out evidence.jsonl \
      [--wait 1700]   # wb-bridge 通道等待 WorkBuddy 会话应答
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[2] / "api"
sys.path.insert(0, str(API_ROOT))

from app.llm.provider import LLMError, OpenAICompatibleProvider  # noqa: E402
from app.llm.transports import transport_meta  # noqa: E402
from app.model_settings import profile_settings  # noqa: E402


def _provider_from_args(args) -> OpenAICompatibleProvider:
    if args.channel == "zcode":
        base_url = "cli://zcode"
        if not args.provider_id or not args.model:
            raise SystemExit("zcode 通道需要 --provider-id 与 --model")
        cli_provider_id, model = args.provider_id, args.model
    else:
        base_url = args.base_url.rstrip("/")
        cli_provider_id, model = None, args.model or "wb-bridge"
    profile = {
        "id": f"probe-{uuid.uuid4().hex[:6]}", "name": "probe",
        "base_url": base_url, "model": model, "api_key": "",
        "timeout": int(args.wait), "json_mode": False, "model_family": "probe",
        "transport": "local_cli" if args.channel == "zcode" else "http",
        "cli_provider_id": cli_provider_id,
    }
    # 与生产同构：dict profile 必须经 profile_settings() 构建快照（provider 只认快照属性）。
    return OpenAICompatibleProvider(profile_settings(profile))


def main() -> int:
    parser = argparse.ArgumentParser(description="S12 单调用验证工装")
    parser.add_argument("--channel", choices=["zcode", "wb-bridge"], required=True)
    parser.add_argument("--prompt-file", required=True, help="冻结 prompt 文本文件（UTF-8）")
    parser.add_argument("--out", required=True, help="证据 jsonl 输出路径")
    parser.add_argument("--provider-id", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--base-url", default="http://127.0.0.1:8787/v1")
    parser.add_argument("--wait", type=int, default=1700, help="等待上限（秒），须 < profile timeout")
    args = parser.parse_args()

    prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    provider = _provider_from_args(args)
    record: dict = {"channel": args.channel, "prompt_chars": len(prompt),
                    "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "transport": transport_meta(provider)}
    started = time.monotonic()
    try:
        content, latency_ms, usage, finish_reason = provider._post(
            [{"role": "user", "content": prompt}], json_mode=False, response_format=None)
        record.update({"outcome": "ok", "latency_ms": latency_ms,
                       "content_chars": len(content),
                       "usage": usage, "finish_reason": finish_reason,
                       "content_head": content[:200]})
    except LLMError as exc:
        record.update({"outcome": "error", "latency_ms": int(exc.latency_ms or (time.monotonic() - started) * 1000),
                       "error": {"outcome_unknown": bool(exc.outcome_unknown), "retryable": bool(exc.retryable),
                                  "http_status": exc.http_status, "message": str(exc)[:600]}})
    record["wall_ms"] = int((time.monotonic() - started) * 1000)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(json.dumps(record, ensure_ascii=False)[:800])
    return 0 if record.get("outcome") == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
