"""Validated, file-backed storage retention policy and action receipts."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import settings
from .contracts import DomainError, digest

POLICY_VERSION = "aiedu.storage-retention.v1"
DEFAULT_POLICY = {
    "delta_days": 14,
    "dispatch_days": None,
    "logs_days": None,
    "backups_keep": 1,
}
_LOCK = threading.RLock()


def retention_path() -> Path:
    raw = os.getenv("AIEDU_RETENTION_FILE", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (settings.private_root / "retention.json").resolve()


def _days(value: Any, key: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 1 or value > 3650:
        raise DomainError("STORAGE_POLICY_INVALID", 422, key=key)
    return value


def _keep(value: Any) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 1 or value > 10000:
        raise DomainError("STORAGE_POLICY_INVALID", 422, key="backups_keep")
    return value


def normalize_policy(value: dict[str, Any] | None) -> dict[str, Any]:
    source = dict(DEFAULT_POLICY)
    if value:
        source.update({key: value.get(key, source[key]) for key in DEFAULT_POLICY})
    return {
        "delta_days": _days(source["delta_days"], "delta_days"),
        "dispatch_days": _days(source["dispatch_days"], "dispatch_days"),
        "logs_days": _days(source["logs_days"], "logs_days"),
        "backups_keep": _keep(source["backups_keep"]),
    }


def _read_raw() -> dict[str, Any]:
    path = retention_path()
    if not path.exists():
        return {"schema_version": POLICY_VERSION, **DEFAULT_POLICY, "receipts": {}}
    if path.is_symlink() or not path.is_file():
        raise DomainError("STORAGE_POLICY_UNSAFE_PATH", 422)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise DomainError("STORAGE_POLICY_INVALID", 422) from exc
    if not isinstance(raw, dict):
        raise DomainError("STORAGE_POLICY_INVALID", 422)
    return raw


def _policy_view(raw: dict[str, Any]) -> dict[str, Any]:
    policy = normalize_policy(raw)
    return {
        **policy,
        "schema_version": POLICY_VERSION,
        "policy_hash": digest({"schema_version": POLICY_VERSION, **policy}),
        "auto_cleanup": False,
        "updated_at": raw.get("updated_at"),
        "last_prune": raw.get("last_prune"),
    }


def read_policy() -> dict[str, Any]:
    with _LOCK:
        return _policy_view(_read_raw())


def _write_raw(raw: dict[str, Any]) -> None:
    path = retention_path()
    if path.is_symlink():
        raise DomainError("STORAGE_POLICY_UNSAFE_PATH", 422)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".tmp")
    try:
        with os.fdopen(
            os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
            "w",
            encoding="utf-8",
        ) as handle:
            json.dump(raw, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def save_policy(
    value: dict[str, Any],
    *,
    expected_hash: str | None = None,
    action_key: str | None = None,
    request_hash: str | None = None,
) -> dict[str, Any]:
    with _LOCK:
        current = _read_raw()
        current_view = _policy_view(current)
        if action_key:
            prior = (current.get("receipts") or {}).get(digest(action_key))
            if isinstance(prior, dict):
                if prior.get("request_hash") != request_hash:
                    raise DomainError("STORAGE_POLICY_ACTION_KEY_REUSED", 409)
                response = prior.get("response")
                if isinstance(response, dict):
                    return response
        if expected_hash and current_view["policy_hash"] != expected_hash:
            raise DomainError(
                "STORAGE_POLICY_STALE",
                409,
                current_hash=current_view["policy_hash"],
            )
        policy = normalize_policy(value)
        current.update(policy)
        current["schema_version"] = POLICY_VERSION
        current["updated_at"] = datetime.now(timezone.utc).isoformat()
        if action_key:
            receipts = current.setdefault("receipts", {})
            if not isinstance(receipts, dict):
                receipts = {}
                current["receipts"] = receipts
            response = _policy_view(current)
            receipts[digest(action_key)] = {
                "request_hash": request_hash,
                "response": response,
            }
            if len(receipts) > 20:
                for old_key in list(receipts)[:-20]:
                    receipts.pop(old_key, None)
        _write_raw(current)
        return _policy_view(current)


def read_action_receipt(key: str) -> dict[str, Any] | None:
    with _LOCK:
        raw = _read_raw()
    receipts = raw.get("receipts") or {}
    if not isinstance(receipts, dict):
        return None
    found = receipts.get(digest(key))
    if not isinstance(found, dict):
        return None
    response = found.get("response")
    if not isinstance(response, dict):
        return None
    return {
        "status": "completed",
        "request_hash": found.get("request_hash"),
        **response,
    }


def record_last_prune(receipt: dict[str, Any]) -> None:
    """Record a concise receipt without copying row payloads into retention.json."""
    with _LOCK:
        raw = _read_raw()
        raw["last_prune"] = {
            "at": datetime.now(timezone.utc).isoformat(),
            "deleted_rows": receipt.get("deleted_rows"),
            "compaction": receipt.get("compaction"),
            "database": receipt.get("database"),
            "archive": (receipt.get("archive") or {}).get("path"),
            "backup": (receipt.get("backup") or {}).get("path"),
        }
        _write_raw(raw)
