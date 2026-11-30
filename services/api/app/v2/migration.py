"""Scratch-only consistent database backup and idempotent v2 delta recovery."""
from __future__ import annotations

import json
import sqlite3
import time
import shutil
from contextlib import closing
from pathlib import Path

from ..config import settings
from .contracts import DomainError, digest, sha
from .storage import (
    DELTA_SUMMARY_TABLES, _file_sha256, _has_reparse_component, _same_file,
    backup_database, known_production_databases,
)


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def validate_scratch(path):
    raw = Path(path)
    if _has_reparse_component(raw):
        raise DomainError("EXPLICIT_SCRATCH_REQUIRED", 422)
    resolved = raw.resolve()
    lower_parts = {part.lower() for part in resolved.parts}
    if (resolved.name.lower() == "aiedu.db" or "data" in lower_parts
            or resolved == (settings.private_root / "aiedu.db").resolve()
            or not any(word in str(resolved).lower() for word in ("scratch", "test_", "pytest-", "fixture"))
            or any(_same_file(resolved, production) for production in known_production_databases())):
        raise DomainError("EXPLICIT_SCRATCH_REQUIRED", 422)
    return resolved


def restore_copy(source, target):
    source, target = validate_scratch(source), validate_scratch(target)
    started = time.monotonic()
    result = backup_database(source, target)
    result.update(elapsed_seconds=time.monotonic()-started, production_restore="not_run")
    return result


def _summary_details(event, sequence, allowed_columns=None):
    """Validate a v2 metadata row before acknowledging it as intentionally non-replayable."""
    try:
        event_id = event["event_id"]
        entity_type = event["entity_type"]
        entity_id = event["entity_id"]
    except KeyError as exc:
        raise DomainError("DELTA_SUMMARY_INVALID", 422) from exc
    if (not isinstance(event_id, str) or not event_id
            or not isinstance(entity_type, str) or not entity_type
            or not isinstance(entity_id, str) or not entity_id):
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    if entity_type not in DELTA_SUMMARY_TABLES:
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    if event.get("payload_state") != "summary":
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    if event.get("before_json") is not None or event.get("after_json") is not None:
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    operation = event.get("operation")
    if operation not in {"insert", "update", "delete"}:
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    raw_columns = event.get("changed_columns")
    try:
        changed_columns = json.loads(raw_columns) if isinstance(raw_columns, str) else raw_columns
    except (TypeError, ValueError) as exc:
        raise DomainError("DELTA_SUMMARY_INVALID", 422) from exc
    if (not isinstance(changed_columns, list)
            or any(not isinstance(name, str) or not name for name in changed_columns)
            or len(set(changed_columns)) != len(changed_columns)):
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    if operation in {"insert", "delete"} and not changed_columns:
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    if allowed_columns is not None and not set(changed_columns) <= set(allowed_columns):
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    byte_counts = {}
    for key in ("before_bytes", "after_bytes"):
        value = event.get(key)
        if type(value) is not int or value < 0:
            raise DomainError("DELTA_SUMMARY_INVALID", 422)
        byte_counts[key] = value
    if operation == "insert" and byte_counts["before_bytes"] != 0:
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    if operation == "delete" and byte_counts["after_bytes"] != 0:
        raise DomainError("DELTA_SUMMARY_INVALID", 422)
    return {
        "event_id": event_id,
        "txn_seq": sequence,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "operation": operation,
        "changed_columns": changed_columns,
        **byte_counts,
        "reason": "summary_only",
    }


def replay_deltas(target, events):
    """Replay lossless v1 events and explicitly skip/record v2 summaries.

    A summary row is never mistaken for a full row. The replay receipt still
    records its exact event hash, so a later audit can prove the event was seen
    and intentionally skipped because its payload was not retained.
    """
    target = validate_scratch(target)
    if not target.is_file():
        raise DomainError("SCRATCH_DATABASE_MISSING", 422)
    applied, skipped, summary_only = [], [], []
    with closing(sqlite3.connect(target)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        db.execute("CREATE TABLE IF NOT EXISTS aiedu_replay_receipts (event_id TEXT PRIMARY KEY, event_hash TEXT NOT NULL)")
        last_sequence = -1
        for event in events:
            if not isinstance(event, dict):
                raise DomainError("DELTA_EVENT_INVALID", 422)
            schema_version = event.get("schema_version", "aiedu.delta.v1")
            if schema_version not in {"aiedu.delta.v1", "aiedu.delta.v2"}:
                raise DomainError("DELTA_SCHEMA_VERSION_UNSUPPORTED", 422)
            sequence = event.get("txn_seq", last_sequence + 1)
            if type(sequence) is not int or sequence <= last_sequence:
                raise DomainError("DELTA_ORDER_INVALID", 422)
            last_sequence = sequence
            event_id = event.get("event_id")
            if not isinstance(event_id, str) or not event_id:
                raise DomainError("DELTA_EVENT_INVALID", 422)
            event_hash = digest(event)
            old = db.execute(
                "SELECT event_hash FROM aiedu_replay_receipts WHERE event_id=?",
                (event_id,),
            ).fetchone()
            if old:
                if old[0] != event_hash:
                    raise DomainError("DELTA_IDEMPOTENCY_CONFLICT")
                skipped.append(event_id)
                if schema_version == "aiedu.delta.v2":
                    summary_only.append(_summary_details(event, sequence))
                continue
            table = event.get("entity_type")
            if not isinstance(table, str) or not table:
                raise DomainError("DELTA_EVENT_INVALID", 422)
            entity_id = event.get("entity_id")
            if not isinstance(entity_id, str) or not entity_id:
                raise DomainError("DELTA_EVENT_INVALID", 422)
            if table not in tables or table in {"migration_delta_log", "sqlite_sequence", "aiedu_replay_receipts"}:
                raise DomainError("UNMAPPED_DELTA_ENTITY", 422)
            operation = event.get("operation")
            if operation not in {"insert", "update", "delete"}:
                raise DomainError("DELTA_OPERATION_INVALID", 422)

            if schema_version == "aiedu.delta.v2":
                table_columns = {
                    row[1] for row in db.execute(f"PRAGMA table_info({_quote_identifier(table)})")
                }
                detail = _summary_details(event, sequence, table_columns)
                db.execute(
                    "INSERT INTO aiedu_replay_receipts VALUES (?,?)",
                    (event_id, event_hash),
                )
                skipped.append(event_id)
                summary_only.append(detail)
                continue

            if event.get("payload_state") not in {None, "full"}:
                raise DomainError("DELTA_SUMMARY_INVALID", 422)
            columns = {
                row[1]: row for row in db.execute(f"PRAGMA table_info({_quote_identifier(table)})")
            }
            keys = [name for name, info in columns.items() if info[5]]
            if len(keys) != 1:
                raise DomainError("DELTA_PRIMARY_KEY_UNSUPPORTED", 422)
            primary = keys[0]
            if operation == "delete":
                db.execute(
                    f"DELETE FROM {_quote_identifier(table)} "
                    f"WHERE {_quote_identifier(primary)}=?",
                    (entity_id,),
                )
            else:
                try:
                    values = json.loads(event.get("after_json"))
                except (TypeError, ValueError) as exc:
                    raise DomainError("DELTA_PAYLOAD_INVALID", 422) from exc
                if not isinstance(values, dict) or not values.keys() <= columns.keys():
                    raise DomainError("DELTA_SCHEMA_MISMATCH", 422)
                if primary not in values or str(values[primary]) != entity_id:
                    raise DomainError("DELTA_ENTITY_MISMATCH", 422)
                names = list(values)
                quoted = ",".join(_quote_identifier(name) for name in names)
                marks = ",".join("?" for _ in names)
                updates = ",".join(
                    f"{_quote_identifier(name)}=excluded.{_quote_identifier(name)}"
                    for name in names if name != primary
                )
                conflict = "DO UPDATE SET " + updates if updates else "DO NOTHING"
                sql = (
                    f"INSERT INTO {_quote_identifier(table)} ({quoted}) VALUES ({marks}) "
                    f"ON CONFLICT({_quote_identifier(primary)}) {conflict}"
                )
                db.execute(sql, [values[name] for name in names])
            db.execute(
                "INSERT INTO aiedu_replay_receipts VALUES (?,?)",
                (event_id, event_hash),
            )
            applied.append(event_id)
    return {
        "applied": applied,
        "skipped": skipped,
        "summary_only": summary_only,
        "production_restore": "not_run",
    }


def _safe_tree(root):
    root = validate_scratch(root)
    for path in [root, *root.rglob("*")]:
        if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            raise DomainError("UNSAFE_RECOVERY_ASSET", 422)
    return root


def backup_asset_set(database, asset_roots, destination, *, quiescent=False):
    """Scratch rehearsal only. Caller must stop all fixture writers first.

    Files/config stay in the private package; public result exposes hashes/counts only.
    This is deliberately NOT a production/cutover endpoint.
    """
    if not quiescent:
        raise DomainError("QUIESCENT_SNAPSHOT_REQUIRED", 422)
    source, destination = validate_scratch(database), validate_scratch(destination)
    if destination.exists():
        raise DomainError("RESTORE_TARGET_EXISTS", 422)
    roots = {}
    import re
    for label, root in asset_roots.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", label):
            raise DomainError("ASSET_LABEL_INVALID", 422)
        roots[label] = _safe_tree(root)
        if destination.is_relative_to(roots[label]) or roots[label].is_relative_to(destination):
            raise DomainError("RECOVERY_PATH_OVERLAP", 422)
    started = time.monotonic()
    destination.mkdir(parents=True)
    database_result = backup_database(source, destination/"test_snapshot.db")
    files = []
    for label, root in roots.items():
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            data = path.read_bytes()
            relative = Path(label)/path.relative_to(root)
            output = destination/"assets"/relative
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(data)
            if sha(path.read_bytes()) != sha(data):
                raise DomainError("SOURCE_CHANGED_DURING_BACKUP", 422)
            files.append({"relative_path":relative.as_posix(), "sha256":sha(data), "size":len(data)})
    manifest = {"schema_version":"aiedu.full-asset-recovery.v1", "database":database_result,
                "files":files, "scope":"quiescent_scratch_fixture", "production_restore":"not_run"}
    manifest["manifest_hash"] = digest(manifest)
    (destination/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    return {"manifest_hash":manifest["manifest_hash"], "files":len(files), "elapsed_seconds":time.monotonic()-started,
            "production_restore":"not_run"}


def restore_asset_set(package, destination):
    package, destination = _safe_tree(package), validate_scratch(destination)
    if destination.exists() or destination.is_relative_to(package) or package.is_relative_to(destination):
        raise DomainError("RESTORE_TARGET_EXISTS_OR_OVERLAP", 422)
    manifest = json.loads((package/"manifest.json").read_text(encoding="utf-8"))
    claimed = manifest.pop("manifest_hash")
    if digest(manifest) != claimed:
        raise DomainError("RECOVERY_MANIFEST_CORRUPTED", 422)
    validated = []
    for file in manifest["files"]:
        relative = Path(file["relative_path"])
        if relative.is_absolute() or ".." in relative.parts or ":" in str(relative) or "\\" in file["relative_path"]:
            raise DomainError("UNSAFE_RECOVERY_ASSET", 422)
        source = package/"assets"/relative
        if not source.is_file() or sha(source.read_bytes()) != file["sha256"] or source.stat().st_size != file["size"]:
            raise DomainError("RECOVERY_ASSET_CORRUPTED", 422)
        validated.append((source,relative))
    database = package/"test_snapshot.db"
    if _file_sha256(database) != manifest["database"]["database_hash"]:
        raise DomainError("RECOVERY_DATABASE_CORRUPTED", 422)
    started = time.monotonic()
    destination.mkdir(parents=True)
    restored = restore_copy(database, destination/"test_restored.db")
    for source, relative in validated:
        target = destination/"assets"/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(source,target)
    return {"manifest_hash":claimed, "restored_files":len(validated), "integrity_check":restored["integrity_check"],
            "elapsed_seconds":time.monotonic()-started, "production_restore":"not_run"}
