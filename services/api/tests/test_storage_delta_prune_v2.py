from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text


TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[2]
PRUNE_SCRIPT = REPO_ROOT / "scripts" / "prune_storage.py"


def _scratch_path(label: str) -> Path:
    path = TESTS_DIR / f"test_aiedu_storage_{label}_{uuid4().hex}.db"
    assert path.parent == TESTS_DIR
    return path


def _cleanup(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal", ".restore-check.db"):
        (path.parent / (path.name + suffix)).unlink(missing_ok=True)


def _cleanup_prune_execution(path: Path, backup: Path, archive: Path) -> None:
    _cleanup(path)
    _cleanup(backup)
    manifest = archive.with_name(archive.name + ".manifest.json")
    for candidate in (archive, manifest):
        candidate.unlink(missing_ok=True)
        for pending in path.parent.glob(f".{candidate.name}.pending-*"):
            pending.unlink(missing_ok=True)


def _load_prune_module():
    spec = importlib.util.spec_from_file_location(f"aiedu_prune_{uuid4().hex}", PRUNE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _iso_days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _create_prune_fixture(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(
            """
            CREATE TABLE migration_delta_log(
              txn_seq INTEGER PRIMARY KEY AUTOINCREMENT,
              event_id TEXT NOT NULL UNIQUE,
              entity_type TEXT NOT NULL,
              entity_id TEXT NOT NULL,
              operation TEXT NOT NULL,
              before_json TEXT,
              after_json TEXT,
              schema_version TEXT,
              applied_key TEXT NOT NULL UNIQUE,
              changed_columns TEXT,
              before_bytes INTEGER,
              after_bytes INTEGER,
              payload_state TEXT,
              created_at TEXT
            );
            CREATE TABLE generation_jobs(id TEXT PRIMARY KEY, status TEXT, lease_until REAL);
            CREATE TABLE generation_call_dispatches(call_id TEXT PRIMARY KEY, status TEXT, outcome TEXT);
            CREATE TABLE tutorials(id TEXT PRIMARY KEY, title TEXT);
            INSERT INTO tutorials VALUES('tutorial-1','保留教程');
            """
        )


def _insert_delta(path: Path, count: int, *, created_at: str | None, start: int = 1) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        for index in range(start, start + count):
            db.execute(
                "INSERT INTO migration_delta_log(event_id,entity_type,entity_id,operation,before_json,after_json,"
                "schema_version,applied_key,changed_columns,before_bytes,after_bytes,payload_state,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"event-{uuid4().hex}", "tutorials", f"tutorial-{index}", "update",
                    '{"title":"old"}', '{"title":"new"}', "aiedu.delta.v1",
                    f"applied-{uuid4().hex}", None, 15, 15, "full", created_at,
                ),
            )


def test_summary_large_table_full_small_table_and_no_duplicate_triggers(client):
    from app.db import SessionLocal, engine
    from app.models import LearningGoal, Source
    from app.v2.storage import install_delta_triggers

    with engine.begin() as connection:
        install_delta_triggers(connection)
        install_delta_triggers(connection)
        trigger_count = connection.exec_driver_sql(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND name LIKE 'aiedu_delta_learning_goals_%'"
        ).scalar()
    assert trigger_count == 3

    with SessionLocal() as db:
        goal = LearningGoal(title="old", domain_key="test")
        db.add(goal)
        db.commit()
        goal_id = goal.id
        db.execute(text("UPDATE learning_goals SET title='new', user_notes='changed' WHERE id=:id"), {"id": goal_id})
        db.commit()
        rows = db.execute(text(
            "SELECT operation,before_json,after_json,schema_version,changed_columns,before_bytes,after_bytes,"
            "payload_state,created_at FROM migration_delta_log "
            "WHERE entity_type='learning_goals' AND entity_id=:id ORDER BY txn_seq"
        ), {"id": goal_id}).mappings().all()
    assert [row["operation"] for row in rows] == ["insert", "update"]
    assert all(row["schema_version"] == "aiedu.delta.v2" for row in rows)
    assert all(row["payload_state"] == "summary" for row in rows)
    assert all(row["before_json"] is None and row["after_json"] is None for row in rows)
    assert rows[0]["before_bytes"] == 0 and rows[0]["after_bytes"] > 0
    update_columns = json.loads(rows[1]["changed_columns"])
    assert {"title", "user_notes"} <= set(update_columns)
    assert rows[1]["before_bytes"] == 3
    assert rows[1]["after_bytes"] == 10
    assert all(row["created_at"] for row in rows)

    with SessionLocal() as db:
        source = Source(title="small table remains lossless")
        db.add(source)
        db.commit()
        full = db.execute(text(
            "SELECT before_json,after_json,schema_version,payload_state FROM migration_delta_log "
            "WHERE entity_type='sources' AND entity_id=:id AND operation='insert'"
        ), {"id": source.id}).mappings().one()
    assert full["schema_version"] == "aiedu.delta.v1"
    assert full["payload_state"] == "full"
    assert full["before_json"] is None
    assert json.loads(full["after_json"])["title"] == "small table remains lossless"

    raw_source_id = "raw-source-" + uuid4().hex
    with SessionLocal() as db:
        db.execute(
            text("INSERT INTO sources(id,title) VALUES(:id,'raw small table')"),
            {"id": raw_source_id},
        )
        db.commit()
        raw_full = db.execute(text(
            "SELECT before_json,after_json,schema_version,payload_state FROM migration_delta_log "
            "WHERE entity_type='sources' AND entity_id=:id AND operation='insert'"
        ), {"id": raw_source_id}).mappings().one()
    assert raw_full["schema_version"] == "aiedu.delta.v1"
    assert raw_full["payload_state"] == "full"
    assert raw_full["before_json"] is None
    assert json.loads(raw_full["after_json"])["title"] == "raw small table"


def test_replay_v1_lossless_and_v2_summary_only_with_receipts():
    from app.v2.contracts import DomainError
    from app.v2.migration import replay_deltas

    path = _scratch_path("replay")
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE generation_jobs(id TEXT PRIMARY KEY, value TEXT)")
            db.execute("INSERT INTO generation_jobs VALUES('one','old')")
        events = [
            {
                "txn_seq": 1, "event_id": "v1-update", "entity_type": "generation_jobs", "entity_id": "one",
                "operation": "update", "after_json": '{"id":"one","value":"new"}',
                "schema_version": "aiedu.delta.v1", "payload_state": "full",
            },
            {
                "txn_seq": 2, "event_id": "v2-summary", "entity_type": "generation_jobs", "entity_id": "one",
                "operation": "update", "before_json": None, "after_json": None,
                "schema_version": "aiedu.delta.v2", "payload_state": "summary",
                "changed_columns": '["value"]', "before_bytes": 3, "after_bytes": 3,
            },
        ]
        result = replay_deltas(path, events)
        assert result["applied"] == ["v1-update"]
        assert result["skipped"] == ["v2-summary"]
        assert result["summary_only"] == [{
            "event_id": "v2-summary", "txn_seq": 2, "entity_type": "generation_jobs", "entity_id": "one",
            "operation": "update", "changed_columns": ["value"], "before_bytes": 3, "after_bytes": 3,
            "reason": "summary_only",
        }]
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("SELECT value FROM generation_jobs WHERE id='one'").fetchone()[0] == "new"
            assert db.execute("SELECT COUNT(*) FROM aiedu_replay_receipts").fetchone()[0] == 2
        repeated = replay_deltas(path, events)
        assert repeated["applied"] == []
        assert repeated["skipped"] == ["v1-update", "v2-summary"]
        assert repeated["summary_only"] == result["summary_only"]
        with pytest.raises(DomainError, match="DELTA_SUMMARY_INVALID"):
            replay_deltas(path, [events[1] | {"event_id": "bad-summary", "after_json": '{"id":"one"}'}])
    finally:
        _cleanup(path)


@pytest.mark.parametrize(
    "override",
    [
        {"changed_columns": '["missing"]'},
        {
            "operation": "insert", "changed_columns": '["id","value"]',
            "before_bytes": 1, "after_bytes": 1,
        },
        {
            "operation": "delete", "changed_columns": '["id","value"]',
            "before_bytes": 1, "after_bytes": 1,
        },
        {
            "operation": "insert", "changed_columns": "[]",
            "before_bytes": 0, "after_bytes": 0, "entity_id": "two",
        },
    ],
    ids=("unknown-column", "insert-before-bytes", "delete-after-bytes", "insert-empty-columns"),
)
def test_v2_summary_validation_rejects_and_rolls_back_prior_events(override):
    from app.v2.contracts import DomainError
    from app.v2.migration import replay_deltas

    path = _scratch_path("bad_summary")
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE generation_jobs(id TEXT PRIMARY KEY, value TEXT)")
            db.execute("INSERT INTO generation_jobs VALUES('one','old')")
            db.execute(
                "CREATE TABLE aiedu_replay_receipts("
                "event_id TEXT PRIMARY KEY,event_hash TEXT NOT NULL)"
            )
        valid = {
            "txn_seq": 1, "event_id": "valid-before-invalid", "entity_type": "generation_jobs",
            "entity_id": "one", "operation": "update",
            "after_json": '{"id":"one","value":"new"}',
            "schema_version": "aiedu.delta.v1", "payload_state": "full",
        }
        summary = {
            "txn_seq": 2, "event_id": "bad-summary", "entity_type": "generation_jobs",
            "entity_id": "one", "operation": "update", "before_json": None,
            "after_json": None, "schema_version": "aiedu.delta.v2",
            "payload_state": "summary", "changed_columns": '["value"]',
            "before_bytes": 3, "after_bytes": 3,
        } | override
        with pytest.raises(DomainError, match="DELTA_SUMMARY_INVALID"):
            replay_deltas(path, [valid, summary])
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("SELECT value FROM generation_jobs WHERE id='one'").fetchone()[0] == "old"
            assert db.execute("SELECT COUNT(*) FROM aiedu_replay_receipts").fetchone()[0] == 0
    finally:
        _cleanup(path)


def test_v2_summary_rejects_non_whitelisted_entity_type():
    from app.v2.contracts import DomainError
    from app.v2.migration import replay_deltas

    path = _scratch_path("summary_whitelist")
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE fixture(id TEXT PRIMARY KEY, value TEXT)")
            db.execute("INSERT INTO fixture VALUES('one','old')")
            db.execute(
                "CREATE TABLE aiedu_replay_receipts("
                "event_id TEXT PRIMARY KEY,event_hash TEXT NOT NULL)"
            )
        event = {
            "txn_seq": 1, "event_id": "non-whitelisted-summary", "entity_type": "fixture",
            "entity_id": "one", "operation": "update", "before_json": None, "after_json": None,
            "schema_version": "aiedu.delta.v2", "payload_state": "summary",
            "changed_columns": '["value"]', "before_bytes": 3, "after_bytes": 3,
        }
        with pytest.raises(DomainError, match="DELTA_SUMMARY_INVALID"):
            replay_deltas(path, [event])
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("SELECT value FROM fixture WHERE id='one'").fetchone()[0] == "old"
            assert db.execute("SELECT COUNT(*) FROM aiedu_replay_receipts").fetchone()[0] == 0
    finally:
        _cleanup(path)


def test_v1_invalid_json_rolls_back_prior_event_and_receipt():
    from app.v2.contracts import DomainError
    from app.v2.migration import replay_deltas

    path = _scratch_path("bad_v1_json")
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE fixture(id TEXT PRIMARY KEY, value TEXT)")
            db.execute("INSERT INTO fixture VALUES('one','old')")
            db.execute(
                "CREATE TABLE aiedu_replay_receipts("
                "event_id TEXT PRIMARY KEY,event_hash TEXT NOT NULL)"
            )
        events = [
            {
                "txn_seq": 1, "event_id": "valid-before-json-error", "entity_type": "fixture",
                "entity_id": "one", "operation": "update",
                "after_json": '{"id":"one","value":"new"}',
                "schema_version": "aiedu.delta.v1", "payload_state": "full",
            },
            {
                "txn_seq": 2, "event_id": "invalid-json", "entity_type": "fixture",
                "entity_id": "one", "operation": "update", "after_json": "{",
                "schema_version": "aiedu.delta.v1", "payload_state": "full",
            },
        ]
        with pytest.raises(DomainError, match="DELTA_PAYLOAD_INVALID"):
            replay_deltas(path, events)
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("SELECT value FROM fixture WHERE id='one'").fetchone()[0] == "old"
            assert db.execute("SELECT COUNT(*) FROM aiedu_replay_receipts").fetchone()[0] == 0
    finally:
        _cleanup(path)


def test_execution_paths_reject_source_sidecars_sidecar_collisions_and_existing_outputs():
    prune = _load_prune_module()
    path = _scratch_path("paths")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        with pytest.raises(prune.PruneError, match="DATABASE_SIDECAR_PATH_FORBIDDEN"):
            prune._validate_execution_paths(
                path, path.with_name(path.name + "-wal"), archive
            )
        with pytest.raises(prune.PruneError, match="OUTPUT_SIDECAR_COLLISION"):
            prune._validate_execution_paths(
                path, backup, backup.with_name(backup.name + "-wal")
            )
        stale = backup.with_name(backup.name + "-shm")
        stale.touch()
        try:
            with pytest.raises(prune.PruneError, match="STALE_OUTPUT_SIDECAR"):
                prune._validate_execution_paths(path, backup, archive)
        finally:
            stale.unlink(missing_ok=True)
        archive.touch()
        with pytest.raises(prune.PruneError, match="UNSAFE_EXECUTION_PATH"):
            prune._validate_execution_paths(path, backup, archive)
    finally:
        _cleanup_prune_execution(path, backup, archive)


def test_backup_database_rejects_stale_target_sidecar_and_cleans_pending(monkeypatch):
    from app.v2 import storage

    source = _scratch_path("backup_source")
    target = _scratch_path("backup_target")
    try:
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("CREATE TABLE fixture(id TEXT PRIMARY KEY)")
            db.execute("INSERT INTO fixture VALUES('one')")
        stale = target.with_name(target.name + "-journal")
        stale.write_text("stale", encoding="utf-8")
        with pytest.raises(storage.DomainError, match="UNSAFE_BACKUP_PATH"):
            storage.backup_database(source, target)
        assert stale.read_text(encoding="utf-8") == "stale"
        stale.unlink(missing_ok=True)

        def fail_replace(*_args, **_kwargs):
            raise OSError("replace failed")

        monkeypatch.setattr(storage.os, "replace", fail_replace)
        with pytest.raises(OSError, match="replace failed"):
            storage.backup_database(source, target)
        assert not target.exists()
        assert list(source.parent.glob(f".{target.name}.pending-*")) == []
    finally:
        _cleanup(source)
        _cleanup(target)


def test_archive_publish_failure_removes_partial_outputs(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("archive_atomic")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    manifest = archive.with_name(archive.name + ".manifest.json")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))
        prune._copy_database(path, backup)
        plan = prune.report_database(path)["plan"]
        real_replace = prune.os.replace
        calls = {"count": 0}

        def fail_second_replace(source, target):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("manifest publish failed")
            return real_replace(source, target)

        monkeypatch.setattr(prune.os, "replace", fail_second_replace)
        with pytest.raises(OSError, match="manifest publish failed"):
            prune._archive_rows(backup, plan, archive)
        assert not archive.exists()
        assert not manifest.exists()
        assert list(path.parent.glob(f".{archive.name}.pending-*")) == []
        assert list(path.parent.glob(f".{manifest.name}.pending-*")) == []
    finally:
        _cleanup_prune_execution(path, backup, archive)


def test_production_detection_rejects_hardlink_alias(monkeypatch):
    prune = _load_prune_module()
    root = TESTS_DIR / f"test_aiedu_storage_hardlink_{uuid4().hex}"
    production = root / "fixture-production.db"
    alias = root / "fixture-scratch-alias.db"
    try:
        root.mkdir()
        with closing(sqlite3.connect(production)) as db:
            db.execute("CREATE TABLE fixture(id TEXT PRIMARY KEY)")
        try:
            os.link(production, alias)
        except OSError as exc:
            pytest.skip(f"hard links unavailable: {exc}")
        monkeypatch.setattr(prune, "_configured_sqlite_path", lambda: production.resolve())
        assert prune._known_production_path(alias) is True
    finally:
        alias.unlink(missing_ok=True)
        production.unlink(missing_ok=True)
        root.rmdir()


def test_execute_holds_write_lock_through_source_snapshot(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("lock")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    real_copy = prune._copy_protected_database
    attempts = {"count": 0}
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))

        def checked_copy(source, target):
            if Path(source).resolve() == path.resolve() and attempts["count"] == 0:
                attempts["count"] += 1
                with closing(sqlite3.connect(path, timeout=0)) as writer:
                    with pytest.raises(sqlite3.OperationalError, match="locked"):
                        writer.execute("INSERT INTO tutorials VALUES('blocked','blocked')")
            return real_copy(source, target)

        monkeypatch.setattr(prune, "_copy_protected_database", checked_copy)
        receipt = prune.execute_prune(
            path,
            backup=backup,
            archive=archive,
            keep_days=14,
            offline_confirmed=True,
        )
        assert attempts["count"] == 1
        assert receipt["deleted_rows"] == 1
        assert receipt["backup"]["mode"] == "protected"
        with closing(sqlite3.connect(backup)) as db:
            assert db.execute("SELECT COUNT(*) FROM tutorials WHERE id='tutorial-1'").fetchone()[0] == 1
            assert db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='migration_delta_log'").fetchone()[0] == 0
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT COUNT(*) FROM tutorials WHERE id='blocked'").fetchone()[0] == 0
    finally:
        _cleanup_prune_execution(path, backup, archive)


def test_delete_trigger_mutation_rolls_back_prune(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("trigger_rollback")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TRIGGER mutate_business_after_delta_delete "
                "AFTER DELETE ON migration_delta_log BEGIN "
                "UPDATE tutorials SET title='mutated' WHERE id='tutorial-1'; END"
            )
        with pytest.raises(prune.PruneError, match="PROTECTED_TABLE_CHANGED_BY_TRIGGER"):
            prune.execute_prune(
                path,
                backup=backup,
                archive=archive,
                keep_days=14,
                offline_confirmed=True,
            )
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT COUNT(*) FROM migration_delta_log").fetchone()[0] == 1
            assert db.execute("SELECT title FROM tutorials WHERE id='tutorial-1'").fetchone()[0] == "保留教程"
    finally:
        _cleanup_prune_execution(path, backup, archive)


def test_repeated_execute_with_new_outputs_is_idempotent(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("idempotent")
    backup1 = path.with_name(path.name + ".backup-1.db")
    archive1 = path.with_name(path.name + ".archive-1.csv.gz")
    backup2 = path.with_name(path.name + ".backup-2.db")
    archive2 = path.with_name(path.name + ".archive-2.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 2, created_at=_iso_days_ago(30))
        first = prune.execute_prune(
            path, backup=backup1, archive=archive1,
            keep_days=14, offline_confirmed=True,
        )
        assert first["deleted_rows"] == 2
        second = prune.execute_prune(
            path, backup=backup2, archive=archive2,
            keep_days=14, offline_confirmed=True,
        )
        assert second["deleted_rows"] == 0
        assert second["final_table_counts_match"] is True
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT COUNT(*) FROM migration_delta_log").fetchone()[0] == 0
            assert db.execute("SELECT title FROM tutorials WHERE id='tutorial-1'").fetchone()[0] == "保留教程"
    finally:
        _cleanup_prune_execution(path, backup1, archive1)
        _cleanup_prune_execution(path, backup2, archive2)


def test_prune_dry_run_is_read_only_and_blocks_active_work(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 1)
    path = _scratch_path("dry_run")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 5, created_at=_iso_days_ago(30))
        before_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        report = prune.report_database(path, keep_days=14)
        assert report["mode"] == "dry_run"
        assert report["plan"]["eligible_rows"] == 4
        assert report["plan"]["total_rows"] == 5
        assert report["blockers"] == []
        assert report["protected_table_counts"]["tutorials"] == 1
        assert report["automatic_cleanup"] is False
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before_hash

        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT INTO generation_jobs VALUES('running-job','running',9999999999)")
            db.execute("INSERT INTO generation_call_dispatches VALUES('call-sent','sent','')")
            db.commit()
        blocked = prune.report_database(path, keep_days=14)
        assert "ACTIVE_JOBS=1" in blocked["blockers"]
        assert "ACTIVE_LEASES=1" in blocked["blockers"]
        assert "UNSETTLED_DISPATCHES=1" in blocked["blockers"]
        assert not prune._known_production_path(path)
        with pytest.raises(prune.PruneError, match="PRUNE_BLOCKED"):
            prune.execute_prune(
                path,
                backup=path.with_name("test_aiedu_backup_should_not_exist.db"),
                archive=path.with_name("test_aiedu_archive_should_not_exist.csv.gz"),
                keep_days=14,
                offline_confirmed=True,
            )
    finally:
        for suffix in ("", "-wal", "-shm", "_backup_should_not_exist.db", "_archive_should_not_exist.csv.gz"):
            (path.parent / (path.name + suffix)).unlink(missing_ok=True)
        (path.parent / "test_aiedu_backup_should_not_exist.db").unlink(missing_ok=True)
        (path.parent / "test_aiedu_archive_should_not_exist.csv.gz").unlink(missing_ok=True)
        _cleanup(path)


def test_execute_requires_explicit_production_flag(monkeypatch):
    prune = _load_prune_module()
    path = _scratch_path("production_guard")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 2, created_at=_iso_days_ago(30))
        monkeypatch.setattr(prune, "_known_production_path", lambda candidate: candidate.resolve() == path.resolve())
        with pytest.raises(prune.PruneError, match="PRODUCTION_DATABASE_FLAG_REQUIRED"):
            prune.execute_prune(
                path,
                backup=backup,
                archive=archive,
                keep_days=14,
                offline_confirmed=True,
            )
        assert not backup.exists()
        assert not archive.exists()
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT COUNT(*) FROM migration_delta_log").fetchone()[0] == 2
    finally:
        _cleanup(path)
        backup.unlink(missing_ok=True)
        archive.unlink(missing_ok=True)
        archive.with_name(archive.name + ".manifest.json").unlink(missing_ok=True)


def test_manual_prune_execute_only_deletes_old_delta_rows_and_verifies_backup(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 2)
    path = _scratch_path("execute")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 6, created_at=_iso_days_ago(30))
        _insert_delta(path, 1, created_at=None, start=7)
        receipt = prune.execute_prune(
            path,
            backup=backup,
            archive=archive,
            keep_days=14,
            offline_confirmed=True,
        )
        assert receipt["deleted_rows"] == 5
        assert receipt["backup"]["integrity_check"] == "ok"
        assert receipt["backup"]["mode"] == "protected"
        assert receipt["backup"]["excluded_tables"] == ["migration_delta_log"]
        assert receipt["backup"]["restore_copy_counts_match"] is True
        assert receipt["protected_table_counts_unchanged"] is True
        assert receipt["automatic_cleanup"] is False
        assert Path(receipt["archive"]["path"]).is_file()
        assert Path(receipt["archive"]["manifest_path"]).is_file()
        manifest = json.loads(Path(receipt["archive"]["manifest_path"]).read_text(encoding="utf-8"))
        assert manifest["row_count"] == 5
        assert manifest["policy"]["keep_days"] == 14
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("SELECT COUNT(*) FROM migration_delta_log").fetchone()[0] == 2
            assert db.execute("SELECT COUNT(*) FROM migration_delta_log WHERE created_at IS NULL").fetchone()[0] == 1
            assert db.execute("SELECT title FROM tutorials WHERE id='tutorial-1'").fetchone()[0] == "保留教程"
            assert db.execute("SELECT COUNT(*) FROM generation_call_dispatches").fetchone()[0] == 0
    finally:
        _cleanup(path)
        backup.unlink(missing_ok=True)
        archive.unlink(missing_ok=True)
        archive.with_name(archive.name + ".manifest.json").unlink(missing_ok=True)


def test_optional_compaction_enables_incremental_auto_vacuum(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("autovacuum")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    restore_check = backup.with_name(backup.name + ".restore-check.db")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 3, created_at=_iso_days_ago(30))
        receipt = prune.execute_prune(
            path,
            backup=backup,
            archive=archive,
            keep_days=14,
            offline_confirmed=True,
            compact=True,
            enable_incremental_auto_vacuum=True,
        )
        assert receipt["compaction"] == "completed"
        assert receipt["incremental_auto_vacuum_requested"] is True
        assert not restore_check.exists()
        with closing(sqlite3.connect(path)) as db:
            assert int(db.execute("PRAGMA auto_vacuum").fetchone()[0]) == 2
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        _cleanup(path)
        backup.unlink(missing_ok=True)
        archive.unlink(missing_ok=True)
        archive.with_name(archive.name + ".manifest.json").unlink(missing_ok=True)
        restore_check.unlink(missing_ok=True)


def test_validate_scratch_rejects_hardlink_alias_of_configured_database(monkeypatch):
    from app.v2 import migration

    root = TESTS_DIR / f"test_aiedu_storage_scratch_alias_{uuid4().hex}"
    production = root / "fixture-production.db"
    alias = root / "test_fixture_scratch_alias.db"
    try:
        root.mkdir()
        with closing(sqlite3.connect(production)) as db:
            db.execute("CREATE TABLE fixture(id TEXT PRIMARY KEY)")
        try:
            os.link(production, alias)
        except OSError as exc:
            pytest.skip(f"hard links unavailable: {exc}")
        monkeypatch.setattr(migration, "known_production_databases", lambda: {production.resolve()})
        with pytest.raises(migration.DomainError, match="EXPLICIT_SCRATCH_REQUIRED"):
            migration.validate_scratch(alias)
    finally:
        alias.unlink(missing_ok=True)
        production.unlink(missing_ok=True)
        root.rmdir()


def test_backup_database_rejects_hardlink_alias_of_production(monkeypatch):
    from app.v2 import storage

    root = TESTS_DIR / f"test_aiedu_storage_backup_alias_{uuid4().hex}"
    production = root / "fixture-production.db"
    alias = root / "test_fixture_backup_alias.db"
    target = root / "test_fixture_backup_target.db"
    try:
        root.mkdir()
        with closing(sqlite3.connect(production)) as db:
            db.execute("CREATE TABLE fixture(id TEXT PRIMARY KEY)")
        try:
            os.link(production, alias)
        except OSError as exc:
            pytest.skip(f"hard links unavailable: {exc}")
        monkeypatch.setattr(storage, "known_production_databases", lambda: {production.resolve()})
        with pytest.raises(storage.DomainError, match="UNSAFE_BACKUP_PATH"):
            storage.backup_database(alias, target)
        assert not target.exists()
    finally:
        alias.unlink(missing_ok=True)
        production.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        root.rmdir()


def test_prune_blocks_active_proposition_analysis_jobs(monkeypatch):
    prune = _load_prune_module()
    path = _scratch_path("analysis_blocker")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 2, created_at=_iso_days_ago(30))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE proposition_analysis_jobs(id TEXT PRIMARY KEY,status TEXT)")
            db.execute("INSERT INTO proposition_analysis_jobs VALUES('q','queued')")
            db.execute("INSERT INTO proposition_analysis_jobs VALUES('r','running')")
        report = prune.report_database(path)
        assert "ACTIVE_ANALYSIS_JOBS=2" in report["blockers"]
        with pytest.raises(prune.PruneError, match="PRUNE_BLOCKED"):
            prune.execute_prune(
                path, backup=backup, archive=archive, keep_days=14, offline_confirmed=True,
            )
        assert not backup.exists() and not archive.exists()
    finally:
        _cleanup_prune_execution(path, backup, archive)


def test_archive_manifest_is_self_verifying_and_bound_to_backup(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("manifest_bind")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))
        prune._copy_database(path, backup)
        plan = prune.report_database(path)["plan"]
        backup_hash = prune._sha256_file(backup)
        result = prune._archive_rows(backup, plan, archive, backup_sha256=backup_hash)
        verified = prune._verify_archive_pair(archive, Path(result["manifest_path"]), backup,
                                             expected_backup_sha256=backup_hash)
        assert verified["row_count"] == 1
        manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
        assert manifest["schema_version"] == "aiedu.delta-prune.v2"
        assert manifest["backup_sha256"] == backup_hash
        assert manifest["manifest_hash"] == result["manifest_sha256"]
        manifest["row_count"] = 99
        Path(result["manifest_path"]).write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(prune.PruneError, match="ARCHIVE_MANIFEST_HASH_MISMATCH"):
            prune._verify_archive_pair(archive, Path(result["manifest_path"]), backup)
    finally:
        _cleanup_prune_execution(path, backup, archive)


def test_cli_dry_run_and_execute_guard_contract(monkeypatch, capsys):
    prune = _load_prune_module()
    path = _scratch_path("cli")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))
        assert prune.main(["--database", str(path)]) == 0
        dry = json.loads(capsys.readouterr().out)
        assert dry["ok"] is True and dry["mode"] == "dry_run"
        assert prune.main(["--database", str(path), "--execute"]) == 2
        missing = json.loads(capsys.readouterr().err)
        assert missing["error"] == "BACKUP_AND_ARCHIVE_REQUIRED"
        assert prune.main([
            "--database", str(path), "--execute", "--backup", str(backup), "--archive", str(archive),
        ]) == 2
        unconfirmed = json.loads(capsys.readouterr().err)
        assert unconfirmed["error"] == "OFFLINE_CONFIRMATION_REQUIRED"
    finally:
        _cleanup_prune_execution(path, backup, archive)


def test_final_integrity_failure_is_not_reported_as_success(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("integrity_failure")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))
        monkeypatch.setattr(prune, "_database_integrity", lambda _path: "not ok")
        with pytest.raises(prune.PruneError, match="FINAL_INTEGRITY_CHECK_FAILED") as raised:
            prune.execute_prune(
                path, backup=backup, archive=archive, keep_days=14, offline_confirmed=True,
            )
        assert raised.value.receipt["deleted_rows"] == 1
        assert raised.value.receipt["final_integrity_check"] == "not ok"
    finally:
        _cleanup_prune_execution(path, backup, archive)


def test_summary_trigger_benchmark_avoids_megabyte_row_payloads():
    from app.models import GenerationJob
    from app.v2.storage import MigrationDelta, install_delta_triggers

    payload = "x" * 32768
    metrics = {}
    paths = []
    try:
        for mode in ("full", "summary"):
            path = _scratch_path("bench_" + mode)
            paths.append(path)
            engine = create_engine(f"sqlite:///{path.as_posix()}", future=True)
            try:
                MigrationDelta.__table__.create(engine)
                GenerationJob.__table__.create(engine)
                with engine.begin() as connection:
                    install_delta_triggers(connection, mode=mode)
                    connection.exec_driver_sql(
                        "INSERT INTO generation_jobs(id,status,state_json) VALUES('job-1','queued',?)",
                        (payload,),
                    )
                    connection.exec_driver_sql(
                        "UPDATE generation_jobs SET state_json=? WHERE id='job-1'",
                        (payload + "y",),
                    )
                    rows, payload_bytes, stored_bytes = connection.exec_driver_sql(
                        "SELECT COUNT(*),"
                        "COALESCE(SUM(COALESCE(length(before_json),0)+COALESCE(length(after_json),0)),0),"
                        "COALESCE(SUM(length(COALESCE(changed_columns,''))+COALESCE(length(COALESCE(before_json,'')),0)+"
                        "COALESCE(length(COALESCE(after_json,'')),0)),0) "
                        "FROM migration_delta_log"
                    ).one()
                    assert rows == 2
                    metrics[mode] = {
                        "json_bytes": int(payload_bytes),
                        "summary_storage_bytes": int(stored_bytes),
                        "page_count": int(connection.exec_driver_sql("PRAGMA page_count").scalar()),
                    }
            finally:
                engine.dispose()
        assert metrics["full"]["json_bytes"] >= 90000
        assert metrics["summary"]["json_bytes"] == 0
        assert metrics["summary"]["summary_storage_bytes"] < 1000
        assert metrics["full"]["json_bytes"] // max(1, metrics["summary"]["summary_storage_bytes"]) >= 100
        assert metrics["summary"]["page_count"] < metrics["full"]["page_count"]
    finally:
        for path in paths:
            _cleanup(path)

def test_quarantined_unknown_is_not_an_activity_blocker(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("quarantined_unknown")
    try:
        _create_prune_fixture(path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "INSERT INTO generation_call_dispatches(call_id,status,outcome) VALUES(?,?,?)",
                ("historical-call", "quarantined", "unknown"),
            )
        report = prune.report_database(path, keep_days=14)
        assert report["blockers"] == []
        assert report["plan"]["total_rows"] == 0
    finally:
        _cleanup(path)


def test_legacy_untimestamped_rows_are_included_by_default(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("legacy_untimestamped")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 2, created_at=None)
        included = prune.report_database(path, keep_days=14)
        excluded = prune.report_database(path, keep_days=14, include_untimestamped=False)
        assert included["plan"]["eligible_rows"] == 2
        assert included["plan"]["policy_warning"] == "LEGACY_UNTIMESTAMPED_ROWS_INCLUDED_UNDER_HARD_KEEP"
        assert excluded["plan"]["eligible_rows"] == 0
    finally:
        _cleanup(path)


def test_missing_timestamp_column_is_an_explicit_schema_error():
    prune = _load_prune_module()
    path = _scratch_path("missing_timestamp")
    try:
        _create_prune_fixture(path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE migration_delta_log DROP COLUMN created_at")
        with pytest.raises(prune.PruneError, match="SCHEMA_MISSING: migration_delta_log.created_at"):
            prune.report_database(path, keep_days=14)
    finally:
        _cleanup(path)

def test_stale_schema_owned_trigger_is_replaced_on_startup(client):
    from app.db import engine
    from app.v2.storage import install_delta_triggers, verify_delta_triggers

    with engine.begin() as connection:
        connection.exec_driver_sql('DROP TRIGGER IF EXISTS "aiedu_delta_learning_goals_update"')
        connection.exec_driver_sql(
            'CREATE TRIGGER "aiedu_delta_learning_goals_update" '
            'AFTER UPDATE ON "learning_goals" BEGIN SELECT 1; END'
        )
        install_delta_triggers(connection, mode="summary")
        verify_delta_triggers(connection, mode="summary")
        sql = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='aiedu_delta_learning_goals_update'"
        ).scalar()
    assert "aiedu.delta.v2" in sql
    assert "json_object(" not in sql


def test_payload_state_guard_rejects_null_on_migrated_database(client):
    from sqlalchemy.exc import IntegrityError
    from app.db import engine

    with engine.begin() as connection:
        with pytest.raises(IntegrityError, match="DELTA_PAYLOAD_STATE_REQUIRED"):
            connection.exec_driver_sql(
                "INSERT INTO migration_delta_log(event_id,entity_type,entity_id,operation,applied_key,payload_state) "
                "VALUES('null-payload','test','test','insert','null-payload-key',NULL)"
            )

def test_new_database_payload_state_has_not_null_and_guard(client):
    from app.db import engine

    with engine.begin() as connection:
        columns = {row[1]: row for row in connection.exec_driver_sql("PRAGMA table_info(migration_delta_log)")}
        guards = connection.exec_driver_sql(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND name LIKE 'aiedu_delta_payload_state_%'"
        ).scalar()
    assert columns["payload_state"][3] == 1
    assert guards == 2


def test_compaction_replace_failure_leaves_original_database_intact(monkeypatch):
    prune = _load_prune_module()
    path = _scratch_path("compact_atomic")
    backup = path.with_name(path.name + ".backup.db")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 2, created_at=_iso_days_ago(30))
        with closing(sqlite3.connect(path)) as db, db:
            expected = prune._table_counts(db)
        monkeypatch.setattr(prune.os, "replace", lambda *_: (_ for _ in ()).throw(OSError("replace failed")))
        with pytest.raises(OSError, match="replace failed"):
            prune._compact_database(path, False, expected)
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert prune._table_counts(db) == expected
        assert not list(path.parent.glob(f".{path.name}.compact-*"))
    finally:
        backup.unlink(missing_ok=True)
        _cleanup(path)


def test_cli_compaction_failure_is_not_success(monkeypatch, capsys):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "execute_prune", lambda *args, **kwargs: {
        "deleted_rows": 1, "compaction": "failed", "compaction_error": "boom",
    })
    code = prune.main([
        "--database", str(_scratch_path("cli_compact_failure")), "--execute",
        "--offline-confirmed", "--backup", "backup", "--archive", "archive",
        "--compact",
    ])
    assert code == 2
    payload = json.loads(capsys.readouterr().err)
    assert payload["ok"] is False
    assert payload["error"] == "COMPACTION_NOT_COMPLETED"
    assert payload["receipt"]["compaction"] == "failed"

def test_full_backup_mode_keeps_delta_when_explicitly_requested(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("full_backup")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))
        receipt = prune.execute_prune(
            path,
            backup=backup,
            archive=archive,
            keep_days=14,
            offline_confirmed=True,
            backup_mode="full",
        )
        assert receipt["backup"]["mode"] == "full"
        with closing(sqlite3.connect(backup)) as db:
            assert db.execute("SELECT COUNT(*) FROM migration_delta_log").fetchone()[0] == 1
    finally:
        _cleanup_prune_execution(path, backup, archive)

def test_successful_prune_keeps_only_configured_delta_backups(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("backup_retention")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    old = path.parent / f"delta-prune-old-{uuid4().hex}.db"
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))
        old.write_bytes(b"old backup sentinel")
        receipt = prune.execute_prune(
            path,
            backup=backup,
            archive=archive,
            keep_days=14,
            offline_confirmed=True,
            keep_backups=1,
        )
        assert receipt["backup_retention"]["keep"] == 1
        assert not old.exists()
        assert backup.exists()
    finally:
        _cleanup_prune_execution(path, backup, archive)
        for suffix in ("", "-wal", "-shm", "-journal"):
            old.with_name(old.name + suffix).unlink(missing_ok=True)

def test_scratch_prune_does_not_pollute_global_last_prune(monkeypatch):
    prune = _load_prune_module()
    monkeypatch.setattr(prune, "HARD_KEEP_ROWS", 0)
    path = _scratch_path("retention_metadata_isolation")
    backup = path.with_name(path.name + ".backup.db")
    archive = path.with_name(path.name + ".archive.csv.gz")
    calls = []
    monkeypatch.setattr(prune, "record_last_prune", lambda receipt: calls.append(receipt))
    try:
        _create_prune_fixture(path)
        _insert_delta(path, 1, created_at=_iso_days_ago(30))
        receipt = prune.execute_prune(
            path,
            backup=backup,
            archive=archive,
            keep_days=14,
            offline_confirmed=True,
            keep_backups=None,
        )
        assert receipt["deleted_rows"] == 1
        assert calls == []
    finally:
        _cleanup_prune_execution(path, backup, archive)
