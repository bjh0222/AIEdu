"""Read-only v2 knowledge API.

All endpoints are owner-scoped GETs. They never invoke a model, fetch a URL, or
mutate the knowledge base.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..db import SessionLocal
from ..v2.knowledge_base import (
    get_asset_detail,
    get_research_report,
    knowledge_summary,
    list_knowledge_assets,
    search_knowledge,
)
from ..v2.security import action_key, owner


router = APIRouter(
    prefix="/v2/knowledge",
    tags=["knowledge.v2"],
    dependencies=[Depends(owner)],
)


@router.post("/report-imports", status_code=201)
def report_imports(request: Request, payload: dict, key: str = Depends(action_key)):
    """Controlled service-layer import of one or more vetted Research Reports.

    The request body is the strict ``kb-bridge-batch.v1`` contract. Writes stay
    inside the AI Edu ORM transaction and never accept direct DB paths.
    """
    from ..v2.knowledge_bridge import BridgeBatch, import_report_batch

    batch = BridgeBatch.model_validate(payload)
    with SessionLocal() as db:
        return import_report_batch(db, batch, idempotency_key=key, operator="owner_session")


@router.get("/report-imports/{receipt_id}")
def report_import_receipt(receipt_id: str):
    from ..v2.knowledge_bridge import get_import_receipt

    with SessionLocal() as db:
        return get_import_receipt(db, receipt_id)


def _csv(value: str) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _filters(domain_keys: str, scenes: str, asset_types: str, statuses: str,
             field_paths: str) -> dict:
    return {
        "domain_keys": _csv(domain_keys),
        "scenes": _csv(scenes),
        "asset_types": _csv(asset_types),
        "statuses": _csv(statuses),
        "field_paths": _csv(field_paths),
    }


@router.get("/summary")
def summary(include_legacy: bool = True):
    with SessionLocal() as db:
        return knowledge_summary(db, include_legacy=include_legacy)


@router.get("/search")
def search(
    q: str = Query(default="", max_length=1000),
    domain_keys: str = "",
    scenes: str = "",
    asset_types: str = "",
    statuses: str = "",
    field_paths: str = "",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    include_legacy: bool = True,
):
    with SessionLocal() as db:
        return search_knowledge(
            db, q, limit=limit, offset=offset, include_legacy=include_legacy,
            **_filters(domain_keys, scenes, asset_types, statuses, field_paths),
        )


@router.get("/assets")
def assets(
    domain_keys: str = "",
    scenes: str = "",
    asset_types: str = "",
    statuses: str = "",
    field_paths: str = "",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    include_legacy: bool = True,
):
    with SessionLocal() as db:
        return list_knowledge_assets(
            db, limit=limit, offset=offset, include_legacy=include_legacy,
            **_filters(domain_keys, scenes, asset_types, statuses, field_paths),
        )


@router.get("/assets/detail/{asset_id}")
def asset_detail(asset_id: str, include_legacy: bool = True):
    with SessionLocal() as db:
        return get_asset_detail(db, asset_id, include_legacy=include_legacy)


@router.get("/reports/{report_id}")
def report_detail(report_id: str):
    with SessionLocal() as db:
        return get_research_report(db, report_id)
