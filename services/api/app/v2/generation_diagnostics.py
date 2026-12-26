"""Minimal read-only projection for isolated, authorized MCP instances."""
from datetime import datetime, timezone
import re

from ..models import GenerationJob, TutorialVersion
from .runtime import SessionLocal, load, CallDispatch, DomainError


def _key(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value) else None


def diagnostic(instance_id, task_id, run_id):
    with SessionLocal() as db:
        obj = db.query(GenerationJob).filter_by(goal_id=task_id, job_type="task_v2", run_id=run_id).first()
        if not obj:
            raise DomainError("RUN_NOT_FOUND", 404)
        parent = db.get(GenerationJob, obj.parent_job_id) if obj.parent_job_id else None
        state = load(obj.state_json)
        records = state.get("business_rejections", {})
        rows = [(k, v) for k, v in records.items() if v.get("run_id") == run_id]
        # JSON dictionaries are serialized in canonical key order, not time order.
        calls = db.query(CallDispatch).filter_by(run_id=run_id).order_by(
            CallDispatch.started_at.desc(), CallDispatch.call_id.desc()).all()
        active = next((c for c in calls if c.status in ("sent", "unknown")), None)
        call = active or (calls[0] if calls else None)
        status = call.status if call and call.status in {"authorized","sent","settled"} else "unknown"
        rejected = {k: v for k,v in rows}
        last = next((rejected[c.call_id] for c in calls if c.call_id in rejected), {})
        initial = rejected.get(last.get("initial_call_id"), {})
        def code(row):
            return _key((row.get("error") or {}).get("code"))
        primary = code(initial or last) or ("REJECTED" if last else None)
        version = db.get(TutorialVersion, state["version_id"]) if state.get("version_id") else None
        committed = version is not None and version.run_id == run_id
        timestamp = datetime.fromisoformat(obj.updated_at)
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        return dict(schema="generation_diagnostics.v1", instance_id=instance_id,
                    task_id=task_id, run_id=run_id,
                    parent_run_id=parent.run_id if parent and parent.goal_id == task_id else None,
                    state_revision=obj.state_revision, stage=_key(last.get("stage") or obj.stage),
                    unit_ref=_key(last.get("unit_id") or (call.unit_id if call else None)),
                    call_state=status, validation_state="rejected" if last else "unknown",
                    commit_state="committed" if committed else "unknown",
                    primary_error=primary, correction_error=code(last) if initial else None,
                    recovery_action="reconcile" if status in {"sent","unknown"} else
                                    "inspect_rejection" if last else "wait",
                    version_ref=version.id if committed else None,
                    observed_at=timestamp.astimezone(timezone.utc).isoformat().replace("+00:00","Z"))
