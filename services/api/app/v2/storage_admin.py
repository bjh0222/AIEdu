"""Read-only storage inventory and offline-prune guidance for the settings API.

The web process may inspect the database and write retention.json. It must not
delete audit rows or VACUUM the live database: those operations require the
explicit offline CLI from scripts/prune_storage.py.
"""
from __future__ import annotations

import importlib.util
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..config import settings
from .contracts import DomainError
from .storage import configured_database_path
from .storage_policy import read_policy

HARD_KEEP_ROWS = 500


def _tree_bytes(root: Path) -> tuple[int, int]:
    """Return (regular-file bytes, skipped reparse entries) without following links."""
    if not root.exists():
        return 0, 0
    if root.is_symlink():
        return 0, 1
    total = skipped = 0
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                try:
                    if entry.is_symlink():
                        skipped += 1
                        continue
                    if entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                    elif entry.is_dir(follow_symlinks=False):
                        child_bytes, child_skipped = _tree_bytes(Path(entry.path))
                        total += child_bytes
                        skipped += child_skipped
                except OSError:
                    skipped += 1
    except OSError:
        skipped += 1
    return total, skipped


def _file_bytes(path: Path) -> int:
    return path.stat().st_size if path.is_file() and not path.is_symlink() else 0


def _database_path() -> Path:
    path = configured_database_path()
    if path is None or not path.is_file():
        raise DomainError("STORAGE_DATABASE_UNAVAILABLE", 503)
    return path


def _db_connect() -> sqlite3.Connection:
    path = _database_path()
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)
    connection.execute("PRAGMA busy_timeout=30000")
    return connection


def _scalar(connection: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> Any:
    row = connection.execute(sql, params).fetchone()
    return row[0] if row else None


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    return bool(_scalar(connection, "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def _user_database_payload_bytes(connection: sqlite3.Connection) -> int:
    total = 0
    if _table_exists(connection, "tutorial_versions"):
        total += int(_scalar(connection, "SELECT COALESCE(SUM(length(CAST(content_json AS BLOB))),0) FROM tutorial_versions") or 0)
    if _table_exists(connection, "goal_materials"):
        total += int(_scalar(connection, "SELECT COALESCE(SUM(length(CAST(text_excerpt AS BLOB))),0) FROM goal_materials") or 0)
    if _table_exists(connection, "tutorials"):
        total += int(_scalar(connection, "SELECT COALESCE(SUM(length(CAST(title AS BLOB))),0) FROM tutorials") or 0)
    return total


def _blockers(connection: sqlite3.Connection) -> list[str]:
    now = time.time()
    blockers: list[str] = []
    jobs = int(_scalar(connection, "SELECT COUNT(*) FROM generation_jobs WHERE status IN ('queued','running')") or 0)
    if jobs:
        blockers.append(f"ACTIVE_JOBS={jobs}")
    if _table_exists(connection, "proposition_analysis_jobs"):
        analysis = int(_scalar(connection, "SELECT COUNT(*) FROM proposition_analysis_jobs WHERE status IN ('queued','running')") or 0)
        if analysis:
            blockers.append(f"ACTIVE_ANALYSIS_JOBS={analysis}")
    leases = int(_scalar(connection, "SELECT COUNT(*) FROM generation_jobs WHERE COALESCE(lease_until,0) > ?", (now,)) or 0)
    if leases:
        blockers.append(f"ACTIVE_LEASES={leases}")
    calls = int(_scalar(connection, "SELECT COUNT(*) FROM generation_call_dispatches WHERE status IN ('sent','authorized','unknown')") or 0)
    if calls:
        blockers.append(f"UNSETTLED_DISPATCHES={calls}")
    return blockers


def _database_sizes(path: Path) -> dict[str, int]:
    names = (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm"), path.with_name(path.name + "-journal"))
    values = {candidate.name: _file_bytes(candidate) for candidate in names}
    return {"database": values[path.name], "wal": values[path.name + "-wal"],
            "shm": values[path.name + "-shm"], "journal": values[path.name + "-journal"]}


def _config_bytes() -> int:
    names = ("model-settings.json", "retention.json", "resource-policy.json")
    return sum(_file_bytes(settings.private_root / name) for name in names)


def usage() -> dict[str, Any]:
    db_path = _database_path()
    db_sizes = _database_sizes(db_path)
    db_bytes = sum(db_sizes.values())
    material_bytes, material_skipped = _tree_bytes(Path(settings.materials_dir))
    export_bytes, export_skipped = _tree_bytes(Path(settings.v2_export_dir))
    blob_bytes, blob_skipped = _tree_bytes(Path(settings.v2_blob_dir))
    analysis_bytes, analysis_skipped = _tree_bytes(Path(settings.analysis_dir))
    backup_bytes, backup_skipped = _tree_bytes(Path(settings.backup_dir))
    logs_path = settings.private_root / "logs"
    logs_bytes, logs_skipped = _tree_bytes(logs_path)
    logs_bytes += _file_bytes(settings.private_root / "errors.log")
    config_bytes = _config_bytes()
    with _db_connect() as connection:
        user_db_bytes = min(db_bytes, _user_database_payload_bytes(connection))
        blockers = _blockers(connection)
        completed_runs = int(_scalar(connection, "SELECT COUNT(*) FROM generation_jobs WHERE status IN ('done','completed','success')") or 0)
    run_db_bytes = max(0, db_bytes - user_db_bytes)
    user_assets_bytes = user_db_bytes + material_bytes + export_bytes + blob_bytes
    run_artifacts_bytes = run_db_bytes + analysis_bytes + backup_bytes + logs_bytes
    total_bytes = user_assets_bytes + run_artifacts_bytes + config_bytes
    breakdown = [
        {"key": "user_database_estimate", "label": "教程与资料数据库内容", "domain": "user_assets", "bytes": user_db_bytes, "estimated": True,
         "detail": "按 content_json/text_excerpt 逻辑字节估算；不是页级精确值。"},
        {"key": "materials", "label": "资料原文件", "domain": "user_assets", "bytes": material_bytes, "estimated": False, "detail": "materials/ 目录"},
        {"key": "exports", "label": "导出文件", "domain": "user_assets", "bytes": export_bytes, "estimated": False, "detail": "exports/ 目录"},
        {"key": "blobs", "label": "引用与外部附件 blob", "domain": "user_assets", "bytes": blob_bytes, "estimated": False, "detail": "为避免误删，全部按用户数据保留。"},
        {"key": "audit_database_estimate", "label": "审计与运行数据库空间", "domain": "run_artifacts", "bytes": run_db_bytes, "estimated": True,
         "detail": "数据库文件总量减去用户内容逻辑估算；包含 delta、索引和页开销。"},
        {"key": "analysis", "label": "分析产物", "domain": "run_artifacts", "bytes": analysis_bytes, "estimated": False, "detail": "analysis/ 目录"},
        {"key": "backups", "label": "备份目录", "domain": "run_artifacts", "bytes": backup_bytes, "estimated": False, "detail": "backups/ 目录"},
        {"key": "logs", "label": "运行日志", "domain": "run_artifacts", "bytes": logs_bytes, "estimated": False, "detail": "logs/ 与 errors.log"},
        {"key": "config", "label": "配置", "domain": "config", "bytes": config_bytes, "estimated": False, "detail": "模型、保留策略与资源策略配置；不参与清理。"},
    ]
    return {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "total_bytes": total_bytes,
        "user_assets_bytes": user_assets_bytes,
        "run_artifacts_bytes": run_artifacts_bytes,
        "config_bytes": config_bytes,
        "database_bytes": db_bytes,
        "database_parts": db_sizes,
        "breakdown": breakdown,
        "blockers": blockers,
        "growth_per_run_bytes": int(db_bytes / completed_runs) if completed_runs else None,
        "growth_basis": "database_bytes_divided_by_completed_runs",
        "skipped_reparse_entries": material_skipped + export_skipped + blob_skipped + analysis_skipped + backup_skipped + logs_skipped,
        "retention": read_policy(),
    }


def _shell_quote(value: str) -> str:
    return '"' + value.replace('"', '\\"') + '"'


def _command(db_path: Path, keep_days: int | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = settings.private_root / "backups" / f"delta-prune-{stamp}.db"
    archive = settings.private_root / "archive" / f"delta-prune-{stamp}.csv.gz"
    archive.parent.mkdir(parents=True, exist_ok=True)
    days = "" if keep_days is None else f" --keep-days {keep_days}"
    return (
        f"python scripts/prune_storage.py --database {_shell_quote(str(db_path))}"
        f"{days} --execute --offline-confirmed --allow-production-database"
        f" --backup {_shell_quote(str(backup))} --archive {_shell_quote(str(archive))}"
        " --backup-mode protected --compact --enable-incremental-auto-vacuum"
    )


def _load_prune_module():
    repo = Path(__file__).resolve().parents[4]
    script = repo / "scripts" / "prune_storage.py"
    spec = importlib.util.spec_from_file_location("aiedu_prune_storage_api", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def prune_preview(*, keep_days: int | None = None, full_scan: bool = False) -> dict[str, Any]:
    db_path = _database_path()
    policy = read_policy()
    if keep_days is None:
        keep_days = policy["delta_days"]
    with _db_connect() as connection:
        blockers = _blockers(connection)
        max_seq = int(_scalar(connection, "SELECT COALESCE(MAX(txn_seq),0) FROM migration_delta_log") or 0)
        if keep_days is None:
            eligible_rows = 0
        else:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            eligible_rows = int(_scalar(
                connection,
                "SELECT COUNT(*) FROM migration_delta_log "
                "WHERE txn_seq <= ? AND (created_at IS NULL OR created_at < ?)",
                (max_seq - HARD_KEEP_ROWS, cutoff),
            ) or 0)
    if keep_days is None:
        return {
            "dry_run": True, "requires_full_scan": False, "estimated": True,
            "blockers": blockers, "deleted_rows": 0, "will_free_bytes": 0,
            "retention_days": None, "database": str(db_path),
            "command": None, "reason": "RETENTION_DISABLED",
            "execution": "offline_cli_required",
            "backup_mode": "protected",
        }
    if full_scan:
        report = _load_prune_module().report_database(db_path, keep_days=keep_days, include_untimestamped=True)
        plan = report["plan"]
        return {
            "dry_run": True, "requires_full_scan": False, "estimated": False,
            "blockers": report.get("blockers", blockers),
            "deleted_rows": plan["eligible_rows"],
            "will_free_bytes": plan["eligible_payload_bytes"],
            "retention_days": keep_days,
            "database": str(db_path),
            "command": _command(db_path, keep_days),
            "reason": "FULL_SCAN",
            "execution": "offline_cli_required",
            "backup_mode": "protected",
        }
    # The row count is exact under the current policy and only scans the
    # primary-key range plus timestamps; payload bytes remain an offline-CLI
    # calculation.
    return {
        "dry_run": True,
        "requires_full_scan": True,
        "estimated": True,
        "blockers": blockers,
        "deleted_rows": eligible_rows,
        "will_free_bytes": None,
        "retention_days": keep_days,
        "database": str(db_path),
        "command": _command(db_path, keep_days),
        "reason": "QUICK_ROW_COUNT_EXACT_BYTES_DEFERRED",
        "execution": "offline_cli_required",
        "backup_mode": "protected",
        "note": "行数已按当前保留策略统计；实际释放字节、保护表小备份和 integrity 校验由离线 CLI 执行。网页不会直接删除主库。",
    }
