"""只读探测本机 AI Edu 实例的启动状态。

不启动服务、不修改配置、不写库。默认只打印；加 --write-auth 才把
cookies.txt / csrf.txt 写到当前目录，供后续 curl 复用。

用法：
  python probe8010.py                # 打印状态，活着返回 0
  python probe8010.py --write-auth   # 顺带写出 cookies.txt / csrf.txt
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import http.cookiejar
from pathlib import Path

HOME_LOCAL = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "AI Edu 2.0"
LAUNCHER = HOME_LOCAL / "launcher"
DB = HOME_LOCAL / "aiedu.db"
SETTINGS = HOME_LOCAL / "model-settings.json"
HERE = Path(__file__).resolve().parent
ISO_SETTINGS = Path(os.environ.get("WB_ISO_SETTINGS", "") or HERE / "model-settings.wb.json")   # 隔离实例专用模型配置
ISO_DB = Path(os.environ.get("WB_ISO_DB", "") or HERE / "aiedu-bridge.db")                # 隔离实例专用库
ORIGINS = ("http://127.0.0.1:3001", "http://localhost:3001", "http://127.0.0.1:3000", "http://localhost:3000")


def read_url() -> tuple[str, str]:
    """启动器记录的后端地址；端口以记录为准，默认 8010。"""
    recorded = ""
    f = LAUNCHER / "web.backend"
    if f.is_file():
        recorded = f.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[0:1]
        recorded = recorded[0].strip() if recorded else ""
    base = recorded or "http://127.0.0.1:8010"
    port = base.rsplit(":", 1)[-1].strip("/") if ":" in base else "8010"
    return base.rstrip("/"), port or "8010"


def run_text(cmd: list[str], timeout: float) -> str:
    """Windows 控制台默认 GBK；按字节读再依次试解码，避免 UnicodeDecodeError。"""
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=timeout).stdout or b""
    except Exception:
        return ""
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def listen_pid(port: str) -> str | None:
    """实际监听该端口的 PID，netstat 是唯一可信来源，pid 文件会过期。"""
    out = run_text(["netstat", "-ano"], 15)
    for line in out.splitlines():
        if "LISTENING" in line and f":{port} " in line + " ":
            parts = line.split()
            if len(parts) >= 5:
                return parts[-1]
    return None


def pid_file() -> dict:
    out = {}
    for name in ("backend.pid", "web.pid"):
        f = LAUNCHER / name
        if f.is_file():
            out[name] = f.read_text(encoding="utf-8", errors="ignore").strip()
    return out


def cmdline(pid: str) -> str:
    out = run_text(
        ["powershell", "-NoProfile", "-Command",
         f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"], 20).strip()
    return out[:400] or "(读不到命令行)"


def call(method: str, url: str, jar: http.cookiejar.CookieJar, body: dict | None = None,
         origin: str | None = None, csrf: str | None = None, timeout: float = 5.0):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if origin:
        req.add_header("Origin", origin)
    if csrf:
        req.add_header("X-CSRF-Token", csrf)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "ignore")
            return resp.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else raw)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "ignore")[:300]
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc)


def qualified_family(value) -> str | None:
    """与 app/v2/model_roles.py:27-36 同规则：占位值不算标签，纯数字标签也不算。"""
    fam = str(value or "").strip().lower()
    ok = fam not in {"unknown", "demo", "none", "null", "n/a"} and any(c.isalpha() for c in fam)
    return fam if ok else None


def independence(cfg: dict) -> str:
    """生成族 vs 复核族；只看 workflow_roles，回落到 model_roles。"""
    profiles = {p.get("id"): p for p in cfg.get("profiles", [])}
    wf, mr = cfg.get("workflow_roles") or {}, cfg.get("model_roles") or {}
    gen_id = wf.get("generation_repair") or mr.get("generation")
    rev_id = wf.get("quality") or mr.get("review")
    gen = qualified_family((profiles.get(gen_id) or {}).get("model_family"))
    rev = qualified_family((profiles.get(rev_id) or {}).get("model_family"))
    if not gen or not rev:
        return f"无标签 → 不独立（gen={gen_id}:{gen or '无效标签'}, review={rev_id}:{rev or '无效标签'}）"
    if gen == rev:
        return f"同族 {gen} → C3/C4 恒 not_run（gen={gen_id}, review={rev_id}）"
    return f"异族 {gen} vs {rev} → 可记录 independent_review（gen={gen_id}, review={rev_id}）"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-auth", action="store_true")
    ap.add_argument("--tasks", type=int, default=5)
    ap.add_argument("--port", default="", help="覆盖启动器记录的端口，用于探测隔离实例")
    ap.add_argument("--url", default="", help="覆盖完整地址，如 http://127.0.0.1:8012")
    ap.add_argument("--settings", default="", help="覆盖要读取的 model-settings 文件")
    ap.add_argument("--db", default="", help="覆盖要显示的实例库路径")
    args = ap.parse_args()

    base, port = read_url()
    isolated = bool(args.url or args.port)
    if args.url:
        base, port = args.url.rstrip("/"), args.url.rstrip("/").rsplit(":", 1)[-1]
    elif args.port:
        base, port = f"http://127.0.0.1:{args.port}", str(args.port)
    pid_live = listen_pid(port)
    pids = pid_file()
    jar = http.cookiejar.CookieJar()

    csrf, origin_used, status = None, None, 0
    for origin in ORIGINS:
        status, payload = call("POST", f"{base}/api/v2/session", jar, origin=origin)
        if status == 200 and isinstance(payload, dict) and payload.get("csrf_token"):
            csrf, origin_used = payload["csrf_token"], origin
            break

    print("== 实例启动状态 ==")
    print(f"地址        {base}（{'--url/--port 指定' if (args.url or args.port) else '启动器记录'}）")
    print(f"存活        {'是' if status == 200 else '否'}  http={status}  origin={origin_used or '-'}")
    print(f"监听 PID    {pid_live or '未监听'}")
    stale = [k for k, v in pids.items() if v and v != pid_live]
    print(f"pid 文件    {pids or '无'}" + (f"  ← 过期：{', '.join(stale)}" if stale else ""))
    if pid_live:
        print(f"命令行      {cmdline(pid_live)}")
    db_path = Path(args.db) if args.db else (ISO_DB if isolated and ISO_DB.is_file() else DB)
    settings_path = Path(args.settings) if args.settings else (
        ISO_SETTINGS if isolated and ISO_SETTINGS.is_file() else SETTINGS)
    if db_path.is_file():
        st = db_path.stat()
        import datetime
        print(f"实例库      {db_path}  {st.st_size/1048576:.1f} MB  更新于 "
              f"{datetime.datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M:%S}")
    else:
        print(f"实例库      {db_path}（不存在）")
    if settings_path.is_file():
        try:
            cfg = json.loads(settings_path.read_text(encoding="utf-8"))
            active = cfg.get("active_id")
            prof = next((p for p in cfg.get("profiles", []) if p.get("id") == active), {})
            print(f"当前模型档  {active} | {prof.get('model')} | {prof.get('base_url')} | family={prof.get('model_family')}")
            print(f"角色绑定    model_roles={cfg.get('model_roles')}")
            print(f"            workflow_roles={cfg.get('workflow_roles')}")
            print(f"质检独立性  {independence(cfg)}")
        except Exception as exc:  # noqa: BLE001
            print(f"配置读取失败 {exc}")

    if status == 200:
        code, caps = call("GET", f"{base}/api/v2/capabilities", jar)
        if code == 200 and isinstance(caps, dict):
            print(f"实例能力    scope={caps.get('scope')}")
        code, page = call("GET", f"{base}/api/v2/tasks?limit={args.tasks}", jar)
        if code == 200 and isinstance(page, dict):
            items = page.get("items") or []
            print(f"最近任务    {len(items)} 条")
            for it in items[:args.tasks]:
                print(f"  {it.get('state','?'):<12} rev={it.get('state_revision','?'):<4} "
                      f"run={(it.get('run_id') or '-')[:8]}  {str(it.get('title'))[:36]}")
        else:
            print(f"最近任务    读取失败 http={code}")

    if args.write_auth and csrf:
        jar_name, csrf_name = f"cookies-{port}.txt", f"csrf-{port}.txt"
        Path(jar_name).write_text(
            "# Netscape HTTP Cookie File\n" +
            "".join(f"127.0.0.1\tFALSE\t/api\tFALSE\t0\t{c.name}\t{c.value}\n" for c in jar),
            encoding="utf-8")
        Path(csrf_name).write_text(csrf, encoding="utf-8")
        print(f"已写出      {jar_name} / {csrf_name}")
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
