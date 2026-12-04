"""上下文答疑服务。"""
from __future__ import annotations

import re
import threading
import weakref
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..llm.provider import OpenAICompatibleProvider
from ..llm.service import AIService, AIServiceError
from ..models import ChatMessage, LearningGoal, PropositionConfig, Tutorial, TutorialVersion
from ..v2.contracts import DomainError, digest, sha
from ..v2.model_roles import for_role
from ..v2.runtime import dump as v2_dump, load as v2_load, materialize
from . import goals as goals_service
from .utils import goal_dict, jload


_CHAT_KEY_LOCKS: weakref.WeakValueDictionary[str, threading.Lock] = weakref.WeakValueDictionary()
_CHAT_KEY_LOCKS_GUARD = threading.Lock()
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+|$)")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _chat_key_lock(key: str) -> threading.Lock:
    """Serialize identical action keys within one REA process.

    Cross-process same-key requests are still protected by the durable
    PropositionConfig receipt after the first request commits.
    """
    with _CHAT_KEY_LOCKS_GUARD:
        lock = _CHAT_KEY_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _CHAT_KEY_LOCKS[key] = lock
        return lock


def _receipt_id(key: str) -> str:
    return "reader-chat:" + digest(key)


def _request_hash(payload) -> str:
    return digest(payload.model_dump(mode="json"))


def _has_version_binding_intent(payload) -> bool:
    return bool(
        (payload.artifact_id is not None and payload.artifact_id != "")
        or (payload.version_id is not None and payload.version_id != "")
        or (payload.content_hash is not None and payload.content_hash != "")
        or payload.quote_binding is not None
        or any(u.unit_hash is not None or u.body_hash is not None for u in payload.context_units)
    )


def _chat_error(code: str, status: int, message: str, **details):
    raise DomainError(code, status, message=message, **details)


def _markdown_section_slices(body: str) -> set[str]:
    """Return exact H2-to-next-H1/H2 markdown slices, ignoring fenced code."""
    lines = body.splitlines(keepends=True)
    headings: list[tuple[int, int]] = []
    offset = 0
    fence: tuple[str, int] | None = None
    for line in lines:
        text = line.rstrip("\r\n")
        fence_match = _FENCE_RE.match(text)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = (marker[0], len(marker))
            elif marker[0] == fence[0] and len(marker) >= fence[1]:
                fence = None
            offset += len(line)
            continue
        if fence is None:
            heading_match = _HEADING_RE.match(text)
            if heading_match:
                headings.append((offset, len(heading_match.group(1))))
        offset += len(line)
    slices: set[str] = set()
    for index, (start, level) in enumerate(headings):
        if level != 2:
            continue
        end = len(body)
        for later_start, later_level in headings[index + 1:]:
            if later_level in {1, 2}:
                end = later_start
                break
        slices.add(body[start:end])
    return slices


def _strict_binding(db: Session, payload) -> dict:
    task_id = (payload.task_id or "").strip()
    artifact_id = (payload.artifact_id or "").strip()
    version_id = (payload.version_id or "").strip()
    content_hash = (payload.content_hash or "").strip()
    if not task_id or not artifact_id:
        _chat_error(
            "CHAT_ARTIFACT_NOT_FOUND", 404,
            "严格问答缺少有效的任务/产物绑定",
            task_id=task_id or None, artifact_id=artifact_id or None,
        )
    artifact = db.get(Tutorial, artifact_id)
    if artifact is None or artifact.goal_id != task_id:
        _chat_error(
            "CHAT_ARTIFACT_NOT_FOUND", 404,
            "产物不存在或不属于当前任务", artifact_id=artifact_id,
        )
    if not version_id:
        _chat_error("CHAT_VERSION_MISMATCH", 409, "严格问答缺少版本绑定")
    version = db.get(TutorialVersion, version_id)
    if version is None or version.tutorial_id != artifact.id:
        _chat_error(
            "CHAT_VERSION_MISMATCH", 409,
            "版本不存在或不属于当前产物", version_id=version_id,
        )
    if not content_hash:
        _chat_error("CHAT_CONTENT_HASH_MISMATCH", 409, "严格问答缺少正文 hash")
    if version.content_hash != content_hash:
        _chat_error(
            "CHAT_CONTENT_HASH_MISMATCH", 409,
            "提交的正文 hash 与固定版本不一致",
            expected=version.content_hash,
        )

    content = materialize(version)
    units: dict[str, dict] = {}
    for unit in content.get("units", []):
        unit_id = str(unit.get("unit_id") or "")
        if not unit_id or unit_id in units:
            _chat_error("CHAT_CONTEXT_UNIT_MISMATCH", 409, "版本文本单元身份无效或重复")
        units[unit_id] = unit

    for submitted in payload.context_units:
        source = units.get(submitted.unit_id)
        if source is None:
            _chat_error(
                "CHAT_CONTEXT_UNIT_MISMATCH", 409,
                "上下文单元不属于固定版本", unit_id=submitted.unit_id,
            )
        if not submitted.unit_hash or not submitted.body_hash:
            _chat_error(
                "CHAT_CONTEXT_UNIT_MISMATCH", 409,
                "严格问答要求每个上下文单元同时提供 unit_hash 与 body_hash",
                unit_id=submitted.unit_id,
            )
        source_body = str(source.get("body") or "")
        source_hash = str(source.get("content_hash") or "")
        if not source_hash or source_hash != sha(source_body):
            _chat_error(
                "CHAT_CONTEXT_UNIT_MISMATCH", 409,
                "固定版本单元的 hash 与正文不一致", unit_id=submitted.unit_id,
            )
        if submitted.unit_hash != source_hash:
            _chat_error(
                "CHAT_CONTEXT_UNIT_MISMATCH", 409,
                "unit_hash 与固定版本单元不一致", unit_id=submitted.unit_id,
            )
        if submitted.body_hash != sha(submitted.body):
            _chat_error(
                "CHAT_CONTEXT_UNIT_MISMATCH", 409,
                "body_hash 与提交正文不一致", unit_id=submitted.unit_id,
            )
        if payload.context_scope == "current_chapter" and submitted.body != source_body:
            _chat_error(
                "CHAT_CONTEXT_UNIT_MISMATCH", 409,
                "current_chapter 正文必须等于完整版本文本单元",
                unit_id=submitted.unit_id,
            )
        if payload.context_scope == "current_section" and submitted.body not in _markdown_section_slices(source_body):
            _chat_error(
                "CHAT_CONTEXT_UNIT_MISMATCH", 409,
                "current_section 正文必须是从二级标题开始、到下一个一级/二级标题前的精确切片",
                unit_id=submitted.unit_id,
            )

    binding = payload.quote_binding
    if binding is None and (payload.selected_quote or "").strip():
        _chat_error("CHAT_QUOTE_BINDING_INVALID", 422, "selected_quote 必须提供 quote_binding")
    if payload.context_scope == "current_quote" and binding is None:
        _chat_error("CHAT_QUOTE_BINDING_INVALID", 422, "current_quote 必须提供 quote_binding")
    if binding is not None:
        selected_quote = payload.selected_quote or ""
        if not selected_quote.strip():
            _chat_error("CHAT_QUOTE_BINDING_INVALID", 422, "quote_binding 必须伴随 selected_quote")
        source = units.get(binding.unit_id)
        if source is None:
            _chat_error(
                "CHAT_QUOTE_BINDING_INVALID", 409,
                "引用单元不属于固定版本", unit_id=binding.unit_id,
            )
        source_body = str(source.get("body") or "")
        source_hash = str(source.get("content_hash") or "")
        if (not source_hash or source_hash != sha(source_body)
                or binding.unit_hash != source_hash):
            _chat_error(
                "CHAT_QUOTE_BINDING_INVALID", 409,
                "引用单元的完整 unit hash 不匹配", unit_id=binding.unit_id,
            )
        if binding.quote_hash != sha(selected_quote):
            _chat_error("CHAT_QUOTE_BINDING_INVALID", 409, "quote_hash 与选中引用不一致")
        if selected_quote not in source_body:
            _chat_error("CHAT_QUOTE_BINDING_INVALID", 409, "选中引用不是源单元正文的精确子串")
        if payload.context_scope in {"current_section", "current_chapter"}:
            scoped = next(
                (item for item in payload.context_units if item.unit_id == binding.unit_id),
                None,
            )
            if scoped is None:
                _chat_error(
                    "CHAT_QUOTE_SCOPE_MISMATCH", 409,
                    "选中引用的单元与上下文单元不一致", unit_id=binding.unit_id,
                )
            if payload.context_scope == "current_section" and selected_quote not in scoped.body:
                _chat_error(
                    "CHAT_QUOTE_SCOPE_MISMATCH", 409,
                    "选中引用不在当前节正文内", unit_id=binding.unit_id,
                )

    return {
        "artifact": artifact,
        "version": version,
        "artifact_id": artifact.id,
        "version_id": version.id,
        "content_hash": version.content_hash,
    }


def _bind_chat_role(ai: AIService) -> str:
    """Bind the explicit reader-chat workflow choice, then the model-role fallback."""
    try:
        profile = for_role("chat")
        ai.provider = OpenAICompatibleProvider(profile)
        ai.role_profile_id = getattr(profile, "llm_profile_id", None)
        return str(ai.role_profile_id or "chat")
    except DomainError as exc:
        if exc.code == "MODEL_ROLE_UNCONFIGURED":
            raise HTTPException(status_code=422, detail={
                "code": "MODEL_ROLE_INVALID", "message": "聊天模型配置不存在",
            }) from exc
        ai.provider = None
        raise HTTPException(status_code=422, detail={
            "code": "MODEL_ROLE_INVALID", "message": "聊天模型配置不可用",
        }) from exc


def _chat_once(db: Session, payload, ai: AIService, key: str | None, request_hash: str | None) -> dict:
    strict = _has_version_binding_intent(payload)
    binding = _strict_binding(db, payload) if strict else None
    binding_status = "verified" if strict else "legacy_unverified"

    if payload.context_scope == "current_quote" and not (payload.selected_quote or "").strip():
        _chat_error("CHAT_QUOTE_BINDING_INVALID", 422, "current_quote requires selected_quote")

    goal = None
    context: dict = {}
    if payload.goal_id:
        goal = db.get(LearningGoal, payload.goal_id)
        if goal is None:
            raise HTTPException(status_code=404, detail={"code": "goal_not_found", "message": "学习目标不存在"})
        context["goal"] = goal_dict(goal)
        criteria = goals_service.confirmed_criteria(db, goal.id)
        context["criteria"] = [
            {"id": c["id"], "statement": c["statement"], "pass_rule": c["pass_rule"]} for c in criteria
        ]

    tutorial_id = binding["artifact_id"] if binding else payload.tutorial_id
    if tutorial_id:
        tutorial = db.get(Tutorial, tutorial_id)
        if tutorial:
            context["tutorial_title"] = tutorial.title
            if tutorial.current_version_id:
                version = db.get(TutorialVersion, tutorial.current_version_id)
                if version:
                    content = jload(version.content_json, {})
                    sections = content.get("sections", [])
                    context["sections"] = [s.get("title", "") for s in sections][:20]
                    if payload.section_id:
                        for s in sections:
                            if s.get("id") == payload.section_id:
                                context["section_title"] = s.get("title", "")
                                context["section_summary"] = s.get("goal_statement", "")
                                break

    # Reader chat sends the immutable version content that the user is viewing.
    # The model provider is called only through AIService, whose accounting is reused.
    # current_quote is deliberately quote-only. The other two scopes may carry
    # the same selected quote as a focal attachment plus their section/chapter
    # background; a stale quote-only client still cannot smuggle background units.
    reader_units = [] if payload.context_scope == "current_quote" else [
        {"unit_id": u.unit_id, "title": u.title, "body": u.body}
        for u in payload.context_units
    ]
    context["reader_chat"] = {
        "task_id": payload.task_id,
        "artifact_id": binding["artifact_id"] if binding else payload.artifact_id,
        "version_id": binding["version_id"] if binding else None,
        "content_hash": binding["content_hash"] if binding else None,
        "binding_status": binding_status,
        "scope": payload.context_scope,
        "units": reader_units,
        "selected_quote": (payload.selected_quote or None),
    }
    chat_goal = goal or SimpleNamespace(
        title="学习答疑", motivation="", application_context="", current_level="", time_budget=""
    )
    # 让 token 日志 / 训练样本能关联到目标、教程与章节
    ai.goal_id = payload.goal_id
    ai.tutorial_id = binding["artifact_id"] if binding else payload.tutorial_id
    ai.section_id = payload.section_id or (payload.context_units[0].unit_id if payload.context_units else None)
    ai.task_id = payload.task_id
    _bind_chat_role(ai)
    data = None
    for attempt in (1, 2):
        try:
            data = ai.chat(chat_goal, payload.question, context, attempt=attempt)
            break
        except AIServiceError as exc:
            # A known, retryable failure has a definite provider response. One
            # bounded retry improves ordinary rate-limit/transient 5xx/format
            # failures without retrying ambiguous transport outcomes.
            if attempt == 1 and exc.retryable and not exc.outcome_unknown:
                continue
            raise
    if data is None:
        raise RuntimeError("reader chat produced no result")

    message_section_id = payload.section_id or (
        payload.context_units[0].unit_id if payload.context_units else None
    )
    message_tutorial_id = binding["artifact_id"] if binding else payload.tutorial_id
    message_artifact_id = binding["artifact_id"] if binding else None
    message_version_id = binding["version_id"] if binding else None
    message_content_hash = binding["content_hash"] if binding else None
    user_msg = ChatMessage(
        goal_id=payload.goal_id,
        tutorial_id=message_tutorial_id,
        task_id=payload.task_id,
        section_id=message_section_id,
        artifact_id=message_artifact_id,
        version_id=message_version_id,
        content_hash=message_content_hash,
        binding_status=binding_status,
        role="user",
        content=payload.question,
    )
    db.add(user_msg)
    assistant_msg = ChatMessage(
        goal_id=payload.goal_id,
        tutorial_id=message_tutorial_id,
        task_id=payload.task_id,
        section_id=message_section_id,
        artifact_id=message_artifact_id,
        version_id=message_version_id,
        content_hash=message_content_hash,
        binding_status=binding_status,
        role="assistant",
        content=str(data.get("answer", "")),
    )
    db.add(assistant_msg)
    db.flush()
    response = {
        "user": {
            "id": user_msg.id, "role": "user", "content": user_msg.content,
            "created_at": user_msg.created_at, "demo": ai.is_demo,
            "artifact_id": message_artifact_id, "version_id": message_version_id,
            "content_hash": message_content_hash, "binding_status": binding_status,
        },
        "assistant": {
            "id": assistant_msg.id, "role": "assistant", "content": assistant_msg.content,
            "created_at": assistant_msg.created_at, "demo": ai.is_demo,
            "artifact_id": message_artifact_id, "version_id": message_version_id,
            "content_hash": message_content_hash, "binding_status": binding_status,
        },
        "demo": ai.is_demo,
        "model_call": None if ai.is_demo else {
            "provider": "openai-compatible",
            "model": ai.provider.model if ai.provider else "",
            "profile_id": getattr(ai, "role_profile_id", None),
            "workflow_role": "chat",
            "usage": dict(ai.usage_last),
        },
    }
    if key is not None and request_hash is not None:
        db.add(PropositionConfig(
            id=_receipt_id(key),
            settings_json=v2_dump({
                "request_hash": request_hash,
                "response": response,
                "action_kind": "reader_chat",
            }),
        ))
    db.commit()
    return response


def chat(db: Session, payload, ai: AIService, key: str | None = None) -> dict:
    if key is None:
        return _chat_once(db, payload, ai, None, None)
    request_hash = _request_hash(payload)
    with _chat_key_lock(key):
        prior = db.get(PropositionConfig, _receipt_id(key))
        if prior is not None:
            saved = v2_load(prior.settings_json)
            if saved.get("request_hash") != request_hash:
                raise DomainError("IDEMPOTENCY_CONFLICT")
            response = saved.get("response")
            if not isinstance(response, dict):
                raise DomainError("IDEMPOTENCY_CONFLICT")
            return response
        return _chat_once(db, payload, ai, key, request_hash)
