"""Storage usage, retention policy and offline-prune guidance endpoints."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import Field

from ..v2.contracts import Contract, DomainError, digest
from ..v2 import storage_admin
from ..v2.storage_policy import read_policy, save_policy
from ..v2.security import action_key, owner

router = APIRouter(prefix="/v2", tags=["storage.v2"], dependencies=[Depends(owner)])


class StorageBreakdownItem(Contract):
    key: str
    label: str
    domain: Literal["user_assets", "run_artifacts", "config"]
    bytes: int = Field(ge=0)
    estimated: bool
    detail: str


class RetentionView(Contract):
    delta_days: int | None
    dispatch_days: int | None
    logs_days: int | None
    backups_keep: int | None
    schema_version: str
    policy_hash: str
    auto_cleanup: Literal[False]
    updated_at: str | None = None
    last_prune: dict | None = None


class StorageUsage(Contract):
    as_of: str
    total_bytes: int = Field(ge=0)
    user_assets_bytes: int = Field(ge=0)
    run_artifacts_bytes: int = Field(ge=0)
    config_bytes: int = Field(ge=0)
    database_bytes: int = Field(ge=0)
    database_parts: dict[str, int]
    breakdown: list[StorageBreakdownItem]
    blockers: list[str]
    growth_per_run_bytes: int | None
    growth_basis: str
    skipped_reparse_entries: int
    retention: RetentionView


class RetentionUpdate(Contract):
    delta_days: int | None = None
    dispatch_days: int | None = None
    logs_days: int | None = None
    backups_keep: int | None = None
    expected_hash: str | None = None


class PruneRequest(Contract):
    dry_run: bool = True
    keep_days: int | None = Field(default=None, ge=1, le=3650)
    full_scan: bool = False
    targets: list[Literal["delta"]] = Field(default_factory=lambda: ["delta"])


class PrunePreview(Contract):
    dry_run: Literal[True]
    requires_full_scan: bool
    estimated: bool
    blockers: list[str]
    deleted_rows: int
    will_free_bytes: int | None
    retention_days: int | None
    database: str
    command: str | None
    reason: str
    execution: Literal["offline_cli_required"]
    backup_mode: Literal["protected", "full"]
    note: str | None = None


@router.get("/storage/usage", response_model=StorageUsage)
def storage_usage():
    return storage_admin.usage()


@router.get("/storage/retention", response_model=RetentionView)
def storage_retention():
    return read_policy()


@router.put("/storage/retention", response_model=RetentionView)
def update_storage_retention(payload: RetentionUpdate, key=Depends(action_key)):
    current = read_policy()
    values = {k: v for k, v in current.items() if k in {"delta_days", "dispatch_days", "logs_days", "backups_keep"}}
    values.update(payload.model_dump(exclude_unset=True, exclude={"expected_hash"}))
    request_hash = digest(payload.model_dump(exclude={"expected_hash"}))
    return save_policy(values, expected_hash=payload.expected_hash, action_key=key, request_hash=request_hash)


@router.post("/storage/prune", response_model=PrunePreview)
def preview_storage_prune(payload: PruneRequest):
    if payload.targets != ["delta"]:
        raise DomainError("STORAGE_PRUNE_TARGET_INVALID", 422)
    preview = storage_admin.prune_preview(keep_days=payload.keep_days, full_scan=payload.full_scan)
    if not payload.dry_run:
        raise DomainError(
            "OFFLINE_PRUNE_REQUIRED",
            409,
            command=preview.get("command"),
            preview=preview,
            reason="The live web process must not delete or VACUUM the primary database.",
        )
    return preview
