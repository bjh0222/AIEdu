"""Durable consumer rejections, independent of provider settlement and publication."""
from __future__ import annotations

from pydantic import ValidationError

from .contracts import DomainError, digest
from .runtime import dump, fence, job, load, write
from .storage import CallDispatch


def schema_error_details(error: ValidationError, schema: dict) -> dict:
    """Keep only paths through schema-owned fields and built-in error codes."""
    def fields(node):
        if isinstance(node, dict):
            yield from node.get("properties", {})
            for child in node.values():
                yield from fields(child)
        elif isinstance(node, list):
            for child in node:
                yield from fields(child)

    names = set(fields(schema))
    known_types = {
        "missing", "extra_forbidden", "literal_error", "string_type",
        "list_type", "dict_type", "model_type", "int_type", "int_parsing",
        "bool_type", "bool_parsing", "too_short", "too_long", "string_too_short",
        "string_too_long", "greater_than_equal", "less_than_equal", "value_error",
    }
    rows = []
    for detail in error.errors(include_url=False, include_context=False, include_input=False)[:16]:
        kind = detail["type"]
        path = [part if type(part) is int or part in names else "<redacted>"
                for part in detail["loc"][:12]]
        rows.append({"type": kind if kind in known_types else "validation_error", "path": path})
    return {"issues": rows, "issue_count": error.error_count()}


def record_rejection(run_id, worker, epoch, audit, *, consumer, error, initial_audit=None):
    call_id = audit.get("call_id")
    if not call_id or not audit.get("request_hash"):
        return
    with write() as db:
        call = db.get(CallDispatch, call_id)
        if call is None:  # In-memory consumers or injected providers with no durable call.
            return
        obj = job(db, run_id)
        fence(obj, worker, epoch)
        local_parse_recovery = (
            call.outcome == "failed" and audit.get("cache") == "explicit_resume_local_parse_recovery"
            and audit.get("raw_result_blob_hash") == call.result_blob_hash
        )
        if (call.status != "settled" or not call.result_blob_hash
                or (call.outcome != "success" and not local_parse_recovery)
                or call.request_hash != audit.get("request_hash")):
            raise DomainError("CANDIDATE_RECEIPT_MISMATCH")
        current = load(obj.state_json)
        records = current.setdefault("business_rejections", {})
        if call_id in records:
            return
        manifest = load(call.manifest_json)
        records[call_id] = {
            "method_version": "aiedu.business-rejection.v1",
            "state": "rejected",
            "consumer": consumer,
            "run_id": run_id,
            "source_run_id": call.run_id,
            "parent_job_id": obj.parent_job_id,
            "epoch": epoch,
            "attempt": call.attempt,
            "unit_id": call.unit_id,
            "stage": manifest.get("stage"),
            "request_hash": call.request_hash,
            "response_hash": call.result_blob_hash,
            "response_processing": audit.get("processing_method") if local_parse_recovery else None,
            "context_hash": call.input_hash,
            "plan_hash": manifest.get("plan_hash"),
            "contract": manifest.get("contract_identity"),
            "schema_hash": digest(load(call.request_json).get("output_schema", {})),
            "base_version_id": current.get("version_id"),
            "initial_call_id": (initial_audit or {}).get("call_id"),
            "error": error,
        }
        obj.state_json, obj.state_revision = dump(current), obj.state_revision + 1


def require_not_rejected(state, call_id):
    rejection = (state.get("business_rejections") or {}).get(call_id)
    if rejection:
        raise DomainError(
            "CANDIDATE_PREVIOUSLY_REJECTED", 409, call_id=call_id,
            stage=rejection["stage"], failure_code=rejection["error"]["code"],
        )
