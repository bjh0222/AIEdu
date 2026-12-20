"""Owner-scoped pairing and read-only synchronization for the Reader app.

The desktop web session proves access to the local owner database. A one-time
pairing code is exchanged only from the Reader app for an opaque device token;
the token is stored hashed by the backend and never grants write authority.
Snapshots are complete current-state manifests so the client can reconcile
deleted tutorials/materials without a mutable cursor or tombstone table.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..models import GoalMaterial, LearningGoal, ReaderDevice, ReaderPairingCode, Tutorial, TutorialVersion
from .contracts import digest
from .insights import record
from .items import project_units
from .management_lifecycle import canonical_kind
from .runtime import load, materialize
from .security import owner
from .storage import BlobStore

SCHEMA = "aiedu.reader.sync.v1"
OWNER_ID = "task_owner"
PAIRING_TTL_SECONDS = 15 * 60
DEVICE_TOKEN_PREFIX = "rdev_"
PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class PairDeviceRequest(BaseModel):
    code: str = Field(min_length=6, max_length=40)
    device_name: str = Field(min_length=1, max_length=120)
    platform: str = Field(default="android", max_length=30)


class RevokeDeviceRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)


router = APIRouter(prefix="/v2/reader", tags=["reader-sync"])
secured = APIRouter(dependencies=[Depends(owner)])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalize_pairing_code(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _new_pairing_code() -> str:
    raw = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(10))
    return f"RDR-{raw[:5]}-{raw[5:]}"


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


def _media_type(name: str, declared: str = "") -> str:
    if declared:
        return declared
    ext = Path(name).suffix.lower()
    return {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif",
        ".svg": "image/svg+xml", ".bmp": "image/bmp",
        ".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8",
        ".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }.get(ext, "application/octet-stream")


def _sniff_image(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.lstrip().lower().startswith((b"<svg", b"<?xml")):
        return "image/svg+xml"
    return "application/octet-stream"


def _device_token(request: Request) -> tuple[ReaderDevice, str]:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise _error("READER_DEVICE_TOKEN_REQUIRED", 401)
    token = header[7:].strip()
    if not token.startswith(DEVICE_TOKEN_PREFIX) or len(token) < 40:
        raise _error("READER_DEVICE_TOKEN_INVALID", 401)
    token_hash = _hash(token)
    with SessionLocal() as db:
        row = db.query(ReaderDevice).filter(ReaderDevice.token_hash == token_hash).first()
        if row is None or row.revoked_at:
            raise _error("READER_DEVICE_UNAUTHORIZED", 401)
        row.last_seen_at = _iso(_now())
        db.commit()
        db.refresh(row)
        return row, token


def _error(code: str, status: int):
    from .contracts import DomainError
    return DomainError(code, status)


def _overlay(db: Session, kind: str, object_id: str | None) -> dict[str, Any]:
    if not object_id:
        return {}
    try:
        value = record(db, "managed:" + canonical_kind(kind) + ":" + object_id, {})
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _is_trashed(db: Session, kind: str, object_id: str | None) -> bool:
    return bool(_overlay(db, kind, object_id).get("trashed"))


def _issue(artifact_id: str, version_id: str, code: str, message: str) -> dict[str, Any]:
    return {"artifact_id": artifact_id, "version_id": version_id, "code": code, "message": message}


def reader_device(request: Request) -> ReaderDevice:
    row, _ = _device_token(request)
    return row


def _material_path(material: GoalMaterial) -> Path:
    root = Path(settings.materials_dir).resolve()
    target = (root / material.goal_id / (material.stored_name or "")).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise _error("MATERIAL_PATH_UNSAFE", 409) from exc
    return target


def _material_row(material: GoalMaterial, goal: LearningGoal | None) -> dict[str, Any]:
    return {
        "id": material.id,
        "goal_id": material.goal_id,
        "task_title": (goal.title if goal else "") or "",
        "kind": material.kind or "reference",
        "filename": material.filename or "",
        "ext": material.ext or "",
        "content_type": _media_type(material.filename or material.stored_name or "", material.content_type or ""),
        "size": int(material.size or 0),
        "status": material.status or "ready",
        "extract_status": material.extract_status or "pending",
        "error_message": material.error_message or "",
        "char_count": int(material.char_count or 0),
        "source_char_count": int(material.source_char_count or 0),
        "sha256": material.raw_hash or "",
        "extracted_sha256": material.extracted_hash or "",
        "note": material.note or "",
        "created_at": material.created_at or "",
        "updated_at": material.updated_at or material.created_at or "",
        "text_path": f"/api/v2/reader/materials/{material.id}/text",
        "content_path": f"/api/v2/reader/materials/{material.id}/content",
        "page_count": None,
    }


def _tutorial_row(db: Session, tutorial: Tutorial, version: TutorialVersion, goal: LearningGoal | None) -> dict[str, Any]:
    content = materialize(version)
    raw_units = content.get("units") if isinstance(content, dict) else None
    if not isinstance(raw_units, list):
        raise ValueError("version units are missing")
    units: list[dict[str, Any]] = []
    assets_by_ref: dict[str, dict[str, Any]] = {}
    for order, unit in enumerate(project_units(raw_units), 1):
        body = str(unit.get("body") or "").replace("\r\n", "\n").replace("\r", "\n")
        unit_assets: list[dict[str, Any]] = []
        for asset in unit.get("assets") or []:
            if not isinstance(asset, dict):
                continue
            original = str(asset.get("original_ref") or "").replace("\\", "/").strip()
            resolved = str(asset.get("resolved_path") or original).replace("\\", "/").strip()
            blob_hash = str(asset.get("blob_hash") or "").strip()
            if not original:
                continue
            record = {
                "original_ref": original,
                "resolved_path": resolved,
                "blob_hash": blob_hash or None,
                "status": str(asset.get("status") or ("present" if blob_hash else "missing")),
                "mime": _media_type(resolved),
            }
            unit_assets.append(record)
            if blob_hash:
                assets_by_ref.setdefault(blob_hash, record)
        units.append({
            "unit_id": str(unit.get("file_id") or unit.get("unit_id") or f"unit-{order}"),
            "source_unit_id": str(unit.get("unit_id") or ""),
            "title": str(unit.get("title") or f"单元 {order}"),
            "artifact_role": str(unit.get("artifact_role") or "tutorial"),
            "artifact_roles": list(unit.get("artifact_roles") or [unit.get("artifact_role") or "tutorial"]),
            "order": order,
            "body": body,
            "content_hash": str(unit.get("content_hash") or ""),
            "assets": unit_assets,
        })
    if not units:
        raise ValueError("version has no readable units")
    quality = load(version.quality_report)
    title = (goal.title if goal and goal.title else tutorial.title) or "Reader 教程"
    return {
        "task_id": tutorial.goal_id,
        "artifact_id": tutorial.id,
        "version_id": version.id,
        "version": int(version.version or 1),
        "title": title,
        "content_hash": version.content_hash,
        "quality_hash": version.quality_hash,
        "quality_scope": _quality_scope(quality),
        "quality_status": str(quality.get("quality_status") or ""),
        "calibration_status": str(quality.get("calibration_status") or "not_calibrated"),
        "professional_certification": bool(quality.get("professional_certification", False)),
        "delivery_status": tutorial.delivery_status or "draft",
        "history": False,
        "updated_at": tutorial.updated_at or version.created_at or "",
        "units": units,
        "assets": list(assets_by_ref.values()),
    }


def build_snapshot() -> dict[str, Any]:
    with SessionLocal() as db:
        # Keep damaged tutorials visible as explicit issues instead of dropping
        # them during an inner join. Archived/trashed resources remain omitted.
        rows = (
            db.query(Tutorial, TutorialVersion, LearningGoal)
            .outerjoin(TutorialVersion, TutorialVersion.id == Tutorial.current_version_id)
            .outerjoin(LearningGoal, LearningGoal.id == Tutorial.goal_id)
            .order_by(Tutorial.updated_at.desc(), Tutorial.id)
            .all()
        )
        tutorials: list[dict[str, Any]] = []
        issues: list[dict[str, Any]] = []
        for tutorial, version, goal in rows:
            if _is_trashed(db, "results", tutorial.id):
                continue
            if goal is None:
                issues.append(_issue(
                    tutorial.id, tutorial.current_version_id or "",
                    "TUTORIAL_GOAL_MISSING", "current tutorial goal is missing",
                ))
                continue
            if bool(goal.archived) or _is_trashed(db, "tasks", goal.id):
                continue
            if version is None:
                issues.append(_issue(
                    tutorial.id, tutorial.current_version_id or "",
                    "TUTORIAL_CURRENT_VERSION_MISSING", "current tutorial version is missing",
                ))
                continue
            if str(version.tutorial_id or "") != str(tutorial.id):
                issues.append(_issue(
                    tutorial.id, version.id,
                    "TUTORIAL_CURRENT_VERSION_BINDING_MISMATCH", "current version belongs to another tutorial",
                ))
                continue
            if _is_trashed(db, "versions", version.id):
                issues.append(_issue(
                    tutorial.id, version.id,
                    "TUTORIAL_CURRENT_VERSION_TRASHED", "current tutorial version is in the management trash",
                ))
                continue
            try:
                tutorials.append(_tutorial_row(db, tutorial, version, goal))
            except Exception as exc:  # one corrupt version must not hide the rest
                issues.append(_issue(
                    tutorial.id, version.id,
                    getattr(exc, "code", "TUTORIAL_MATERIALIZE_FAILED"), str(exc),
                ))
        material_rows = (
            db.query(GoalMaterial, LearningGoal)
            .outerjoin(LearningGoal, LearningGoal.id == GoalMaterial.goal_id)
            .order_by(GoalMaterial.updated_at.desc(), GoalMaterial.id)
            .all()
        )
        materials: list[dict[str, Any]] = []
        for material, goal in material_rows:
            if _is_trashed(db, "materials", material.id):
                continue
            if goal is None:
                issues.append(_issue(
                    material.id, "", "MATERIAL_GOAL_MISSING", "current material goal is missing",
                ))
                continue
            if bool(goal.archived) or _is_trashed(db, "tasks", goal.id):
                continue
            try:
                materials.append(_material_row(material, goal))
            except Exception as exc:  # one damaged material row must not fail the snapshot
                issues.append(_issue(
                    material.id, "", "MATERIAL_MATERIALIZE_FAILED", str(exc),
                ))
    current = _now()
    stable = {
        "tutorials": tutorials,
        "materials": materials,
        "issues": issues,
        "counts": {"tutorials": len(tutorials), "materials": len(materials), "issues": len(issues)},
    }
    return {
        "schema": SCHEMA,
        "owner": {"id": OWNER_ID, "display_name": "当前用户"},
        "generated_at": _iso(current),
        "snapshot_id": digest(stable),
        **stable,
    }


@secured.post("/pairing-codes", status_code=201)
def create_pairing_code():
    code = _new_pairing_code()
    expires = _now() + timedelta(seconds=PAIRING_TTL_SECONDS)
    with SessionLocal() as db:
        db.query(ReaderPairingCode).filter(ReaderPairingCode.expires_at < _iso(_now())).delete(synchronize_session=False)
        db.add(ReaderPairingCode(owner_id=OWNER_ID, code_hash=_hash(_normalize_pairing_code(code)), expires_at=_iso(expires)))
        db.commit()
    return {
        "code": code,
        "expires_at": _iso(expires),
        "pair_path": "/api/v2/reader/devices/pair",
        "owner": {"id": OWNER_ID, "display_name": "当前用户"},
        "instructions": "在 Reader 中打开同步，输入服务器地址与此配对码。",
    }


@router.post("/devices/pair")
def pair_device(payload: PairDeviceRequest):
    normalized = _normalize_pairing_code(payload.code)
    code_hash = _hash(normalized)
    now = _now()
    now_iso = _iso(now)
    with SessionLocal() as db:
        # Claim the code with one conditional UPDATE. The device insert is in
        # the same transaction, so a concurrent loser cannot mint a second token.
        claimed = db.execute(
            update(ReaderPairingCode)
            .where(
                ReaderPairingCode.code_hash == code_hash,
                or_(ReaderPairingCode.used_at == "", ReaderPairingCode.used_at.is_(None)),
                ReaderPairingCode.expires_at >= now_iso,
            )
            .values(used_at=now_iso)
        )
        if claimed.rowcount != 1:
            row = db.query(ReaderPairingCode).filter(ReaderPairingCode.code_hash == code_hash).first()
            if row is not None and not (row.used_at or "") and (row.expires_at or "") < now_iso:
                raise _error("READER_PAIRING_CODE_EXPIRED", 410)
            raise _error("READER_PAIRING_CODE_INVALID", 401)
        row = db.query(ReaderPairingCode).filter(ReaderPairingCode.code_hash == code_hash).first()
        if row is None:
            raise _error("READER_PAIRING_CODE_INVALID", 401)
        token = DEVICE_TOKEN_PREFIX + secrets.token_urlsafe(36)
        device = ReaderDevice(
            owner_id=row.owner_id,
            name=payload.device_name.strip() or "Reader",
            platform=payload.platform.strip() or "android",
            token_hash=_hash(token),
            scopes='["reader:sync"]',
            paired_at=now_iso,
            last_seen_at=now_iso,
        )
        db.add(device)
        db.commit()
        db.refresh(device)
        return {
            "schema": "aiedu.reader.device.v1",
            "token": token,
            "device_id": device.id,
            "device_name": device.name,
            "owner": {"id": device.owner_id, "display_name": "当前用户"},
            "scopes": ["reader:sync"],
            "paired_at": device.paired_at,
        }


def _etag_candidates(value: str) -> set[str]:
    candidates: set[str] = set()
    for raw in value.split(","):
        item = raw.strip()
        if not item:
            continue
        if item == "*":
            candidates.add("*")
            continue
        weak = item[:2].lower() == "w/"
        token = item[2:].strip() if weak else item
        candidates.add(token)
        if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
            candidates.add(token[1:-1])
    return candidates


@router.get("/sync")
def sync_snapshot(request: Request, _: ReaderDevice = Depends(reader_device)):
    payload = build_snapshot()
    etag = '"' + payload["snapshot_id"] + '"'
    candidates = _etag_candidates(request.headers.get("if-none-match", ""))
    if "*" in candidates or etag in candidates or payload["snapshot_id"] in candidates:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private,no-cache"})
    return JSONResponse(payload, headers={"ETag": etag, "Cache-Control": "private,no-cache"})


@router.get("/assets/{blob_hash}")
def sync_asset(blob_hash: str, _: ReaderDevice = Depends(reader_device)):
    if not re.fullmatch(r"[0-9a-f]{64}", blob_hash):
        raise _error("INVALID_BLOB_HASH", 422)
    data = BlobStore().get(blob_hash)
    media_type = _sniff_image(data)
    if media_type == "application/octet-stream":
        raise _error("ASSET_NOT_IMAGE", 422)
    return Response(content=data, media_type=media_type,
                    headers={"ETag": '"' + hashlib.sha256(data).hexdigest() + '"', "Cache-Control": "private, immutable"})


def _material_or_404(db: Session, material_id: str) -> GoalMaterial:
    material = db.get(GoalMaterial, material_id)
    if material is None:
        raise _error("MATERIAL_NOT_FOUND", 404)
    goal = db.get(LearningGoal, material.goal_id)
    if (goal is None or goal.archived or _is_trashed(db, "tasks", goal.id)
            or _is_trashed(db, "materials", material.id)):
        raise _error("MATERIAL_NOT_FOUND", 404)
    return material


def _read_material_blob(blob_hash: str) -> bytes:
    if not re.fullmatch(r"[0-9a-f]{64}", blob_hash or ""):
        raise _error("MATERIAL_BLOB_HASH_INVALID", 409)
    try:
        return BlobStore().get(blob_hash)
    except Exception as exc:
        code = getattr(exc, "code", "") or "MATERIAL_BLOB_MISSING"
        raise _error(code, 404 if "MISSING" in code else 409) from exc


def _material_bytes(material: GoalMaterial) -> tuple[bytes, str]:
    if material.raw_hash:
        return _read_material_blob(material.raw_hash), "verified"
    if material.stored_name:
        path = _material_path(material)
        if path.is_file():
            return path.read_bytes(), "unverified"
    raise _error("MATERIAL_CONTENT_NOT_FOUND", 404)


@router.get("/materials/{material_id}/text")
def material_text(material_id: str, _: ReaderDevice = Depends(reader_device)):
    with SessionLocal() as db:
        material = _material_or_404(db, material_id)
        if material.extracted_hash:
            data = _read_material_blob(material.extracted_hash)
            integrity = "verified"
        elif material.stored_name:
            path = _material_path(material)
            if not path.is_file():
                raise _error("MATERIAL_TEXT_NOT_FOUND", 404)
            data = path.read_bytes()
            integrity = "unverified"
        else:
            raise _error("MATERIAL_TEXT_NOT_FOUND", 404)
        try:
            text = data.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise _error("MATERIAL_TEXT_ENCODING_INVALID", 409) from exc
        computed = hashlib.sha256(data).hexdigest()
        return {
            "material_id": material.id,
            "text": text,
            "char_count": len(text),
            "source_char_count": max(len(text), int(material.source_char_count or 0)),
            "truncated": bool(material.source_char_count and material.source_char_count > len(text)),
            "extract_status": material.extract_status or "pending",
            "sha256": material.extracted_hash or None,
            "computed_sha256": computed,
            "integrity": integrity,
        }


@router.get("/materials/{material_id}/content")
def material_content(material_id: str, _: ReaderDevice = Depends(reader_device)):
    with SessionLocal() as db:
        material = _material_or_404(db, material_id)
        data, integrity = _material_bytes(material)
        filename = material.filename or material.stored_name or f"{material.id}.bin"
        digest = hashlib.sha256(data).hexdigest()
        if material.raw_hash and not hmac.compare_digest(digest, material.raw_hash):
            raise _error("MATERIAL_CONTENT_HASH_MISMATCH", 409)
        return Response(content=data, media_type=_media_type(filename, material.content_type or ""),
                        headers={
                            "ETag": '"' + digest + '"',
                            "X-AI-Edu-Integrity": integrity,
                            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
                            "Cache-Control": "private, immutable",
                        })


@router.post("/devices/self/revoke")
def revoke_self(device: ReaderDevice = Depends(reader_device)):
    with SessionLocal() as db:
        row = db.get(ReaderDevice, device.id)
        if row is None:
            raise _error("READER_DEVICE_NOT_FOUND", 404)
        row.revoked_at = row.revoked_at or _iso(_now())
        db.commit()
        return {"id": row.id, "revoked": True, "revoked_at": row.revoked_at}


@secured.get("/devices")
def list_devices():
    with SessionLocal() as db:
        rows = db.query(ReaderDevice).filter(ReaderDevice.owner_id == OWNER_ID).order_by(ReaderDevice.paired_at.desc()).all()
        return {"items": [{
            "id": row.id, "name": row.name, "platform": row.platform,
            "paired_at": row.paired_at, "last_seen_at": row.last_seen_at,
            "revoked_at": row.revoked_at, "active": not bool(row.revoked_at),
        } for row in rows]}


@secured.post("/devices/{device_id}/revoke")
def revoke_device(device_id: str):
    with SessionLocal() as db:
        row = db.get(ReaderDevice, device_id)
        if row is None or row.owner_id != OWNER_ID:
            raise _error("READER_DEVICE_NOT_FOUND", 404)
        if not row.revoked_at:
            row.revoked_at = _iso(_now())
            db.commit()
        return {"id": row.id, "revoked": True, "revoked_at": row.revoked_at}


router.include_router(secured)
