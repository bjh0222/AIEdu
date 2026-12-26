"""Targeted revision of isolated v2 snapshots. No provider or production fallback."""
from copy import deepcopy
import os
from typing import Literal
from uuid import uuid4

from pydantic import Field

from ..models import GenerationJob, Tutorial, TutorialVersion
from .contracts import DomainError, Revision, digest, sha
from .correction_guard import validate_protected_rows
from .quality import dependency_closure
from .runtime import ACTIVE_JOB_STATUSES, cas, dump, job, load, materialize, write
from .storage import BlobStore
from .tasks import receipt, remember


class TargetedRevision(Revision):
    base_version_id: str
    target_unit_ids: list[str] = Field(min_length=1)
    protected_hashes: dict[str, str]
    instruction: str = Field(min_length=1, max_length=4000)
    materials: list[str]
    plan_hash: str


class Selection(Revision):
    action: Literal["adopt", "restore"]


def _locked(db, artifact_id, version_id):
    version, artifact = db.get(TutorialVersion, version_id), db.get(Tutorial, artifact_id)
    if not version or not artifact or version.tutorial_id != artifact_id:
        raise DomainError("VERSION_NOT_FOUND", 404)
    parent = job(db, version.run_id)
    state = load(parent.state_json)
    if (artifact.goal_id != parent.goal_id or state.get("artifact_id") != artifact_id
            or state.get("version_id") != version_id or digest(load(version.content_json)) != version.content_hash):
        raise DomainError("VERSION_BINDING_INVALID")
    return artifact, version, parent, state


def _idle(db, artifact):
    if db.query(GenerationJob.id).filter(GenerationJob.goal_id == artifact.goal_id,
                                         GenerationJob.status.in_(ACTIVE_JOB_STATUSES)).first():
        raise DomainError("ACTIVE_RUN")


def _guard(units, request):
    by_id = {u["unit_id"]:u for u in units}
    targets = set(request.target_unit_ids)
    if (len(by_id) != len(units) or len(targets) != len(request.target_unit_ids)
            or not targets <= by_id.keys() or not request.instruction.strip() or request.materials):
        raise DomainError("REVISION_SCOPE_INVALID")
    if any(u.get("items") or u.get("assets") for k,u in by_id.items() if k in targets):
        raise DomainError("TARGET_FORMAT_UNSUPPORTED", 422)
    expected = {k:digest({field:v for field,v in u.items() if field != "blob_hash"})
                for k,u in by_id.items() if k not in targets}
    if request.protected_hashes != expected:
        raise DomainError("PROTECTED_SCOPE_CHANGED")
    impact = dependency_closure(units, targets)
    if impact["full_semantic_rerun"]:
        raise DomainError("REVISION_IMPACT_REQUIRED", impact=impact)
    return {key:by_id[key]["body"] for key in request.target_unit_ids}, impact


def propose(artifact_id, request, key, generator):
    if os.environ.get("AIEDU_LAB_ISOLATED_DB") != "1" or not callable(generator):
        raise DomainError("TARGETED_REVISION_UNAVAILABLE", 422)
    fingerprint = digest([artifact_id, request.model_dump()])
    # This synchronous path accepts only a local, deterministic isolated executor.
    with write() as db:
        artifact, base, parent, state = _locked(db, artifact_id, request.base_version_id)
        prior = receipt(state, key, fingerprint)
        if prior:
            return prior
        cas(parent, request.expected_revision)
        _idle(db, artifact)
        content = load(base.content_json)
        if (artifact.current_version_id != base.id or request.plan_hash != content["plan_hash"]
                or request.plan_hash != state["plan"]["plan_hash"]):
            raise DomainError("VERSION_MISMATCH")
        units = materialize(base)["units"]
        selected, impact = _guard(units, request)
        changes = generator(dict(selected), request.instruction)
        if (not isinstance(changes, dict) or changes.keys() != selected.keys()
                or any(not isinstance(v, str) or not v.strip() or v == selected[k] for k,v in changes.items())):
            raise DomainError("REVISION_OUT_OF_SCOPE")
        updated = deepcopy(units)
        store = BlobStore()
        for unit in updated:
            if unit["unit_id"] in changes:
                body = changes[unit["unit_id"]]
                unit.update(body=body, content_hash=sha(body), blob_hash=store.put(body.encode()))
        validate_protected_rows(units, updated, list(request.protected_hashes), item_key="unit_id")
        if dependency_closure(updated, set(selected)) != impact:
            raise DomainError("REVISION_DEPENDENCY_CHANGED")
        content["units"] = [{k:v for k,v in u.items() if k != "body"} for u in updated]
        version_id, root, run_id = (str(uuid4()) for _ in range(3))
        quality = {"quality_status":"needs_review", "tqi_verdict":"blocked",
                   "checks":[], "findings":[], "check_coverage":{}, "calibration_status":"not_calibrated",
                   "blocking_reasons":[{"code":"REVISION_REVIEW_REQUIRED"}]}
        child_state = {k:deepcopy(state[k]) for k in ("context","plan","artifact_id","mode","budget","check_plan")}
        child_state.update(stages={"revision":"done"}, version_id=version_id, quality=quality, revision_base=base.id,
                           revision_targets=request.target_unit_ids, receipts={})
        db.add(GenerationJob(id=root, run_id=run_id, root_job_id=root, parent_job_id=parent.id,
                             goal_id=parent.goal_id, job_type="task_v2", status="done", stage="revision_draft",
                             state_json=dump(child_state), request_hash=fingerprint, state_revision=0))
        db.add(TutorialVersion(id=version_id, tutorial_id=artifact.id, parent_version_id=base.id,
            version=db.query(TutorialVersion).filter_by(tutorial_id=artifact.id).count()+1,
            run_id=run_id, content_json=dump(content), quality_report=dump(quality),
            content_hash=digest(content), quality_hash=digest(quality), schema_version=base.schema_version,
            operation_id=digest(["revision",artifact.id,key]), model_provider="demo"))
        result = dict(revision_run_id=run_id, version_id=version_id, base_version_id=base.id,
                      revision=0, impact=impact, quality_status="needs_review")
        remember(state, key, fingerprint, result, "targeted_revision")
        parent.state_json = dump(state)
        parent.state_revision += 1
        return result


def select_version(artifact_id, version_id, request, key):
    if os.environ.get("AIEDU_LAB_ISOLATED_DB") != "1":
        raise DomainError("TARGETED_REVISION_UNAVAILABLE", 422)
    fingerprint = digest([artifact_id,version_id,request.model_dump()])
    with write() as db:
        artifact, child, obj, state = _locked(db, artifact_id, version_id)
        prior = receipt(state, key, fingerprint)
        if prior:
            return prior
        cas(obj, request.expected_revision)
        _idle(db, artifact)
        base_id = child.parent_version_id
        if not base_id or state.get("revision_base") != base_id:
            raise DomainError("VERSION_MISMATCH")
        _, base, parent, _ = _locked(db, artifact_id, base_id)
        origin, target = (base, child) if request.action == "adopt" else (child, base)
        if artifact.current_version_id != origin.id:
            raise DomainError("VERSION_MISMATCH")
        materialize(target)
        obj.stage = "revision_adopted" if request.action == "adopt" else "revision_restored"
        artifact.current_version_id = target.id
        parent.state_revision += 1
        obj.state_revision += 1
        result = {"version_id":target.id, "revision":obj.state_revision}
        remember(state, key, fingerprint, result, "revision_selection")
        obj.state_json = dump(state)
        return result
