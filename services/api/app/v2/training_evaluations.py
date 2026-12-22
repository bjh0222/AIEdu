"""Short-lived local evaluation receipts. No submitted code is persisted."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic
from uuid import uuid4

from .contracts import DomainError
from .training import access, ready_package

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="training-judge")
_lock = Lock()
_jobs = {}


def start(task_id, run_id, body):
    ready_package(task_id, run_id)
    code = body.get("code")
    if not isinstance(code, str) or not 1 <= len(code.encode()) <= 32768:
        raise DomainError("TRAINING_SYNTAX", 422)
    if body.get("action") not in ("run", "submit"):
        raise DomainError("TRAINING_PACKAGE_INVALID", 422)
    custom = body.get("custom", "")
    if not isinstance(custom, str) or len(custom) > 8192:
        raise DomainError("TRAINING_INVALID_INPUT", 422)
    body = {"code": code, "action": body["action"], "index": body.get("index", 0), "custom": custom}
    with _lock:
        now = monotonic()
        for key, (_, expiry, future) in list(_jobs.items()):
            if future.done() and (expiry <= now or len(_jobs) >= 64):
                del _jobs[key]
        if sum(not future.done() for _, _, future in _jobs.values()) >= 8:
            raise DomainError("TRAINING_EVALUATION_BUSY", 429)
        evaluation = uuid4().hex
        _jobs[evaluation] = ((task_id, run_id), now + 900,
                             _executor.submit(access, task_id, run_id, body))
    return {"evaluation_id": evaluation, "status": "running"}


def result(task_id, run_id, evaluation):
    from ..db import SessionLocal
    from .tasks import require_live_task

    with _lock:
        entry = _jobs.get(evaluation)
        if entry is None or entry[0] != (task_id, run_id):
            raise DomainError("TRAINING_EVALUATION_NOT_FOUND", 404)
        future = entry[2]
    with SessionLocal() as db:
        require_live_task(db, task_id)
    if future.done():
        return {"status": "completed", "rows": future.result()}
    return {"status": "running"}
