#!/usr/bin/env python3
"""Manual, offline-only pruning for AI Edu delta audit rows.

The default action is a read-only report. Destructive execution requires an
explicit database path, --execute, --offline-confirmed, a new backup file, a
new metadata archive, and a verified restore copy. It never runs on startup and
never removes jobs, dispatches, materials, tutorials, versions, exports, or
other user assets.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
from contextlib import closing
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "services" / "api"
sys.path.insert(0, str(BACKEND_ROOT))

from app.config import settings  # noqa: E402
from app.v2.storage_policy import read_policy, record_last_prune  # noqa: E402

HARD_KEEP_ROWS = 500
HARD_KEEP_HOURS = 24
REQUIRED_TABLES = ("migration_delta_log", "generation_jobs", "generation_call_dispatches")
REQUIRED_COLUMNS = {
    "migration_delta_log": {"txn_seq", "event_id", "entity_type", "entity_id", "operation",
                             "before_json", "after_json", "schema_version", "applied_key",
                             "changed_columns", "before_bytes", "after_bytes", "payload_state", "created_at"},
    "generation_jobs": {"id", "status", "lease_until"},
    "generation_call_dispatches": {"call_id", "status", "outcome"},
}
ACTIVE_JOB_STATUSES = ("queued", "running")
ACTIVE_CALL_STATUSES = ("sent", "authorized", "unknown")
PROTECTED_BACKUP_EXCLUDED = ("migration_delta_log",)
BACKUP_MODES = ("protected", "full")
DELTA_BACKUP_PREFIX = "delta-prune-"
ARCHIVE_COLUMNS = (
    "txn_seq", "event_id", "entity_type", "entity_id", "operation",
    "before_bytes", "after_bytes", "changed_columns",
    "schema_version", "payload_state", "applied_key", "created_at",
)


class PruneError(RuntimeError):
    def __init__(self, message: str, *, receipt: dict | None = None):
        super().__init__(message)
        self.receipt = receipt


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _connect(path: Path, readonly: bool = False) -> sqlite3.Connection:
    uri = path.resolve().as_uri()
    if readonly:
        uri += "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=30, isolation_level=None)
    connection.execute("PRAGMA busy_timeout=30000")
    return connection


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _require_schema(connection: sqlite3.Connection) -> None:
    names = _table_names(connection)
    missing = sorted(set(REQUIRED_TABLES) - names)
    if missing:
        raise PruneError("SCHEMA_MISSING: " + ", ".join(missing))
    for table, required in REQUIRED_COLUMNS.items():
        columns = {row[1] for row in connection.execute(f"PRAGMA table_info({_quote(table)})")}
        absent = sorted(required - columns)
        if absent:
            raise PruneError("SCHEMA_MISSING: " + ", ".join(f"{table}.{column}" for column in absent))


def _table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    return {
        name: int(connection.execute(f"SELECT COUNT(*) FROM {_quote(name)}").fetchone()[0])
        for name in sorted(_table_names(connection))
    }


def _activity_blockers(connection: sqlite3.Connection, now: float) -> list[str]:
    blockers: list[str] = []
    jobs = connection.execute(
        f"SELECT COUNT(*) FROM generation_jobs WHERE status IN ({','.join('?' for _ in ACTIVE_JOB_STATUSES)})",
        ACTIVE_JOB_STATUSES,
    ).fetchone()[0]
    if jobs:
        blockers.append(f"ACTIVE_JOBS={jobs}")
    if "proposition_analysis_jobs" in _table_names(connection):
        analysis_jobs = connection.execute(
            f"SELECT COUNT(*) FROM proposition_analysis_jobs "
            f"WHERE status IN ({','.join('?' for _ in ACTIVE_JOB_STATUSES)})",
            ACTIVE_JOB_STATUSES,
        ).fetchone()[0]
        if analysis_jobs:
            blockers.append(f"ACTIVE_ANALYSIS_JOBS={analysis_jobs}")
    leases = connection.execute(
        "SELECT COUNT(*) FROM generation_jobs WHERE COALESCE(lease_until,0) > ?", (now,)
    ).fetchone()[0]
    if leases:
        blockers.append(f"ACTIVE_LEASES={leases}")
    # `quarantined` is an explicitly isolated historical outcome. It does
    # not occupy execution or make the primary database unsafe to prune.
    calls = connection.execute(
        "SELECT COUNT(*) FROM generation_call_dispatches "
        f"WHERE status IN ({','.join('?' for _ in ACTIVE_CALL_STATUSES)}) "
        "OR (outcome='unknown' AND status!='quarantined')",
        ACTIVE_CALL_STATUSES,
    ).fetchone()[0]
    if calls:
        blockers.append(f"UNSETTLED_DISPATCHES={calls}")
    return blockers


def _storage_metrics(database: Path, connection: sqlite3.Connection) -> dict:
    page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
    page_count = int(connection.execute("PRAGMA page_count").fetchone()[0])
    freelist = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
    auto_vacuum = int(connection.execute("PRAGMA auto_vacuum").fetchone()[0])
    journal_mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0])
    files = {}
    for candidate in (
        database,
        database.with_name(database.name + "-wal"),
        database.with_name(database.name + "-shm"),
        database.with_name(database.name + "-journal"),
    ):
        if candidate.is_file():
            files[candidate.name] = candidate.stat().st_size
    return {
        "file_bytes": files.get(database.name, 0),
        "wal_bytes": files.get(database.name + "-wal", 0),
        "shm_bytes": files.get(database.name + "-shm", 0),
        "journal_bytes": files.get(database.name + "-journal", 0),
        "page_size": page_size,
        "page_count": page_count,
        "freelist_pages": freelist,
        "auto_vacuum": auto_vacuum,
        "auto_vacuum_name": {0: "none", 1: "full", 2: "incremental"}.get(auto_vacuum, "unknown"),
        "journal_mode": journal_mode,
        "disk_free_bytes": shutil.disk_usage(database.parent).free,
    }


def _copy_size_bound(database: Path, connection: sqlite3.Connection) -> int:
    """Conservative space needed for one SQLite backup file."""
    page_bytes = (
        int(connection.execute("PRAGMA page_size").fetchone()[0])
        * int(connection.execute("PRAGMA page_count").fetchone()[0])
    )
    file_bytes = 0
    for suffix in ("", "-wal", "-journal"):
        candidate = database.with_name(database.name + suffix)
        if candidate.is_file():
            file_bytes += candidate.stat().st_size
    return max(page_bytes, file_bytes)


def _row_payload_bytes_sql() -> str:
    return "(COALESCE(length(CAST(before_json AS BLOB)),0)+COALESCE(length(CAST(after_json AS BLOB)),0))"


def _timestamp_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _plan(connection: sqlite3.Connection, keep_days: int, include_untimestamped: bool = True,
          now: datetime | None = None) -> dict:
    if type(keep_days) is not int or keep_days < 1:
        raise PruneError("KEEP_DAYS_INVALID")
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=keep_days)
    recent_cutoff = now - timedelta(hours=HARD_KEEP_HOURS)
    cutoff_text, recent_text = _timestamp_text(cutoff), _timestamp_text(recent_cutoff)
    max_seq = int(connection.execute("SELECT COALESCE(MAX(txn_seq),0) FROM migration_delta_log").fetchone()[0])
    max_keep_seq = max_seq - HARD_KEEP_ROWS
    clauses = ["txn_seq <= ?"]
    params: list[object] = [max_keep_seq]
    if include_untimestamped:
        clauses.append("(created_at IS NULL OR created_at < ?)")
        params.append(cutoff_text)
    else:
        clauses.append("created_at IS NOT NULL AND created_at < ?")
        params.append(cutoff_text)
    where = " AND ".join(clauses)
    eligible_rows = int(connection.execute(
        f"SELECT COUNT(*) FROM migration_delta_log WHERE {where}", params
    ).fetchone()[0])
    total_rows = int(connection.execute("SELECT COUNT(*) FROM migration_delta_log").fetchone()[0])
    legacy_rows = int(connection.execute(
        "SELECT COUNT(*) FROM migration_delta_log WHERE created_at IS NULL"
    ).fetchone()[0])
    recent_rows = int(connection.execute(
        "SELECT COUNT(*) FROM migration_delta_log WHERE created_at IS NULL OR created_at >= ?",
        (recent_text,),
    ).fetchone()[0])

    def estimate_bytes(row_count: int, clause: str = "", values: tuple[object, ...] = ()) -> int:
        if row_count <= 0:
            return 0
        where_sql = f" WHERE {clause}" if clause else ""
        sample = connection.execute(
            "SELECT COALESCE(AVG(payload_bytes),0),COUNT(*) FROM ("
            f"SELECT {_row_payload_bytes_sql()} AS payload_bytes "
            f"FROM migration_delta_log{where_sql} ORDER BY txn_seq DESC LIMIT 64"
            ")",
            values,
        ).fetchone()
        average, sampled = sample
        return int(round(float(average or 0) * row_count)) if sampled else 0
    return {
        "keep_days": keep_days,
        "cutoff": cutoff_text,
        "hard_keep_rows": HARD_KEEP_ROWS,
        "hard_keep_hours": HARD_KEEP_HOURS,
        "max_txn_seq": max_seq,
        "max_keep_txn_seq": max_keep_seq,
        "include_untimestamped": include_untimestamped,
        "eligible_rows": eligible_rows,
        "eligible_payload_bytes": estimate_bytes(eligible_rows, where, tuple(params)),
        "total_rows": total_rows,
        "total_payload_bytes": estimate_bytes(total_rows),
        "legacy_untimestamped_rows": legacy_rows,
        "legacy_untimestamped_bytes": estimate_bytes(legacy_rows, "created_at IS NULL"),
        "recent_or_unknown_age_rows": recent_rows,
        "recent_or_unknown_age_bytes": estimate_bytes(
            recent_rows, "created_at IS NULL OR created_at >= ?", (recent_text,)
        ),
        "payload_bytes_estimated": True,
        "payload_estimation_sample_rows": 64,
        "policy_warning": (
            "LEGACY_UNTIMESTAMPED_ROWS_INCLUDED_UNDER_HARD_KEEP"
            if include_untimestamped and legacy_rows else None
        ),
        "where": where,
        "where_params": params,
    }


def _configured_sqlite_path() -> Path | None:
    prefix = "sqlite:///"
    url = settings.database_url
    if not url.startswith(prefix):
        return None
    raw = url[len(prefix):]
    if raw == ":memory:" or raw.startswith("file:"):
        return None
    return Path(raw).resolve()


def _known_production_path(database: Path) -> bool:
    resolved = database.resolve()
    known = {
        (settings.private_root / "aiedu.db").resolve(),
        Path("D:/桌面/dsh/ai-edu/services/api/data/aiedu.db").resolve(),
    }
    configured = _configured_sqlite_path()
    if configured is not None:
        known.add(configured)
    # Product databases are named aiedu.db. Requiring an explicit override for
    # every such file is deliberately conservative on custom installs.
    if resolved.name.lower() == "aiedu.db" or resolved in known:
        return True
    # A hard link can point at production data under an innocuous scratch name.
    for candidate in known:
        try:
            if resolved.is_file() and candidate.is_file() and os.path.samefile(resolved, candidate):
                return True
        except OSError:
            continue
    return False


def _database_sidecars(database: Path) -> set[Path]:
    return {
        database,
        database.with_name(database.name + "-wal"),
        database.with_name(database.name + "-shm"),
        database.with_name(database.name + "-journal"),
    }


def _remove_database_files(database: Path) -> None:
    for path in _database_sidecars(database):
        path.unlink(missing_ok=True)


def _has_reparse_component(path: Path) -> bool:
    absolute = Path(os.path.abspath(path))
    for candidate in (absolute, *absolute.parents):
        try:
            if candidate.is_symlink():
                return True
            if candidate.exists() and getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400:
                return True
        except OSError:
            return True
    return False


def _validate_execution_paths(database: Path, backup: Path, archive: Path) -> tuple[Path, ...]:
    if any(_has_reparse_component(path) for path in (database, backup, archive)):
        raise PruneError("UNSAFE_EXECUTION_PATH")
    database, backup, archive = database.resolve(), backup.resolve(), archive.resolve()
    restore_check = backup.with_name(backup.name + ".restore-check.db")
    manifest = archive.with_name(archive.name + ".manifest.json")
    outputs = (backup, archive, restore_check, manifest)
    if len(set(outputs)) != len(outputs):
        raise PruneError("OUTPUT_PATH_COLLISION")
    if any(path in _database_sidecars(database) for path in outputs):
        raise PruneError("DATABASE_SIDECAR_PATH_FORBIDDEN")
    if any(
        path in _database_sidecars(other)
        for path in outputs
        for other in outputs
        if path != other
    ):
        raise PruneError("OUTPUT_SIDECAR_COLLISION")
    if not backup.parent.is_dir():
        raise PruneError("BACKUP_PARENT_MISSING")
    if not archive.parent.is_dir():
        raise PruneError("ARCHIVE_PARENT_MISSING")
    if any(
        sidecar.exists()
        for output in outputs
        for sidecar in _database_sidecars(output)
        if sidecar != output
    ):
        raise PruneError("STALE_OUTPUT_SIDECAR")
    if any(path.exists() for path in outputs):
        raise PruneError("UNSAFE_EXECUTION_PATH")
    return database, backup, archive, restore_check, manifest


def _copy_database(source: Path, target: Path) -> None:
    if _has_reparse_component(source) or _has_reparse_component(target):
        raise PruneError("UNSAFE_DATABASE_COPY")
    source, target = source.resolve(), target.resolve()
    if (source == target or not source.is_file() or target.exists()
            or not target.parent.is_dir()
            or any(path.exists() for path in _database_sidecars(target) - {target})):
        raise PruneError("UNSAFE_DATABASE_COPY")
    pending = target.with_name(f".{target.name}.pending-{uuid4().hex}")
    try:
        with closing(_connect(source, readonly=True)) as src, closing(_connect(pending)) as dst:
            src.backup(dst)
            dst.commit()
        if target.exists() or any(path.exists() for path in _database_sidecars(target) - {target}):
            raise PruneError("UNSAFE_DATABASE_COPY")
        os.replace(pending, target)
    finally:
        for path in _database_sidecars(pending):
            path.unlink(missing_ok=True)


def _protected_expected_counts(counts: dict[str, int]) -> dict[str, int]:
    return {name: value for name, value in counts.items() if name not in PROTECTED_BACKUP_EXCLUDED}


def _protected_payload_bytes(connection: sqlite3.Connection) -> int:
    """Estimate non-delta data bytes without scanning the multi-GB delta table."""
    total = 0
    for name in sorted(_table_names(connection)):
        if name in PROTECTED_BACKUP_EXCLUDED:
            continue
        columns = [
            row[1] for row in connection.execute(f"PRAGMA table_info({_quote(name)})")
        ]
        if not columns:
            continue
        expression = "+".join(
            f"COALESCE(length(CAST({_quote(column)} AS BLOB)),0)" for column in columns
        )
        total += int(
            connection.execute(
                f"SELECT COALESCE(SUM({expression}),0) FROM {_quote(name)}"
            ).fetchone()[0]
        )
    return total


def _copy_protected_database(source: Path, target: Path) -> None:
    """Create a small consistent backup of user/protected tables.

    `migration_delta_log` is deliberately excluded: its metadata is archived
    separately, and startup recreates the table and schema-owned triggers if a
    backup ever has to be restored. Copying the 46 GB payload again would defeat
    the purpose of pruning it.
    """
    if _has_reparse_component(source) or _has_reparse_component(target):
        raise PruneError("UNSAFE_DATABASE_COPY")
    source, target = source.resolve(), target.resolve()
    if (source == target or not source.is_file() or target.exists()
            or not target.parent.is_dir()
            or any(path.exists() for path in _database_sidecars(target) - {target})):
        raise PruneError("UNSAFE_DATABASE_COPY")
    pending = target.with_name(f".{target.name}.pending-{uuid4().hex}")
    try:
        with closing(_connect(pending)) as destination:
            destination.execute("PRAGMA journal_mode=DELETE")
            destination.execute("PRAGMA foreign_keys=OFF")
            destination.execute("ATTACH DATABASE ? AS src", (source.as_uri() + "?mode=ro",))
            destination.execute("BEGIN")
            tables = destination.execute(
                "SELECT name,sql FROM src.sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN (" + ",".join("?" for _ in PROTECTED_BACKUP_EXCLUDED) + ") "
                "ORDER BY name",
                PROTECTED_BACKUP_EXCLUDED,
            ).fetchall()
            if not tables:
                raise PruneError("PROTECTED_BACKUP_EMPTY")
            for name, ddl in tables:
                if not ddl or ddl.lstrip().upper().startswith("CREATE VIRTUAL TABLE"):
                    raise PruneError(f"PROTECTED_BACKUP_UNSUPPORTED_TABLE: {name}")
                destination.execute(ddl)
            for name, _ in tables:
                columns = [
                    row[1]
                    for row in destination.execute(
                        f"PRAGMA src.table_xinfo({_quote(name)})"
                    ).fetchall()
                    if row[6] == 0
                ]
                if not columns:
                    continue
                column_sql = ",".join(_quote(column) for column in columns)
                destination.execute(
                    f"INSERT INTO {_quote(name)} ({column_sql}) "
                    f"SELECT {column_sql} FROM src.{_quote(name)}"
                )
            indexes = destination.execute(
                "SELECT sql FROM src.sqlite_master "
                "WHERE type='index' AND sql IS NOT NULL "
                "AND tbl_name NOT IN (" + ",".join("?" for _ in PROTECTED_BACKUP_EXCLUDED) + ") "
                "ORDER BY name",
                PROTECTED_BACKUP_EXCLUDED,
            ).fetchall()
            for (ddl,) in indexes:
                destination.execute(ddl)
            user_version = int(destination.execute("PRAGMA src.user_version").fetchone()[0])
            destination.execute(f"PRAGMA main.user_version={user_version}")
            destination.commit()
            destination.execute("DETACH DATABASE src")
            integrity = str(destination.execute("PRAGMA main.integrity_check").fetchone()[0])
            if integrity != "ok":
                raise PruneError("PROTECTED_BACKUP_INTEGRITY_FAILED")
        if target.exists() or any(path.exists() for path in _database_sidecars(target) - {target}):
            raise PruneError("UNSAFE_DATABASE_COPY")
        os.replace(pending, target)
    finally:
        for path in _database_sidecars(pending):
            path.unlink(missing_ok=True)


def _check_protected_copy(path: Path, expected_counts: dict[str, int]) -> dict:
    protected_expected = _protected_expected_counts(expected_counts)
    with closing(_connect(path, readonly=True)) as connection:
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        counts = _table_counts(connection)
        user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if integrity != "ok":
        raise PruneError("RESTORE_INTEGRITY_FAILED")
    if counts != protected_expected:
        raise PruneError("RESTORE_COUNT_MISMATCH")
    if any(name in counts for name in PROTECTED_BACKUP_EXCLUDED):
        raise PruneError("PROTECTED_BACKUP_CONTAINS_EXCLUDED_TABLE")
    return {
        "integrity_check": integrity,
        "table_counts": counts,
        "user_version": user_version,
        "excluded_tables": list(PROTECTED_BACKUP_EXCLUDED),
    }


def _check_copy(path: Path, expected_counts: dict[str, int]) -> dict:
    with closing(_connect(path, readonly=True)) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        counts = _table_counts(connection)
        user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if integrity != "ok":
        raise PruneError("RESTORE_INTEGRITY_FAILED")
    if counts != expected_counts:
        raise PruneError("RESTORE_COUNT_MISMATCH")
    return {"integrity_check": integrity, "table_counts": counts, "user_version": user_version}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_digest(manifest: dict) -> str:
    payload = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _archive_row_count(path: Path) -> int:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader, None)
        if header != list(ARCHIVE_COLUMNS):
            raise PruneError("ARCHIVE_COLUMNS_MISMATCH")
        return sum(1 for _ in reader)


def _verify_archive_pair(archive: Path, manifest_path: Path, backup: Path, *,
                         expected_backup_sha256: str = "") -> dict:
    if not archive.is_file() or not manifest_path.is_file() or not backup.is_file():
        raise PruneError("ARCHIVE_PAIR_INCOMPLETE")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PruneError("ARCHIVE_MANIFEST_INVALID") from exc
    claimed = manifest.pop("manifest_hash", "")
    if not claimed or _manifest_digest(manifest) != claimed:
        raise PruneError("ARCHIVE_MANIFEST_HASH_MISMATCH")
    if _sha256_file(archive) != manifest.get("archive_sha256"):
        raise PruneError("ARCHIVE_HASH_MISMATCH")
    if _sha256_file(backup) != manifest.get("backup_sha256"):
        raise PruneError("ARCHIVE_BACKUP_HASH_MISMATCH")
    if expected_backup_sha256 and manifest.get("backup_sha256") != expected_backup_sha256:
        raise PruneError("ARCHIVE_BACKUP_BINDING_MISMATCH")
    if _archive_row_count(archive) != manifest.get("row_count"):
        raise PruneError("ARCHIVE_ROW_COUNT_MISMATCH")
    return {"manifest_hash": claimed, "row_count": manifest["row_count"],
            "archive_sha256": manifest["archive_sha256"], "backup_sha256": manifest["backup_sha256"]}


def _archive_rows(backup: Path, plan: dict, archive: Path, *, backup_sha256: str = "",
                  backup_mode: str = "full", excluded_tables: list[str] | None = None) -> dict:
    archive = archive.resolve()
    manifest_path = archive.with_name(archive.name + ".manifest.json")
    if archive.exists() or manifest_path.exists() or not archive.parent.is_dir():
        raise PruneError("UNSAFE_ARCHIVE_PATH")
    pending_archive = archive.with_name(f".{archive.name}.pending-{uuid4().hex}")
    pending_manifest = manifest_path.with_name(f".{manifest_path.name}.pending-{uuid4().hex}")
    archive_committed = False
    manifest_committed = False
    try:
        rows = 0
        with closing(_connect(backup, readonly=True)) as connection:
            cursor = connection.execute(
                f"SELECT {','.join(ARCHIVE_COLUMNS)} FROM migration_delta_log "
                f"WHERE {plan['where']} ORDER BY txn_seq",
                plan["where_params"],
            )
            with gzip.open(pending_archive, "wt", encoding="utf-8", newline="") as output:
                writer = csv.writer(output)
                writer.writerow(ARCHIVE_COLUMNS)
                for row in cursor:
                    writer.writerow(row)
                    rows += 1
        if rows != plan["eligible_rows"]:
            raise PruneError(f"ARCHIVE_COUNT_MISMATCH expected={plan['eligible_rows']} actual={rows}")
        archive_hash = _sha256_file(pending_archive)
        manifest = {
            "schema_version": "aiedu.delta-prune.v2",
            "archive_sha256": archive_hash,
            "backup_sha256": backup_sha256 or _sha256_file(backup),
            "backup_mode": backup_mode,
            "backup_excluded_tables": list(excluded_tables or []),
            "row_count": rows,
            "columns": list(ARCHIVE_COLUMNS),
            "policy": {key: plan[key] for key in (
                "keep_days", "cutoff", "hard_keep_rows", "hard_keep_hours",
                "include_untimestamped", "max_txn_seq", "max_keep_txn_seq",
            )},
        }
        manifest_hash = _manifest_digest(manifest)
        manifest["manifest_hash"] = manifest_hash
        manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        pending_manifest.write_bytes(manifest_bytes)
        if archive.exists() or manifest_path.exists():
            raise PruneError("UNSAFE_ARCHIVE_PATH")
        os.replace(pending_archive, archive)
        archive_committed = True
        os.replace(pending_manifest, manifest_path)
        manifest_committed = True
    except BaseException:
        # A two-file publish is not one filesystem transaction. If the manifest
        # cannot be published, remove our archive so a retry is not poisoned by
        # half of a successful operation.
        if archive_committed:
            archive.unlink(missing_ok=True)
        if manifest_committed:
            manifest_path.unlink(missing_ok=True)
        raise
    finally:
        pending_archive.unlink(missing_ok=True)
        pending_manifest.unlink(missing_ok=True)
    return {
        "path": str(archive),
        "manifest_path": str(manifest_path),
        "sha256": archive_hash,
        "manifest_sha256": manifest_hash,
        "row_count": rows,
    }


def _database_integrity(database: Path) -> str:
    with closing(_connect(database, readonly=True)) as connection:
        return str(connection.execute("PRAGMA integrity_check").fetchone()[0])


def report_database(database: Path, keep_days: int = 14, include_untimestamped: bool = True) -> dict:
    database = database.resolve()
    if not database.is_file():
        raise PruneError("DATABASE_NOT_FOUND")
    now = datetime.now(timezone.utc)
    with closing(_connect(database, readonly=True)) as connection:
        _require_schema(connection)
        plan = _plan(connection, keep_days, include_untimestamped, now)
        metrics = _storage_metrics(database, connection)
        blockers = _activity_blockers(connection, now.timestamp())
        counts = _table_counts(connection)
    return {
        "mode": "dry_run",
        "database": str(database),
        "production_database": _known_production_path(database),
        "blockers": blockers,
        "plan": plan,
        "metrics": metrics,
        "protected_table_counts": counts,
        "automatic_cleanup": False,
        "production_restore": "not_run",
    }


def execute_prune(database: Path, *, backup: Path, archive: Path, keep_days: int = 14,
                  include_untimestamped: bool = True, offline_confirmed: bool = False,
                  allow_production_database: bool = False, compact: bool = False,
                  enable_incremental_auto_vacuum: bool = False,
                  backup_mode: str = "protected", keep_backups: int | None = None) -> dict:
    if not offline_confirmed:
        raise PruneError("OFFLINE_CONFIRMATION_REQUIRED")
    database = database.resolve()
    backup = backup.resolve()
    archive = archive.resolve()
    if not database.is_file():
        raise PruneError("DATABASE_NOT_FOUND")
    if not allow_production_database and _known_production_path(database):
        raise PruneError("PRODUCTION_DATABASE_FLAG_REQUIRED")
    if enable_incremental_auto_vacuum and not compact:
        raise PruneError("COMPACTION_REQUIRED_FOR_AUTO_VACUUM")
    if backup_mode not in BACKUP_MODES:
        raise PruneError("BACKUP_MODE_INVALID")
    if keep_backups is None:
        keep_backups = read_policy().get("backups_keep")
    if keep_backups is not None and (type(keep_backups) is not int or keep_backups < 1):
        raise PruneError("BACKUP_KEEP_INVALID")
    database, backup, archive, restore_check_path, _ = _validate_execution_paths(
        database, backup, archive
    )
    now = datetime.now(timezone.utc)
    with closing(_connect(database)) as connection:
        try:
            # Hold the write lock from the source snapshot through deletion. This
            # prevents a writer from changing rows between backup and DELETE.
            connection.execute("BEGIN IMMEDIATE")
            _require_schema(connection)
            blockers = _activity_blockers(connection, now.timestamp())
            if blockers:
                raise PruneError("PRUNE_BLOCKED: " + ",".join(blockers))
            source_counts = _table_counts(connection)
            source_plan = _plan(connection, keep_days, include_untimestamped, now)
            if backup_mode == "protected":
                protected_bytes = _protected_payload_bytes(connection)
                copy_size_bound = max(protected_bytes * 2 + 64 * 1024 * 1024, 256 * 1024 * 1024)
            else:
                copy_size_bound = _copy_size_bound(database, connection) * 2 + 64 * 1024 * 1024
            free_bytes = shutil.disk_usage(database.parent).free
            if free_bytes < copy_size_bound:
                raise PruneError("INSUFFICIENT_SPACE_FOR_BACKUP_AND_RESTORE_CHECK")

            if backup_mode == "protected":
                _copy_protected_database(database, backup)
                backup_check = _check_protected_copy(backup, source_counts)
                _copy_database(backup, restore_check_path)
                restore_check = _check_protected_copy(restore_check_path, source_counts)
            else:
                _copy_database(database, backup)
                backup_check = _check_copy(backup, source_counts)
                _copy_database(backup, restore_check_path)
                restore_check = _check_copy(restore_check_path, source_counts)
            restore_check_path.unlink(missing_ok=True)
            backup_hash = _sha256_file(backup)
            # Re-read the plan under the same write lock. A protected backup
            # intentionally omits delta rows, so it cannot be used as the plan
            # source; the locked source is the authoritative snapshot.
            execution_plan = _plan(connection, keep_days, include_untimestamped, now)
            plan_keys = (
                "where", "where_params", "max_txn_seq", "max_keep_txn_seq",
                "eligible_rows", "total_rows", "total_payload_bytes", "cutoff",
            )
            if any(source_plan[key] != execution_plan[key] for key in plan_keys):
                raise PruneError("DATABASE_CHANGED_AFTER_BACKUP")
            archive_result = _archive_rows(
                database, execution_plan, archive, backup_sha256=backup_hash,
                backup_mode=backup_mode,
                excluded_tables=list(PROTECTED_BACKUP_EXCLUDED) if backup_mode == "protected" else [],
            )
            archive_result["verified"] = _verify_archive_pair(
                Path(archive_result["path"]), Path(archive_result["manifest_path"]), backup,
                expected_backup_sha256=backup_hash,
            )

            blockers = _activity_blockers(connection, now.timestamp())
            if blockers:
                raise PruneError("PRUNE_BLOCKED: " + ",".join(blockers))
            before_counts = _table_counts(connection)
            if before_counts != source_counts:
                raise PruneError("DATABASE_CHANGED_AFTER_BACKUP")
            changes_before = connection.total_changes
            cursor = connection.execute(
                f"DELETE FROM migration_delta_log WHERE {execution_plan['where']}",
                execution_plan["where_params"],
            )
            total_changes = connection.total_changes - changes_before
            if cursor.rowcount != archive_result["row_count"]:
                raise PruneError(
                    f"DELETE_COUNT_MISMATCH expected={archive_result['row_count']} actual={cursor.rowcount}"
                )
            if total_changes != cursor.rowcount:
                raise PruneError("PROTECTED_TABLE_CHANGED_BY_TRIGGER")
            after_counts = _table_counts(connection)
            if any(
                before_counts[name] != after_counts[name]
                for name in before_counts if name != "migration_delta_log"
            ):
                raise PruneError("PROTECTED_TABLE_CHANGED")
            if after_counts["migration_delta_log"] != before_counts["migration_delta_log"] - cursor.rowcount:
                raise PruneError("DELTA_COUNT_MISMATCH")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            _remove_database_files(restore_check_path)

    expected_final_counts = dict(source_counts)
    expected_final_counts["migration_delta_log"] -= archive_result["row_count"]
    compaction = "not_requested"
    compaction_error = None
    compaction_result = None
    warnings: list[str] = []
    if compact:
        if archive_result["row_count"] == 0:
            compaction = "skipped_no_deletions"
            warnings.append("COMPACTION_SKIPPED_NO_DELETIONS")
        else:
            with closing(_connect(database, readonly=True)) as connection:
                compact_size_bound = _copy_size_bound(database, connection)
            if shutil.disk_usage(database.parent).free < compact_size_bound + 64 * 1024 * 1024:
                compaction = "skipped_insufficient_space"
                warnings.append("COMPACTION_SKIPPED_INSUFFICIENT_SPACE")
            else:
                try:
                    compaction_result = _compact_database(
                        database, enable_incremental_auto_vacuum, expected_final_counts
                    )
                    compaction = "completed"
                except (PruneError, sqlite3.Error, OSError) as exc:
                    # Deletion has already committed; report optional compaction
                    # failure explicitly instead of implying that no prune occurred.
                    compaction = "failed"
                    compaction_error = str(exc)
                    warnings.append("COMPACTION_FAILED")

    final_integrity = _database_integrity(database)
    with closing(_connect(database, readonly=True)) as connection:
        final_metrics = _storage_metrics(database, connection)
        final_counts = _table_counts(connection)
    if final_counts != expected_final_counts:
        raise PruneError("FINAL_TABLE_COUNTS_MISMATCH")
    receipt = {
        "mode": "execute",
        "database": str(database),
        "production_database": _known_production_path(database),
        "deleted_rows": archive_result["row_count"],
        "archive": archive_result,
        "backup": {
            "path": str(backup),
            "sha256": backup_hash,
            "mode": backup_mode,
            "excluded_tables": list(PROTECTED_BACKUP_EXCLUDED) if backup_mode == "protected" else [],
            "integrity_check": backup_check["integrity_check"],
            "user_version": backup_check["user_version"],
            "restore_copy_integrity_check": restore_check["integrity_check"],
            "restore_copy_counts_match": True,
        },
        "protected_table_counts_unchanged": True,
        "final_table_counts_match": True,
        "automatic_cleanup": False,
        "retention": {"keep_days": execution_plan["keep_days"],
                      "hard_keep_rows": HARD_KEEP_ROWS,
                      "hard_keep_hours": HARD_KEEP_HOURS},
        "lock_scope": "source_snapshot_through_delta_delete",
        "compaction": compaction,
        "compaction_error": compaction_error,
        "compaction_result": compaction_result,
        "incremental_auto_vacuum_requested": enable_incremental_auto_vacuum,
        "metrics_after": final_metrics,
        "final_integrity_check": final_integrity,
        "backup_retention": {"keep": keep_backups, "removed": [], "kept_previous": None},
        "warnings": warnings,
        "production_restore": "not_run",
    }
    if final_integrity != "ok":
        receipt["warnings"].append("FINAL_INTEGRITY_CHECK_FAILED")
        raise PruneError("FINAL_INTEGRITY_CHECK_FAILED", receipt=receipt)
    if keep_backups is not None:
        try:
            receipt["backup_retention"] = _cleanup_old_delta_backups(backup, keep_backups)
        except (OSError, PruneError) as exc:
            receipt["warnings"].append("BACKUP_RETENTION_CLEANUP_FAILED")
            receipt["backup_retention"] = {"keep": keep_backups, "removed": [], "error": str(exc)}
    if _known_production_path(database):
        record_last_prune(receipt)
    return receipt


def _cleanup_old_delta_backups(current: Path, keep: int) -> dict:
    """Keep the current protected backup plus `keep - 1` recent prior runs."""
    if type(keep) is not int or keep < 1:
        raise PruneError("BACKUP_KEEP_INVALID")
    current = current.resolve()
    parent = current.parent
    candidates = []
    for candidate in parent.iterdir():
        name = candidate.name
        if (not name.startswith(DELTA_BACKUP_PREFIX) or not name.endswith(".db")
                or ".restore-check." in name or not candidate.is_file()
                or candidate.is_symlink()):
            continue
        resolved = candidate.resolve()
        if resolved.parent != parent or resolved == current:
            continue
        candidates.append(resolved)
    candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    keep_previous = max(0, keep - 1)
    removed = []
    for candidate in candidates[keep_previous:]:
        for path in _database_sidecars(candidate):
            path.unlink(missing_ok=True)
        removed.append(str(candidate))
    return {"keep": keep, "removed": removed, "kept_previous": min(len(candidates), keep_previous)}


def _remove_sidecars(database: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        database.with_name(database.name + suffix).unlink(missing_ok=True)


def _compact_database(database: Path, enable_incremental_auto_vacuum: bool,
                      expected_counts: dict[str, int] | None = None) -> dict:
    """Build and verify a compact replacement, then atomically install it.

    The original file is never modified by VACUUM. A crash or verification
    failure therefore leaves the already-pruned database intact and only
    removes the scratch replacement.
    """
    database = database.resolve()
    compact = database.with_name(f".{database.name}.compact-{uuid4().hex}")
    try:
        with closing(_connect(database)) as source:
            source.execute("VACUUM INTO ?", (str(compact),))
        with closing(_connect(compact)) as target:
            if enable_incremental_auto_vacuum:
                target.execute("PRAGMA auto_vacuum=INCREMENTAL")
                target.execute("VACUUM")
            integrity = str(target.execute("PRAGMA integrity_check").fetchone()[0])
            if integrity != "ok":
                raise PruneError("COMPACT_INTEGRITY_FAILED")
            if expected_counts is not None and _table_counts(target) != expected_counts:
                raise PruneError("COMPACT_COUNT_MISMATCH")
            if enable_incremental_auto_vacuum and int(target.execute("PRAGMA auto_vacuum").fetchone()[0]) != 2:
                raise PruneError("INCREMENTAL_AUTO_VACUUM_NOT_APPLIED")
            busy, _, _ = target.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise PruneError("CHECKPOINT_BUSY")
        if not compact.is_file() or compact.stat().st_size <= 0:
            raise PruneError("COMPACT_FILE_MISSING")
        with closing(_connect(database)) as source:
            busy, _, _ = source.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise PruneError("CHECKPOINT_BUSY")
        os.replace(compact, database)
        _remove_sidecars(database)
        return {"size_bytes": database.stat().st_size, "integrity_check": "ok",
                "table_counts_match": expected_counts is not None,
                "incremental_auto_vacuum": bool(enable_incremental_auto_vacuum)}
    finally:
        _remove_database_files(compact)

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AI Edu manual delta-log pruning")
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--execute", action="store_true", help="perform deletion; default is read-only dry-run")
    parser.add_argument("--offline-confirmed", action="store_true")
    parser.add_argument("--allow-production-database", action="store_true")
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--backup-mode", choices=BACKUP_MODES, default="protected",
                        help="protected: small critical-table backup; full: whole database copy")
    parser.add_argument("--keep-days", type=int, default=None)
    # Existing databases predate created_at. Include those legacy rows by
    # default so a 14-day policy is not a silent "delete 0 rows" operation;
    # operators can still opt out explicitly.
    parser.add_argument("--include-untimestamped", dest="include_untimestamped", action="store_true", default=True)
    parser.add_argument("--exclude-untimestamped", dest="include_untimestamped", action="store_false")
    parser.add_argument("--compact", action="store_true", help="offline VACUUM into a verified replacement")
    parser.add_argument("--enable-incremental-auto-vacuum", action="store_true")
    return parser


def _resolved_keep_days(value: int | None) -> int:
    selected = value
    if selected is None:
        selected = read_policy().get("delta_days")
    if type(selected) is not int or selected < 1:
        raise PruneError("RETENTION_DISABLED")
    return selected


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        keep_days = _resolved_keep_days(args.keep_days)
        if args.execute:
            if args.backup is None or args.archive is None:
                raise PruneError("BACKUP_AND_ARCHIVE_REQUIRED")
            result = execute_prune(
                args.database,
                backup=args.backup,
                archive=args.archive,
                keep_days=keep_days,
                include_untimestamped=args.include_untimestamped,
                offline_confirmed=args.offline_confirmed,
                allow_production_database=args.allow_production_database,
                compact=args.compact,
                enable_incremental_auto_vacuum=args.enable_incremental_auto_vacuum,
                backup_mode=args.backup_mode,
            )
        else:
            result = report_database(args.database, keep_days, args.include_untimestamped)
    except (PruneError, sqlite3.Error, OSError) as exc:
        payload = {"ok": False, "error": str(exc)}
        receipt = getattr(exc, "receipt", None)
        if receipt:
            payload["receipt"] = receipt
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        return 2
    if args.execute and result.get("compaction") in {"failed", "skipped_insufficient_space"}:
        print(json.dumps({
            "ok": False,
            "error": "COMPACTION_NOT_COMPLETED",
            "receipt": result,
        }, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
