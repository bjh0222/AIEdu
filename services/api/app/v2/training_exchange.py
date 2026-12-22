"""Owner import/export for replayable training packages."""
import json
from pathlib import PurePath
from uuid import uuid4

from sqlalchemy import func

from ..models import GenerationJob, GoalMaterial
from .contracts import DomainError, TaskInput, digest
from .runtime import dump, load, write
from .storage import BlobStore
from .training import SUPPORTED_PACKAGES, VERSION as INTEGER_VERSION, ready_package
from .training_runner import LANGUAGES

FORMAT = "aiedu-training.v1"
EXTENSION = ".aiedu-training"


def export_package(task_id, run_id):
    from ..db import SessionLocal
    from .tasks import goal, _visible_task_title

    package = ready_package(task_id, run_id)
    with SessionLocal() as db:
        title = _visible_task_title(db, task_id, goal(db, task_id).title)
    return title, dump(dict(format=FORMAT, title=title, package_hash=digest(package), package=package))


def unpack(raw):
    try:
        record = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        package = record["package"]
        if (not isinstance(record["title"], str) or not record["title"].strip()
                or record["format"] != FORMAT or package["version"] not in SUPPORTED_PACKAGES
                or not isinstance(package["problem"], dict) or digest(package) != record["package_hash"]):
            raise ValueError
        if package["version"] != INTEGER_VERSION:
            if (package["language"] not in LANGUAGES or package["problem"].get("language") != package["language"]
                    or package["version"] == "cpp17.v1" and package["language"] != "C++17"
                    or not isinstance(package.get("problems"), list) or not 1 <= len(package["problems"]) <= 15):
                raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError):
        raise DomainError("TRAINING_IMPORT_INVALID", 422) from None
    return record


def import_package(filename, raw, key):
    from . import tasks

    record = unpack(raw)
    title = record["title"].strip()[:200]
    package = record["package"]
    package_hash = record["package_hash"]
    language = package.get("language")
    specification = "，使用 " + language if language else ""
    blob = BlobStore().put(raw)
    body_hash = digest({"filename": filename, "blob": blob})
    created = tasks.create_task(TaskInput(
        title=title, raw_input="编程仿真训练" + specification,
        execution_policy={"training": True, "training_import": FORMAT, "kb_promotion": False}),
        "training-import:" + digest(key))
    with write() as db:
        task_id = created["task_id"]
        tasks.require_live_task(db, task_id)
        owner = tasks.goal(db, task_id)
        state = load(owner.task_state_json)
        prior = tasks.receipt(state, key, body_hash)
        if prior:
            return prior
        source_id = str(uuid4())
        context = {**state["context"], "material_ids": [source_id]}
        del context["context_hash"]
        state["context"] = tasks.context_of(context, owner.input_revision)
        state.update(task_state="confirmed", confirmed_context_hash=state["context"]["context_hash"])
        db.add(GoalMaterial(id=source_id, goal_id=task_id, filename=filename,
                            ext=PurePath(filename).suffix, content_type="application/json",
                            size=len(raw), status="ready", extract_status="ok",
                            raw_hash=blob, extracted_hash=blob, extractor_version=FORMAT))

        # Only a previously verified local run can attest to C's verdict.
        # Files can carry reference programs and checks, but cannot attest to model calls.
        original = db.query(GenerationJob).filter_by(job_type="task_v2", status="completed").filter(
            func.json_extract(GenerationJob.state_json, "$.training_hash") == package_hash,
            func.json_extract(GenerationJob.state_json, "$.training_quality.verdict") == "pass",
            func.json_extract(GenerationJob.state_json, "$.stop_reason") == "training_ready",
        ).first()
        run_id = None
        if original:
            evidence = load(original.state_json)
            if digest(evidence.get("training_package")) == package_hash:
                run_id, job_id = str(uuid4()), str(uuid4())
                plan = {"units": []}
                plan["plan_hash"] = digest(plan)
                run = dict(context=state["context"], training=True, mode="configured", artifact_id=str(uuid4()),
                           version_id=None, plan=plan, budget={"calls": 0}, stop_reason="training_ready",
                           stages={"importing": "done"}, training_package=evidence["training_package"],
                           training_hash=package_hash, training_quality=evidence["training_quality"],
                           training_origin_run_id=original.run_id)
                db.add(GenerationJob(id=job_id, root_job_id=job_id, run_id=run_id, goal_id=task_id,
                                     job_type="task_v2", status="completed", state_json=dump(run),
                                     state_revision=0, cancel_epoch=0))
        response = dict(task_id=task_id, run_id=run_id, title=title, source_format=FORMAT,
                        source_hash=blob, unit_count=len(package.get("problems", [None])),
                        language=language, trainable=run_id is not None)
        tasks.remember(state, key, body_hash, response, "external_import")
        owner.task_state_json = dump(state)
    return response
