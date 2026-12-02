"""Thin durable responsibilities; domain identity stays in existing models."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Column, Float, Integer, String, Text, event, inspect
from sqlalchemy.orm import Session

from ..config import settings
from ..db import Base
from .contracts import DomainError, canonical, digest, sha


def utc_now_text() -> str:
    """Canonical timestamp shared by ORM rows and SQLite triggers."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%fZ")


class CallDispatch(Base):
    __tablename__ = "generation_call_dispatches"
    call_id = Column(String(36), primary_key=True)
    root_job_id = Column(String(64), nullable=False, index=True)
    run_id = Column(String(64), nullable=False, index=True)
    unit_id = Column(String(64), nullable=False)
    epoch = Column(Integer, nullable=False)
    attempt = Column(Integer, nullable=False)
    idempotency_key = Column(String(128), nullable=False, unique=True)
    request_hash = Column(String(64), nullable=False)
    input_hash = Column(String(64), nullable=False)
    manifest_json = Column(Text, default="{}")
    request_json = Column(Text, default="{}")
    provider = Column(String(80), nullable=False)
    model_family = Column(String(80), nullable=False)
    model = Column(String(200), nullable=False)
    status = Column(String(24), default="authorized", index=True)
    outcome = Column(String(24), default="")
    supersedes_call_id = Column(String(36), nullable=True)
    receipt_json = Column(Text, default="{}")
    usage_json = Column(Text, nullable=True)
    price_json = Column(Text, nullable=True)
    provider_request_id = Column(String(200), nullable=True)
    result_blob_hash = Column(String(64), nullable=True)
    started_at = Column(Float, default=0)
    finished_at = Column(Float, default=0)


class ExportSet(Base):
    __tablename__ = "artifact_export_sets"
    bundle_id = Column(String(36), primary_key=True)
    artifact_id = Column(String(36), nullable=False, index=True)
    version_id = Column(String(36), nullable=False, index=True)
    kind = Column(String(24), nullable=False)
    state = Column(String(16), default="building")
    request_hash = Column(String(64), nullable=False)
    action_key = Column(String(128), nullable=False, unique=True)
    renderer_version = Column(String(40), default="markdown.v2")
    options_hash = Column(String(64), nullable=False)
    manifest_json = Column(Text, default="{}")
    manifest_hash = Column(String(64), default="")
    cache_relpath = Column(String(200), default="")


class MigrationDelta(Base):
    """Append-only audit journal.

    v1 keeps full before/after rows for small tables. v2 is summary-only for
    explicitly listed large tables: changed column names and changed-value
    byte counts are stored, but the row payloads are deliberately absent.
    created_at is also the manual-retention clock; legacy NULL timestamps are
    never treated as old by the default pruning policy.
    """
    __tablename__ = "migration_delta_log"
    txn_seq = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(36), nullable=False, unique=True)
    entity_type = Column(String(100), nullable=False)
    entity_id = Column(String(128), nullable=False, index=True)
    operation = Column(String(16), nullable=False)
    before_json = Column(Text, nullable=True)
    after_json = Column(Text, nullable=True)
    schema_version = Column(String(40), default="aiedu.delta.v1")
    applied_key = Column(String(128), nullable=False, unique=True)
    changed_columns = Column(Text, nullable=True)
    before_bytes = Column(Integer, nullable=True)
    after_bytes = Column(Integer, nullable=True)
    payload_state = Column(String(16), default="full", nullable=False)
    created_at = Column(String(40), nullable=True, default=utc_now_text)


DELTA_SCHEMA_V1 = "aiedu.delta.v1"
DELTA_SCHEMA_V2 = "aiedu.delta.v2"
# Static whitelist: unknown/new tables stay on the lossless full-row path.
DELTA_SUMMARY_TABLES = frozenset({
    "generation_jobs",
    "generation_call_dispatches",
    "tutorial_versions",
    "learning_goals",
    "proposition_config",
    "goal_materials",
})


@event.listens_for(Session, "after_flush")
def audit_writes(session, context):
    """Capture all ORM writers in the SAME transaction, including legacy entities.

    SQL/bulk writers require explicit migration coverage; production cutover remains blocked.
    """
    for operation, objects in (("insert", session.new), ("update", session.dirty), ("delete", session.deleted)):
        for obj in list(objects):
            if isinstance(obj, MigrationDelta) or not isinstance(obj, Base):
                continue
            if session.get_bind().dialect.name == "sqlite":
                from sqlalchemy import text
                installed = session.connection().execute(text("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=:name"),
                    {"name": "aiedu_delta_"+obj.__tablename__+"_insert"}).first()
                if installed:
                    continue  # SQLite triggers cover ORM, Core, bulk and raw SQL atomically.
            if operation == "update" and not session.is_modified(obj, include_collections=False):
                continue
            state = inspect(obj)
            after = {c.key: getattr(obj, c.key) for c in state.mapper.columns}
            before = dict(after)
            for attr in state.attrs:
                if attr.history.deleted:
                    before[attr.key] = attr.history.deleted[0]
            primary = state.mapper.primary_key[0].key
            event_id = str(uuid4())
            session.add(MigrationDelta(event_id=event_id, entity_type=obj.__tablename__,
                        entity_id=str(after[primary]), operation=operation,
                        before_json=None if operation == "insert" else canonical(before).decode(),
                        after_json=None if operation == "delete" else canonical(after).decode(), applied_key=event_id))


def _sql_quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _changed_columns_sql(columns, operation: str) -> str:
    if operation == "update":
        parts = []
        for column in columns:
            quoted = _sql_quote(column.name)
            name_literal = _sql_string(json.dumps(column.name, ensure_ascii=False))
            parts.append(
                f"CASE WHEN OLD.{quoted} IS NOT NEW.{quoted} "
                f"THEN {name_literal}||',' ELSE '' END"
            )
        return "'[' || trim(" + " || ".join(parts or ["''"]) + ", ',') || ']'"
    names = ",".join(json.dumps(column.name, ensure_ascii=False) for column in columns)
    return _sql_string("[" + names + "]")


def _byte_sum_sql(columns, operation: str, side: str = "OLD") -> str:
    if operation == "insert":
        prefix = "NEW"
        terms = [
            f"coalesce(length(CAST({prefix}.{_sql_quote(column.name)} AS BLOB)),0)"
            for column in columns
        ]
    elif operation == "delete":
        prefix = "OLD"
        terms = [
            f"coalesce(length(CAST({prefix}.{_sql_quote(column.name)} AS BLOB)),0)"
            for column in columns
        ]
    else:
        if side not in {"OLD", "NEW"}:
            raise ValueError("side must be OLD or NEW")
        prefix = side
        terms = []
        for column in columns:
            quoted = _sql_quote(column.name)
            terms.append(
                f"CASE WHEN OLD.{quoted} IS NOT NEW.{quoted} "
                f"THEN coalesce(length(CAST({prefix}.{quoted} AS BLOB)),0) ELSE 0 END"
            )
    return "(" + "+".join(terms or ["0"]) + ")"


def install_delta_integrity_guard(connection) -> None:
    """Enforce the model's NOT NULL payload_state contract on migrated tables.

    SQLite cannot add NOT NULL to an existing column with ALTER TABLE. The
    startup migration adds the column with NOT NULL for fresh databases; this
    guard closes the same hole for databases upgraded from older schemas.
    """
    if connection.dialect.name != "sqlite":
        return
    names = {r[0] for r in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
    if "migration_delta_log" not in names:
        return
    statements = {
        "aiedu_delta_payload_state_insert": (
            "CREATE TRIGGER IF NOT EXISTS aiedu_delta_payload_state_insert "
            "BEFORE INSERT ON migration_delta_log "
            "WHEN NEW.payload_state IS NULL BEGIN "
            "SELECT RAISE(ABORT, 'DELTA_PAYLOAD_STATE_REQUIRED'); END"
        ),
        "aiedu_delta_payload_state_update": (
            "CREATE TRIGGER IF NOT EXISTS aiedu_delta_payload_state_update "
            "BEFORE UPDATE OF payload_state ON migration_delta_log "
            "WHEN NEW.payload_state IS NULL BEGIN "
            "SELECT RAISE(ABORT, 'DELTA_PAYLOAD_STATE_REQUIRED'); END"
        ),
    }
    for name, sql in statements.items():
        existing = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (name,)
        ).scalar()
        if existing and existing.replace("CREATE TRIGGER", "CREATE TRIGGER IF NOT EXISTS", 1) != sql:
            connection.exec_driver_sql('DROP TRIGGER "' + name + '"')
        connection.exec_driver_sql(sql)


def install_delta_triggers(connection, mode: str | None = None):
    """Journal SQLite writers atomically.

    `full` keeps v1 lossless rows. `summary` keeps lossless rows for small
    tables and writes v2 metadata-only rows for the static large-table set.
    Summary byte counts cover only changed column values (not whole-row JSON),
    which is the point of avoiding multi-megabyte trigger writes.
    """
    if connection.dialect.name != "sqlite":
        return
    selected_mode = (mode or settings.v2_delta_mode).strip().lower()
    if selected_mode not in {"full", "summary"}:
        raise ValueError("AIEDU_DELTA_MODE must be full or summary")
    names = {r[0] for r in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
    if "migration_delta_log" not in names:
        return
    install_delta_integrity_guard(connection)
    for table in Base.metadata.sorted_tables:
        if table.name == "migration_delta_log" or table.name not in names:
            continue
        columns = list(table.columns)
        summary = selected_mode == "summary" and table.name in DELTA_SUMMARY_TABLES

        def row_json(prefix):
            groups = []
            for i in range(0, len(columns), 40):
                args = ','.join(
                    _sql_string(column.name) + "," + prefix + '.' + _sql_quote(column.name)
                    for column in columns[i:i + 40]
                )
                groups.append("json_object(" + args + ")")
            value = groups[0]
            # Concatenate disjoint object members instead of merge-patch so
            # NULL-valued columns remain present in the lossless row.
            for group in groups[1:]:
                value = "json(substr(" + value + ",1,length(" + value + ")-1)||','||substr(" + group + ",2))"
            return value

        primary = list(table.primary_key.columns)[0].name
        for operation in ("insert", "update", "delete"):
            prefix = "OLD" if operation == "delete" else "NEW"
            entity = _sql_string(table.name)
            trigger = _sql_quote("aiedu_delta_" + table.name + "_" + operation)
            created_at = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"
            if summary:
                changed = _changed_columns_sql(columns, operation)
                before_bytes = (
                    "0" if operation == "insert"
                    else _byte_sum_sql(columns, operation, side="OLD")
                )
                after_bytes = (
                    "0" if operation == "delete"
                    else _byte_sum_sql(columns, operation, side="NEW")
                )
                sql = (
                    f"CREATE TRIGGER IF NOT EXISTS {trigger} AFTER {operation.upper()} ON {_sql_quote(table.name)} BEGIN "
                    "INSERT INTO migration_delta_log(event_id,entity_type,entity_id,operation,before_json,after_json,"
                    "schema_version,applied_key,changed_columns,before_bytes,after_bytes,payload_state,created_at) "
                    f"VALUES(lower(hex(randomblob(16))),{entity},CAST({prefix}.{_sql_quote(primary)} AS TEXT),'{operation}',"
                    f"NULL,NULL,'{DELTA_SCHEMA_V2}',lower(hex(randomblob(16))),{changed},{before_bytes},{after_bytes},"
                    f"'summary',{created_at}); END"
                )
            else:
                before = "NULL" if operation == "insert" else row_json("OLD")
                after = "NULL" if operation == "delete" else row_json("NEW")
                sql = (
                    f"CREATE TRIGGER IF NOT EXISTS {trigger} AFTER {operation.upper()} ON {_sql_quote(table.name)} BEGIN "
                    "INSERT INTO migration_delta_log(event_id,entity_type,entity_id,operation,before_json,after_json,"
                    "schema_version,applied_key,payload_state,created_at) "
                    f"VALUES(lower(hex(randomblob(16))),{entity},CAST({prefix}.{_sql_quote(primary)} AS TEXT),'{operation}',"
                    f"{before},{after},'{DELTA_SCHEMA_V1}',lower(hex(randomblob(16))),'full',{created_at}); END"
                )
            # Replace only our own schema-owned trigger when its definition
            # changes; an existing private database must not keep stale logic.
            existing = connection.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?",
                ("aiedu_delta_" + table.name + "_" + operation,),
            ).scalar()
            if existing and existing.replace("CREATE TRIGGER", "CREATE TRIGGER IF NOT EXISTS", 1) != sql:
                connection.exec_driver_sql("DROP TRIGGER " + trigger)
            connection.exec_driver_sql(sql)


def verify_delta_triggers(connection, mode: str | None = None) -> None:
    """Fail startup instead of silently running with stale trigger definitions."""
    if connection.dialect.name != "sqlite":
        return
    selected_mode = (mode or settings.v2_delta_mode).strip().lower()
    names = {r[0] for r in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
    if "migration_delta_log" not in names:
        return
    missing = []
    for table in Base.metadata.sorted_tables:
        if table.name == "migration_delta_log" or table.name not in names:
            continue
        summary = selected_mode == "summary" and table.name in DELTA_SUMMARY_TABLES
        wanted_version = DELTA_SCHEMA_V2 if summary else DELTA_SCHEMA_V1
        for operation in ("insert", "update", "delete"):
            name = "aiedu_delta_" + table.name + "_" + operation
            sql = connection.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (name,)
            ).scalar()
            if not sql or wanted_version not in sql:
                missing.append(name)
    if missing:
        raise RuntimeError("DELTA_TRIGGER_DEPLOYMENT_INCOMPLETE: " + ", ".join(sorted(missing)))


class BlobStore:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root or settings.v2_blob_dir).resolve()

    def path(self, key: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise DomainError("INVALID_BLOB_HASH", 422)
        path = self.root / key[:2] / key
        # Reject every existing reparse/symlink component, not only the final file.
        for parent in [path, *path.parents]:
            if parent.is_symlink() or (parent.exists() and getattr(parent.lstat(), "st_file_attributes", 0) & 0x400):
                raise DomainError("UNSAFE_STORAGE_PATH", 422)
        return path

    def put(self, data: bytes) -> str:
        key = sha(data)
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if sha(path.read_bytes()) != key:
                raise DomainError("BLOB_CORRUPTED", 500)
            return key
        fd, temp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
        return key

    def get(self, key: str) -> bytes:
        try:
            data = self.path(key).read_bytes()
        except FileNotFoundError as exc:
            # An interrupted purge cannot make surviving source rows unreadable.
            # Only the durable, explicit purge receipt may finish file removal.
            candidates = list(self.path(key).parent.glob(key + ".purge-*"))
            candidates = [p for p in candidates if p.is_file() and not p.is_symlink()
                and re.fullmatch(key + r"\.purge-[0-9a-f]{64}", p.name)]
            if not candidates:
                raise DomainError("BLOB_MISSING", 410) from exc
            data = candidates[0].read_bytes()
        if sha(data) != key:
            raise DomainError("BLOB_CORRUPTED", 500)
        return data


def _file_sha256(path: Path) -> str:
    """Hash large database copies without materializing them in memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_sidecars(path: Path) -> set[Path]:
    return {
        path,
        path.with_name(path.name + "-wal"),
        path.with_name(path.name + "-shm"),
        path.with_name(path.name + "-journal"),
    }


def configured_database_path() -> Path | None:
    """Return the configured on-disk SQLite file, if one can be identified."""
    prefix = "sqlite:///"
    url = str(settings.database_url or "")
    if not url.startswith(prefix):
        return None
    raw = url[len(prefix):]
    if not raw or raw == ":memory:" or raw.startswith("file:"):
        return None
    return Path(raw).expanduser().resolve()


def _has_reparse_component(path: Path) -> bool:
    """Reject symlinks/junctions in every existing component of a path."""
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


def _same_file(left: Path, right: Path) -> bool:
    try:
        return left.is_file() and right.is_file() and os.path.samefile(left, right)
    except OSError:
        return False


def known_production_databases() -> set[Path]:
    known = {
        Path(settings.private_root / "aiedu.db").resolve(),
        Path("D:/桌面/dsh/ai-edu/services/api/data/aiedu.db").resolve(),
    }
    configured = configured_database_path()
    if configured is not None:
        known.add(configured)
    return known


def backup_database(source: Path, target: Path) -> dict:
    """Create an atomic, consistent scratch copy, including committed WAL frames."""
    source_arg, target_arg = Path(source), Path(target)
    if _has_reparse_component(source_arg) or _has_reparse_component(target_arg):
        raise DomainError("UNSAFE_BACKUP_PATH", 422)
    source, target = source_arg.resolve(), target_arg.resolve()
    forbidden = known_production_databases()
    if any(_same_file(candidate, source) for candidate in forbidden):
        raise DomainError("UNSAFE_BACKUP_PATH", 422)
    source_sidecars = _sqlite_sidecars(source)
    target_sidecars = _sqlite_sidecars(target)
    if (source in forbidden or target in forbidden or target in source_sidecars
            or source == target or target.exists() or not source.is_file()
            or any(path.exists() for path in target_sidecars - {target})):
        raise DomainError("UNSAFE_BACKUP_PATH", 422)
    target.parent.mkdir(parents=True, exist_ok=True)
    if _has_reparse_component(target.parent):
        raise DomainError("UNSAFE_BACKUP_PATH", 422)
    pending = target.with_name(f".{target.name}.pending-{uuid4().hex}")
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(pending)) as dst:
            src.backup(dst)
            dst.commit()
            result = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                raise DomainError("RESTORE_INTEGRITY_FAILED", 500)
        database_hash = _file_sha256(pending)
        if target.exists() or any(path.exists() for path in target_sidecars - {target}):
            raise DomainError("UNSAFE_BACKUP_PATH", 422)
        os.replace(pending, target)
    finally:
        for path in _sqlite_sidecars(pending):
            path.unlink(missing_ok=True)
    return {"database_hash": database_hash, "integrity_check": result,
            "external_assets": "not_run", "production_restore": "not_run"}
