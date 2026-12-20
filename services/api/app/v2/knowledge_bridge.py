"""Controlled service-layer bridge for importing isolated ResearchReports into the KB.

This module is additive and performs no direct database access outside the caller's
ORM session. Imported reports are re-validated and re-scored by the server; client
quality claims are advisory only. All rows and the receipt share one transaction.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field

from ..models import KBImportReceipt
from .contracts import DomainError, digest
from .knowledge_base import (
    _registration_receipt,
    _report_identity,
    knowledge_summary,
    register_research_report,
)
from .knowledge_quality import assess_claim_quality
from .research_contracts import ResearchReport


CONTRACT_VERSION = "kb-bridge-report.v1"
BATCH_SCHEMA = "kb-bridge-batch.v1"
MAX_REPORTS = 100
MAX_REPORT_BYTES = 1024 * 1024
MAX_BATCH_BYTES = 20 * 1024 * 1024


class BridgeOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lab_instance_id: str = Field(min_length=1, max_length=128)
    isolated_db_sha256: str = Field(min_length=64, max_length=64)
    run_root: str = ""
    source_run_id: str = ""
    source_task_id: str = ""
    artifact_sha256: str = ""
    artifact_version_id: str = ""
    candidate_id: str = ""
    task_type: Literal["ordinary", "comparison", "interference", "unknown"] = "unknown"
    publication_policy: str = "forbidden"


class BridgeGate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evaluation_status: Literal["pass", "fail", "needs_review", "unknown", "not_evaluated"] = "unknown"
    policy_allows_publication: bool = False
    selection_receipt_sha256: str = ""
    quality_snapshot_sha256: str = ""


class BridgeEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["kb-bridge-report.v1"] = CONTRACT_VERSION
    bridge_batch_id: str = Field(min_length=1, max_length=128)
    exported_at: str = ""
    origin: BridgeOrigin
    domain_keys: list[str] = Field(default_factory=list)
    scenes: list[str] = Field(default_factory=list)
    report: dict[str, Any]
    report_hash: str = Field(min_length=64, max_length=64)
    source_hashes: list[str] = Field(default_factory=list)
    evidence_hashes: list[str] = Field(default_factory=list)
    quality_decision: dict[str, Any] = Field(default_factory=dict)
    gate: BridgeGate = Field(default_factory=BridgeGate)


class BridgeBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["kb-bridge-batch.v1"] = BATCH_SCHEMA
    batch_id: str = Field(min_length=1, max_length=128)
    generated_at: str = ""
    reports: list[BridgeEnvelope] = Field(min_length=1, max_length=MAX_REPORTS)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _request_identity(payload: Mapping[str, Any]) -> str:
    return digest({"contract": CONTRACT_VERSION, "payload": payload})


def _reported_claim_ids(report: Mapping[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    accepted, rejected = [], []
    for claim in report.get("claims") or []:
        if not isinstance(claim, Mapping):
            rejected.append({"claim_id": "", "reasons": ["CLAIM_INVALID"]})
            continue
        decision = assess_claim_quality(claim, report=report)
        if decision["accepted"]:
            accepted.append(decision["claim_id"])
        else:
            rejected.append({"claim_id": decision["claim_id"], "reasons": decision["reasons"]})
    return accepted, rejected


def _require_sha256(value: str, field: str) -> None:
    if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value.lower()):
        raise DomainError("KB_BRIDGE_SCHEMA_INVALID", 422, field=field)


def _policy_gate(envelope: BridgeEnvelope) -> None:
    origin = envelope.origin
    gate = envelope.gate
    if origin.task_type == "interference" or origin.publication_policy in {
        "never_publish", "forbidden", "forbidden_by_task_type",
    }:
        raise DomainError("KB_BRIDGE_POLICY_BLOCKED", 422, task_type=origin.task_type,
                          publication_policy=origin.publication_policy)
    if origin.task_type == "unknown":
        raise DomainError("KB_BRIDGE_POLICY_BLOCKED", 422, reason="TASK_TYPE_UNKNOWN")
    if gate.evaluation_status != "pass":
        raise DomainError("KB_BRIDGE_QUALITY_REJECTED", 422,
                          evaluation_status=gate.evaluation_status)
    if not gate.policy_allows_publication:
        raise DomainError("KB_BRIDGE_POLICY_BLOCKED", 422, reason="POLICY_DOES_NOT_ALLOW_BRIDGE")
    if origin.task_type == "comparison" and len(gate.selection_receipt_sha256) != 64:
        raise DomainError("KB_BRIDGE_POLICY_BLOCKED", 422, reason="SELECTION_RECEIPT_REQUIRED")


def _validate_hash_presence(envelope: BridgeEnvelope, report: ResearchReport) -> str:
    payload = report.model_dump()
    expected_hash = _report_identity(report)
    if payload.get("report_hash") and payload.get("report_hash") != expected_hash:
        raise DomainError("KB_BRIDGE_HASH_MISMATCH", 422, field="report.report_hash",
                          expected=expected_hash, received=payload.get("report_hash"))
    if envelope.report_hash != expected_hash:
        raise DomainError("KB_BRIDGE_HASH_MISMATCH", 422, field="report_hash",
                          expected=expected_hash, received=envelope.report_hash)
    from .contracts import sha
    for claim in report.claims:
        for ref in claim.evidence_refs:
            if ref.quote and ref.quote_hash != sha(ref.quote):
                raise DomainError("KB_BRIDGE_HASH_MISMATCH", 422, field="evidence.quote_hash",
                                  evidence_id=ref.evidence_id)
    return expected_hash


def import_report_batch(db, payload: BridgeBatch | Mapping[str, Any], *, idempotency_key: str,
                        operator: str = "") -> dict[str, Any]:
    """Validate and transactionally import one battle of ResearchReports.

    The caller owns the transaction. ``commit=False`` is passed to the lower-level
    registration helper; this function commits only after all rows and receipts
    have been staged. Supplying ``idempotency_key`` is mandatory and replay with
    the same key and exact payload is idempotent.
    """
    if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 128:
        raise DomainError("IDEMPOTENCY_KEY_REQUIRED", 422)
    batch = payload if isinstance(payload, BridgeBatch) else BridgeBatch.model_validate(payload)
    request_hash = _request_identity(batch.model_dump())
    existing = db.query(KBImportReceipt).filter(
        KBImportReceipt.idempotency_key == idempotency_key
    ).one_or_none()
    if existing is not None:
        if existing.request_hash != request_hash:
            raise DomainError("IDEMPOTENCY_CONFLICT", 409, idempotency_key=idempotency_key)
        return {**{
            "receipt_id": existing.id, "idempotency_key": existing.idempotency_key,
            "request_hash": existing.request_hash, "replayed": True,
            "report_count": 1, "results": [],
            "summary_after": _load(existing.after_summary_json),
        }}
    before = knowledge_summary(db, include_legacy=False)
    staged: list[dict[str, Any]] = []
    receipt_token = "batch:" + request_hash
    receipt_payloads: list[dict[str, Any]] = []
    try:
        for envelope in batch.reports:
            if envelope.origin.lab_instance_id in {"production", "aiedu-production"}:
                raise DomainError("KB_BRIDGE_POLICY_BLOCKED", 422, reason="ORIGIN_IS_PRODUCTION")
            _policy_gate(envelope)
            try:
                report = ResearchReport.model_validate(envelope.report)
            except Exception as exc:
                raise DomainError("KB_BRIDGE_SCHEMA_INVALID", 422, errors=[str(exc)]) from exc
            report_hash = _validate_hash_presence(envelope, report)
            accepted, rejected = _reported_claim_ids(envelope.report)
            if not accepted:
                raise DomainError("KB_REPORT_NO_ACCEPTED_CLAIMS", 422,
                                  report_id=report.report_id)
            # advisory client declaration must agree with deterministic server audit
            registration = register_research_report(
                db, report, domain_keys=envelope.domain_keys, scenes=envelope.scenes,
                commit=False,
            )
            result = {
                "report_id": report.report_id, "report_hash": report_hash,
                "registration": registration,
                "accepted_claim_ids": accepted,
                "rejected_claims": rejected,
                "reused": bool(registration.get("reused")),
            }
            staged.append(result)
            receipt_payloads.append({
                "report_id": report.report_id, "report_hash": report_hash,
                "payload_sha256": digest(envelope.model_dump()),
                "staged": result,
            })
        db.flush()
        after = knowledge_summary(db, include_legacy=False)
        receipt = KBImportReceipt(
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            payload_sha256=receipt_token,
            report_id=batch.reports[0].report.report_id,
            report_hash=batch.reports[0].report_hash,
            origin_task_id=batch.reports[0].origin.source_task_id,
            origin_run_id=batch.reports[0].origin.source_run_id,
            origin_artifact_sha256=batch.reports[0].origin.artifact_sha256,
            origin_version_id=batch.reports[0].origin.artifact_version_id,
            operator=operator,
            receipt_json=_dumps({"reports": receipt_payloads}),
            before_summary_json=_dumps(before),
            after_summary_json=_dumps(after),
        )
        db.add(receipt)
        db.commit()
        return {
            "receipt_ids": [receipt.id], "request_hash": request_hash,
            "replayed": False, "report_count": len(staged), "results": staged,
            "summary_before": before, "summary_after": after,
            "readback": {"summary_endpoint": "/api/v2/knowledge/summary?include_legacy=false"},
            "calibration_status": "not_calibrated", "professional_certification": False,
        }
    except BaseException:
        db.rollback()
        raise


def get_import_receipt(db, receipt_id: str) -> dict[str, Any]:
    row = db.get(KBImportReceipt, receipt_id)
    if row is None:
        raise DomainError("KB_IMPORT_RECEIPT_NOT_FOUND", 404, receipt_id=receipt_id)
    return {
        "receipt_id": row.id, "idempotency_key": row.idempotency_key,
        "request_hash": row.request_hash, "payload_sha256": row.payload_sha256,
        "report_id": row.report_id, "report_hash": row.report_hash,
        "origin_task_id": row.origin_task_id, "origin_run_id": row.origin_run_id,
        "origin_artifact_sha256": row.origin_artifact_sha256,
        "origin_version_id": row.origin_version_id, "operator": row.operator,
        "receipt": _load(row.receipt_json), "before_summary": _load(row.before_summary_json),
        "after_summary": _load(row.after_summary_json), "created_at": row.created_at,
    }


def _load(value: str | None) -> dict[str, Any]:
    import json
    try:
        loaded = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _dumps(value: Any) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
