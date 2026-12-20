"""桥接作业的应答助手。

用法：
  python wb_answer.py list                # 待应答/已完成作业
  python wb_answer.py show <job_id>       # 打印该作业的 system/user 全文
  python wb_answer.py answer <job_id> --file reply.txt [--finish-reason stop]
  python wb_answer.py answer <job_id> --stdin
  python wb_answer.py check <job_id>      # 校验应答是否为合法 JSON（json_mode 作业）

只做搬运，不生成内容；内容由调用方（模型/人）提供。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import os as _os

_DEFAULT_JOBS = Path(__file__).with_name("jobs")
JOBS = Path(_os.environ.get("WB_JOBS_DIR", "") or _DEFAULT_JOBS)


def set_jobs_dir(value: str | None) -> None:
    """--jobs-dir / WB_JOBS_DIR 优先；未提供时保持历史默认（脚本同级 jobs/）。"""
    global JOBS
    if value:
        JOBS = Path(value).expanduser().resolve()


def load_request(job_id: str) -> dict:
    path = JOBS / f"{job_id}.request.json"
    if not path.is_file():
        raise SystemExit(f"未找到作业：{job_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def cmd_list(_args) -> int:
    rows = []
    for req_path in sorted(JOBS.glob("*.request.json")):
        job_id = req_path.name.split(".request.json")[0]
        req = json.loads(req_path.read_text(encoding="utf-8"))
        answered = (JOBS / f"{job_id}.result.json").is_file()
        rows.append((job_id, req.get("created_at", ""), req.get("message_count", 0),
                     req.get("json_mode", False), answered))
    if not rows:
        print("（无作业）")
        return 0
    pending = [r for r in rows if not r[4]]
    print(f"共 {len(rows)} 个作业，待应答 {len(pending)} 个\n")
    print(f"{'job_id':<14}{'created':<28}{'msgs':>5}{'json':>6}{'状态':>8}")
    for job_id, created, msgs, json_mode, answered in rows:
        print(f"{job_id:<14}{created:<28}{msgs:>5}{str(json_mode):>6}{'已应答' if answered else '待应答':>8}")
    return 0


def cmd_show(args) -> int:
    req = load_request(args.job_id)
    print(f"# job {args.job_id}  json_mode={req.get('json_mode')}  max_tokens={req.get('max_tokens')}")
    for index, message in enumerate(req.get("messages") or []):
        role = message.get("role", "?")
        content = message.get("content", "")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        print(f"\n===== [{index}] {role} ({len(content)} chars) =====")
        print(content)
    return 0


def cmd_answer(args) -> int:
    req = load_request(args.job_id)
    if args.file:
        content = Path(args.file).read_text(encoding="utf-8")
    else:
        content = sys.stdin.read()
    if not content.strip():
        raise SystemExit("应答内容为空，拒绝写入")
    if req.get("json_mode"):
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"json_mode 作业要求合法 JSON：{exc}")
    result = {"content": content, "finish_reason": args.finish_reason, "answered_at": req.get("created_at")}
    tmp = JOBS / f"{args.job_id}.result.json.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    tmp.replace(JOBS / f"{args.job_id}.result.json")
    print(f"已应答 {args.job_id}（{len(content)} chars, finish={args.finish_reason}）")
    return 0


def cmd_check(args) -> int:
    req = load_request(args.job_id)
    path = JOBS / f"{args.job_id}.result.json"
    if not path.is_file():
        print("尚未应答")
        return 1
    content = json.loads(path.read_text(encoding="utf-8")).get("content", "")
    if not req.get("json_mode"):
        print("非 json_mode 作业，跳过校验")
        return 0
    try:
        json.loads(content)
    except json.JSONDecodeError as exc:
        print(f"非法 JSON：{exc}")
        return 1
    print("合法 JSON")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="桥接作业应答助手")
    parser.add_argument("--jobs-dir", default=None, help="作业目录（默认 WB_JOBS_DIR 环境变量或脚本同级 jobs/）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list").set_defaults(func=cmd_list)

    show = sub.add_parser("show")
    show.add_argument("job_id")
    show.set_defaults(func=cmd_show)

    answer = sub.add_parser("answer")
    answer.add_argument("job_id")
    answer.add_argument("--file")
    answer.add_argument("--stdin", action="store_true")
    answer.add_argument("--finish-reason", default="stop", choices=["stop", "length"])
    answer.set_defaults(func=cmd_answer)

    check = sub.add_parser("check")
    check.add_argument("job_id")
    check.set_defaults(func=cmd_check)

    args = parser.parse_args()
    set_jobs_dir(args.jobs_dir)
    if args.command == "answer" and not args.file and not args.stdin:
        parser.error("answer 需要 --file 或 --stdin")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
