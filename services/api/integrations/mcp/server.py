"""AI Edu MCP stdio server.

This module is an adapter over the existing v2 application service layer. It
does not reproduce generation, cancellation, external import or persistence
logic. MCP tools return structured dictionaries and delegate every state change
to the deterministic backend functions.
"""

from __future__ import annotations

import atexit
import base64
import hashlib
import io
import json
import logging
import os
import re
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from functools import wraps
from pathlib import Path, PurePath
from typing import Annotated, Any, Literal, NotRequired
from urllib.parse import unquote, urlsplit

from mcp import types
from mcp.server.mcpserver import MCPServer
from pydantic import Field, ValidationError
from sqlalchemy import desc
from sqlalchemy.exc import IntegrityError
from typing_extensions import TypedDict

from app.config import settings
from app.db import SessionLocal, init_db
from app.model_settings import concurrency_capacity, configured_concurrency
from app.models import GenerationJob, GoalMaterial, LearningGoal, Tutorial, TutorialVersion
from app.v2 import external_imports, knowledge_base, materials, tasks
from app.v2.adaptive_format import document_end_answers
from app.v2.contracts import (
    Confirmation,
    DomainError,
    ImportProfileRef,
    InputPatch,
    KnowledgeRequest,
    Pause,
    ResearchRequest,
    SpecBinding,
    StartRun,
    SubjectBinding,
    TaskInput,
    TaskStart,
    digest,
    sha,
)
from app.v2.exports import safe_markdown
from app.v2.format_runtime import normalize_answer_heading_gap
from app.v2.items import project_units
from app.v2.quality import POLICY, compile_plan
from app.v2.research_contracts import RESEARCH_PIPELINE_VERSION, RESEARCH_REPORT_VERSION, ResearchReport
from app.v2.resolver import SCENES
from app.v2.runtime import dump, load, materialize, write
from app.v2.storage import CallDispatch
from app.v2.worker import dispatcher

logger = logging.getLogger("aiedu.mcp")

MCP_SDK_VERSION = "2.3.0"
SCHEMA_VERSION = "aiedu.task-run.v2"
EXTERNAL_IMPORT_SCHEMA = "external-import.v1"
LAB_ISOLATION_ENV = "AIEDU_LAB_ISOLATED_DB"
TOOL_NAMES = (
    "create_task",
    "upload_task_material",
    "get_action_receipt",
    "describe_executor",
    "get_generation_diagnostics",
    "update_task_input",
    "start_task",
    "research_and_import",
    "get_research_result",
    "import_research_report",
    "import_knowledge_batch",
    "get_knowledge_batch",
    "list_knowledge_assets",
    "search_knowledge",
    "knowledge_summary",
    "create_generation",
    "get_generation_status",
    "get_generation_result",
    "get_generation_logs",
    "cancel_generation",
    "list_generations",
    "import_external",
)
RESOURCE_URIS = (
    "ai-edu://capabilities",
    "ai-edu://build-info",
    "ai-edu://generation-modes",
    "ai-edu://tutorial-rubric",
    "ai-edu://exercise-rubric",
    "ai-edu://task-schema",
    "ai-edu://research-schema",
)
ERROR_CATEGORIES = (
    "INVALID_ARGUMENT",
    "NOT_FOUND",
    "CONFLICT",
    "IDEMPOTENCY_CONFLICT",
    "UNSUPPORTED_CAPABILITY",
    "RATE_LIMITED",
    "UPSTREAM_UNAVAILABLE",
    "UPSTREAM_TIMEOUT",
    "CANCELLED",
    "INTERNAL",
)

_init_lock = threading.RLock()
_initialized = False
_worker_lock = threading.RLock()
_worker_thread: threading.Thread | None = None
_worker_stop: threading.Event | None = None

_STAGE_PRIORITY = (
    "optimizing",
    "verifying",
    "repairing",
    "checking",
    "generating",
    "researching",
    "planning",
    "importing",
)
_ACTIVE_STAGE_VALUES = {"running", "in_progress", "starting", "authorized"}
_SECRET_TEXT = re.compile(r"(?i)(sk-[a-z0-9_-]{8,}|bearer\s+[a-z0-9._~+/=-]+|api[_ -]?key\s*[:=]\s*\S+)")


IdempotencyKey = Annotated[str, Field(min_length=1, max_length=128)]
NonEmptyText = Annotated[str, Field(min_length=1)]
TitleText = Annotated[str, Field(min_length=1, max_length=200)]
FilenameText = Annotated[str, Field(min_length=1, max_length=255)]


class ToolErrorPayload(TypedDict, closed=True):
    category: str
    code: str
    status: int
    message: str
    retryable: bool
    details: dict[str, Any]


class ExecutorResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    descriptor: NotRequired[dict[str, Any]]


class ReadResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    diagnostic: NotRequired[dict[str, Any]]
    instance_id: NotRequired[str]
    task_id: NotRequired[str]
    found: NotRequired[bool]
    source_id: NotRequired[str]
    size: NotRequired[int]
    raw_hash: NotRequired[str]
    extraction_status: NotRequired[str]


class UploadResult(ReadResult, closed=True):
    revision: NotRequired[int]
    extracted_hash: NotRequired[str]
    extractor_version: NotRequired[str]
    encoding: NotRequired[str]
    permissions: NotRequired[str]
    chunks: NotRequired[list[dict[str, Any]]]
    split_policy: NotRequired[str]
    material_injection_policy: NotRequired[str]
    source_segments: NotRequired[list[dict[str, Any]]]
    memory_limiter: NotRequired[Any]
    coverage: NotRequired[dict[str, Any]]
    policy_version: NotRequired[str]
    source_format: NotRequired[str]
    converter_version: NotRequired[str]
    warnings: NotRequired[list[Any]]
    assets: NotRequired[list[Any]]
    converted_markdown_hash: NotRequired[str]
    conversion_policy: NotRequired[dict[str, Any]]


class CreateTaskResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    task_id: NotRequired[str]
    input_revision: NotRequired[int]
    context_hash: NotRequired[str]
    task_state: NotRequired[str]
    conflicts: NotRequired[list[dict[str, Any]]]


class StartTaskResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    task_id: NotRequired[str]
    run_id: NotRequired[str | None]
    root_job_id: NotRequired[str | None]
    snapshot_url: NotRequired[str | None]
    status: NotRequired[str | None]
    stage: NotRequired[str | None]
    input_revision: NotRequired[int]
    context_hash: NotRequired[str]
    state_revision: NotRequired[int]
    background_dispatch: NotRequired[dict[str, Any]]
    status_detail: NotRequired[dict[str, Any]]


class ResearchStartResult(StartTaskResult, closed=True):
    research_pipeline_version: NotRequired[str]
    research_request: NotRequired[dict[str, Any]]


class ResearchResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    available: NotRequired[bool]
    task_id: NotRequired[str]
    run_id: NotRequired[str]
    status: NotRequired[str]
    stage: NotRequired[str]
    research_result: NotRequired[dict[str, Any] | None]
    research_reports: NotRequired[list[dict[str, Any]]]
    research_bundle: NotRequired[dict[str, Any] | None]
    research_registration: NotRequired[dict[str, Any] | None]
    research_limitations: NotRequired[list[Any]]
    research_artifacts: NotRequired[dict[str, Any]]
    report_ids: NotRequired[list[str]]


class ResearchImportResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    idempotency_key_hash: NotRequired[str]
    idempotency_basis: NotRequired[str]
    report_ids: NotRequired[list[str]]
    reports: NotRequired[list[dict[str, Any]]]
    asset_ids: NotRequired[list[str]]
    asset_refs: NotRequired[list[dict[str, Any]]]
    source_ids: NotRequired[list[str]]
    evidence_ids: NotRequired[list[str]]
    count: NotRequired[int]


class KnowledgeBatchImportResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    id: NotRequired[str]
    filename: NotRequired[str]
    domain_key: NotRequired[str]
    branch: NotRequired[str]
    learner: NotRequired[str]
    status: NotRequired[str]
    source_hash: NotRequired[str]
    created_at: NotRequired[str]
    counts: NotRequired[dict[str, int]]
    source_identity: NotRequired[dict[str, Any]]
    duplicate: NotRequired[bool]
    analysis: NotRequired[str]
    idempotency_key_hash: NotRequired[str]
    source_text: NotRequired[str]
    questions: NotRequired[list[dict[str, Any]]]
    jobs: NotRequired[list[dict[str, Any]]]
    job: NotRequired[dict[str, Any] | None]


class KnowledgeBatchResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    batch: NotRequired[dict[str, Any]]


class KnowledgeResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    items: NotRequired[list[dict[str, Any]]]
    total: NotRequired[int]
    limit: NotRequired[int]
    offset: NotRequired[int]
    query: NotRequired[str]
    query_mode: NotRequired[str]
    legacy_included: NotRequired[bool]
    limitations: NotRequired[list[Any]]
    read_only: NotRequired[bool]
    calibration_status: NotRequired[str]
    professional_certification: NotRequired[bool]


class KnowledgeSummaryResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    sources: NotRequired[int]
    evidence: NotRequired[int]
    assets: NotRequired[int]
    asset_versions: NotRequired[int]
    reports: NotRequired[int]
    conflicts: NotRequired[int]
    legacy_projection_count: NotRequired[int]
    by_asset_type: NotRequired[dict[str, int]]
    by_version_status: NotRequired[dict[str, int]]
    fts_available: NotRequired[bool]
    read_only: NotRequired[bool]
    calibration_status: NotRequired[str]
    professional_certification: NotRequired[bool]


class CreateGenerationResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    task_id: NotRequired[str]
    run_id: NotRequired[str | None]
    root_job_id: NotRequired[str | None]
    snapshot_url: NotRequired[str | None]
    mode: NotRequired[str]
    status: NotRequired[str | None]
    stage: NotRequired[str | None]
    background_dispatch: NotRequired[dict[str, Any]]
    status_detail: NotRequired[dict[str, Any]]


class GenerationStatusResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    task_id: NotRequired[str]
    run_id: NotRequired[str | None]
    root_job_id: NotRequired[str | int]
    status: NotRequired[str]
    task_state: NotRequired[str | None]
    stage: NotRequired[str]
    stages: NotRequired[dict[str, Any]]
    progress: NotRequired[int]
    state_revision: NotRequired[int]
    cancel_epoch: NotRequired[int]
    error_code: NotRequired[str | None]
    error_message: NotRequired[str | None]
    stop_reason: NotRequired[str | None]
    retry_count: NotRequired[int]
    tokens: NotRequired[dict[str, Any]]
    created_at: NotRequired[str]
    updated_at: NotRequired[str]


class GenerationResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    available: NotRequired[bool]
    reason: NotRequired[str]
    task_id: NotRequired[str]
    run_id: NotRequired[str]
    status: NotRequired[str]
    stage: NotRequired[str]
    error_code: NotRequired[str | None]
    artifact_id: NotRequired[str]
    version_id: NotRequired[str]
    version: NotRequired[int]
    markdown: NotRequired[str]
    documents: NotRequired[list[dict[str, Any]]]
    metadata: NotRequired[dict[str, Any]]
    quality: NotRequired[dict[str, Any]]
    warnings: NotRequired[list[Any]]


class GenerationLogsResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    run_id: NotRequired[str]
    task_id: NotRequired[str]
    events: NotRequired[list[dict[str, Any]]]
    cursor: NotRequired[int]
    limit: NotRequired[int]
    total: NotRequired[int]
    next_cursor: NotRequired[int | None]


class CancelGenerationResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    run_id: NotRequired[str]
    status: NotRequired[str]
    already_cancelled: NotRequired[bool]
    state_revision: NotRequired[int]
    cancel_epoch: NotRequired[int]
    state: NotRequired[str]
    version_id: NotRequired[str | None]
    checkpoint_hash: NotRequired[str]
    inflight_count: NotRequired[int]
    bundle_status: NotRequired[str]
    available_draft: NotRequired[bool]
    cancel_propagation: NotRequired[dict[str, Any]]


class ListGenerationsResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    items: NotRequired[list[dict[str, Any]]]
    cursor: NotRequired[int]
    limit: NotRequired[int]
    total: NotRequired[int]
    next_cursor: NotRequired[int | None]


class ImportExternalResult(TypedDict, closed=True):
    ok: bool
    error: NotRequired[ToolErrorPayload]
    task_id: NotRequired[str]
    run_id: NotRequired[str | None]
    artifact_id: NotRequired[str | None]
    version_id: NotRequired[str | None]
    status: NotRequired[str]
    stage: NotRequired[str]
    content_hash: NotRequired[str | None]
    source_hash: NotRequired[str]
    raw_hash: NotRequired[str]
    unit_count: NotRequired[int]
    import_path: NotRequired[str]
    idempotency_key_hash: NotRequired[str]
    quality: NotRequired[dict[str, Any] | None]


def _sqlite_file_identity(url: str) -> tuple[str, str] | None:
    """Return a normalized SQLite path identity without exposing credentials."""
    value = str(url or "").strip()
    if not value.startswith(("sqlite:///", "sqlite+pysqlite:///")) or ":///" not in value:
        return None
    raw = unquote(value.split(":///", 1)[1])
    if raw in {":memory:", ""} or raw.startswith("file::memory:"):
        return ("memory", ":memory:")
    if raw.startswith("file:"):
        return ("uri", raw)
    path = Path(raw)
    try:
        normalized = os.path.normcase(os.path.normpath(str(path.resolve(strict=False))))
    except OSError:
        normalized = os.path.normcase(os.path.normpath(str(path.absolute())))
    return ("file", normalized)


def _database_identity() -> dict[str, Any]:
    effective = str(settings.database_url or "")
    sqlite_identity = _sqlite_file_identity(effective)
    if sqlite_identity is not None:
        basis = {"backend": "sqlite", "identity": sqlite_identity[1]}
        backend = "sqlite"
    else:
        # Do not retain userinfo, query parameters or credentials in the build-info projection.
        try:
            parts = urlsplit(effective)
            backend = parts.scheme or "unknown"
            basis = {
                "backend": backend,
                "host": (parts.hostname or "").lower(),
                "port": parts.port,
                "path": parts.path,
            }
        except ValueError:
            backend = effective.split(":", 1)[0] if effective else "unknown"
            basis = {"backend": backend}
    return {
        "backend": backend,
        "identity_hash": hashlib.sha256(json.dumps(basis, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest(),
        "isolated": True,
    }


def _normalized_path(value: str | Path) -> str:
    candidate = Path(value).expanduser()
    try:
        resolved = candidate.resolve(strict=False)
    except OSError:
        resolved = candidate.absolute()
    return os.path.normcase(os.path.normpath(str(resolved)))


def _path_is_within(path: str | Path, root: str | Path) -> bool:
    try:
        return os.path.commonpath([_normalized_path(path), _normalized_path(root)]) == _normalized_path(root)
    except ValueError:
        return False


def _path_identity(payload: dict[str, Any]) -> dict[str, Any]:
    identity = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {"identity_hash": identity, "isolated": True}


def _storage_identity(name: str, value: str | Path) -> dict[str, Any]:
    return {name: _path_identity({"kind": name, "path": _normalized_path(value)})}


def _instance_id() -> str:
    value = os.getenv("AIEDU_INSTANCE_ID", "").strip()
    if not value:
        raise DomainError(
            "LAB_ISOLATION_INSTANCE_ID_REQUIRED",
            403,
            required_env="AIEDU_INSTANCE_ID",
            reason="Every Lab MCP process must declare a stable unique instance id.",
        )
    if len(value) > 128 or any(ord(char) < 32 for char in value):
        raise DomainError("LAB_ISOLATION_INSTANCE_ID_INVALID", 422, required_env="AIEDU_INSTANCE_ID")
    return value


def _validate_isolated_storage(env_name: str, setting_name: str, label: str) -> str:
    explicit = os.getenv(env_name, "").strip()
    if not explicit:
        raise DomainError(
            f"LAB_ISOLATION_{label}_REQUIRED",
            403,
            required_env=env_name,
            reason="Lab MCP storage paths must be explicit and separate from AI Edu production data.",
        )
    effective = _normalized_path(getattr(settings, setting_name))
    declared = _normalized_path(explicit)
    if effective != declared:
        raise DomainError(
            f"LAB_ISOLATION_{label}_MISMATCH",
            403,
            required_env=env_name,
            reason="The explicit storage path does not match the path loaded by the AI Edu process.",
        )
    if _path_is_within(declared, settings.private_root):
        raise DomainError(
            f"LAB_ISOLATION_{label}_PRODUCTION_DIR_FORBIDDEN",
            403,
            required_env=env_name,
            reason="Lab MCP storage must not use the AI Edu production data root.",
        )
    return declared


def _validate_isolated_database() -> None:
    """Fail closed unless all Lab-owned state is explicitly isolated."""
    _instance_id()
    if os.getenv(LAB_ISOLATION_ENV, "").strip() != "1":
        raise DomainError(
            "LAB_ISOLATION_REQUIRED",
            403,
            required_env=f"{LAB_ISOLATION_ENV}=1",
            reason="Lab MCP instances must explicitly bind to an isolated AI Edu database.",
        )
    explicit_url = os.getenv("DATABASE_URL", "").strip()
    if not explicit_url:
        raise DomainError(
            "LAB_ISOLATION_DATABASE_URL_REQUIRED",
            403,
            required_env="DATABASE_URL",
            reason="The default AI Edu database URL is forbidden for Lab MCP.",
        )
    production_path = _normalized_path(settings.private_root / "aiedu.db")
    effective = _sqlite_file_identity(settings.database_url)
    explicit = _sqlite_file_identity(explicit_url)
    if effective is not None and explicit is not None and effective != explicit:
        raise DomainError(
            "LAB_ISOLATION_DATABASE_URL_MISMATCH",
            403,
            required_env="DATABASE_URL",
            reason="The explicit database URL does not match the database loaded by the AI Edu process.",
        )
    if effective is None and explicit is None and str(settings.database_url).strip() != explicit_url:
        raise DomainError(
            "LAB_ISOLATION_DATABASE_URL_MISMATCH",
            403,
            required_env="DATABASE_URL",
            reason="The explicit database URL does not match the database loaded by the AI Edu process.",
        )
    if effective is not None and effective[0] == "file" and effective[1] == production_path:
        raise DomainError("LAB_ISOLATION_PRODUCTION_DB_FORBIDDEN", 403, database_identity="production_default")
    if explicit is not None and explicit[0] == "file" and explicit[1] == production_path:
        raise DomainError("LAB_ISOLATION_PRODUCTION_DB_FORBIDDEN", 403, database_identity="production_default")
    blob_dir = _validate_isolated_storage("AIEDU_BLOB_DIR", "v2_blob_dir", "BLOB_DIR")
    export_dir = _validate_isolated_storage("AIEDU_EXPORT_DIR", "v2_export_dir", "EXPORT_DIR")
    if blob_dir == export_dir:
        raise DomainError(
            "LAB_ISOLATION_STORAGE_PATHS_MUST_DIFFER",
            403,
            required_env="AIEDU_BLOB_DIR,AIEDU_EXPORT_DIR",
        )


def _ensure_initialized() -> None:
    """Initialize the existing AI Edu schema once per server process."""
    global _initialized
    # Validate on every entry point: tests and operators may change environment
    # between imports, and an already-open process must never silently drift to
    # the production database.
    _validate_isolated_database()
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        init_db()
        _initialized = True


def _autostart_worker() -> bool:
    return os.getenv("AIEDU_MCP_AUTOSTART_WORKER", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def start_background_worker() -> dict[str, Any]:
    """Start the existing durable v2 dispatcher in this MCP process."""
    global _worker_thread, _worker_stop
    _ensure_initialized()
    with _worker_lock:
        if _worker_thread is not None and _worker_thread.is_alive():
            return {"started": False, "state": "running", "thread": _worker_thread.name}
        _worker_stop = threading.Event()
        _worker_thread = threading.Thread(
            target=dispatcher,
            args=(_worker_stop,),
            name="aiedu-mcp-dispatcher",
            daemon=True,
        )
        _worker_thread.start()
        return {"started": True, "state": "running", "thread": _worker_thread.name}


def stop_background_worker(timeout: float = 2.0) -> None:
    """Stop this adapter's dispatcher without touching the AI Edu database."""
    global _worker_thread, _worker_stop
    with _worker_lock:
        thread, stop = _worker_thread, _worker_stop
        _worker_thread = None
        _worker_stop = None
    if stop is not None:
        stop.set()
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout)


def _detached_worker_enabled() -> bool:
    return os.getenv("AIEDU_MCP_DETACHED_WORKER", "0").strip().lower() in {"1", "true", "yes", "on"}


def start_detached_worker() -> dict[str, Any]:
    """Start a separate dispatcher process that survives this stdio server session."""
    _ensure_initialized()
    cwd = Path(__file__).resolve().parents[2]
    command = [sys.executable, "-m", "integrations.mcp.worker"]
    base = {
        "cwd": str(cwd),
        "env": os.environ.copy(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | 0x01000000
    try:
        process = subprocess.Popen(command, creationflags=creationflags, **base)
    except OSError:
        if os.name != "nt":
            raise
        process = subprocess.Popen(
            command,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS,
            **base,
        )
    return {"started": True, "state": "running", "mode": "detached", "pid": process.pid}


def _maybe_start_background_worker() -> dict[str, Any]:
    if not _autostart_worker():
        return {"started": False, "state": "disabled", "thread": None}
    if _detached_worker_enabled():
        return start_detached_worker()
    return start_background_worker()


@asynccontextmanager
async def _lifespan(_: MCPServer):
    _ensure_initialized()
    _maybe_start_background_worker()
    try:
        yield
    finally:
        stop_background_worker()


atexit.register(stop_background_worker)


def _redact(value: Any, *, depth: int = 0) -> Any:
    """Keep structured error details while removing obvious credentials."""
    if depth > 5:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(token in lowered for token in ("api_key", "token", "secret", "password", "authorization")):
                result[str(key)] = "[REDACTED]"
            else:
                result[str(key)] = _redact(item, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [_redact(item, depth=depth + 1) for item in value[:200]]
    if isinstance(value, str):
        return _SECRET_TEXT.sub("[REDACTED]", value[:2000])
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:2000]


def _error_category(code: str, status: int) -> str:
    if code == "IDEMPOTENCY_CONFLICT":
        return "IDEMPOTENCY_CONFLICT"
    if code == "INTERNAL":
        return "INTERNAL"
    if code.startswith("LAB_ISOLATION"):
        return "UNSUPPORTED_CAPABILITY"
    if code == "INVALID_ARGUMENT" or status in {413, 422}:
        return "INVALID_ARGUMENT"
    if code.endswith("NOT_FOUND") or status == 404:
        return "NOT_FOUND"
    if code in {"PAID_RUN_NOT_AUTHORIZED", "UNSUPPORTED_CAPABILITY"}:
        return "UNSUPPORTED_CAPABILITY"
    if "RATE_LIMIT" in code or status == 429:
        return "RATE_LIMITED"
    if "TIMEOUT" in code:
        return "UPSTREAM_TIMEOUT"
    if "CANCEL" in code:
        return "CANCELLED"
    if status >= 500:
        return "UPSTREAM_UNAVAILABLE"
    return "CONFLICT"


def _error_payload(code: str, *, status: int = 409, details: dict[str, Any] | None = None) -> dict[str, Any]:
    category = _error_category(code, status)
    return {
        "ok": False,
        "error": {
            "category": category,
            "code": code,
            "status": status,
            "message": code,
            "retryable": category in {"RATE_LIMITED", "UPSTREAM_UNAVAILABLE", "UPSTREAM_TIMEOUT"}
            or code in {"RESOURCE_BACKPRESSURE", "FIFO_WAIT", "REVISION_STALE"},
            "details": _redact(details or {}),
        },
    }


def _guard(fn):
    """Convert deterministic backend failures into stable MCP result dictionaries."""

    @wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except DomainError as exc:
            return _error_payload(exc.code, status=exc.status, details=exc.details)
        except ValidationError as exc:
            return _error_payload(
                "INVALID_ARGUMENT",
                status=422,
                details={"errors": exc.errors(include_url=False, include_input=False)},
            )
        except (ValueError, TypeError) as exc:
            return _error_payload("INVALID_ARGUMENT", status=422, details={"type": type(exc).__name__})
        except Exception:
            logger.exception("MCP tool failed: %s", fn.__name__)
            return _error_payload("INTERNAL", status=500)

    return wrapped


def _idempotency_key(value: str) -> str:
    key = str(value or "").strip()
    if not key or len(key) > 128 or any(ord(char) < 32 for char in key):
        raise DomainError("INVALID_ARGUMENT", 422, field="idempotency_key")
    return key


def _safe_filename(value: str) -> str:
    filename = PurePath(str(value or "").replace("\\", "/")).name.strip()
    if not filename or any(ord(char) < 32 for char in filename):
        raise DomainError("INVALID_ARGUMENT", 422, field="filename")
    if len(filename) > 255:
        raise DomainError("INVALID_ARGUMENT", 422, field="filename", reason="too_long")
    return filename



def _external_import_service_key(key: str) -> str:
    # The backend appends a fixed suffix to its action key. Hashing keeps the
    # deterministic replay key within the database column bound.
    return "mcp-ext:" + sha(key)


def _external_import_request_hash(filename: str, content: str) -> str:
    return digest(
        {
            "method_version": external_imports.METHOD_VERSION,
            "raw_hash": sha(content.encode("utf-8")),
            "filename": filename,
            "asset_hashes": [],
        }
    )


def _external_import_replay(service_key: str, filename: str, content: str) -> dict[str, Any] | None:
    action_key = service_key + ":external-import"
    expected_hash = _external_import_request_hash(filename, content)
    with SessionLocal() as db:
        obj = db.query(GenerationJob).filter_by(action_key=action_key).first()
        if obj is None:
            return None
        if obj.request_hash != expected_hash:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT",
                409,
                action="import_external",
                idempotency_key_hash=sha(service_key),
            )
        task = db.get(LearningGoal, obj.goal_id)
        state = load(task.task_state_json) if task is not None else {}
        prior = state.get("external_import") if isinstance(state.get("external_import"), dict) else {}
        response = prior.get("response") if prior.get("request_hash") == expected_hash else None
        if isinstance(response, dict) and response.get("version_id"):
            return response
        raise DomainError(
            "EXTERNAL_IMPORT_INCOMPLETE",
            409,
            run_id=obj.run_id,
            reason="A matching import exists but did not complete; inspect the run before retrying.",
        )


def _task_start_payload(
    *,
    raw_input: str,
    title: str,
    mode: Literal["demo", "configured"],
    domain_key: str,
    branch: str,
    runtime_target: str,
    difficulty_mode: str,
    difficulty_note: str,
    operation: Literal["generate", "knowledge_analysis", "benchmark_build"],
    generation_scope: Literal["focused", "system"] | None,
    hard_constraints: list[str] | None,
    material_ids: list[str] | None,
    requested_artifacts: list[str] | None,
    spec_bindings: list[dict[str, Any]] | None,
    subject_bindings: list[dict[str, Any]] | None,
    execution_policy: dict[str, Any] | None,
    knowledge: dict[str, Any] | None,
    research_request: dict[str, Any] | None,
    import_profile_refs: list[dict[str, Any]] | None,
) -> TaskStart:
    value: dict[str, Any] = {
        "raw_input": raw_input,
        "title": title,
        "mode": mode,
        "domain_key": domain_key,
        "branch": branch,
        "runtime_target": runtime_target,
        "difficulty_mode": difficulty_mode,
        "difficulty_note": difficulty_note,
        "operation": operation,
    }
    optional = {
        "generation_scope": generation_scope,
        "hard_constraints": hard_constraints,
        "material_ids": material_ids,
        "requested_artifacts": requested_artifacts,
        "spec_bindings": spec_bindings,
        "subject_bindings": subject_bindings,
        "execution_policy": execution_policy,
        "knowledge": knowledge,
        "research_request": research_request,
        "import_profile_refs": import_profile_refs,
    }
    value.update({key: item for key, item in optional.items() if item is not None})
    return TaskStart.model_validate(value)


def _task_input_payload(
    *,
    raw_input: str,
    title: str,
    domain_key: str,
    branch: str,
    runtime_target: str,
    difficulty_mode: str,
    difficulty_note: str,
    operation: Literal["generate", "knowledge_analysis", "benchmark_build"],
    generation_scope: Literal["focused", "system"] | None,
    hard_constraints: list[str] | None,
    material_ids: list[str] | None,
    requested_artifacts: list[str] | None,
    spec_bindings: list[dict[str, Any]] | None,
    subject_bindings: list[dict[str, Any]] | None,
    execution_policy: dict[str, Any] | None,
    knowledge: dict[str, Any] | None,
    research_request: dict[str, Any] | None,
    import_profile_refs: list[dict[str, Any]] | None,
) -> TaskInput:
    value: dict[str, Any] = {
        "raw_input": raw_input,
        "title": title,
        "domain_key": domain_key,
        "branch": branch,
        "runtime_target": runtime_target,
        "difficulty_mode": difficulty_mode,
        "difficulty_note": difficulty_note,
        "operation": operation,
    }
    optional = {
        "generation_scope": generation_scope,
        "hard_constraints": hard_constraints,
        "material_ids": material_ids,
        "requested_artifacts": requested_artifacts,
        "spec_bindings": spec_bindings,
        "subject_bindings": subject_bindings,
        "execution_policy": execution_policy,
        "knowledge": knowledge,
        "research_request": research_request,
        "import_profile_refs": import_profile_refs,
    }
    value.update({key: item for key, item in optional.items() if item is not None})
    return TaskInput.model_validate(value)


def _status_after_task_start(task_id: str, run_id: str | None) -> dict[str, Any]:
    with SessionLocal() as db:
        task = db.get(LearningGoal, task_id)
        if run_id:
            obj = _job_for(db, run_id=run_id)
            return _status_payload(obj, task)
        state = load(task.task_state_json) if task is not None else {}
        return {
            "task_id": task_id,
            "run_id": None,
            "status": state.get("task_state", "awaiting_input"),
            "task_state": state.get("task_state", "awaiting_input"),
            "stage": state.get("task_state", "awaiting_input"),
        }


def _job_for(db, *, task_id: str | None = None, run_id: str | None = None) -> GenerationJob:
    if run_id:
        obj = db.query(GenerationJob).filter_by(run_id=run_id, job_type="task_v2").first()
        if obj is None:
            raise DomainError("RUN_NOT_FOUND", 404)
        return obj
    if task_id:
        obj = (
            db.query(GenerationJob)
            .filter_by(goal_id=task_id, job_type="task_v2")
            .order_by(desc(GenerationJob.created_at), desc(GenerationJob.id))
            .first()
        )
        if obj is None:
            raise DomainError("RUN_NOT_FOUND", 404)
        return obj
    raise DomainError("INVALID_ARGUMENT", 422, field="task_id_or_run_id")


def _current_stage(status: str, state: dict[str, Any]) -> str:
    stages = state.get("stages") if isinstance(state.get("stages"), dict) else {}
    for stage in _STAGE_PRIORITY:
        if stages.get(stage) in _ACTIVE_STAGE_VALUES:
            return stage
    for stage in _STAGE_PRIORITY:
        if stages.get(stage) in {"done", "deterministic_only", "stopped"}:
            return stage
    for stage in reversed(_STAGE_PRIORITY):
        if stage in stages:
            if status in {"paused", "interrupted", "failed"} and stages[stage] not in {"done", "not_applicable", "not_run"}:
                return stage
            if stages[stage] in {"done", "not_applicable", "not_run", "deterministic_only", "stopped"}:
                return stage
    return status or "unknown"


def _status_payload(obj: GenerationJob, task: LearningGoal | None = None) -> dict[str, Any]:
    state = load(obj.state_json)
    status = obj.status or "unknown"
    error_code = obj.error_code or state.get("stop_reason")
    error_message = _redact(obj.error_message or "") if obj.error_message else ""
    return {
        "task_id": obj.goal_id,
        "run_id": obj.run_id,
        "root_job_id": obj.root_job_id or obj.id,
        "status": status,
        "task_state": load(task.task_state_json).get("task_state") if task is not None else None,
        "stage": _current_stage(status, state),
        "stages": _redact(state.get("stages") or {}),
        "progress": int(obj.progress or 0),
        "state_revision": int(obj.state_revision or 0),
        "cancel_epoch": int(obj.cancel_epoch or 0),
        "error_code": error_code or None,
        "error_message": error_message or None,
        "stop_reason": state.get("stop_reason"),
        "retry_count": int(obj.retry_count or 0),
        "tokens": {
            "prompt": int(obj.prompt_tokens or 0),
            "completion": int(obj.completion_tokens or 0),
            "total": int(obj.total_tokens or 0),
            "source": obj.usage_source or None,
        },
        "created_at": obj.created_at,
        "updated_at": obj.updated_at,
    }


def _parse_json(value: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _render_documents(version: TutorialVersion) -> tuple[list[dict[str, Any]], str]:
    content = materialize(version)
    selected = list(project_units(content.get("units", [])))
    targets: dict[str, str] = {}
    sanitized: dict[str, str] = {}
    for unit in selected:
        body, _ = safe_markdown(str(unit.get("body") or ""), targets, "text")
        sanitized[unit["file_id"]] = body.replace("\r\n", "\n").replace("\r", "\n")

    def render(rows: list[dict[str, Any]]) -> str:
        body = "\n\n".join(sanitized[row["file_id"]] for row in rows).replace("\r\n", "\n").replace("\r", "\n")
        return normalize_answer_heading_gap(body)

    answer_rows = [unit for unit in selected if unit["artifact_role"] == "answer"]
    main_rows = [unit for unit in selected if unit["artifact_role"] != "answer"]
    primary_rows = main_rows or ([] if answer_rows else selected)
    main = render(primary_rows)
    ended = document_end_answers(primary_rows)
    if ended:
        answer_text, _ = safe_markdown(ended, targets, "text")
        main = normalize_answer_heading_gap(main + "\n\n" + answer_text)
    answers = render(answer_rows) if answer_rows else ""
    documents = []
    if primary_rows:
        documents.append({"file_id": "main", "artifact_role": "document", "markdown": main, "sha256": sha(main)})
    if answer_rows:
        documents.append({"file_id": "answers", "artifact_role": "answer", "markdown": answers, "sha256": sha(answers)})
    if not documents and main:
        documents.append({"file_id": "main", "artifact_role": "document", "markdown": main, "sha256": sha(main)})
    combined = "\n\n".join(item["markdown"] for item in documents if item["markdown"])
    return documents, combined


server = MCPServer(
    name="aiedu",
    title="AI Edu MCP",
    version=MCP_SDK_VERSION,
    description="Versioned MCP adapter over isolated AI Edu v2 task, research, knowledge and external-import services.",
    instructions=(
        "Read ai-edu://capabilities, ai-edu://build-info and the rubric/research schemas first. "
        "For a staged workflow, call create_task, review conflicts/context_hash, then start_task with the exact revision and hash. "
        "research_and_import starts the real AI Edu generate pipeline with research_request.enabled=true; its research reports are registered into the knowledge base by the existing pipeline. "
        "Read research state with get_research_result; import stored or complete reports with import_research_report; use the three knowledge read tools for retrieval. "
        "Poll get_generation_status and retrieve immutable output with get_generation_result. "
        "This server only runs against an explicitly isolated AI Edu database and never modifies AI Edu normal generation logic. "
        "Send quality-approved final Markdown to import_external only after the Lab gate passes."
    ),
    lifespan=_lifespan,
    debug=False,
    log_level="INFO",
)


@server.tool(
    name="create_task",
    description="Idempotently create an AI Edu task and freeze its input context without starting a run.",
    structured_output=True,
)
@_guard
def create_task(
    idempotency_key: IdempotencyKey,
    raw_input: NonEmptyText,
    title: TitleText = "新学习任务",
    domain_key: str = "general",
    branch: str = "",
    runtime_target: str = "",
    difficulty_mode: str = "",
    difficulty_note: str = "",
    operation: Literal["generate", "knowledge_analysis", "benchmark_build"] = "generate",
    generation_scope: Literal["focused", "system"] | None = None,
    hard_constraints: list[str] | None = None,
    material_ids: list[str] | None = None,
    requested_artifacts: list[str] | None = None,
    spec_bindings: list[SpecBinding] | None = None,
    subject_bindings: list[SubjectBinding] | None = None,
    execution_policy: dict[str, Any] | None = None,
    knowledge: KnowledgeRequest | None = None,
    research_request: ResearchRequest | None = None,
    import_profile_refs: list[ImportProfileRef] | None = None,
) -> CreateTaskResult:
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    payload = _task_input_payload(
        raw_input=raw_input,
        title=title,
        domain_key=domain_key,
        branch=branch,
        runtime_target=runtime_target,
        difficulty_mode=difficulty_mode,
        difficulty_note=difficulty_note,
        operation=operation,
        generation_scope=generation_scope,
        hard_constraints=hard_constraints,
        material_ids=material_ids,
        requested_artifacts=requested_artifacts,
        spec_bindings=spec_bindings,
        subject_bindings=subject_bindings,
        execution_policy=execution_policy,
        knowledge=knowledge,
        research_request=research_request,
        import_profile_refs=import_profile_refs,
    )
    created = tasks.create_task(payload, key)
    return {
        "ok": True,
        "task_id": created["task_id"],
        "input_revision": created["input_revision"],
        "context_hash": created["context_hash"],
        "task_state": created["task_state"],
        "conflicts": created.get("conflicts", []),
    }


def _upload_hash(task_id, revision, filename, raw_hash):
    return digest(dict(task_id=task_id, raw_hash=raw_hash, filename=filename, revision=revision))


def _upload_receipt(state, key, request_hash):
    record = state.get("receipts", {}).get(key)
    if record and record.get("action_kind") != "upload_material":
        raise DomainError("IDEMPOTENCY_CONFLICT")
    return tasks.receipt(state, key, request_hash)


def _check_instance(instance_id):
    _ensure_initialized()
    if instance_id != _instance_id():
        raise DomainError("INSTANCE_MISMATCH", 403)


@server.tool(name="describe_executor", structured_output=True)
@_guard
def describe_executor(instance_id: NonEmptyText,
                      channel: Literal["codex", "workbuddy", "zcode"]) -> ExecutorResult:
    """Return lab.executor.v1 without triggering authorization or execution."""
    _check_instance(instance_id)
    from app.v2.subscriptions import describe_executor as describe
    return {"ok": True, "descriptor": describe(channel)}


@server.tool(name="get_action_receipt", structured_output=True)
@_guard
def get_action_receipt(instance_id: NonEmptyText, task_id: NonEmptyText, idempotency_key: IdempotencyKey,
                       expected_revision: Annotated[int, Field(ge=0)], filename: FilenameText,
                       raw_hash: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]) -> ReadResult:
    """Read a matching upload receipt without ingesting or advancing a draft."""
    _check_instance(instance_id)
    with SessionLocal() as db:
        state = load(tasks.goal(db, task_id).task_state_json)
        prior = _upload_receipt(state, _idempotency_key(idempotency_key),
                                _upload_hash(task_id, expected_revision, filename, raw_hash))
        response = dict(ok=True, found=bool(prior), task_id=task_id, instance_id=instance_id)
        if prior:
            response.update({k: prior[k] for k in ("source_id","raw_hash","size","extraction_status")})
        return response


@server.tool(name="get_generation_diagnostics", structured_output=True)
@_guard
def get_generation_diagnostics(instance_id: NonEmptyText, task_id: NonEmptyText,
                               run_id: NonEmptyText) -> ReadResult:
    """Read generation_diagnostics.v1 for this isolated task and run."""
    _check_instance(instance_id)
    from app.v2.generation_diagnostics import diagnostic
    return {"ok": True, "diagnostic": diagnostic(instance_id, task_id, run_id)}


@server.tool(
    name="upload_task_material",
    description="Idempotently upload one UTF-8 text/Markdown/PDF/DOCX/PPTX/EPUB material into an isolated AI Edu task before confirmation.",
    structured_output=True,
)
@_guard
def upload_task_material(
    idempotency_key: IdempotencyKey,
    task_id: NonEmptyText,
    expected_revision: Annotated[int, Field(ge=0)],
    filename: FilenameText,
    content_base64: NonEmptyText,
) -> UploadResult:
    """Upload material bytes without exposing the MCP caller to a file path.

    The service layer remains authoritative for parsing, resource admission,
    extraction metadata and immutable blob storage.  The tool only decodes the
    bounded base64 payload and persists the same material rows/receipt that the
    HTTP upload endpoint persists.
    """
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    from pathlib import PurePath
    from app.v2.materials import ingest, resource_policy
    if "\x00" in filename or any(ord(char) < 32 for char in filename):
        raise DomainError("INVALID_MATERIAL_FILENAME", 422, filename=filename)
    suffix = PurePath(filename).suffix.lower()
    if "/" in filename or "\\" in filename or suffix not in {".txt", ".md", ".csv", ".markdown", ".pdf", ".docx", ".pptx", ".epub"}:
        raise DomainError("UNSUPPORTED_MATERIAL_TYPE", 422, filename=filename)
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except (ValueError, TypeError):
        raise DomainError("INVALID_MATERIAL_ENCODING", 422) from None
    request_hash = _upload_hash(task_id, expected_revision, filename, sha(raw))
    with SessionLocal() as db:
        before = tasks.goal(db, task_id)
        prior = _upload_receipt(load(before.task_state_json), key, request_hash)
        if prior:
            return {"ok": True, **prior}
        if before.input_revision != expected_revision:
            raise DomainError("CONTEXT_STALE", current_revision=before.input_revision)
    result = ingest(io.BytesIO(raw), resource_policy(), filename=filename)
    if result["raw_hash"] != sha(raw):
        raise DomainError("UPLOAD_HASH_MISMATCH")
    with write() as db:
        obj = tasks.goal(db, task_id)
        state = load(obj.task_state_json)
        prior = _upload_receipt(state, key, request_hash)
        if prior:
            return {"ok": True, **prior}
        if obj.input_revision != expected_revision:
            raise DomainError("CONTEXT_STALE", current_revision=obj.input_revision)
        if db.query(GenerationJob).filter(GenerationJob.goal_id == task_id, GenerationJob.status.in_(["running", "queued"])).first():
            raise DomainError("ACTIVE_RUN")
        db.add(GoalMaterial(
            id=result["source_id"], goal_id=task_id, filename=filename, size=result["size"],
            status="ready", extract_status="ok", raw_hash=result["raw_hash"],
            extracted_hash=result["extracted_hash"], extractor_version=result["extractor_version"],
            manifest_json=dump(result),
        ))
        tasks.remember(state, key, request_hash, result, "upload_material")
        obj.task_state_json = dump(state)
    return {"ok": True, **result}


@server.tool(
    name="update_task_input",
    description="Idempotently patch a task input and material bindings while it is still a draft.",
    structured_output=True,
)
@_guard
def update_task_input(
    idempotency_key: IdempotencyKey,
    task_id: NonEmptyText,
    expected_revision: Annotated[int, Field(ge=0)],
    input_data: dict[str, Any],
) -> CreateTaskResult:
    """Patch a task using the same TaskInput/InputPatch contract as `/api/v2`."""
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    try:
        payload = InputPatch(expected_revision=expected_revision, input=TaskInput.model_validate(input_data))
    except ValidationError as exc:
        raise DomainError("INVALID_ARGUMENT", 422, validation_errors=exc.errors(include_url=False)) from None
    return {"ok": True, **tasks.mutate_input(task_id, payload, key)}


@server.tool(
    name="start_task",
    description="Confirm an existing task when needed, start its durable run and dispatch the existing AI Edu worker.",
    structured_output=True,
)
@_guard
def start_task(
    idempotency_key: IdempotencyKey,
    task_id: NonEmptyText,
    expected_revision: Annotated[int, Field(ge=0)],
    context_hash: NonEmptyText,
    mode: Literal["demo", "configured"] = "configured",
) -> StartTaskResult:
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    with SessionLocal() as db:
        task = db.get(LearningGoal, task_id)
        if task is None:
            raise DomainError("TASK_NOT_FOUND", 404, task_id=task_id)
        state = load(task.task_state_json)
        current_hash = (state.get("context") or {}).get("context_hash")
        if task.input_revision != expected_revision or current_hash != context_hash:
            raise DomainError(
                "CONTEXT_STALE",
                409,
                current_revision=task.input_revision,
                current_context_hash=current_hash,
            )
        task_state = state.get("task_state")

    if task_state in {"draft", "awaiting_input"}:
        confirmation_key = "confirm:" + digest({"tool": "start_task", "idempotency_key": key})
        confirmed = tasks.mutate_input(
            task_id,
            Confirmation(expected_revision=expected_revision, context_hash=context_hash),
            confirmation_key,
            confirmation=True,
        )
        expected_revision = confirmed["input_revision"]
        context_hash = confirmed["context_hash"]

    started = tasks.start_run(
        task_id,
        StartRun(
            expected_revision=expected_revision,
            confirmed_context_hash=context_hash,
            mode=mode,
        ),
        "start:" + digest({"tool": "start_task", "idempotency_key": key}),
        automatic=True,
    )
    worker = _maybe_start_background_worker()
    status = _status_after_task_start(task_id, started.get("run_id"))
    return {
        "ok": True,
        "task_id": task_id,
        "run_id": started.get("run_id"),
        "root_job_id": started.get("root_job_id"),
        "snapshot_url": started.get("snapshot_url"),
        "status": status.get("status"),
        "stage": status.get("stage"),
        "input_revision": expected_revision,
        "context_hash": context_hash,
        "state_revision": started.get("state_revision", 0),
        "background_dispatch": worker,
        "status_detail": status,
    }


@server.tool(
    name="research_and_import",
    description=(
        "Start the real AI Edu task pipeline with research enabled. The existing research pipeline "
        "registers its Research Reports into the isolated knowledge base before content generation."
    ),
    structured_output=True,
)
@_guard
def research_and_import(
    idempotency_key: IdempotencyKey,
    raw_input: NonEmptyText,
    title: TitleText = "研究任务",
    mode: Literal["demo", "configured"] = "configured",
    domain_key: str = "general",
    branch: str = "",
    runtime_target: str = "",
    difficulty_mode: str = "",
    difficulty_note: str = "",
    requested_artifacts: list[str] | None = None,
    hard_constraints: list[str] | None = None,
    material_ids: list[str] | None = None,
    spec_bindings: list[SpecBinding] | None = None,
    subject_bindings: list[SubjectBinding] | None = None,
    execution_policy: dict[str, Any] | None = None,
    knowledge: KnowledgeRequest | None = None,
    research_requirements: list[str] | None = None,
    public_topic: dict[str, Any] | None = None,
) -> ResearchStartResult:
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    research_request = {
        "enabled": True,
        "requirements": list(research_requirements or []),
        "public_topic": dict(public_topic or {}),
    }
    payload = _task_start_payload(
        raw_input=raw_input,
        title=title,
        mode=mode,
        domain_key=domain_key,
        branch=branch,
        runtime_target=runtime_target,
        difficulty_mode=difficulty_mode,
        difficulty_note=difficulty_note,
        operation="generate",
        generation_scope=None,
        hard_constraints=hard_constraints,
        material_ids=material_ids,
        requested_artifacts=requested_artifacts,
        spec_bindings=spec_bindings,
        subject_bindings=subject_bindings,
        execution_policy=execution_policy,
        knowledge=knowledge,
        research_request=research_request,
        import_profile_refs=None,
    )
    started = tasks.task_start(payload, key)
    worker = _maybe_start_background_worker()
    status = _status_after_task_start(started["task_id"], started.get("run_id"))
    return {
        "ok": True,
        "task_id": started["task_id"],
        "run_id": started.get("run_id"),
        "root_job_id": started.get("root_job_id"),
        "snapshot_url": started.get("snapshot_url"),
        "status": status.get("status"),
        "stage": status.get("stage"),
        "research_pipeline_version": RESEARCH_PIPELINE_VERSION,
        "research_request": research_request,
        "background_dispatch": worker,
        "status_detail": status,
    }


@server.tool(
    name="get_research_result",
    description="Read research reports, registration receipts, bundle and stage artifacts for a task or run.",
    structured_output=True,
)
@_guard
def get_research_result(task_id: str | None = None, run_id: str | None = None) -> ResearchResult:
    _ensure_initialized()
    with SessionLocal() as db:
        obj = _job_for(db, task_id=task_id, run_id=run_id)
        state = load(obj.state_json)
        reports = state.get("research_reports") if isinstance(state.get("research_reports"), list) else []
        artifacts = state.get("research_artifacts") if isinstance(state.get("research_artifacts"), dict) else {}
        result = state.get("research_result") if isinstance(state.get("research_result"), dict) else None
        bundle = state.get("research_bundle") if isinstance(state.get("research_bundle"), dict) else None
        registration = state.get("research_registration") if isinstance(state.get("research_registration"), dict) else None
        return {
            "ok": True,
            "available": bool(reports or artifacts or result),
            "task_id": obj.goal_id,
            "run_id": obj.run_id,
            "status": obj.status,
            "stage": _current_stage(obj.status, state),
            "research_result": result,
            "research_reports": reports,
            "research_bundle": bundle,
            "research_registration": registration,
            "research_limitations": state.get("research_limitations", []),
            "research_artifacts": artifacts,
            "report_ids": [row.get("report_id") for row in reports if isinstance(row, dict) and row.get("report_id")],
        }


@server.tool(
    name="import_research_report",
    description=(
        "Register a complete Research Report, or every stored report for a run, into the knowledge base. "
        "Durable replay is keyed by report content hash; a reused report_id with different content is a conflict."
    ),
    structured_output=True,
)
@_guard
def import_research_report(
    idempotency_key: IdempotencyKey,
    report: ResearchReport | None = None,
    run_id: str | None = None,
    report_id: str | None = None,
    domain_keys: list[str] | None = None,
    scenes: list[str] | None = None,
) -> ResearchImportResult:
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    task_domain_key: str | None = None
    if report is not None:
        if isinstance(report, ResearchReport):
            candidate = report.model_dump()
        elif isinstance(report, dict):
            candidate = report
        else:
            raise DomainError("INVALID_ARGUMENT", 422, field="report")
        if run_id and candidate.get("run_id") and candidate.get("run_id") != run_id:
            raise DomainError("RESEARCH_REPORT_RUN_MISMATCH", 422, run_id=run_id)
        reports = [candidate]
    else:
        if not run_id:
            raise DomainError("INVALID_ARGUMENT", 422, field="report_or_run_id")
        with SessionLocal() as db:
            obj = _job_for(db, run_id=run_id)
            state = load(obj.state_json)
            task = db.get(LearningGoal, obj.goal_id)
            task_domain_key = (state.get("context") or {}).get("domain_key") if isinstance(state.get("context"), dict) else None
            stored = state.get("research_reports") if isinstance(state.get("research_reports"), list) else []
            reports = [row for row in stored if isinstance(row, dict)]
            if report_id:
                reports = [row for row in reports if row.get("report_id") == report_id]
                if not reports:
                    raise DomainError("RESEARCH_REPORT_NOT_FOUND", 404, report_id=report_id, run_id=run_id)
        if not reports:
            raise DomainError("RESEARCH_RESULT_NOT_READY", 409, run_id=run_id)

    receipts: list[dict[str, Any]] = []
    for item in reports:
        validated = ResearchReport.model_validate(item)
        with SessionLocal() as db:
            receipt = knowledge_base.register_research_report(
                db,
                validated,
                domain_keys=domain_keys or ([task_domain_key] if task_domain_key else None),
                scenes=scenes,
            )
        receipts.append(receipt)
    asset_refs = [ref for receipt in receipts for ref in receipt.get("asset_refs", []) if isinstance(ref, dict)]
    return {
        "ok": True,
        "idempotency_key_hash": sha(key),
        "idempotency_basis": "research_report_content_hash_with_report_id_conflict",
        "report_ids": list(dict.fromkeys(receipt.get("report_id") for receipt in receipts if receipt.get("report_id"))),
        "reports": receipts,
        "asset_ids": sorted({ref.get("asset_id") for ref in asset_refs if ref.get("asset_id")}),
        "asset_refs": asset_refs,
        "source_ids": sorted({source_id for receipt in receipts for source_id in receipt.get("source_ids", [])}),
        "evidence_ids": sorted({evidence_id for receipt in receipts for evidence_id in receipt.get("evidence_ids", [])}),
        "count": len(receipts),
    }


@server.tool(
    name="import_knowledge_batch",
    description=(
        "Upload a Markdown question/reference batch through the existing v2 knowledge import service. "
        "This adapter preserves source identity, is idempotent, and never starts model analysis."
    ),
    structured_output=True,
)
@_guard
def import_knowledge_batch(
    idempotency_key: IdempotencyKey,
    filename: FilenameText,
    markdown: NonEmptyText,
    domain_key: str = "math_logic",
    branch: str = "",
    learner: str = "",
    source_identity: dict[str, Any] | None = None,
) -> KnowledgeBatchImportResult:
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    from app.models import PropositionConfig
    from app.schemas import PropositionBatchImport
    from app.services.proposition_knowledge import import_batch

    if "/" in filename or "\\" in filename:
        raise DomainError("FILENAME_INVALID", 422)
    payload = {
        "filename": filename,
        "markdown": markdown,
        "domain_key": domain_key,
        "branch": branch,
        "learner": learner,
        "source_identity": source_identity or {},
    }
    request_hash = digest(payload)
    receipt_key = "knowledge-import:" + digest(key)
    with SessionLocal() as db:
        prior = db.get(PropositionConfig, receipt_key)
        if prior is not None:
            saved = load(prior.settings_json)
            if saved.get("request_hash") != request_hash:
                raise DomainError("IDEMPOTENCY_CONFLICT", 409)
            return {
                "ok": True,
                **dict(saved.get("response") or {}),
                "idempotency_key_hash": sha(key),
            }
        result = import_batch(
            db,
            PropositionBatchImport(
                filename=filename,
                markdown=markdown,
                domain_key=domain_key,
                branch=branch,
                learner=learner,
                auto_analyse=False,
            ),
            start=False,
            commit=False,
        )
        result["analysis"] = "not_started; use knowledge_analysis task-start for explicit same-root execution"
        if source_identity:
            from app.models import PropositionQuestion
            from app.v2.insights import save as save_insight
            identity = {
                **source_identity,
                "filename": filename,
                "source_hash": result["source_hash"],
                "calibration_status": "not_calibrated",
            }
            save_insight(db, "knowledge-batch-meta:" + result["id"], identity)
            for question in db.query(PropositionQuestion).filter_by(batch_id=result["id"]):
                source_map = load(question.source_map)
                source_map["source_identity"] = identity
                question.source_map = json.dumps(source_map, ensure_ascii=False, sort_keys=True)
            result["source_identity"] = identity
        db.add(PropositionConfig(
            id=receipt_key,
            settings_json=json.dumps({"request_hash": request_hash, "response": result}, ensure_ascii=False, sort_keys=True),
        ))
        db.commit()
    return {"ok": True, **result, "idempotency_key_hash": sha(key)}


@server.tool(
    name="get_knowledge_batch",
    description="Read one imported knowledge/proposition batch, including parsed questions and source identity.",
    structured_output=True,
)
@_guard
def get_knowledge_batch(batch_id: NonEmptyText) -> KnowledgeBatchResult:
    _ensure_initialized()
    from app.models import PropositionBatch
    from app.services.proposition_knowledge import batch_dict

    with SessionLocal() as db:
        row = db.get(PropositionBatch, batch_id)
        if row is None:
            raise DomainError("NOT_FOUND", 404, batch_id=batch_id)
        return {"ok": True, "batch": batch_dict(db, row, details=True)}


@server.tool(
    name="list_knowledge_assets",
    description="List latest registered knowledge assets with optional domain, scene, type, status and field filters.",
    structured_output=True,
)
@_guard
def list_knowledge_assets(
    domain_keys: list[str] | None = None,
    scenes: list[str] | None = None,
    asset_types: list[str] | None = None,
    statuses: list[str] | None = None,
    field_paths: list[str] | None = None,
    limit: int = 20,
    offset: int = 0,
    include_legacy: bool = True,
) -> KnowledgeResult:
    _ensure_initialized()
    with SessionLocal() as db:
        result = knowledge_base.list_knowledge_assets(
            db,
            limit=limit,
            offset=offset,
            include_legacy=include_legacy,
            domain_keys=domain_keys or [],
            scenes=scenes or [],
            asset_types=asset_types or [],
            statuses=statuses or [],
            field_paths=field_paths or [],
        )
    return {"ok": True, **result}


@server.tool(
    name="search_knowledge",
    description="Search registered research knowledge assets and optional legacy projections without model calls.",
    structured_output=True,
)
@_guard
def search_knowledge(
    query: str = "",
    domain_keys: list[str] | None = None,
    scenes: list[str] | None = None,
    asset_types: list[str] | None = None,
    statuses: list[str] | None = None,
    field_paths: list[str] | None = None,
    limit: int = 20,
    offset: int = 0,
    include_legacy: bool = True,
) -> KnowledgeResult:
    _ensure_initialized()
    with SessionLocal() as db:
        result = knowledge_base.search_knowledge(
            db,
            query,
            limit=limit,
            offset=offset,
            include_legacy=include_legacy,
            domain_keys=domain_keys or [],
            scenes=scenes or [],
            asset_types=asset_types or [],
            statuses=statuses or [],
            field_paths=field_paths or [],
        )
    return {"ok": True, **result}


@server.tool(
    name="knowledge_summary",
    description="Read knowledge-base counts, version status, FTS availability and calibration status.",
    structured_output=True,
)
@_guard
def knowledge_summary(include_legacy: bool = True) -> KnowledgeSummaryResult:
    _ensure_initialized()
    with SessionLocal() as db:
        result = knowledge_base.knowledge_summary(db, include_legacy=include_legacy)
    return {"ok": True, **result}


@server.tool(
    name="create_generation",
    description="Idempotently create an AI Edu v2 task/run and dispatch execution in the background.",
    structured_output=True,
)
@_guard
def create_generation(
    idempotency_key: IdempotencyKey,
    raw_input: NonEmptyText,
    title: TitleText = "新学习任务",
    mode: Literal["demo", "configured"] = "configured",
    domain_key: str = "general",
    branch: str = "",
    runtime_target: str = "",
    difficulty_mode: str = "",
    difficulty_note: str = "",
    operation: Literal["generate", "knowledge_analysis", "benchmark_build"] = "generate",
    generation_scope: Literal["focused", "system"] | None = None,
    hard_constraints: list[str] | None = None,
    material_ids: list[str] | None = None,
    requested_artifacts: list[str] | None = None,
    spec_bindings: list[SpecBinding] | None = None,
    subject_bindings: list[SubjectBinding] | None = None,
    execution_policy: dict[str, Any] | None = None,
    knowledge: KnowledgeRequest | None = None,
    research_request: ResearchRequest | None = None,
    import_profile_refs: list[ImportProfileRef] | None = None,
) -> CreateGenerationResult:
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    payload = _task_start_payload(
        raw_input=raw_input,
        title=title,
        mode=mode,
        domain_key=domain_key,
        branch=branch,
        runtime_target=runtime_target,
        difficulty_mode=difficulty_mode,
        difficulty_note=difficulty_note,
        operation=operation,
        generation_scope=generation_scope,
        hard_constraints=hard_constraints,
        material_ids=material_ids,
        requested_artifacts=requested_artifacts,
        spec_bindings=spec_bindings,
        subject_bindings=subject_bindings,
        execution_policy=execution_policy,
        knowledge=knowledge,
        research_request=research_request,
        import_profile_refs=import_profile_refs,
    )
    result = tasks.task_start(payload, key)
    worker = _maybe_start_background_worker()
    with SessionLocal() as db:
        task = db.get(LearningGoal, result["task_id"])
        if result.get("run_id"):
            obj = _job_for(db, run_id=result["run_id"])
            status = _status_payload(obj, task)
        else:
            task_state = load(task.task_state_json) if task is not None else {}
            status = {
                "task_id": result["task_id"],
                "run_id": None,
                "status": task_state.get("task_state", "awaiting_input"),
                "task_state": task_state.get("task_state", "awaiting_input"),
                "stage": "awaiting_input",
            }
    return {
        "ok": True,
        "task_id": result["task_id"],
        "run_id": result.get("run_id"),
        "root_job_id": result.get("root_job_id"),
        "snapshot_url": result.get("snapshot_url"),
        "mode": mode,
        "status": status.get("status"),
        "stage": status.get("stage"),
        "background_dispatch": worker,
        "status_detail": status,
    }


@server.tool(
    name="get_generation_status",
    description="Read the durable status, stage, error and revision of a task or run.",
    structured_output=True,
)
@_guard
def get_generation_status(task_id: str | None = None, run_id: str | None = None) -> GenerationStatusResult:
    _ensure_initialized()
    with SessionLocal() as db:
        obj = _job_for(db, task_id=task_id, run_id=run_id)
        task = db.get(LearningGoal, obj.goal_id)
        return {"ok": True, **_status_payload(obj, task)}


@server.tool(
    name="get_generation_result",
    description="Return the immutable Markdown artifacts and metadata for a run.",
    structured_output=True,
)
@_guard
def get_generation_result(task_id: str | None = None, run_id: str | None = None) -> GenerationResult:
    _ensure_initialized()
    with SessionLocal() as db:
        obj = _job_for(db, task_id=task_id, run_id=run_id)
        task = db.get(LearningGoal, obj.goal_id)
        state = load(obj.state_json)
        version_id = state.get("version_id")
        if not version_id:
            return {
                "ok": True,
                "available": False,
                "reason": "NO_IMMUTABLE_VERSION",
                "run_id": obj.run_id,
                "task_id": obj.goal_id,
                "status": obj.status,
                "stage": _current_stage(obj.status, state),
                "error_code": obj.error_code or state.get("stop_reason"),
            }
        version = db.get(TutorialVersion, version_id)
        artifact = db.get(Tutorial, state.get("artifact_id"))
        if version is None or artifact is None or version.tutorial_id != artifact.id:
            raise DomainError("VERSION_NOT_FOUND", 404, version_id=version_id)
        documents, markdown = _render_documents(version)
        quality = _parse_json(version.quality_report)
        status = _status_payload(obj, task)
        return {
            "ok": True,
            "available": True,
            "task_id": obj.goal_id,
            "run_id": obj.run_id,
            "artifact_id": artifact.id,
            "version_id": version.id,
            "version": version.version,
            "markdown": markdown,
            "documents": documents,
            "metadata": {
                "schema_version": version.schema_version,
                "content_hash": version.content_hash,
                "quality_hash": version.quality_hash,
                "model_provider": version.model_provider,
                "status": obj.status,
                "stage": status["stage"],
                "stop_reason": state.get("stop_reason"),
                "created_at": version.created_at,
                "task_title": task.title if task is not None else artifact.title,
            },
            "quality": quality,
            "warnings": quality.get("blocking_reasons", []),
        }


@server.tool(
    name="get_generation_logs",
    description="Return cursor-paged readable stage, error and provider-call events for a run.",
    structured_output=True,
)
@_guard
def get_generation_logs(
    run_id: NonEmptyText,
    cursor: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=500)] = 100,
) -> GenerationLogsResult:
    if cursor < 0 or limit < 1 or limit > 500:
        raise DomainError("INVALID_ARGUMENT", 422, cursor=cursor, limit=limit)
    _ensure_initialized()
    with SessionLocal() as db:
        obj = _job_for(db, run_id=run_id)
        state = load(obj.state_json)
        events: list[dict[str, Any]] = []
        stages = state.get("stages") if isinstance(state.get("stages"), dict) else {}
        for stage, stage_status in stages.items():
            events.append({"type": "stage", "stage": str(stage), "status": str(stage_status), "source": "generation_state"})
        if state.get("stop_reason"):
            events.append({"type": "stop", "stop_reason": state["stop_reason"], "source": "generation_state"})
        if obj.error_code or obj.error_message:
            events.append(
                {
                    "type": "error",
                    "code": obj.error_code or "",
                    "message": _redact(obj.error_message or ""),
                    "source": "generation_job",
                }
            )
        if state.get("worker_error_diagnostics"):
            events.append(
                {
                    "type": "diagnostic",
                    "payload": _redact(state["worker_error_diagnostics"]),
                    "source": "generation_state",
                }
            )
        calls = (
            db.query(CallDispatch)
            .filter_by(run_id=run_id)
            .order_by(CallDispatch.started_at, CallDispatch.call_id)
            .all()
        )
        for call in calls:
            receipt = _parse_json(call.receipt_json)
            events.append(
                {
                    "type": "provider_call",
                    "call_id": call.call_id,
                    "unit_id": call.unit_id,
                    "attempt": call.attempt,
                    "epoch": call.epoch,
                    "status": call.status,
                    "outcome": call.outcome or None,
                    "provider": call.provider,
                    "model": call.model,
                    "started_at": call.started_at,
                    "finished_at": call.finished_at,
                    "usage": _redact(_parse_json(call.usage_json)),
                    "price": _redact(_parse_json(call.price_json)),
                    "failure_code": receipt.get("failure_code"),
                    "source": "call_dispatch",
                }
            )
        page = events[cursor : cursor + limit]
        for offset, event in enumerate(page, start=cursor):
            event["seq"] = offset
        next_cursor = cursor + len(page) if cursor + len(page) < len(events) else None
        return {
            "ok": True,
            "run_id": run_id,
            "task_id": obj.goal_id,
            "events": page,
            "cursor": cursor,
            "limit": limit,
            "total": len(events),
            "next_cursor": next_cursor,
        }


@server.tool(
    name="cancel_generation",
    description="Pause a run through the existing cancel-epoch fencing mechanism.",
    structured_output=True,
)
@_guard
def cancel_generation(run_id: NonEmptyText, idempotency_key: IdempotencyKey) -> CancelGenerationResult:
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    for _ in range(4):
        with SessionLocal() as db:
            obj = _job_for(db, run_id=run_id)
            if obj.status == "paused":
                return {
                    "ok": True,
                    "run_id": run_id,
                    "status": "paused",
                    "already_cancelled": True,
                    "state_revision": obj.state_revision,
                    "cancel_epoch": obj.cancel_epoch,
                }
            revision = obj.state_revision
        try:
            result = tasks.pause(run_id, Pause(expected_revision=revision), key)
            break
        except DomainError as exc:
            if exc.code in {"REVISION_STALE", "REVISION_CONFLICT"}:
                continue
            raise
    else:
        raise DomainError("REVISION_STALE", 409, run_id=run_id)
    with SessionLocal() as db:
        obj = _job_for(db, run_id=run_id)
        status = _status_payload(obj, db.get(LearningGoal, obj.goal_id))
    return {
        "ok": True,
        **result,
        "status": status["status"],
        "cancel_epoch": status["cancel_epoch"],
        "state_revision": status["state_revision"],
        "cancel_propagation": {
            "method": "cancel_epoch_fencing",
            "provider_calls_fenced": True,
            "inflight_count": result.get("inflight_count", 0),
            "note": "In-flight provider work may finish remotely but cannot publish into the fenced run.",
        },
    }


@server.tool(
    name="list_generations",
    description="Cursor-page historical AI Edu generation jobs.",
    structured_output=True,
)
@_guard
def list_generations(
    cursor: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=200)] = 50,
    status: str | None = None,
    task_id: str | None = None,
) -> ListGenerationsResult:
    if cursor < 0 or limit < 1 or limit > 200:
        raise DomainError("INVALID_ARGUMENT", 422, cursor=cursor, limit=limit)
    _ensure_initialized()
    with SessionLocal() as db:
        query = db.query(GenerationJob).filter(GenerationJob.job_type == "task_v2")
        if status:
            query = query.filter(GenerationJob.status == status)
        if task_id:
            query = query.filter(GenerationJob.goal_id == task_id)
        total = query.count()
        rows = query.order_by(desc(GenerationJob.created_at), desc(GenerationJob.id)).offset(cursor).limit(limit).all()
        items = []
        for obj in rows:
            task = db.get(LearningGoal, obj.goal_id)
            item = _status_payload(obj, task)
            item["parent_job_id"] = obj.parent_job_id
            item["action_key"] = obj.action_key
            items.append(item)
        next_cursor = cursor + len(items) if cursor + len(items) < total else None
        return {
            "ok": True,
            "items": items,
            "cursor": cursor,
            "limit": limit,
            "total": total,
            "next_cursor": next_cursor,
        }


@server.tool(
    name="import_external",
    description="Import quality-approved Markdown through the existing external-import publishing path.",
    structured_output=True,
)
@_guard
def import_external(
    idempotency_key: IdempotencyKey,
    filename: FilenameText,
    content: NonEmptyText,
) -> ImportExternalResult:
    _ensure_initialized()
    key = _idempotency_key(idempotency_key)
    service_key = _external_import_service_key(key)
    name = _safe_filename(filename)
    if PurePath(name).suffix.lower() not in {".md", ".markdown"}:
        raise DomainError("INVALID_ARGUMENT", 422, field="filename", reason="markdown_suffix_required")
    if not isinstance(content, str) or not content.strip():
        raise DomainError("INVALID_ARGUMENT", 422, field="content")
    imported = _external_import_replay(service_key, name, content)
    if imported is None:
        try:
            imported = external_imports.import_markdown(
                external_imports.ImportedFile(filename=name, data=content.encode("utf-8")),
                [],
                service_key,
            )
        except IntegrityError:
            # A concurrent identical/tampered caller may have won the unique
            # action-key race. Resolve the durable row before classifying it.
            imported = _external_import_replay(service_key, name, content)
            if imported is None:
                raise
    run_id = imported.get("run_id")
    version_id = imported.get("version_id")
    status = None
    content_hash = None
    quality = None
    if run_id:
        with SessionLocal() as db:
            obj = _job_for(db, run_id=run_id)
            status = _status_payload(obj, db.get(LearningGoal, obj.goal_id))
            if version_id:
                version = db.get(TutorialVersion, version_id)
                if version is not None:
                    content_hash = version.content_hash
                    quality = _parse_json(version.quality_report)
    return {
        "ok": True,
        "task_id": imported.get("task_id"),
        "run_id": run_id,
        "artifact_id": imported.get("artifact_id"),
        "version_id": version_id,
        "status": status["status"] if status else "completed",
        "stage": status["stage"] if status else "importing",
        "content_hash": content_hash,
        "source_hash": imported.get("source_hash"),
        "raw_hash": imported.get("raw_hash"),
        "unit_count": imported.get("unit_count"),
        "import_path": "POST /api/v2/external-imports",
        "idempotency_key_hash": sha(key),
        "quality": quality,
    }


def _json_resource(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@server.resource(
    "ai-edu://capabilities",
    name="AI Edu capabilities",
    description="Stable capability manifest for the AI Edu MCP tools and resources.",
    mime_type="application/json",
)
def capabilities_resource() -> str:
    return _json_resource(
        {
            "schema_version": SCHEMA_VERSION,
            "mcp_sdk_version": MCP_SDK_VERSION,
            "protocol_version": types.LATEST_PROTOCOL_VERSION,
            "tools": list(TOOL_NAMES),
            "extensions": {"generation_diagnostics.v1": "get_generation_diagnostics"},
            "resources": list(RESOURCE_URIS),
            "tool_groups": {
                "task_lifecycle": ["create_task", "start_task"],
                "research": ["research_and_import", "get_research_result", "import_research_report"],
                "knowledge": ["import_knowledge_batch", "get_knowledge_batch", "list_knowledge_assets", "search_knowledge", "knowledge_summary"],
                "generation": [
                    "create_generation",
                    "get_generation_status",
                    "get_generation_result",
                    "get_generation_logs",
                    "cancel_generation",
                    "list_generations",
                ],
                "publishing": ["import_external"],
            },
            "scenes": sorted(SCENES),
            "generation_modes": [
                {"id": "demo", "paid_calls": False, "requires_paid_permit": False},
                {"id": "configured", "paid_calls": True, "requires_paid_permit": True},
            ],
            "operations": ["generate", "knowledge_analysis", "benchmark_build"],
            "research_pipeline_version": RESEARCH_PIPELINE_VERSION,
            "research_registration": "knowledge_base.register_research_report",
            "isolated_database_required": True,
            "isolation_env": {
                "required": f"{LAB_ISOLATION_ENV}=1",
                "database_url": "explicit non-production DATABASE_URL",
                "instance_id": "explicit unique AIEDU_INSTANCE_ID",
                "storage": ["explicit non-production AIEDU_BLOB_DIR", "explicit non-production AIEDU_EXPORT_DIR"],
            },
            "active_root_limit": concurrency_capacity()["max_active_roots"],
            "provider_concurrency": configured_concurrency(),
            "concurrency_capacity": concurrency_capacity(),
            "paid_calls_enabled": settings.v2_allow_paid,
            "error_categories": list(ERROR_CATEGORIES),
        }
    )


@server.resource(
    "ai-edu://build-info",
    name="AI Edu build info",
    description="Instance, build, schema, paid-mode and concurrency facts.",
    mime_type="application/json",
)
def build_info_resource() -> str:
    _validate_isolated_database()
    return _json_resource(
        {
            "instance_id": _instance_id(),
            "build": {
                "version": os.getenv("AIEDU_BUILD_VERSION", "development"),
                "git_commit": os.getenv("AIEDU_GIT_COMMIT", "unknown"),
            },
            "schema": {
                "task_run": SCHEMA_VERSION,
                "external_import": EXTERNAL_IMPORT_SCHEMA,
                "mcp_sdk": MCP_SDK_VERSION,
                "mcp_protocol": types.LATEST_PROTOCOL_VERSION,
                "research_report": RESEARCH_REPORT_VERSION,
            },
            "paid_calls_enabled": settings.v2_allow_paid,
            "active_root_limit": concurrency_capacity()["max_active_roots"],
            "provider_concurrency": configured_concurrency(),
            "concurrency_capacity": concurrency_capacity(),
            "database": _database_identity(),
            "storage": {
                **_storage_identity("blob", settings.v2_blob_dir),
                **_storage_identity("export", settings.v2_export_dir),
            },
            "isolation": {
                "required_env": f"{LAB_ISOLATION_ENV}=1",
                "explicit_instance_id_required": True,
                "explicit_database_url_required": True,
                "production_default_database_rejected": True,
                "explicit_storage_required": True,
                "production_storage_root_rejected": True,
                "normal_generation_logic_modified": False,
            },
            "research_pipeline_version": RESEARCH_PIPELINE_VERSION,
            "material_max_bytes": settings.material_max_bytes,
        }
    )


@server.resource(
    "ai-edu://generation-modes",
    name="AI Edu generation modes",
    description="Generation modes and supported task operations.",
    mime_type="application/json",
)
def generation_modes_resource() -> str:
    return _json_resource(
        {
            "schema_version": "aiedu.generation-modes.v1",
            "modes": [
                {
                    "id": "demo",
                    "description": "Deterministic local/demo path; no paid provider authorization.",
                },
                {
                    "id": "configured",
                    "description": "Configured provider path; requires AIEDU_ALLOW_PAID=1.",
                },
            ],
            "operations": [
                {"id": "generate", "produces": ["tutorial", "exercise", "paper", "answer"]},
                {"id": "knowledge_analysis", "produces": ["knowledge_analysis"]},
                {"id": "benchmark_build", "produces": ["benchmark"]},
            ],
            "paid_calls_enabled": settings.v2_allow_paid,
        }
    )


def _rubric_resource(scene: str, artifact_role: str, requested_artifact: str) -> str:
    plan = compile_plan(
        {
            "domain_key": "general",
            "requested_artifacts": [requested_artifact],
            "spec_bindings": [{"scene": scene, "artifact_role": artifact_role}],
            "subject_bindings": [],
            "hard_constraints": [],
            "material_ids": [],
            "knowledge": {},
            "runtime_target": "",
            "execution_policy": {},
        }
    )
    return _json_resource(
        {
            "schema_version": "aiedu.rubric-resource.v1",
            "scene": scene,
            "artifact_role": artifact_role,
            "policy": POLICY,
            "check_plan": plan,
        }
    )


@server.resource(
    "ai-edu://tutorial-rubric",
    name="AI Edu tutorial rubric",
    description="Deterministic tutorial check plan and repair policy.",
    mime_type="application/json",
)
def tutorial_rubric_resource() -> str:
    return _rubric_resource("knowledge_tutorial", "tutorial", "tutorial")


@server.resource(
    "ai-edu://exercise-rubric",
    name="AI Edu exercise rubric",
    description="Deterministic exercise check plan and repair policy.",
    mime_type="application/json",
)
def exercise_rubric_resource() -> str:
    return _rubric_resource("exercise", "exercise", "exercise")


@server.resource(
    "ai-edu://task-schema",
    name="AI Edu task schema",
    description="JSON schemas for task creation and run start payloads.",
    mime_type="application/json",
)
def task_schema_resource() -> str:
    return _json_resource(
        {
            "schema_version": "aiedu.mcp-task-schema.v1",
            "task_input": TaskInput.model_json_schema(),
            "task_start": TaskStart.model_json_schema(),
            "confirmation": Confirmation.model_json_schema(),
            "start_run": StartRun.model_json_schema(),
        }
    )


@server.resource(
    "ai-edu://research-schema",
    name="AI Edu research schema",
    description="Research Report schema and the existing local-first research registration contract.",
    mime_type="application/json",
)
def research_schema_resource() -> str:
    return _json_resource(
        {
            "schema_version": "aiedu.mcp-research-schema.v1",
            "research_report_version": RESEARCH_REPORT_VERSION,
            "research_pipeline_version": RESEARCH_PIPELINE_VERSION,
            "research_report": ResearchReport.model_json_schema(),
            "registration_owner": "app.v2.knowledge_base.register_research_report",
            "workflow": [
                "create_task",
                "start_task",
                "research_and_import",
                "get_research_result",
                "import_research_report",
                "import_knowledge_batch",
                "get_knowledge_batch",
                "search_knowledge",
            ],
            "privacy": "Only validated public query hints may reach public indexes; raw input and materials are not sent.",
        }
    )


def main() -> None:
    """Run the server over stdio."""
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
