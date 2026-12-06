#!/usr/bin/env python3
"""Export committed AI Edu tutorial versions as Reader Markdown.

The exporter is intentionally read-only. Database mode opens an explicit SQLite
file with ``mode=ro`` and reads through one transaction; API mode is restricted
to loopback origins. Body projection is delegated to the existing v2 service
functions instead of being reimplemented here.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.cookiejar import CookieJar
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from types import SimpleNamespace
from typing import Any, Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4


SCHEMA = "aiedu.reader.markdown.v1"
SUMMARY_SCHEMA = "aiedu.reader.export-summary.v1"
API_ROOT = Path(__file__).resolve().parents[1] / "services" / "api"
FENCE_OR_CODE_RE = re.compile(
    r"(^\s*`{3,}[^\n]*\n.*?^\s*`{3,}\s*$|^\s*~{3,}[^\n]*\n.*?^\s*~{3,}\s*$|`[^`\n]+`)",
    flags=re.M | re.S,
)
ATX_RE = re.compile(r"^( {0,3})(#{1,6})([ \t].*?)?$")
IMAGE_RE = re.compile(
    r"!\[([^\]\n]*)\]\(\s*(<[^>\n]+>|[^)\s]+)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)"
)
HTML_IMG_RE = re.compile(r"<img\b[^>]*>", flags=re.I | re.S)
HTML_SRC_RE = re.compile(r"(\bsrc\s*=\s*)([\"'])(.*?)\2", flags=re.I | re.S)
HTML_ALT_RE = re.compile(r"(\balt\s*=\s*)([\"'])(.*?)\2", flags=re.I | re.S)
REF_IMAGE_RE = re.compile(r"!\[([^\]\n]*)\]\[([^\]\n]*)\]")
REF_DEF_RE = re.compile(r"(?m)^ {0,3}\[([^\]\n]+)\]:[ \t]*(<[^>\n]+>|[^ \t\n]+)(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?[ \t]*$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
DRIVE_RE = re.compile(r"^[A-Za-z]:")
VERSION_NUMBER_RE = re.compile(r"^(?:v|V)?(\d+)$")


class ReaderExportError(RuntimeError):
    """Stable CLI/API failure with a machine-readable code."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class AssetMissing(LookupError):
    """A referenced asset is absent, not corrupt."""


@dataclass(frozen=True)
class VersionSelector:
    kind: str
    value: str | int


@dataclass(frozen=True)
class VersionRecord:
    task_id: str
    artifact_id: str
    artifact_title: str
    task_title: str
    current_version_id: str | None
    delivery_status: str
    version_id: str
    version: int
    content_hash: str
    content: dict[str, Any]
    quality: dict[str, Any]

    @property
    def is_current(self) -> bool:
        return self.current_version_id == self.version_id

    @property
    def title(self) -> str:
        return self.task_title.strip() or self.artifact_title.strip() or "教程"


@dataclass(frozen=True)
class AssetFile:
    relative_name: str
    data: bytes
    blob_hash: str


@dataclass
class RenderedBook:
    record: VersionRecord
    relative_markdown: Path
    markdown: bytes
    assets: dict[str, AssetFile] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CoreDeps:
    materialize: Callable[[Any], dict[str, Any]]
    project_units: Callable[[list[dict[str, Any]]], Iterator[dict[str, Any]]]
    document_end_answers: Callable[[list[dict[str, Any]]], str]
    blob_store: type
    settings: Any
    digest: Callable[[Any], str]


@dataclass
class AssetIndexEntry:
    blob_hash: str | None
    status: str
    unit_id: str


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest(value: Any) -> str:
    canonical = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return _sha(canonical)


def _error(code: str, message: str, **details: Any) -> ReaderExportError:
    return ReaderExportError(code, message, **details)


def _parse_json_object(raw: str | bytes | None, code: str) -> dict[str, Any]:
    if raw is None:
        raise _error(code, "数据为空，无法导出。")
    try:
        value = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise _error(code, "数据不是有效 JSON。") from exc
    if not isinstance(value, dict):
        raise _error(code, "数据必须是 JSON 对象。")
    return value


def _parse_version_selector(value: str | None) -> VersionSelector | None:
    if value is None or not value.strip():
        return None
    text = value.strip()
    number = VERSION_NUMBER_RE.fullmatch(text)
    if number:
        return VersionSelector("number", int(number.group(1)))
    return VersionSelector("id", text)


def _safe_filename(value: str, fallback: str = "教程") -> str:
    text = CONTROL_RE.sub("", str(value or ""))
    text = re.sub(r'[\r\n\t\\/:*?"<>|]+', "-", text)
    text = re.sub(r"\s+", " ", text).strip(" .-")
    return (text or fallback)[:120].rstrip(" .") or fallback


def _one_line_text(value: str, fallback: str = "") -> str:
    text = CONTROL_RE.sub("", str(value or "")).replace("\r", " ").replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text or fallback


def _dedupe_name(base: str, used: set[str], suffix: str) -> str:
    candidate = base
    if candidate.casefold() in used:
        candidate = f"{base}-{suffix}"
    counter = 2
    root = candidate
    while candidate.casefold() in used:
        candidate = f"{root}-{counter}"
        counter += 1
    used.add(candidate.casefold())
    return candidate

def _load_dependencies(blob_dir: Path | None) -> CoreDeps:
    """Import service-layer projection helpers without opening the app database."""
    if str(API_ROOT) not in sys.path:
        sys.path.insert(0, str(API_ROOT))
    # A CLI process must not create or touch the configured production database.
    # app.db is not used here; an in-memory URL keeps the import side-effect free.
    if "app.db" not in sys.modules and not os.environ.get("DATABASE_URL"):
        os.environ["DATABASE_URL"] = "sqlite:///:memory:"
    if blob_dir is not None:
        os.environ["AIEDU_BLOB_DIR"] = str(blob_dir)
    from app.config import settings
    from app.v2.adaptive_format import document_end_answers
    from app.v2.contracts import digest
    from app.v2.items import project_units
    from app.v2.runtime import materialize
    from app.v2.storage import BlobStore

    return CoreDeps(
        materialize=materialize,
        project_units=project_units,
        document_end_answers=document_end_answers,
        blob_store=BlobStore,
        settings=settings,
        digest=digest,
    )


@contextmanager
def _blob_root(deps: CoreDeps, root: Path | None) -> Iterator[None]:
    if root is None:
        yield
        return
    previous = deps.settings.v2_blob_dir
    deps.settings.v2_blob_dir = str(root)
    try:
        yield
    finally:
        deps.settings.v2_blob_dir = previous


def _database_path(db_path: str | Path) -> Path:
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise _error("DATABASE_NOT_FOUND", "找不到指定的 SQLite 数据库。", path=str(path))
    return path


def _connect_readonly(path: Path) -> sqlite3.Connection:
    uri = path.as_uri() + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=30)
    except sqlite3.Error as exc:
        raise _error("DATABASE_OPEN_FAILED", "无法以只读方式打开数据库。", path=str(path)) from exc
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    except sqlite3.Error as exc:
        connection.close()
        raise _error("DATABASE_SNAPSHOT_FAILED", "无法建立只读一致性快照。", path=str(path)) from exc
    required = {"tutorials", "tutorial_versions", "learning_goals"}
    missing = sorted(required - tables)
    if missing:
        connection.close()
        raise _error(
            "DATABASE_SCHEMA_MISSING",
            "数据库缺少教程版本表，拒绝导出。",
            missing=missing,
        )
    return connection


def _tutorial_exists(
    connection: sqlite3.Connection, artifact_id: str | None, task_id: str | None
) -> bool:
    where, params = [], []
    if artifact_id:
        where.append("t.id=?")
        params.append(artifact_id)
    if task_id:
        where.append("t.goal_id=?")
        params.append(task_id)
    if not where:
        return True
    sql = "SELECT 1 FROM tutorials t WHERE " + " AND ".join(where) + " LIMIT 1"
    return connection.execute(sql, params).fetchone() is not None


def _db_version_rows(
    connection: sqlite3.Connection,
    artifact_id: str | None,
    task_id: str | None,
    selector: VersionSelector | None,
    include_history: bool,
) -> list[sqlite3.Row]:
    where: list[str] = []
    params: list[Any] = []
    if artifact_id:
        where.append("t.id=?")
        params.append(artifact_id)
    if task_id:
        where.append("t.goal_id=?")
        params.append(task_id)
    if selector is not None:
        if selector.kind == "id":
            where.append("v.id=?")
            params.append(selector.value)
        else:
            if not artifact_id and not task_id:
                raise _error(
                    "VERSION_NUMBER_REQUIRES_SELECTOR",
                    "版本号必须与 --artifact 或 --task 一起使用；全局版本号不唯一。",
                )
            where.append("v.version=?")
            params.append(selector.value)
    elif not include_history:
        where.append("v.id=t.current_version_id")
    sql = (
        "SELECT t.id AS artifact_id, t.goal_id AS task_id, "
        "t.title AS artifact_title, t.current_version_id, t.delivery_status, "
        "COALESCE(g.title, '') AS task_title, "
        "v.id AS version_id, v.version, v.content_json, v.quality_report, v.content_hash "
        "FROM tutorial_versions v "
        "JOIN tutorials t ON t.id=v.tutorial_id "
        "LEFT JOIN learning_goals g ON g.id=t.goal_id "
    )
    if where:
        sql += "WHERE " + " AND ".join(where) + " "
    sql += "ORDER BY t.title, t.id, v.version, v.id"
    return list(connection.execute(sql, params))


def _quality_scope(quality: dict[str, Any]) -> str:
    direct = quality.get("quality_scope")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    profile = quality.get("quality_profile")
    if isinstance(profile, dict):
        for key in ("id", "profile_id", "name"):
            value = profile.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    elif isinstance(profile, str) and profile.strip():
        return profile.strip()
    for key in ("profile_id", "quality_profile_id"):
        value = quality.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "unknown"


def _delivery_status(value: Any, quality: dict[str, Any]) -> str:
    for candidate in (value, quality.get("delivery_status"), quality.get("delivery_state")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return "draft"


def _record_from_row(
    row: sqlite3.Row,
    deps: CoreDeps,
    blob_dir: Path,
) -> VersionRecord:
    content_text = row["content_json"] or ""
    raw_content = _parse_json_object(content_text, "VERSION_CONTENT_INVALID")
    stored_hash = str(row["content_hash"] or "").strip()
    if not stored_hash:
        raise _error(
            "VERSION_HASH_MISSING",
            "目标 TutorialVersion 缺少 content_hash，拒绝生成可被误认为已验证的导出。",
            version_id=row["version_id"],
        )
    actual_hash = deps.digest(raw_content)
    if actual_hash != stored_hash:
        raise _error(
            "VERSION_HASH_MISMATCH",
            "TutorialVersion 内容 hash 校验失败。",
            version_id=row["version_id"],
            expected=stored_hash,
            actual=actual_hash,
        )
    version_obj = SimpleNamespace(
        id=row["version_id"],
        tutorial_id=row["artifact_id"],
        content_json=content_text,
        content_hash=stored_hash,
        quality_report=row["quality_report"] or "{}",
    )
    try:
        with _blob_root(deps, blob_dir):
            content = deps.materialize(version_obj)
    except Exception as exc:  # DomainError is imported only inside the service layer.
        code = getattr(exc, "code", "VERSION_MATERIALIZE_FAILED")
        raise _error(code, "无法从 BlobStore 还原目标版本正文。", version_id=row["version_id"]) from exc
    if not isinstance(content, dict) or not isinstance(content.get("units"), list):
        raise _error("VERSION_CONTENT_INVALID", "版本正文缺少 units。", version_id=row["version_id"])
    quality = _parse_json_object(row["quality_report"] or "{}", "VERSION_QUALITY_INVALID")
    current_version_id = str(row["current_version_id"] or "") or None
    return VersionRecord(
        task_id=str(row["task_id"] or ""),
        artifact_id=str(row["artifact_id"]),
        artifact_title=str(row["artifact_title"] or ""),
        task_title=str(row["task_title"] or ""),
        current_version_id=current_version_id,
        delivery_status=_delivery_status(row["delivery_status"], quality),
        version_id=str(row["version_id"]),
        version=int(row["version"] or 0),
        content_hash=stored_hash,
        content=content,
        quality=quality,
    )

def _load_db_records(
    db_path: str | Path,
    artifact_id: str | None,
    task_id: str | None,
    selector: VersionSelector | None,
    include_history: bool,
    deps: CoreDeps,
    blob_dir: Path,
) -> list[VersionRecord]:
    path = _database_path(db_path)
    connection = _connect_readonly(path)
    try:
        if (artifact_id or task_id) and not _tutorial_exists(connection, artifact_id, task_id):
            raise _error(
                "TUTORIAL_NOT_FOUND",
                "没有找到匹配的已提交教程。",
                artifact_id=artifact_id,
                task_id=task_id,
            )
        rows = _db_version_rows(connection, artifact_id, task_id, selector, include_history)
        if not rows:
            raise _error(
                "VERSION_NOT_FOUND",
                "没有找到可导出的已提交 TutorialVersion。",
                artifact_id=artifact_id,
                task_id=task_id,
                include_history=include_history,
            )
        records = [_record_from_row(row, deps, blob_dir) for row in rows]
        for record in records:
            if selector is not None and selector.kind == "id" and record.version_id != selector.value:
                raise _error("VERSION_NOT_FOUND", "指定版本不属于可导出的教程。")
            if not record.is_current and not include_history and selector is not None:
                raise _error(
                    "HISTORICAL_VERSION_REQUIRES_INCLUDE_HISTORY",
                    "历史版本必须显式使用 --include-history。",
                    version_id=record.version_id,
                    current_version_id=record.current_version_id,
                )
        return records
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


def _validate_loopback_base(base_url: str) -> tuple[str, str]:
    parsed = urlsplit(base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise _error("BASE_URL_INVALID", "--base-url 必须是本机 HTTP(S) 地址。")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise _error("BASE_URL_INVALID", "--base-url 不允许包含凭据、查询或片段。")
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise _error("BASE_URL_NOT_LOOPBACK", "API 导出仅允许访问本机回环 API。")
    path = parsed.path.rstrip("/")
    if path not in {"", "/api"}:
        raise _error("BASE_URL_INVALID", "--base-url 只允许根路径或 /api。")
    root = f"{parsed.scheme}://{parsed.netloc}"
    origin = f"{parsed.scheme}://{parsed.netloc}"
    return root, origin


class LocalApiClient:
    """Minimal authenticated client for the loopback read API."""

    def __init__(self, base_url: str) -> None:
        self.root, self.origin = _validate_loopback_base(base_url)
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self._start_session()

    def _url(self, path: str) -> str:
        return f"{self.root}/api/v2{path}"

    def _open(self, request: Request, *, allow_404: bool = False) -> bytes:
        try:
            with self.opener.open(request, timeout=30) as response:
                return response.read()
        except HTTPError as exc:
            if allow_404 and exc.code == 404:
                raise AssetMissing from exc
            detail = ""
            try:
                parsed = json.loads(exc.read().decode("utf-8"))
                detail = str(parsed.get("code") or parsed.get("message") or "")
            except (ValueError, UnicodeError, OSError):
                pass
            raise _error(
                "API_REQUEST_FAILED",
                "读取本机 API 失败。",
                status=exc.code,
                detail=detail,
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise _error("API_UNAVAILABLE", "无法连接本机 API。", origin=self.origin) from exc

    def _get_json(self, path: str) -> dict[str, Any]:
        request = Request(self._url(path), headers={"Accept": "application/json"})
        raw = self._open(request)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise _error("API_RESPONSE_INVALID", "本机 API 返回了无效 JSON。") from exc
        if not isinstance(value, dict):
            raise _error("API_RESPONSE_INVALID", "本机 API 返回结构无效。")
        return value

    def _post_session(self, origin: str) -> None:
        request = Request(
            self._url("/session"),
            data=b"{}",
            method="POST",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Origin": origin,
            },
        )
        self._open(request)

    def _start_session(self) -> None:
        origins = [self.origin]
        for candidate in ("http://127.0.0.1:3000", "http://127.0.0.1:3001", "http://localhost:3000"):
            if candidate not in origins:
                origins.append(candidate)
        errors: list[ReaderExportError] = []
        for origin in origins:
            try:
                self._post_session(origin)
                return
            except ReaderExportError as exc:
                if exc.details.get("status") != 403:
                    raise
                errors.append(exc)
        raise _error("API_SESSION_FAILED", "无法建立本机只读 API 会话。", attempts=len(errors))

    def task_snapshot(self, task_id: str) -> dict[str, Any]:
        return self._get_json(f"/tasks/{quote(task_id, safe='')}/snapshot")

    def version(self, artifact_id: str, version_id: str) -> dict[str, Any]:
        return self._get_json(
            f"/artifacts/{quote(artifact_id, safe='')}/versions/{quote(version_id, safe='')}"
        )

    def asset(self, blob_hash: str) -> bytes:
        request = Request(
            self._url(f"/external-assets/{quote(blob_hash, safe='')}"),
            headers={"Accept": "image/*,application/octet-stream"},
        )
        return self._open(request, allow_404=True)


def _frozen_content_hash(content: dict[str, Any]) -> str:
    if content.get("schema_version") == "aiedu.task-run.v2":
        frozen = dict(content)
        frozen["units"] = [
            {key: value for key, value in unit.items() if key != "body"}
            for unit in content.get("units", [])
            if isinstance(unit, dict)
        ]
        return _digest(frozen)
    return _digest(content)


def _load_api_records(
    base_url: str,
    task_id: str,
    artifact_id: str | None,
    selector: VersionSelector | None,
    include_history: bool,
) -> tuple[list[VersionRecord], LocalApiClient]:
    client = LocalApiClient(base_url)
    snapshot = client.task_snapshot(task_id)
    snapshot_artifact = str(snapshot.get("artifact_id") or "")
    current_version = str(snapshot.get("version_id") or "")
    if artifact_id and artifact_id != snapshot_artifact:
        raise _error(
            "ARTIFACT_TASK_MISMATCH",
            "--artifact 与 --task 的当前教程不一致。",
            artifact_id=artifact_id,
            task_artifact_id=snapshot_artifact or None,
        )
    artifact = artifact_id or snapshot_artifact
    if not artifact:
        raise _error("VERSION_NOT_FOUND", "任务当前没有已提交教程。", task_id=task_id)
    if selector is None:
        if include_history:
            raise _error(
                "API_HISTORY_SELECTION_REQUIRED",
                "API 模式无法列出历史版本；使用 --include-history 时必须同时指定 --version <version_id>。",
            )
        selected_version = current_version
    elif selector.kind == "number":
        if not current_version:
            raise _error("VERSION_NOT_FOUND", "任务当前没有可解析版本号的教程。")
        current = client.version(artifact, current_version)
        if int(current.get("version") or -1) != selector.value:
            raise _error(
                "API_HISTORY_SELECTION_REQUIRED",
                "API 模式无法按版本号列出历史版本；请改为指定 --version <version_id>。",
            )
        selected_version = current_version
    else:
        selected_version = str(selector.value)
    if not selected_version:
        raise _error("VERSION_NOT_FOUND", "任务当前没有已提交版本。", task_id=task_id)
    document = client.version(artifact, selected_version)
    content = document.get("content")
    quality = document.get("quality")
    if not isinstance(content, dict) or not isinstance(quality, dict):
        raise _error("API_RESPONSE_INVALID", "版本接口缺少正文或质量元数据。")
    stored_hash = str(document.get("content_hash") or "").strip()
    if not stored_hash:
        raise _error("VERSION_HASH_MISSING", "版本接口缺少 content_hash。")
    actual_hash = _frozen_content_hash(content)
    if actual_hash != stored_hash:
        raise _error(
            "VERSION_HASH_MISMATCH",
            "API 返回的版本内容与 content_hash 不一致。",
            expected=stored_hash,
            actual=actual_hash,
        )
    resolved_task = snapshot.get("resolved_task") if isinstance(snapshot.get("resolved_task"), dict) else {}
    task_obj = snapshot.get("task") if isinstance(snapshot.get("task"), dict) else {}
    title = _one_line_text(str(resolved_task.get("title") or task_obj.get("title") or ""))
    is_current = selected_version == current_version
    if not is_current and not include_history:
        raise _error(
            "HISTORICAL_VERSION_REQUIRES_INCLUDE_HISTORY",
            "历史版本必须显式使用 --include-history。",
            version_id=selected_version,
        )
    export_binding = document.get("export_binding") if isinstance(document.get("export_binding"), dict) else {}
    delivery_hint = snapshot.get("delivery_state") if is_current else None
    record = VersionRecord(
        task_id=str(export_binding.get("task_id") or task_id),
        artifact_id=str(document.get("artifact_id") or artifact),
        artifact_title=title,
        task_title=title,
        current_version_id=current_version or None,
        delivery_status=_delivery_status(export_binding.get("delivery_status") or delivery_hint, quality),
        version_id=str(document.get("version_id") or selected_version),
        version=int(document.get("version") or 0),
        content_hash=stored_hash,
        content=content,
        quality=quality,
    )
    return [record], client

def _normalize_heading_text(value: str) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"[*_`~]+", "", text)
    text = re.sub(r"^(?:第?\s*[一二三四五六七八九十百\d]+(?:[、.．]\s*|\s+))", "", text)
    text = re.sub(r"\s+", "", text)
    return text.casefold()


def _strip_duplicate_heading(body: str, unit_title: str) -> str:
    if not body or not unit_title:
        return body
    lines = body.splitlines(keepends=True)
    in_fence = False
    fence_char = ""
    fence_len = 0
    for index, line in enumerate(lines):
        bare = line.rstrip("\r\n")
        fence = re.match(r"^\s*(`{3,}|~{3,})", bare)
        if fence:
            marker = fence.group(1)
            if not in_fence:
                in_fence, fence_char, fence_len = True, marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if in_fence or not bare.strip():
            continue
        heading = ATX_RE.match(bare)
        if not heading:
            return body
        if _normalize_heading_text(heading.group(3) or "") == _normalize_heading_text(unit_title):
            lines.pop(index)
            while index < len(lines) and not lines[index].strip():
                lines.pop(index)
            return "".join(lines)
        return body
    return body


def _demote_headings(body: str, minimum: int = 3) -> str:
    lines = body.splitlines(keepends=True)
    levels: list[int] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in lines:
        bare = line.rstrip("\r\n")
        fence = re.match(r"^\s*(`{3,}|~{3,})", bare)
        if fence:
            marker = fence.group(1)
            if not in_fence:
                in_fence, fence_char, fence_len = True, marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if not in_fence:
            heading = ATX_RE.match(bare)
            if heading:
                levels.append(len(heading.group(2)))
    if not levels:
        return body
    source_min = min(levels)
    output: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in lines:
        bare = line.rstrip("\r\n")
        ending = line[len(bare):]
        fence = re.match(r"^\s*(`{3,}|~{3,})", bare)
        if fence:
            marker = fence.group(1)
            output.append(line)
            if not in_fence:
                in_fence, fence_char, fence_len = True, marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        heading = None if in_fence else ATX_RE.match(bare)
        if not heading:
            output.append(line)
            continue
        source_level = len(heading.group(2))
        target_level = min(6, minimum + source_level - source_min)
        output.append(f"{heading.group(1)}{'#' * target_level}{heading.group(3) or ''}{ending}")
    return "".join(output)


def _reference_keys(raw: str) -> set[str]:
    keys = {raw.strip()}
    try:
        decoded = html.unescape(unquote(raw.strip(), errors="strict"))
    except (UnicodeError, ValueError):
        return keys
    keys.add(decoded)
    try:
        parsed = urlsplit(decoded)
        if parsed.path:
            keys.add(parsed.path)
    except ValueError:
        pass
    return {key for key in keys if key}


def _asset_index(units: list[dict[str, Any]]) -> dict[str, AssetIndexEntry]:
    index: dict[str, AssetIndexEntry] = {}
    for unit in units:
        for asset in unit.get("assets") or []:
            if not isinstance(asset, dict):
                continue
            original = asset.get("original_ref")
            if not isinstance(original, str) or not original.strip():
                continue
            blob_hash = asset.get("blob_hash")
            entry = AssetIndexEntry(
                blob_hash=str(blob_hash) if isinstance(blob_hash, str) and blob_hash else None,
                status=str(asset.get("status") or ""),
                unit_id=str(unit.get("unit_id") or ""),
            )
            for key in _reference_keys(original):
                prior = index.get(key)
                if prior is not None and prior.blob_hash != entry.blob_hash:
                    raise _error(
                        "AMBIGUOUS_ASSET_REFERENCE",
                        "同一图片引用映射到了不同资源。",
                        reference=key,
                    )
                index[key] = entry
    return index


def _validate_relative_image_ref(raw: str) -> str:
    value = raw.strip()
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1].strip()
    if not value:
        raise _error("UNSAFE_IMAGE_REFERENCE", "图片引用为空。")
    try:
        decoded = html.unescape(unquote(value, errors="strict"))
    except (UnicodeError, ValueError) as exc:
        raise _error("UNSAFE_IMAGE_REFERENCE", "图片引用编码无效。") from exc
    if CONTROL_RE.search(decoded):
        raise _error("UNSAFE_IMAGE_REFERENCE", "图片引用包含控制字符。")
    if "\\" in decoded:
        raise _error("UNSAFE_IMAGE_REFERENCE", "图片引用不允许反斜杠路径。")
    parsed = urlsplit(decoded)
    if parsed.scheme or parsed.netloc:
        raise _error("REMOTE_IMAGE_FORBIDDEN", "禁止导出远程图片引用。", scheme=parsed.scheme or None)
    if decoded.startswith("/") or decoded.startswith("//") or DRIVE_RE.match(decoded):
        raise _error("UNSAFE_IMAGE_REFERENCE", "禁止导出绝对路径图片引用。")
    parts = [part for part in parsed.path.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise _error("UNSAFE_IMAGE_REFERENCE", "禁止导出包含 .. 的图片路径。")
    if not parts:
        raise _error("UNSAFE_IMAGE_REFERENCE", "图片引用没有有效文件名。")
    return "/".join(parts)


def _redacted_reference(raw: str) -> str:
    try:
        parsed = urlsplit(html.unescape(raw))
    except ValueError:
        return "<invalid>"
    if parsed.scheme or parsed.netloc:
        return f"{parsed.scheme or '?'}://{parsed.netloc or '?'}/<redacted>"
    return parsed.path


def _image_kind(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    lowered = data.lstrip().lower()
    if lowered.startswith(b"<svg") or (lowered.startswith(b"<?xml") and b"<svg" in lowered[:2048]):
        return "svg"
    return None


def _validate_svg(data: bytes, blob_hash: str) -> None:
    lowered = data.lower()
    if b"<script" in lowered or b"javascript:" in lowered or re.search(rb"\son[a-z]+\s*=", lowered):
        raise _error("UNSAFE_IMAGE_ASSET", "SVG 图片包含可执行内容，拒绝导出。", blob_hash=blob_hash)


def _missing_placeholder(alt: str) -> str:
    clean = CONTROL_RE.sub("", alt).replace("\r", " ").replace("\n", " ")
    clean = re.sub(r"\s+", " ", clean).strip()
    return f"> 图片缺失：{clean}" if clean else "> 图片缺失"

@dataclass
class AssetContext:
    index: dict[str, AssetIndexEntry]
    load_asset: Callable[[str], bytes]
    assets_dir_name: str
    unit_id: str
    used_assets: dict[str, AssetFile] = field(default_factory=dict)
    cache: dict[str, tuple[bytes, str]] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)

    def rewrite(self, raw_ref: str, alt: str) -> str:
        _validate_relative_image_ref(raw_ref)
        entry = None
        for key in _reference_keys(raw_ref):
            if key in self.index:
                entry = self.index[key]
                break
        if entry is None or entry.status == "missing" or not entry.blob_hash:
            self.warnings.append(
                {
                    "code": "MISSING_ASSET",
                    "unit_id": self.unit_id,
                    "reference": _redacted_reference(raw_ref),
                }
            )
            return _missing_placeholder(alt)
        blob_hash = entry.blob_hash
        if not HASH_RE.fullmatch(blob_hash):
            raise _error("INVALID_ASSET_HASH", "图片资源 hash 格式无效。", blob_hash=blob_hash)
        cached = self.cache.get(blob_hash)
        if cached is None:
            try:
                data = self.load_asset(blob_hash)
            except AssetMissing:
                self.warnings.append(
                    {
                        "code": "MISSING_ASSET",
                        "unit_id": self.unit_id,
                        "reference": _redacted_reference(raw_ref),
                    }
                )
                return _missing_placeholder(alt)
            if not isinstance(data, bytes):
                data = bytes(data)
            actual = _sha(data)
            if actual != blob_hash:
                raise _error(
                    "ASSET_HASH_MISMATCH",
                    "图片资源内容 hash 校验失败。",
                    blob_hash=blob_hash,
                    actual=actual,
                )
            kind = _image_kind(data)
            if kind is None:
                raise _error("ASSET_NOT_IMAGE", "引用的本地资源不是受支持的图片。", blob_hash=blob_hash)
            if kind == "svg":
                _validate_svg(data, blob_hash)
            cached = (data, kind)
            self.cache[blob_hash] = cached
        data, kind = cached
        filename = f"{blob_hash[:16]}.{kind}"
        self.used_assets[filename] = AssetFile(
            relative_name=f"{self.assets_dir_name}/{filename}",
            data=data,
            blob_hash=blob_hash,
        )
        return self.used_assets[filename].relative_name


def _reference_label(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


def _rewrite_images_outside_code(text: str, context: AssetContext) -> str:
    def warn_missing(raw_ref: str) -> None:
        context.warnings.append(
            {
                "code": "MISSING_ASSET",
                "unit_id": context.unit_id,
                "reference": _redacted_reference(raw_ref),
            }
        )

    def transform(segment: str) -> str:
        reference_images: list[tuple[str, str]] = []
        for match in REF_IMAGE_RE.finditer(segment):
            label = match.group(2).strip() or match.group(1).strip()
            reference_images.append((_reference_label(label), match.group(1)))

        definitions: dict[str, re.Match[str]] = {}
        for match in REF_DEF_RE.finditer(segment):
            definitions[_reference_label(match.group(1))] = match

        definition_replacements: dict[str, str] = {}
        missing_labels: set[str] = set()
        for key in {key for key, _ in reference_images}:
            definition = definitions.get(key)
            if definition is None:
                missing_labels.add(key)
                warn_missing(f"[{key}]")
                continue
            alt = next((alt for candidate, alt in reference_images if candidate == key), "")
            replacement = context.rewrite(definition.group(2), alt)
            if replacement.startswith(">"):
                missing_labels.add(key)
            else:
                definition_replacements[key] = replacement

        def markdown_image(match: re.Match[str]) -> str:
            replacement = context.rewrite(match.group(2), match.group(1))
            return replacement if replacement.startswith(">") else f"![{match.group(1)}]({replacement})"

        def reference_image(match: re.Match[str]) -> str:
            label = match.group(2).strip() or match.group(1).strip()
            if _reference_label(label) in missing_labels:
                return _missing_placeholder(match.group(1))
            return match.group(0)

        def reference_definition(match: re.Match[str]) -> str:
            key = _reference_label(match.group(1))
            replacement = definition_replacements.get(key)
            if replacement is None:
                return match.group(0)
            start, end = match.span(2)
            return match.group(0)[:start - match.start()] + replacement + match.group(0)[end - match.start():]

        def html_image(match: re.Match[str]) -> str:
            tag = match.group(0)
            source = HTML_SRC_RE.search(tag)
            if source is None:
                raise _error("UNSAFE_IMAGE_REFERENCE", "HTML 图片缺少 src。")
            alt_match = HTML_ALT_RE.search(tag)
            alt = html.unescape(alt_match.group(3)) if alt_match else ""
            replacement = context.rewrite(html.unescape(source.group(3)), alt)
            if replacement.startswith(">"):
                return replacement
            start, end = source.span(3)
            return tag[:start] + replacement + tag[end:]

        segment = REF_IMAGE_RE.sub(reference_image, segment)
        segment = REF_DEF_RE.sub(reference_definition, segment)
        segment = IMAGE_RE.sub(markdown_image, segment)
        return HTML_IMG_RE.sub(html_image, segment)

    pieces = FENCE_OR_CODE_RE.split(text)
    return "".join(piece if index % 2 else transform(piece) for index, piece in enumerate(pieces))

def _unit_title(unit: dict[str, Any], ordinal: int) -> str:
    title = _one_line_text(str(unit.get("title") or ""))
    if title:
        return re.sub(r"^#{1,6}\s*", "", title).strip() or f"单元 {ordinal}"
    body = str(unit.get("body") or "")
    in_fence = False
    for line in body.splitlines():
        fence = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence:
            in_fence = not in_fence
            continue
        heading = None if in_fence else ATX_RE.match(line)
        if heading:
            text = re.sub(r"\s+#+\s*$", "", heading.group(3) or "").strip()
            if text:
                return text
    return f"单元 {ordinal}"


def _front_matter(record: VersionRecord, body_hash: str) -> str:
    values: list[tuple[str, Any]] = [
        ("schema", SCHEMA),
        ("task_id", record.task_id),
        ("artifact_id", record.artifact_id),
        ("version_id", record.version_id),
        ("version", record.version),
        ("content_hash", body_hash),
        ("source_content_hash", record.content_hash),
        ("quality_scope", _quality_scope(record.quality)),
        ("delivery_status", record.delivery_status),
        ("history", not record.is_current),
        ("version_label", "当前版本" if record.is_current else "历史版本"),
    ]
    lines = ["---", "aiedu_reader:"]
    for key, value in values:
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, int):
            rendered = str(value)
        else:
            rendered = json.dumps(value, ensure_ascii=False)
        lines.append(f"  {key}: {rendered}")
    lines.append("---")
    return "\n".join(lines)


def _render_book(
    record: VersionRecord,
    *,
    deps: CoreDeps,
    load_asset: Callable[[str], bytes],
    relative_markdown: Path,
    include_front_matter: bool,
) -> RenderedBook:
    units = record.content.get("units")
    if not isinstance(units, list):
        raise _error("VERSION_CONTENT_INVALID", "版本正文缺少 units。", version_id=record.version_id)
    projected = list(deps.project_units(units))
    if not projected:
        raise _error("EMPTY_VERSION", "版本没有可投影的正文单元。", version_id=record.version_id)
    primary = [unit for unit in projected if unit.get("artifact_role") != "answer"]
    answers = [unit for unit in projected if unit.get("artifact_role") == "answer"]
    chosen = primary or projected
    all_visible = [*chosen, *answers]
    asset_index = _asset_index(all_visible)
    assets_dir_name = f"{relative_markdown.stem}.assets"
    warnings: list[dict[str, Any]] = []
    used_assets: dict[str, AssetFile] = {}
    rendered_units: list[str] = []
    for ordinal, unit in enumerate(chosen, 1):
        title = _unit_title(unit, ordinal)
        context = AssetContext(
            index=asset_index,
            load_asset=load_asset,
            assets_dir_name=assets_dir_name,
            unit_id=str(unit.get("unit_id") or ""),
        )
        body = str(unit.get("body") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        body = _rewrite_images_outside_code(body, context)
        body = _strip_duplicate_heading(body, title)
        body = _demote_headings(body, 3).strip()
        warnings.extend(context.warnings)
        used_assets.update(context.used_assets)
        rendered_units.extend([f"## {title}", "", body, ""])
    end_answers = deps.document_end_answers(chosen).strip()
    if end_answers:
        context = AssetContext(
            index=asset_index,
            load_asset=load_asset,
            assets_dir_name=assets_dir_name,
            unit_id="document_end_answers",
        )
        end_answers = _rewrite_images_outside_code(end_answers, context)
        end_answers = _demote_headings(end_answers, 3).strip()
        warnings.extend(context.warnings)
        used_assets.update(context.used_assets)
        rendered_units.extend(["## 文末参考答案", "", end_answers, ""])
    if answers and primary:
        answer_body = "\n\n".join(
            str(unit.get("body") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
            for unit in answers
        ).strip()
        if answer_body and answer_body != end_answers:
            context = AssetContext(
                index=asset_index,
                load_asset=load_asset,
                assets_dir_name=assets_dir_name,
                unit_id="answer_projection",
            )
            answer_body = _rewrite_images_outside_code(answer_body, context)
            answer_body = _demote_headings(answer_body, 3).strip()
            warnings.extend(context.warnings)
            used_assets.update(context.used_assets)
            rendered_units.extend(["## 独立答案投影", "", answer_body, ""])
    title = _one_line_text(record.title, "教程")
    body = "\n".join([f"# {title}", "", *rendered_units]).rstrip() + "\n"
    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    markdown = _front_matter(record, body_hash) + "\n" + body if include_front_matter else body
    return RenderedBook(
        record=record,
        relative_markdown=relative_markdown,
        markdown=markdown.encode("utf-8"),
        assets=used_assets,
        warnings=warnings,
    )

def _select_asset_loader_db(
    deps: CoreDeps, blob_dir: Path
) -> Callable[[str], bytes]:
    store = deps.blob_store(root=blob_dir)

    def load(blob_hash: str) -> bytes:
        try:
            return store.get(blob_hash)
        except Exception as exc:
            code = getattr(exc, "code", "")
            if code == "BLOB_MISSING":
                raise AssetMissing from exc
            raise _error(code or "ASSET_READ_FAILED", "读取图片资源失败。", blob_hash=blob_hash) from exc

    return load


def _render_all(
    records: list[VersionRecord],
    *,
    deps: CoreDeps,
    load_asset: Callable[[str], bytes],
    artifact_id: str | None,
    task_id: str | None,
    selector: VersionSelector | None,
    include_history: bool,
    include_front_matter: bool,
) -> list[RenderedBook]:
    by_artifact: dict[str, list[VersionRecord]] = {}
    for record in records:
        by_artifact.setdefault(record.artifact_id, []).append(record)
    grouped = (
        len(by_artifact) > 1
        or (artifact_id is None and task_id is None)
        or (selector is None and include_history and len(records) > 1)
    )
    used_stems: set[str] = set()
    group_stems: dict[str, str] = {}
    for index, (aid, rows) in enumerate(by_artifact.items(), 1):
        base = rows[0].title if len(by_artifact) == 1 else (rows[0].artifact_title or rows[0].title)
        group_stems[aid] = _dedupe_name(_safe_filename(base), used_stems, aid[:8] or str(index))
    rendered: list[RenderedBook] = []
    flat_stems: set[str] = set()
    for aid, rows in by_artifact.items():
        for record in rows:
            history = not record.is_current
            if grouped:
                group_stem = group_stems[aid]
                if history:
                    file_stem = _safe_filename(f"{group_stem}-v{record.version}（历史版本）")
                    relative = Path(group_stem) / "历史版本" / f"{file_stem}.md"
                else:
                    file_stem = group_stem
                    relative = Path(group_stem) / f"{file_stem}.md"
            else:
                suffix = f"-v{record.version}（历史版本）" if history else ""
                file_stem = _dedupe_name(
                    _safe_filename(record.title + suffix),
                    flat_stems,
                    record.version_id[:8] or str(record.version),
                )
                relative = Path(f"{file_stem}.md")
            rendered.append(
                _render_book(
                    record,
                    deps=deps,
                    load_asset=load_asset,
                    relative_markdown=relative,
                    include_front_matter=include_front_matter,
                )
            )
    return rendered


def _fsync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _write_staging(staging: Path, books: list[RenderedBook]) -> None:
    for book in books:
        target = staging / book.relative_markdown
        _write_bytes(target, book.markdown)
        for asset in book.assets.values():
            _write_bytes(target.parent / asset.relative_name, asset.data)
    for root, _, _ in os.walk(staging):
        _fsync_directory(Path(root))
    _fsync_directory(staging.parent)


def _publish_staged_directory(staging: Path, output: Path) -> None:
    """Swap a complete staging tree into place, restoring old output on failure."""
    if output.exists() and (output.is_symlink() or not output.is_dir()):
        raise _error("OUTPUT_PATH_UNSAFE", "--output 必须是普通目录，不能是文件或符号链接。")
    backup = output.parent / f".{output.name}.backup-{uuid4().hex}"
    moved_old = False
    installed = False
    try:
        if output.exists():
            os.replace(output, backup)
            moved_old = True
            _fsync_directory(output.parent)
        os.replace(staging, output)
        installed = True
        _fsync_directory(output.parent)
    except Exception:
        if not installed and moved_old and backup.exists() and not output.exists():
            try:
                os.replace(backup, output)
                _fsync_directory(output.parent)
            except OSError:
                # A second rename failure is rare, but the old tree must still
                # return to the user's output path rather than remain hidden.
                try:
                    shutil.copytree(backup, output)
                    for root, _, _ in os.walk(output):
                        _fsync_directory(Path(root))
                    _fsync_directory(output.parent)
                except OSError:
                    pass
        raise
    if backup.exists():
        try:
            shutil.rmtree(backup)
            _fsync_directory(output.parent)
        except OSError:
            # The new output is complete and visible; keep a hidden backup if
            # cleanup is interrupted rather than rolling back a good install.
            pass


def _prepare_output_path(output: str | Path) -> Path:
    path = Path(output).expanduser().resolve()
    if not path.name or path.parent == path:
        raise _error("OUTPUT_PATH_UNSAFE", "必须提供明确的输出目录。")
    if path.exists() and (path.is_symlink() or not path.is_dir()):
        raise _error("OUTPUT_PATH_UNSAFE", "--output 必须是普通目录。")
    return path


def _summary(
    *,
    source_mode: str,
    output: Path,
    dry_run: bool,
    books: list[RenderedBook],
    include_history: bool,
    db_path: Path | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    rows = []
    for book in books:
        rows.append(
            {
                "task_id": book.record.task_id,
                "artifact_id": book.record.artifact_id,
                "version_id": book.record.version_id,
                "version": book.record.version,
                "history": not book.record.is_current,
                "markdown": book.relative_markdown.as_posix(),
                "assets": sorted(asset.relative_name for asset in book.assets.values()),
                "warnings": book.warnings,
            }
        )
    warnings = [warning for row in rows for warning in row["warnings"]]
    return {
        "schema": SUMMARY_SCHEMA,
        "source": {"mode": source_mode, "database": str(db_path) if db_path else None, "base_url": base_url},
        "output": str(output),
        "dry_run": dry_run,
        "include_history": include_history,
        "book_count": len(books),
        "asset_count": sum(len(book.assets) for book in books),
        "warning_count": len(warnings),
        "warnings": warnings,
        "books": rows,
    }

def export_reader_markdown(
    *,
    output: str | Path,
    db_path: str | Path | None = None,
    base_url: str | None = None,
    artifact_id: str | None = None,
    task_id: str | None = None,
    version: str | None = None,
    include_history: bool = False,
    blob_dir: str | Path | None = None,
    dry_run: bool = False,
    include_front_matter: bool = True,
) -> dict[str, Any]:
    """Export committed TutorialVersion rows to a complete Markdown tree."""
    if bool(db_path) == bool(base_url):
        raise _error("SOURCE_REQUIRED", "必须且只能指定 --db 或 --base-url 之一。")
    if not str(output).strip():
        raise _error("OUTPUT_REQUIRED", "必须显式指定 --output 目录。")
    if base_url and not task_id:
        raise _error("TASK_REQUIRED", "API 模式必须指定 --task。")
    selector = _parse_version_selector(version)
    output_path = _prepare_output_path(output)
    db_path_obj = _database_path(db_path) if db_path else None
    env_blob = os.environ.get("AIEDU_BLOB_DIR")
    resolved_blob = (
        Path(blob_dir).expanduser().resolve()
        if blob_dir
        else Path(env_blob).expanduser().resolve()
        if env_blob
        else (db_path_obj.parent / "blobs").resolve()
        if db_path_obj
        else None
    )
    deps = _load_dependencies(resolved_blob)
    if db_path_obj is not None:
        if resolved_blob is None:
            raise _error("BLOB_DIRECTORY_REQUIRED", "无法确定 BlobStore 目录。")
        records = _load_db_records(
            db_path_obj,
            artifact_id,
            task_id,
            selector,
            include_history,
            deps,
            resolved_blob,
        )
        load_asset = _select_asset_loader_db(deps, resolved_blob)
        source_mode = "sqlite"
    else:
        assert base_url is not None and task_id is not None
        records, client = _load_api_records(
            base_url, task_id, artifact_id, selector, include_history
        )
        load_asset = client.asset
        source_mode = "api"
    rendered = _render_all(
        records,
        deps=deps,
        load_asset=load_asset,
        artifact_id=artifact_id,
        task_id=task_id,
        selector=selector,
        include_history=include_history,
        include_front_matter=include_front_matter,
    )
    summary = _summary(
        source_mode=source_mode,
        output=output_path,
        dry_run=dry_run,
        books=rendered,
        include_history=include_history,
        db_path=db_path_obj,
        base_url=base_url,
    )
    if dry_run:
        return summary
    output_path.parent.mkdir(parents=True, exist_ok=True)
    staging = output_path.parent / f".{output_path.name}.staging-{uuid4().hex}"
    try:
        staging.mkdir()
        _write_staging(staging, rendered)
        _publish_staged_directory(staging, output_path)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return summary


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="只读导出 AI Edu 已提交 TutorialVersion 为 Reader Markdown。"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", help="一致性只读 SQLite 数据库路径")
    source.add_argument("--base-url", help="本机回环 AI Edu 地址（API 模式必须同时给 --task）")
    parser.add_argument("--output", required=True, help="用户显式指定的输出目录")
    parser.add_argument("--artifact", dest="artifact_id", help="Tutorial/artifact ID")
    parser.add_argument("--task", dest="task_id", help="LearningGoal/task ID")
    parser.add_argument("--version", help="版本 ID；或配合 --artifact/--task 使用 vN/N")
    parser.add_argument("--include-history", action="store_true", help="允许/包含历史版本")
    parser.add_argument("--blob-dir", help="DB 模式的 BlobStore 目录；默认数据库同级 blobs")
    parser.add_argument("--no-front-matter", action="store_true", help="不生成 aiedu.reader.markdown.v1 front matter")
    parser.add_argument("--dry-run", action="store_true", help="只校验并输出摘要，不写文件")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出摘要")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        summary = export_reader_markdown(
            output=args.output,
            db_path=args.db,
            base_url=args.base_url,
            artifact_id=args.artifact_id,
            task_id=args.task_id,
            version=args.version,
            include_history=args.include_history,
            blob_dir=args.blob_dir,
            dry_run=args.dry_run,
            include_front_matter=not args.no_front_matter,
        )
    except ReaderExportError as exc:
        if args.json:
            print(json.dumps({"ok": False, **exc.as_dict()}, ensure_ascii=False, indent=2), file=sys.stderr)
        else:
            print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 2
    except Exception as exc:  # Last-resort boundary: never emit a half publication.
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "code": "UNEXPECTED_EXPORT_FAILURE", "message": str(exc)},
                    ensure_ascii=False,
                    indent=2,
                ),
                file=sys.stderr,
            )
        else:
            print(f"UNEXPECTED_EXPORT_FAILURE: {exc}", file=sys.stderr)
        return 1
    payload = {"ok": True, **summary}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        action = "预检完成" if args.dry_run else "导出完成"
        print(f"{action}：{summary['book_count']} 本，{summary['asset_count']} 个图片资源，输出 {summary['output']}")
        for warning in summary["warnings"]:
            print(f"警告 {warning['code']}：{warning.get('reference') or warning.get('unit_id') or ''}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
