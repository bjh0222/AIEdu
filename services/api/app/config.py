"""应用配置：从环境变量 / .env 加载（零第三方依赖）。"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]  # ai-edu/
BACKEND_ROOT = Path(__file__).resolve().parents[1]  # services/api/

# Every generation-path deadline uses this same value. Watchdog leases, database
# lock waits, login sessions and UI polling are not generation deadlines.
GENERATION_TIMEOUT_SECONDS = 1800


def _resolve_path(value: str) -> str:
    """相对路径一律相对后端目录解析。

    这些路径（数据目录、材料目录、备份目录）以前是相对进程工作目录的：从仓库根启动
    后端就会打开 / 新建另一份空库，表现为每个请求 500「unable to open database file」。
    锚定到后端目录后，从哪里启动都落在同一份数据上。
    """
    path = Path(value)
    if path.is_absolute():
        return str(path)
    return str((BACKEND_ROOT / path).resolve())


def _resolve_database_url(url: str) -> str:
    """把相对的 SQLite 连接串锚定到后端目录；绝对路径 / 内存库 / URI 形式原样返回。"""
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return url
    raw = url[len(prefix):]
    if raw == ":memory:" or raw.startswith("file:"):
        return url
    return prefix + Path(_resolve_path(raw)).as_posix()


def _load_env_files() -> None:
    for candidate in (REPO_ROOT / ".env",):
        if not candidate.exists():
            continue
        try:
            for raw in candidate.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
        except OSError:
            continue


class Settings:
    """运行配置。"""

    def __init__(self) -> None:
        _load_env_files()
        self.llm_base_url = os.getenv("LLM_BASE_URL", "").strip()
        self.llm_api_key = os.getenv("LLM_API_KEY", "").strip()
        self.llm_model = os.getenv("LLM_MODEL", "").strip()
        self.llm_timeout = int(os.getenv("LLM_TIMEOUT", str(GENERATION_TIMEOUT_SECONDS)) or GENERATION_TIMEOUT_SECONDS)
        # 单次输出上限（max_tokens）：0 表示不发送，沿用提供方默认。章节正文很长时
        # 可能被截断（finish_reason=length），调大此值可减少截断，代价是单次调用更慢。
        self.llm_max_tokens = int(os.getenv("LLM_MAX_TOKENS", "0") or 0)
        self.quality_max_repairs = max(0, int(os.getenv("AIEDU_QUALITY_MAX_REPAIRS", "6")))
        self.quality_review_retries = max(0, int(os.getenv("AIEDU_QUALITY_REVIEW_RETRIES", "2")))
        # Resolve packaged-Windows drive aliases BEFORE deriving siblings. Atomic
        # replacement through an unresolved C: alias to D: can fail with WinError
        # 17 even when both apparent paths name the same directory.
        private_root = (Path(os.getenv("LOCALAPPDATA", str(Path.home() / ".local" / "share"))) / "AI Edu 2.0").resolve()
        self.private_root = private_root
        self.database_url = _resolve_database_url(os.getenv("DATABASE_URL", f"sqlite:///{(private_root / 'aiedu.db').as_posix()}").strip())
        self.v2_allow_paid = os.getenv("AIEDU_ALLOW_PAID", "0") == "1"
        # v1 remains lossless for ordinary tables. Large-table delta rows default
        # to v2 summaries; set AIEDU_DELTA_MODE=full only for an isolated audit
        # database that explicitly needs whole-row replay.
        self.v2_delta_mode = os.getenv("AIEDU_DELTA_MODE", "summary").strip().lower()
        if self.v2_delta_mode not in {"full", "summary"}:
            raise ValueError("AIEDU_DELTA_MODE must be full or summary")
        # Manual retention default only. No startup/background job reads this to
        # delete data; the pruning CLI requires an explicit --execute.
        try:
            self.storage_delta_retention_days = int(
                os.getenv("AIEDU_DELTA_RETENTION_DAYS", "14") or 14
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("AIEDU_DELTA_RETENTION_DAYS must be a positive integer") from exc
        if self.storage_delta_retention_days < 1:
            raise ValueError("AIEDU_DELTA_RETENTION_DAYS must be a positive integer")
        # Legacy mutation routes have no v2 dispatch/CSRF/revision contract. Quarantine
        # by default; opt-in is only for isolated compatibility regression.
        self.enable_legacy_api = os.getenv("AIEDU_ENABLE_LEGACY_API", "0") == "1"
        self.v2_blob_dir = _resolve_path(os.getenv("AIEDU_BLOB_DIR", str(private_root / "blobs")))
        self.v2_export_dir = _resolve_path(os.getenv("AIEDU_EXPORT_DIR", str(private_root / "exports")))
        # 默认仅本机；经 Tailscale Serve 等方式访问时，用环境变量显式放行
        # （逗号分隔），例如 AIEDU_V2_ALLOWED_HOSTS=laptop-xxx.ts.net 与
        # AIEDU_V2_ALLOWED_ORIGIN_HOSTS=laptop-xxx.ts.net，并同步 CORS_ORIGINS。
        self.v2_allowed_hosts = {"127.0.0.1", "localhost", "testserver"} | {
            h.strip().lower() for h in os.getenv("AIEDU_V2_ALLOWED_HOSTS", "").split(",") if h.strip()
        }
        self.v2_allowed_origin_hosts = {"127.0.0.1", "localhost", "::1"} | {
            h.strip().lower() for h in os.getenv("AIEDU_V2_ALLOWED_ORIGIN_HOSTS", "").split(",") if h.strip()
        }
        # 用户上传的参考资料 / 例题来源：文件落在 MATERIALS_DIR，元数据落库
        self.materials_dir = _resolve_path(os.getenv("MATERIALS_DIR", str(private_root / "materials")).strip())
        # 删除学习目标前的 JSON 备份目录（不可逆操作的兜底）
        self.backup_dir = _resolve_path(os.getenv("BACKUP_DIR", str(private_root / "backups")).strip())
        # 板块五（质量基准 / 反馈闭环）：离线分析产物（反馈证据台账、基准历轮台账）的
        # 落盘目录。一律 JSON 文件、不新建数据库表；路径锚定后端目录，与启动目录无关。
        self.analysis_dir = _resolve_path(
            os.getenv("AIEDU_ANALYSIS_DIR", str(private_root / "analysis")).strip()
        )
        self.material_max_bytes = int(os.getenv("MATERIAL_MAX_BYTES", str(20 * 1024 * 1024)) or 20 * 1024 * 1024)
        # 材料正文入库上限（字符）：默认 0 = 不截断，原文逐字入库（磁盘与 SQLite 都承受得住
        # 整本书量级；用户明确要求「不要限制注入字数」）。设正数才启用截断保险丝，
        # 截断会显式标记 extract_status='truncated' 并在注入时告知后段不可见。
        self.material_max_text_chars = int(os.getenv("MATERIAL_MAX_TEXT_CHARS", "0") or 0)
        # 注入 prompt 的材料正文上限（字符）：0 表示不额外截断，文本材料按原始全文注入。
        # 这不同于上传时的入库保险丝 material_max_text_chars；只有显式设置正数时才启用
        # prompt 侧预算，并且 materials_context 会在正文中明确标注截断状态。
        self.material_prompt_per_file_chars = int(
            os.getenv("MATERIAL_PROMPT_PER_FILE_CHARS", "0") or 0
        )
        self.material_prompt_total_chars = int(
            os.getenv("MATERIAL_PROMPT_TOTAL_CHARS", "0") or 0
        )
        self.cors_origins = os.getenv(
            "CORS_ORIGINS",
            "http://127.0.0.1:3000,http://localhost:3000,http://127.0.0.1:3001,http://localhost:3001,app://obsidian.md,capacitor://localhost",
        ).strip()
        self.demo_mode = os.getenv("DEMO_MODE", "1").strip() not in ("0", "false", "False")
        # L1 试卷盲解核验开关：对每份卷额外发起 1~2 次模型往返（盲解 + 冲突仲裁），
        # 用于揪出「账目全对但答案算错」的题目（实测最新一份卷 67 题里 21 处实质错误）。
        # 默认开启；关掉可省 token，代价是答案正确性只靠 L0 账目校验、不再复核内容。
        # 演示模式（未配置模型）下自动跳过，与此开关无关。
        self.exam_verify_enabled = os.getenv("AIEDU_EXAM_VERIFY", "1").strip() not in ("0", "false", "False")
        # 独立 LLM 质量评估开关：默认关闭。设置页保存后，这个默认值会被
        # model-settings.json 的 independent_eval.enabled 覆盖（便于运行时切换）。
        self.independent_eval_enabled = os.getenv(
            "AIEDU_INDEPENDENT_EVAL", "0"
        ).strip().lower() not in ("0", "false", "false")

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_model and (self.llm_api_key or getattr(self, "allow_no_key", False)))

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
