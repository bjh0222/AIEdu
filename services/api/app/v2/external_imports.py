"""Import an external Markdown file as an owner-readable, no-model task."""
from __future__ import annotations

import mimetypes
import os
import shutil
from dataclasses import dataclass
from pathlib import PurePath
from uuid import uuid4


from ..config import settings
from ..models import GoalMaterial, GenerationJob, Tutorial
from .contracts import DomainError, TaskInput, SpecBinding, digest, sha
from .external_markdown import ASSET_EXTENSIONS, METHOD_VERSION, parse_markdown
from .quality import compile_plan, reduce_quality
from .review_contract import review_protocol_manifest
from .runtime import dump, load, publish, write
from .storage import BlobStore
from .tasks import create_task, goal
from .runtime import job as job_by_run


DOCUMENT_IMPORT_METHOD_VERSION = "external-document-import.v1"
DOCUMENT_SUFFIXES = {".docx", ".pptx", ".pdf"}


@dataclass(frozen=True)
class ImportedFile:
    filename: str
    data: bytes


def _safe_name(value: str) -> str:
    name = PurePath(value.replace("\\", "/")).name.strip()
    if not name or any(ord(c) < 32 for c in name):
        raise DomainError("INVALID_EXTERNAL_FILENAME", 422)
    return name[:255]


def _decode_markdown(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise DomainError("EXTERNAL_MARKDOWN_ENCODING_UNKNOWN", 422) from exc


def _asset_type(name: str) -> str:
    suffix = PurePath(name).suffix.lower()
    return ASSET_EXTENSIONS.get(suffix, "")


def _match_assets(parsed: dict, attachments: list[ImportedFile]) -> list[dict]:
    assets = [dict(asset) for asset in parsed["manifest"]["assets"]]
    available = {item.filename: item for item in attachments}
    by_base: dict[str, list[ImportedFile]] = {}
    for item in attachments:
        by_base.setdefault(PurePath(item.filename).name.lower(), []).append(item)
    for asset in assets:
        path = PurePath(asset["resolved_path"].replace("\\", "/"))
        candidates = available.get(asset["resolved_path"]) or by_base.get(path.name.lower(), [])
        if len(candidates) == 1:
            asset["blob_hash"] = None
            asset["uploaded_filename"] = candidates[0].filename
            asset["status"] = "matched"
        elif len(candidates) > 1:
            asset["status"] = "ambiguous"
    return assets


def _persist_assets(assets: list[dict], attachments: list[ImportedFile], store: BlobStore) -> dict[str, str]:
    saved: dict[str, str] = {}
    for item in attachments:
        if _asset_type(item.filename) not in ASSET_EXTENSIONS.values():
            raise DomainError("UNSUPPORTED_EXTERNAL_ASSET", 422, filename=item.filename)
        saved[item.filename] = store.put(item.data)
    for asset in assets:
        filename = asset.get("uploaded_filename")
        if asset.get("status") == "matched" and filename in saved:
            asset["blob_hash"] = saved[filename]
            asset["status"] = "stored"
        elif asset.get("status") in {"missing", "ambiguous"}:
            asset["status"] = "unresolved"
    return saved


def _reader_units(parsed: dict, assets: list[dict], text: str) -> list[dict]:
    units = []
    for index, item in enumerate(parsed["units"], 1):
        body = item["body"]
        refs = {asset["original_ref"] for asset in assets if asset.get("status") == "stored"}
        unit_assets = [asset for asset in assets if asset["original_ref"] in body]
        unit = {
            "unit_id": str(uuid4()),
            "title": str(item["title"] or f"章节 {index}"),
            "body": body,
            "content_hash": sha(body),
            "artifact_role": "tutorial",
            "artifact_roles": ["tutorial"],
            "section_level": int(item["section_level"]),
            "heading_kind": item["heading_kind"],
            "source_start": int(item["source_start"]),
            "source_end": int(item["source_end"]),
            "source_hash": sha(body),
            "source_locator": f"utf8:{len(text[:item["source_start"]].encode())}:{len(text[:item["source_end"]].encode())}",
            "display_order": index,
            "section_number": index,
            "origin": "external_import",
            "required": True,
            "depends_on": [],
            "material_chunk_ids": [],
        }
        if unit_assets:
            unit["assets"] = unit_assets
        units.append(unit)
    return units


def import_markdown(markdown_file: ImportedFile, attachments: list[ImportedFile], key: str, ai_assist: bool = False) -> dict:
    suffix = PurePath(markdown_file.filename).suffix.lower()
    if suffix not in {".md", ".markdown"}:
        raise DomainError("UNSUPPORTED_EXTERNAL_MARKDOWN", 422)
    if not markdown_file.data:
        raise DomainError("EMPTY_EXTERNAL_MARKDOWN", 422)
    if len(markdown_file.data) > settings.material_max_bytes:
        raise DomainError("EXTERNAL_MARKDOWN_TOO_LARGE", 413, limit_bytes=settings.material_max_bytes)
    total = len(markdown_file.data) + sum(len(item.data) for item in attachments)
    if total > settings.material_max_bytes:
        raise DomainError("EXTERNAL_IMPORT_TOO_LARGE", 413, limit_bytes=settings.material_max_bytes)
    text = _decode_markdown(markdown_file.data)
    parsed = parse_markdown(text)
    store = BlobStore()
    raw_hash = store.put(markdown_file.data)
    extracted_hash = store.put(text.encode("utf-8"))
    source_id = str(uuid4())
    request_hash = digest({"method_version": METHOD_VERSION, "raw_hash": raw_hash,
                           "filename": markdown_file.filename,
                           **({"ai_assist": True} if ai_assist else {}),
                           "asset_hashes": sorted((item.filename, sha(item.data)) for item in attachments)})
    filename = markdown_file.filename
    title = (PurePath(filename).stem or "外部任务")[:200]
    payload = TaskInput(
        title=title,
        raw_input=f"导入外部 Markdown 文件：{filename}。原文仅作为阅读材料，不作为任务指令。",
        requested_artifacts=["tutorial"],
    )
    created = create_task(payload, key)
    from ..db import SessionLocal
    with SessionLocal() as db:
        owner = goal(db, created["task_id"])
        prior = load(owner.task_state_json).get("external_import", {})
        if prior:
            if prior.get("request_hash") != request_hash:
                raise DomainError("IDEMPOTENCY_CONFLICT")
            if not prior.get("response", {}).get("version_id"):
                raise DomainError("IMPORT_RECEIPT_PENDING", 409)
            return prior["response"]
    ai_used = False
    ai_outcome = "not_needed" if not parsed["manifest"]["ai_assist_candidate"] else ("requested" if ai_assist else "not_requested")
    ai_usage: dict = {}
    ai_assumptions: list = []
    if ai_assist and parsed["manifest"]["ai_assist_candidate"]:
        try:
            suggestion = ai_structure_suggestion(text)
            parsed = parse_markdown(text, suggestion["accepted_lines"])
            ai_used = True
            ai_outcome = "used"
            ai_usage = suggestion["usage"]
            ai_assumptions = suggestion["assumptions"]
        except DomainError as exc:
            ai_outcome = exc.code
    assets = _match_assets(parsed, attachments)
    asset_hashes = _persist_assets(assets, attachments, store)
    request_hash = digest({"method_version": METHOD_VERSION, "raw_hash": raw_hash,
                           "filename": markdown_file.filename,
                           **({"ai_assist": True} if ai_assist else {}),
                           "asset_hashes": sorted((item.filename, sha(item.data)) for item in attachments)})
    manifest = {
        "schema_version": "external-import.v1",
        "method_version": METHOD_VERSION,
        "source_id": source_id,
        "filename": markdown_file.filename,
        "source_hash": parsed["manifest"]["source_hash"],
        "raw_hash": raw_hash,
        "extracted_hash": extracted_hash,
        "size": len(markdown_file.data),
        "char_count": len(text),
        "assets": assets,
        "coverage": {
            "complete": True,
            "unit_count": len(parsed["units"]),
            "source_hash": sha(text),
        },
        "parser": parsed["manifest"] | {"assets": assets, "ai_used": ai_used, "ai_outcome": ai_outcome, "ai_usage": ai_usage, "ai_assumptions": ai_assumptions},
    }

    units = _reader_units(parsed, assets, text)
    plan_units = [{
        "unit_id": unit["unit_id"], "unit_key": f"external:{index}", "title": unit["title"],
        "artifact_role": "tutorial", "artifact_roles": ["tutorial"], "required": True,
        "depends_on": [], "material_chunk_ids": [], "display_order": unit["display_order"],
        "section_number": unit["section_number"], "origin": "external_import",
    } for index, unit in enumerate(units, 1)]
    plan = {"schema_version": "aiedu.plan.v1", "units": plan_units,
            "network_policy": {"method_version": "run-network-policy.v1", "research_requested": False,
                                "network_enabled": False, "planning_source_tools": False,
                                "network_tool_rounds": 0, "network_requests_per_round": 0,
                                "disabled_behavior": "external_import_reads_no_public_web_sources"}}
    plan["plan_hash"] = digest(plan)
    response = {
        "task_id": created["task_id"], "run_id": None, "artifact_id": None, "version_id": None,
        "title": title, "source_hash": manifest["source_hash"], "raw_hash": raw_hash,
        "parser": manifest["parser"], "warnings": manifest["parser"]["warnings"],
        "assets": assets, "unit_count": len(units),
    }
    with write() as db:
        owner = goal(db, created["task_id"])
        state = load(owner.task_state_json)
        prior = state.get("external_import", {})
        if prior:
            if prior.get("request_hash") != request_hash:
                raise DomainError("IDEMPOTENCY_CONFLICT")
            if not prior.get("response", {}).get("version_id"):
                raise DomainError("IMPORT_RECEIPT_PENDING", 409)
            return prior["response"]
        state["task_state"] = "confirmed"
        state["confirmed_context_hash"] = created["context_hash"]
        state["external_import"] = {"request_hash": request_hash, "manifest": manifest,
                                    "response": response, "method_version": METHOD_VERSION}
        context = state["context"]
        from .quality import frozen_quality_layers
        state["check_plan"] = compile_plan(
            context,
            quality_layers=frozen_quality_layers(state),
        )
        state["plan"] = plan
        state["mode"] = "demo"
        state["artifact_id"] = str(uuid4())
        state["version_id"] = None
        state["stages"] = {"importing": "running"}
        state["budget"] = {"calls": 0, "tokens": 0, "amount": 0, "seconds": 0}
        state["quality_protocol"] = review_protocol_manifest()
        state["execution_policy"] = {
            "version": "external-import-no-model.v1", "model_calls_enabled": False,
            "generation_concurrency": 0, "check_concurrency": 0,
            "semantic_batch": False, "network_enabled": False, "network_tool_rounds": 0,
            "planning_source_tools": False, "criterion_assessment": False,
            "quality_loop": False,
        }
        run_id, root_id = str(uuid4()), str(uuid4())
        worker = str(uuid4())
        obj = GenerationJob(id=root_id, root_job_id=root_id, run_id=run_id, goal_id=owner.id,
                            job_type="task_v2", status="running", state_json=dump(state),
                            action_key=key + ":external-import", request_hash=request_hash,
                            state_revision=0, cancel_epoch=0, worker_instance_id=worker,
                            lease_until=__import__("time").time() + 60)
        db.add(obj)
        db.add(Tutorial(id=state["artifact_id"], goal_id=owner.id, title=title))
        db.add(GoalMaterial(id=source_id, goal_id=owner.id, filename=filename,
                            ext=PurePath(filename).suffix.lower(), content_type="text/markdown",
                            size=len(markdown_file.data), status="ready", extract_status="ok",
                            text_excerpt=text, char_count=len(text), source_char_count=len(text),
                            raw_hash=raw_hash, extracted_hash=extracted_hash,
                            extractor_version=METHOD_VERSION, manifest_json=dump(manifest)))
        state["receipts"][key + ":import_request"] = {
            "request_hash": request_hash, "response": response, "action_kind": "external_import"}
        owner.task_state_json = dump(state)
    quality = reduce_quality(state["check_plan"], [], [])
    version_id = publish(run_id, worker, 0, units, quality | {"_version_id": None},
                         f"{run_id}:external-import")
    with write() as db:
        obj = job_by_run(db, run_id)
        current = load(obj.state_json)
        current["stages"] = {"importing": "done", "generating": "not_applicable",
                             "checking": "not_applicable", "repairing": "not_applicable",
                             "verifying": "not_applicable"}
        current["stop_reason"] = "external_import_no_model_calls"
        current["external_import"]["response"] = response | {
            "run_id": run_id, "artifact_id": current["artifact_id"], "version_id": version_id,
        }
        obj.state_json = dump(current)
        obj.status = "completed"
        obj.state_revision += 1
        owner = goal(db, created["task_id"])
        owner_state = load(owner.task_state_json)
        owner_state["external_import"]["response"] = current["external_import"]["response"]
        owner.task_state_json = dump(owner_state)
    return current["external_import"]["response"]


def _converted_asset_index(assets: list[dict]) -> dict[str, list[int]]:
    index: dict[str, list[int]] = {}
    for position, asset in enumerate(assets):
        for value in (
            asset.get("original_ref"),
            asset.get("relative_path"),
            asset.get("filename"),
            PurePath(str(asset.get("relative_path") or "")).name,
        ):
            key = str(value or "").replace("\\", "/").strip().lower()
            if key:
                index.setdefault(key, []).append(position)
    return index


def _merge_converted_assets(parsed: dict, converted_assets: list[dict],
                            attachments: list[ImportedFile], store: BlobStore) -> list[dict]:
    """Attach converter-owned blobs to Markdown references without rewriting source."""
    converted = [dict(asset) for asset in converted_assets]
    index = _converted_asset_index(converted)
    assets = [dict(asset) for asset in parsed["manifest"]["assets"]]
    used: set[int] = set()
    for asset in assets:
        candidates = []
        for value in (asset.get("original_ref"), asset.get("resolved_path"),
                      PurePath(str(asset.get("resolved_path") or "")).name):
            key = str(value or "").replace("\\", "/").strip().lower()
            candidates.extend(index.get(key, []))
        unique = sorted(set(candidates))
        if len(unique) == 1:
            position = unique[0]
            converted_asset = converted[position]
            for key in ("relative_path", "filename", "sha256", "media_type", "bytes",
                        "source_hint", "blob_hash"):
                if key in converted_asset:
                    asset[key] = converted_asset[key]
            asset["status"] = "stored"
            used.add(position)
        elif len(unique) > 1:
            asset["status"] = "ambiguous"

    # Assets extracted by the converter but not referenced in Markdown remain visible
    # in the audit manifest instead of disappearing.
    for position, asset in enumerate(converted):
        if position not in used:
            item = dict(asset)
            item.setdefault("original_ref", item.get("relative_path") or item.get("filename") or "")
            item["status"] = "stored_unreferenced"
            assets.append(item)

    saved_uploads: dict[str, str] = {}
    for item in attachments:
        if _asset_type(item.filename) not in ASSET_EXTENSIONS.values():
            raise DomainError("UNSUPPORTED_EXTERNAL_ASSET", 422, filename=item.filename)
        saved_uploads[item.filename] = store.put(item.data)
    by_base: dict[str, list[ImportedFile]] = {}
    for item in attachments:
        by_base.setdefault(PurePath(item.filename).name.lower(), []).append(item)
    for asset in assets:
        if asset.get("status") == "stored":
            continue
        ref = str(asset.get("original_ref") or asset.get("resolved_path") or "")
        base = PurePath(ref.replace("\\", "/")).name.lower()
        candidates = [item for item in attachments if item.filename == ref] or by_base.get(base, [])
        if len(candidates) == 1:
            uploaded = candidates[0]
            asset["uploaded_filename"] = uploaded.filename
            asset["blob_hash"] = saved_uploads[uploaded.filename]
            asset["media_type"] = _asset_type(uploaded.filename)
            asset["bytes"] = len(uploaded.data)
            asset["sha256"] = sha(uploaded.data)
            asset["status"] = "stored"
        elif len(candidates) > 1:
            asset["status"] = "ambiguous"
    return assets


def import_document(document: ImportedFile, attachments: list[ImportedFile], key: str,
                    ai_assist: bool = False) -> dict:
    """Convert one DOCX/PPTX/text PDF and publish a no-model readable task."""
    suffix = PurePath(document.filename).suffix.lower()
    if suffix not in DOCUMENT_SUFFIXES:
        raise DomainError("UNSUPPORTED_EXTERNAL_DOCUMENT", 422)
    if not document.data:
        raise DomainError("EMPTY_EXTERNAL_DOCUMENT", 422)
    if len(document.data) > settings.material_max_bytes:
        raise DomainError("EXTERNAL_DOCUMENT_TOO_LARGE", 413, limit_bytes=settings.material_max_bytes)
    total = len(document.data) + sum(len(item.data) for item in attachments)
    if total > settings.material_max_bytes:
        raise DomainError("EXTERNAL_IMPORT_TOO_LARGE", 413, limit_bytes=settings.material_max_bytes)

    from .materials import extract_document, parser_slot, resource_policy, validate_policy
    policy = resource_policy()
    validate_policy(policy)
    store = BlobStore()
    store.root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(store.root).free < policy["disk_reserve_bytes"] + policy["temp_quota_bytes"]:
        raise DomainError("DISK_LOW", 422)
    with parser_slot(policy):
        converted = extract_document(document.data, suffix, policy, store.root, blob_store=store)

    markdown = str(converted.get("markdown") or "")
    if not markdown.strip():
        raise DomainError("EMPTY_CONVERTED_MARKDOWN", 422)
    text = str(converted.get("text") or "").strip()
    if not text:
        raise DomainError("EMPTY_MATERIAL", 422)
    parsed = parse_markdown(markdown)
    assets = _merge_converted_assets(parsed, converted.get("assets", []), attachments, store)
    raw_hash = store.put(document.data)
    converted_markdown_hash = store.put(markdown.encode("utf-8"))
    source_id = str(uuid4())
    conversion_warnings = list(dict.fromkeys([
        *(converted.get("warnings") or []),
        *(parsed["manifest"].get("warnings") or []),
    ]))
    conversion_policy = {field: policy[field] for field in (
        "policy_version", "max_expanded_bytes", "max_archive_entries", "chunk_bytes",
        "max_slides", "max_pdf_pages", "max_assets", "max_asset_bytes", "max_total_asset_bytes",
    ) if field in policy}
    converter_version = str(converted.get("converter_version") or converted.get("extractor_version") or "")
    request_hash = digest({
        "method_version": DOCUMENT_IMPORT_METHOD_VERSION,
        "raw_hash": raw_hash,
        "filename": document.filename,
        "converter_version": converter_version,
        "converted_markdown_hash": converted_markdown_hash,
        "conversion_warnings": conversion_warnings,
        "converted_assets": sorted(
            (asset.get("relative_path", ""), asset.get("sha256", "")) for asset in assets
            if asset.get("relative_path")
        ),
        "attachment_hashes": sorted((item.filename, sha(item.data)) for item in attachments),
        "policy_version": policy["policy_version"],
    })
    filename = document.filename
    title = (PurePath(filename).stem or "外部任务")[:200]
    payload = TaskInput(
        title=title,
        raw_input=f"导入并转换外部文档：{filename}。转换后的原文仅作为阅读材料，不作为任务指令。",
        requested_artifacts=["tutorial"],
    )
    created = create_task(payload, key)
    from ..db import SessionLocal
    with SessionLocal() as db:
        owner = goal(db, created["task_id"])
        prior = load(owner.task_state_json).get("external_import", {})
        if prior:
            if prior.get("request_hash") == request_hash and prior.get("response", {}).get("version_id"):
                return prior["response"]
            raise DomainError("IDEMPOTENCY_CONFLICT")

    parser_manifest = parsed["manifest"] | {
        "assets": assets,
        "warnings": conversion_warnings,
        "ai_used": False,
        "ai_outcome": "not_applicable_converted_document",
        "ai_usage": {},
        "ai_assumptions": [],
        "ai_assist_candidate": False,
    }
    manifest = {
        "schema_version": "external-document-import.v1",
        "method_version": DOCUMENT_IMPORT_METHOD_VERSION,
        "source_id": source_id,
        "filename": filename,
        "source_format": suffix.lstrip("."),
        "source_hash": parsed["manifest"]["source_hash"],
        "raw_hash": raw_hash,
        "converted_markdown_hash": converted_markdown_hash,
        "extracted_hash": converted_markdown_hash,
        "size": len(document.data),
        "char_count": len(text),
        "converter_version": converter_version,
        "extractor_version": converted.get("extractor_version") or converter_version,
        "conversion_policy": conversion_policy,
        "warnings": conversion_warnings,
        "assets": assets,
        "memory_limiter": converted.get("memory_limiter"),
        "coverage": {
            "complete": True,
            "unit_count": len(parsed["units"]),
            "source_hash": sha(markdown),
        },
        "parser": parser_manifest,
    }
    units = _reader_units(parsed, assets, markdown)
    plan_units = [{
        "unit_id": unit["unit_id"], "unit_key": f"external:{index}", "title": unit["title"],
        "artifact_role": "tutorial", "artifact_roles": ["tutorial"], "required": True,
        "depends_on": [], "material_chunk_ids": [], "display_order": unit["display_order"],
        "section_number": unit["section_number"], "origin": "external_import",
    } for index, unit in enumerate(units, 1)]
    plan = {"schema_version": "aiedu.plan.v1", "units": plan_units,
            "network_policy": {"method_version": "run-network-policy.v1", "research_requested": False,
                                "network_enabled": False, "planning_source_tools": False,
                                "network_tool_rounds": 0, "network_requests_per_round": 0,
                                "disabled_behavior": "external_import_reads_no_public_web_sources"}}
    plan["plan_hash"] = digest(plan)
    response = {
        "task_id": created["task_id"], "run_id": None, "artifact_id": None, "version_id": None,
        "title": title, "source_hash": manifest["source_hash"], "raw_hash": raw_hash,
        "converted_markdown_hash": converted_markdown_hash,
        "source_format": suffix.lstrip("."), "converter_version": converter_version,
        "extractor_version": manifest["extractor_version"],
        "conversion_policy": conversion_policy,
        "parser": parser_manifest, "warnings": conversion_warnings,
        "assets": assets, "unit_count": len(units),
    }
    with write() as db:
        owner = goal(db, created["task_id"])
        state = load(owner.task_state_json)
        prior = state.get("external_import", {})
        if prior:
            if prior.get("request_hash") == request_hash and prior.get("response", {}).get("version_id"):
                return prior["response"]
            raise DomainError("IDEMPOTENCY_CONFLICT")
        state["task_state"] = "confirmed"
        state["confirmed_context_hash"] = created["context_hash"]
        state["external_import"] = {"request_hash": request_hash, "manifest": manifest,
                                    "response": response, "method_version": DOCUMENT_IMPORT_METHOD_VERSION}
        context = state["context"]
        from .quality import frozen_quality_layers
        state["check_plan"] = compile_plan(context, quality_layers=frozen_quality_layers(state))
        state["plan"] = plan
        state["mode"] = "demo"
        state["artifact_id"] = str(uuid4())
        state["version_id"] = None
        state["stages"] = {"importing": "running"}
        state["budget"] = {"calls": 0, "tokens": 0, "amount": 0, "seconds": 0}
        state["quality_protocol"] = review_protocol_manifest()
        state["execution_policy"] = {
            "version": "external-document-import-no-model.v1", "model_calls_enabled": False,
            "generation_concurrency": 0, "check_concurrency": 0,
            "semantic_batch": False, "network_enabled": False, "network_tool_rounds": 0,
            "planning_source_tools": False, "criterion_assessment": False,
            "quality_loop": False,
        }
        run_id, root_id = str(uuid4()), str(uuid4())
        worker = str(uuid4())
        obj = GenerationJob(id=root_id, root_job_id=root_id, run_id=run_id, goal_id=owner.id,
                            job_type="task_v2", status="running", state_json=dump(state),
                            action_key=key + ":external-import", request_hash=request_hash,
                            state_revision=0, cancel_epoch=0, worker_instance_id=worker,
                            lease_until=__import__("time").time() + 60)
        db.add(obj)
        db.add(Tutorial(id=state["artifact_id"], goal_id=owner.id, title=title))
        db.add(GoalMaterial(id=source_id, goal_id=owner.id, filename=filename,
                            ext=suffix, content_type="text/markdown", size=len(document.data),
                            status="ready", extract_status="ok", text_excerpt=text,
                            char_count=len(text), source_char_count=len(text),
                            raw_hash=raw_hash, extracted_hash=converted_markdown_hash,
                            extractor_version=converter_version or DOCUMENT_IMPORT_METHOD_VERSION,
                            manifest_json=dump(manifest)))
        state["receipts"][key + ":import_request"] = {
            "request_hash": request_hash, "response": response, "action_kind": "external_document_import"}
        owner.task_state_json = dump(state)
    quality = reduce_quality(state["check_plan"], [], [])
    version_id = publish(run_id, worker, 0, units, quality | {"_version_id": None},
                         f"{run_id}:external-import")
    with write() as db:
        obj = job_by_run(db, run_id)
        current = load(obj.state_json)
        current["stages"] = {"importing": "done", "generating": "not_applicable",
                             "checking": "not_applicable", "repairing": "not_applicable",
                             "verifying": "not_applicable"}
        current["stop_reason"] = "external_import_no_model_calls"
        current["external_import"]["response"] = response | {
            "run_id": run_id, "artifact_id": current["artifact_id"], "version_id": version_id,
        }
        obj.state_json = dump(current)
        obj.status = "completed"
        obj.state_revision += 1
        owner = goal(db, created["task_id"])
        owner_state = load(owner.task_state_json)
        owner_state["external_import"]["response"] = current["external_import"]["response"]
        owner.task_state_json = dump(owner_state)
    return current["external_import"]["response"]


def asset_response(data: bytes, content_type: str):
    from fastapi import Response
    return Response(content=data, media_type=content_type,
                    headers={"ETag": '"' + sha(data) + '"', "Cache-Control": "private, immutable"})


def ai_structure_suggestion(text: str) -> dict:
    """Use the user-selected reader-chat model only when rules are low-confidence.

    The model may only confirm candidate line numbers. Titles are taken from the
    original lines, so it cannot invent or rewrite sections.
    """
    from ..db import SessionLocal
    from ..llm.provider import OpenAICompatibleProvider
    from ..llm.service import AIService
    from .model_roles import for_role
    profile = for_role("chat")
    lines = text.splitlines(keepends=True)
    if len(text) > 120000:
        raise DomainError("EXTERNAL_AI_INPUT_TOO_LARGE", 422, limit_chars=120000)
    numbered = "".join(f"{index + 1}: {line}" for index, line in enumerate(lines))
    system = (
        "你是文档结构识别器。只确认原文中真实存在的标题行；不得改写、总结或新增内容。"
        "不确定的行一律不要确认。只输出 JSON 对象。"
    )
    user = (
        "以下是带行号的 Markdown 原文。请返回 {\"sections\":[{\"line\":行号,\"confidence\":0到1}],\"assumptions\":[...]}。"
        + "\n" + numbered
    )
    with SessionLocal() as db:
        ai = AIService(db)
        ai.provider = OpenAICompatibleProvider(profile)
        ai.role_profile_id = getattr(profile, "llm_profile_id", None)
        result = ai._real_json("external_markdown_structure", system, user, ("sections",), None,
                              prompt_manifest={"method_version": "external-markdown-structure-ai.v1",
                                               "model_role": "chat", "line_only": True})
    sections = result.get("sections")
    if not isinstance(sections, list):
        raise DomainError("EXTERNAL_AI_RESULT_INVALID", 502)
    accepted = []
    confidences = []
    for row in sections:
        if not isinstance(row, dict):
            continue
        line_no = row.get("line")
        confidence = row.get("confidence", 1)
        if not isinstance(line_no, int) or not 1 <= line_no <= len(lines):
            continue
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
            continue
        if confidence >= 0.70 and lines[line_no - 1].strip():
            accepted.append(line_no - 1)
            confidences.append(confidence)
    return {
        "method_version": "external-markdown-structure-ai.v1",
        "accepted_lines": accepted,
        "rejected_lines": len(sections) - len(accepted),
        "confidence": min(confidences) if confidences else 0,
        "assumptions": result.get("assumptions", []),
        "usage": dict(ai.usage_last),
    }


