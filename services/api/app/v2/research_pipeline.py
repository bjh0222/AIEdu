"""Run-level local-first research orchestration for knowledge needs.

The pipeline never sends raw user input or task material to public indexes.
External requests use only ``KnowledgeNeed.public_query_hint`` after a local
privacy preflight. Evidence gaps are represented in reports; unknown calls,
cancellation, lease loss, actual private-data transmission and database failures
remain hard failures.
"""
from __future__ import annotations

from copy import deepcopy
import inspect
import re
import unicodedata
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from . import public_sources
from .contracts import DomainError, digest, sha
from .research_reports import (
    build_bundle,
    build_report,
    hit_from_raw,
    registration_with_report,
    report_from_existing,
    report_hash,
    suffices,
)


DEFAULT_SEARCH_INDEXES = ("crossref", "openalex")
DEFAULT_CANDIDATE_LIMIT = 3
DEFAULT_MAX_READS_PER_NEED = 1
_HARD_GUARD_PARTS = (
    "UNKNOWN_CALL",
    "TOKEN_BUDGET_USAGE_UNKNOWN",
    "CANCEL",
    "LEASE",
    "DATABASE",
    "INTEGRITY",
    "AUTHORIZATION",
    "UNAUTHORIZED",
    "FORBIDDEN",
    "PERMISSION",
    "PRIVATE_DATA_SENT",
    "SENSITIVE_DATA_SENT",
    "EXFILTRAT",
)
_DEGRADABLE_EXTERNAL_CODES = {
    "SEARCH_QUERY_INVALID",
    "SEARCH_QUERY_PRIVATE_DATA",
    "GENERATION_TOOL_LIMIT_OR_OUTPUT_INVALID",
}


def _hard_guard(code: str) -> bool:
    upper = str(code).upper()
    return any(part in upper for part in _HARD_GUARD_PARTS)


def _degradable_external(code: str) -> bool:
    upper = str(code).upper()
    return upper.startswith("PUBLIC_SOURCE_") or upper in _DEGRADABLE_EXTERNAL_CODES


def _gap(code: str, message: str, need: Any, *, severity: str = "limitation",
         attempted_actions: Sequence[str] = ()) -> dict:
    return {
        "code": code,
        "message": message,
        "severity": severity,
        "field_paths": [need.field_path],
        "attempted_actions": list(attempted_actions),
    }


def _normalized(value: Any) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold()


def _query_terms(*values: Any) -> list[str]:
    text = " ".join(_normalized(value) for value in values if value)
    result = []
    for token in re.findall(r"[a-z0-9][a-z0-9_+.-]*|[\u3400-\u9fff]+", text):
        if token not in result:
            result.append(token)
        if "\u3400" <= token[0] <= "\u9fff" and len(token) > 2:
            for index in range(len(token) - 1):
                bigram = token[index:index + 2]
                if bigram not in result:
                    result.append(bigram)
    return [token for token in result if len(token) >= 2][:32]


def _best_quote(text: Any, terms: Sequence[str], limit: int = 1600) -> str:
    if not isinstance(text, str) or not text.strip():
        return ""
    normalized = _normalized(text)
    positions = [normalized.find(term) for term in terms]
    positions = [position for position in positions if position >= 0]
    if not positions:
        return ""
    position = min(positions)
    start = max(0, position - 220)
    end = min(len(text), position + limit - 220)
    while start > 0 and text[start - 1] not in "\n。！？.!?":
        start -= 1
        if position - start >= 300:
            break
    while end < len(text) and text[end] not in "\n。！？.!?":
        end += 1
        if end - position >= limit:
            break
    quote = text[start:end].strip()
    return quote[:limit].strip()


_CLAIM_STATEMENT_LIMIT = 800


def _evidence_payload(*, source_id: str, quote: str, evidence_level: str, locator: str) -> dict:
    return {
        "evidence_id": "evidence:" + digest({
            "source_id": source_id, "quote": quote, "locator": locator,
        })[:24],
        "source_id": source_id,
        "quote": quote,
        "quote_hash": sha(quote),
        "locator": locator,
        "evidence_level": evidence_level,
        "status": "candidate",
    }


def _material_rows(materials: Sequence[Mapping[str, Any]] | None) -> list[dict]:
    rows = []
    for material in materials or []:
        if not isinstance(material, Mapping):
            continue
        text = material.get("text") or material.get("body") or material.get("content")
        source_id = str(material.get("source_id") or material.get("id") or "").strip()
        if not source_id or not isinstance(text, str) or not text.strip():
            continue
        rows.append({
            "source_id": source_id,
            "source_kind": str(material.get("source_kind") or "user_file"),
            "title": str(material.get("title") or material.get("filename") or ""),
            "publisher": str(material.get("publisher") or ""),
            "license": str(material.get("license") or "user_provided_task_scope"),
            "raw_hash": str(material.get("raw_hash") or ""),
            "text_hash": str(material.get("text_hash") or material.get("source_hash") or sha(text)),
            "text": text,
        })
    return rows


def search_task_materials(need: Any, materials: Sequence[Mapping[str, Any]]) -> list[dict]:
    terms = _query_terms(need.question, need.field_path)
    hits = []
    for material in _material_rows(materials):
        quote = _best_quote(material["text"], terms)
        if not quote:
            continue
        raw = {
            "source_id": material["source_id"],
            "source_kind": material["source_kind"],
            "title": material["title"],
            "publisher": material["publisher"],
            "license": material["license"],
            "raw_hash": material["raw_hash"],
            "text_hash": material["text_hash"],
            "access_level": "full_text",
            "evidence_level": "full_text",
            "quote": quote,
            "statement": quote,
            "field_paths": [need.field_path],
            "scope": need.scope,
            "conditions": [],
            "limitations": ["Bound to a task-local user material; no professional verification."],
            "confidence": "medium",
            "locator": f"chars:{material['text'].find(quote)}:{material['text'].find(quote) + len(quote)}",
        }
        hit = hit_from_raw(raw, need, default_source_kind="user_file")
        if hit:
            hits.append(hit)
    return hits


def _invoke_kb(function, kwargs: dict, *, commit: bool = False):
    """Call a lazily imported KB service while tolerating optional session parameters."""
    parameters = inspect.signature(function).parameters
    accepts_kwargs = any(item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values())
    filtered = kwargs if accepts_kwargs else {key: value for key, value in kwargs.items() if key in parameters}
    needs_session = "db" in parameters or "session" in parameters
    if not needs_session:
        return function(**filtered)
    from ..db import SessionLocal
    with SessionLocal() as db:
        if "db" in parameters:
            filtered["db"] = db
        if "session" in parameters:
            filtered["session"] = db
        result = function(**filtered)
        if commit:
            db.commit()
        return result


def _default_search_knowledge(need: Any, *, domain_keys: Sequence[str], scenes: Sequence[str], limit: int):
    from .knowledge_base import search_knowledge
    return _invoke_kb(search_knowledge, {
        "query": need.question,
        "field_path": need.field_path,
        "field_paths": [need.field_path],
        "domain_keys": list(domain_keys),
        "scenes": list(scenes),
        "statuses": ["active"],
        "latest_only": True,
        "include_legacy": False,
        "limit": limit,
    })

def _knowledge_rows(value: Any) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        value = value.get("items") or value.get("results") or value.get("hits") or value.get("assets") or []
    return [row for row in value or [] if isinstance(row, Mapping)]


def _normalize_knowledge_hits(rows: Iterable[Mapping[str, Any]], need: Any) -> list[dict]:
    hits = []
    for row in rows:
        hit = hit_from_raw(row, need, default_source_kind="local_source")
        if hit and (not hit["field_paths"] or need.field_path in hit["field_paths"]):
            hits.append(hit)
    return hits


def _abstract_text(candidate: Mapping[str, Any]) -> str:
    if isinstance(candidate.get("abstract"), str):
        return candidate["abstract"]
    inverted = candidate.get("abstract_inverted_index")
    if not isinstance(inverted, Mapping):
        return ""
    positions = []
    for word, offsets in inverted.items():
        if not isinstance(word, str) or not isinstance(offsets, list):
            continue
        for offset in offsets:
            if isinstance(offset, int) and offset >= 0:
                positions.append((offset, word))
    return " ".join(word for _, word in sorted(positions))


def _candidate_hit(candidate: Mapping[str, Any], need: Any, terms: Sequence[str], index: str) -> dict | None:
    title = str(candidate.get("title") or "").strip()
    abstract = _abstract_text(candidate).strip()
    quote = (abstract or title).strip()[:_CLAIM_STATEMENT_LIMIT]
    if not quote:
        return None
    statement = quote
    urls = [candidate.get("url"), *(candidate.get("open_urls") or [])]
    url = next((item for item in urls if isinstance(item, str) and item.startswith("https://")), "")
    candidate_identity = str(candidate.get("candidate_id") or candidate.get("doi") or digest(candidate))
    level = "abstract" if abstract else "metadata"
    source_id = "public:" + digest({"index": index, "candidate_id": candidate_identity})[:24]
    raw = {
        "source_id": source_id,
        "source_kind": "paper",
        "title": title,
        "url": url,
        "publisher": str(candidate.get("publisher") or ""),
        "license": str(candidate.get("license") or ""),
        "raw_hash": str(candidate.get("metadata_hash") or ""),
        "text_hash": sha(quote),
        "access_level": level,
        "evidence_level": level,
        "evidence": _evidence_payload(
            source_id=source_id, quote=quote, evidence_level=level,
            locator=f"index:{index}:candidate:{candidate_identity}",
        ),
        "statement": statement,
        "field_paths": [need.field_path],
        "scope": need.scope,
        "limitations": ["Index metadata/abstract only; not full-text or professional verification."],
        "confidence": "low",
    }
    return hit_from_raw(raw, need, default_source_kind="paper")


def _candidate_urls(candidate: Mapping[str, Any]) -> list[str]:
    urls = [candidate.get("url"), *(candidate.get("open_urls") or [])]
    result = []
    for url in urls:
        if not isinstance(url, str) or not url.startswith("https://") or url.lower().split("?", 1)[0].endswith(".pdf"):
            continue
        if url not in result:
            result.append(url)
    return result


def _read_hit(result: Mapping[str, Any], need: Any, terms: Sequence[str], *, source_kind: str = "web_page") -> dict | None:
    text = result.get("text") if isinstance(result.get("text"), str) else ""
    quote = _best_quote(text, terms, limit=_CLAIM_STATEMENT_LIMIT)
    if not quote:
        return None
    host = urlsplit(str(result.get("final_url") or result.get("url") or "")).hostname or ""
    source_id = str(result.get("source_id") or "")
    char_start = text.find(quote)
    if char_start < 0:
        return None
    byte_start = len(text[:char_start].encode("utf-8"))
    locator = f"utf8:{byte_start}:{byte_start + len(quote.encode('utf-8'))}"
    raw = {
        "source_id": source_id,
        "source_kind": source_kind,
        "title": host,
        "url": str(result.get("url") or ""),
        "publisher": host,
        "license": "",
        "raw_hash": str(result.get("source_hash") or ""),
        "text_hash": str(result.get("text_hash") or ""),
        "access_level": "full_text",
        "evidence_level": "full_text",
        "claim_type": "quotation",
        "evidence": _evidence_payload(
            source_id=source_id, quote=quote, evidence_level="full_text", locator=locator,
        ),
        "statement": quote,
        "field_paths": [need.field_path],
        "scope": need.scope,
        "limitations": ["Extracted from a public page; not professionally verified."],
        "confidence": "high",
        "locator": locator,
    }
    return hit_from_raw(raw, need, default_source_kind=source_kind)


def _failure_trace(exc: DomainError, phase: str) -> dict:
    return {"phase": phase, "reason": exc.code, "sent": False}


def _resolve_external_research(need: Any, existing_hits: Sequence[dict], *, transport=None,
                               search_indexes: Sequence[str] = DEFAULT_SEARCH_INDEXES,
                               candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
                               max_reads: int = DEFAULT_MAX_READS_PER_NEED) -> tuple[list[dict], dict, list[dict]]:
    hint = str(need.public_query_hint or "").strip()
    hits, failures, gaps = [], [], []
    indexes, queries = [], []
    attempted = False
    if not hint:
        gaps.append(_gap("RESEARCH_PUBLIC_QUERY_MISSING", "The knowledge need has no public query hint.", need))
        return hits, {
            "local_queried": True, "external_enabled": True, "external_attempted": False,
            "queries": [], "indexes": [], "failures": [],
        }, gaps

    terms = _query_terms(hint, need.question, need.field_path)
    if hint.lower().startswith(("https://", "http://")):
        attempted = True
        try:
            public_sources.validate_url(hint, resolve=False)
            result = public_sources.read_source(hint, transport=transport)
        except DomainError as exc:
            if _hard_guard(exc.code):
                raise
            if not _degradable_external(exc.code):
                raise
            gaps.append(_gap(exc.code, "The public URL could not be read safely.", need))
            failures.append(_failure_trace(exc, "direct_url"))
            result = None
        if isinstance(result, Mapping):
            if result.get("status") == "ok":
                hit = _read_hit(result, need, terms)
                if hit:
                    hits.append(hit)
            else:
                reason = str(result.get("reason") or "PUBLIC_SOURCE_UNAVAILABLE")
                failures.append({"phase": "direct_url", "reason": reason, "http_status": result.get("http_status")})
                gaps.append(_gap(reason, "The public URL did not yield readable text.", need))
        return hits, {
            "local_queried": True, "external_enabled": True, "external_attempted": True,
            "queries": [], "indexes": ["direct_url"], "failures": failures,
        }, gaps

    try:
        query = public_sources.validate_public_query(hint)
    except DomainError as exc:
        if _hard_guard(exc.code):
            raise
        if exc.code == "PUBLIC_SOURCE_QUERY_PRIVATE_DATA":
            gaps.append(_gap("RESEARCH_PRIVATE_QUERY_BLOCKED",
                             "The derived public query contained private-looking data and was not sent.", need,
                             severity="warning", attempted_actions=["privacy_preflight"]))
            failures.append(_failure_trace(exc, "privacy_preflight"))
            return hits, {
                "local_queried": True, "external_enabled": True, "external_attempted": False,
                "queries": [], "indexes": [], "failures": failures,
            }, gaps
        gaps.append(_gap(exc.code, "The public query did not pass validation and was not sent.", need))
        failures.append(_failure_trace(exc, "query_preflight"))
        return hits, {
            "local_queried": True, "external_enabled": True, "external_attempted": False,
            "queries": [], "indexes": [], "failures": failures,
        }, gaps

    queries.append(query)
    candidates = []
    for index in search_indexes:
        attempted = True
        indexes.append(index)
        try:
            result = public_sources.search_sources(
                query, index=index, transport=transport, limit=candidate_limit,
            )
        except DomainError as exc:
            if _hard_guard(exc.code):
                raise
            if not _degradable_external(exc.code):
                raise
            failures.append(_failure_trace(exc, f"index:{index}"))
            gaps.append(_gap(exc.code, f"The {index} public index could not be queried.", need))
            continue
        if not isinstance(result, Mapping) or result.get("status") != "ok":
            reason = str((result or {}).get("reason") or "PUBLIC_SOURCE_INDEX_UNAVAILABLE")
            failures.append({"phase": f"index:{index}", "reason": reason,
                             "http_status": (result or {}).get("http_status")})
            gaps.append(_gap(reason, f"The {index} public index did not return usable results.", need))
            continue
        candidates.extend(result.get("candidates") or [])

    unique_candidates, seen = [], set()
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        identity = str(candidate.get("candidate_id") or candidate.get("doi") or digest(candidate))
        if identity in seen:
            continue
        seen.add(identity)
        unique_candidates.append(candidate)

    for candidate in unique_candidates:
        hit = _candidate_hit(candidate, need, terms, str(candidate.get("index") or "academic_index"))
        if hit:
            hits.append(hit)
    if not unique_candidates:
        gaps.append(_gap("RESEARCH_EXTERNAL_NO_RESULTS",
                         "External indexes returned no relevant public candidates.", need))

    reads = 0
    if not suffices(list(existing_hits) + hits, need):
        for candidate in unique_candidates:
            if reads >= max_reads:
                break
            for url in _candidate_urls(candidate):
                reads += 1
                try:
                    public_sources.validate_url(url, resolve=False)
                    result = public_sources.read_source(url, transport=transport)
                except DomainError as exc:
                    if _hard_guard(exc.code):
                        raise
                    if not _degradable_external(exc.code):
                        raise
                    failures.append(_failure_trace(exc, "candidate_read"))
                    gaps.append(_gap(exc.code, "A public candidate URL could not be read safely.", need))
                    break
                if isinstance(result, Mapping) and result.get("status") == "ok":
                    hit = _read_hit(result, need, terms)
                    if hit:
                        hits.append(hit)
                        break
                else:
                    reason = str((result or {}).get("reason") or "PUBLIC_SOURCE_UNAVAILABLE")
                    failures.append({"phase": "candidate_read", "reason": reason,
                                     "http_status": (result or {}).get("http_status")})
                    gaps.append(_gap(reason, "A public candidate URL did not yield readable text.", need))
                if reads >= max_reads:
                    break

    return hits, {
        "local_queried": True,
        "external_enabled": True,
        "external_attempted": attempted,
        "queries": queries,
        "indexes": indexes,
        "failures": failures,
    }, gaps


def _load_task_materials(state: Mapping[str, Any], supplied: Sequence[Mapping[str, Any]] | None) -> list[dict]:
    if supplied is not None:
        return list(supplied)
    context = state.get("context") if isinstance(state.get("context"), Mapping) else {}
    if not context.get("material_ids"):
        return []
    from .rubric_research import selected_materials
    return selected_materials(state)


def _needs_from_input(knowledge_needs: Sequence[Any] | None, state: Mapping[str, Any]) -> list[Any]:
    from .research_contracts import KnowledgeNeed
    raw = knowledge_needs
    if raw is None:
        contract = state.get("task_contract") if isinstance(state.get("task_contract"), Mapping) else {}
        if not contract:
            context = state.get("context") if isinstance(state.get("context"), Mapping) else {}
            contract = context.get("task_contract") if isinstance(context.get("task_contract"), Mapping) else {}
        raw = (contract.get("knowledge_need_map") or state.get("knowledge_needs")
               or state.get("context", {}).get("knowledge_needs") or [])
    needs = [value if isinstance(value, KnowledgeNeed) else KnowledgeNeed.model_validate(value)
             for value in raw or []]
    ids = [need.need_id for need in needs]
    if len(ids) != len(set(ids)):
        raise DomainError("RESEARCH_KNOWLEDGE_NEED_DUPLICATE", 422)
    if len({need.field_path + "\0" + need.binding_id for need in needs}) != len(needs):
        raise DomainError("RESEARCH_KNOWLEDGE_NEED_DUPLICATE", 422)
    return needs


def _existing_reports(values: Sequence[Mapping[str, Any] | Any] | None) -> dict[str, Any]:
    result = {}
    for value in values or []:
        report = report_from_existing(value)
        if report.need_id in result:
            raise DomainError("RESEARCH_REPORT_CACHE_DUPLICATE", 422)
        result[report.need_id] = report
    return result


def _default_register_research_report(report: dict, *, domain_keys=None, scenes=None):
    from .knowledge_base import register_research_report
    parameters = inspect.signature(register_research_report).parameters
    argument = "report" if "report" in parameters or any(item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values()) else (
        "report_data" if "report_data" in parameters else "payload"
    )
    return _invoke_kb(
        register_research_report,
        {argument: report, "domain_keys": list(domain_keys or []), "scenes": list(scenes or [])},
        commit=True,
    )


def _call_report_registration(function, *, report, domain_keys, scenes):
    parameters = inspect.signature(function).parameters
    accepts_kwargs = any(item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values())
    kwargs = {"report": report}
    if accepts_kwargs or "domain_keys" in parameters:
        kwargs["domain_keys"] = list(domain_keys)
    if accepts_kwargs or "scenes" in parameters:
        kwargs["scenes"] = list(scenes)
    return function(**kwargs)


def _registration_summary(reports: Sequence[Any]) -> dict:
    statuses = [report.registration.status for report in reports]
    if not statuses or all(status == "not_required" for status in statuses):
        status = "not_required"
    elif all(status == "registered" for status in statuses):
        status = "registered"
    elif any(status == "failed" for status in statuses):
        status = "failed"
    else:
        status = "pending"
    return {
        "status": status,
        "report_ids": [report.report_id for report in reports],
        "source_ids": sorted({source_id for report in reports for source_id in report.registration.source_ids}),
        "evidence_ids": sorted({evidence_id for report in reports for evidence_id in report.registration.evidence_ids}),
        "accepted_claim_count": sum(report.quality_audit.accepted_count for report in reports),
        "rejected_claim_count": sum(report.quality_audit.rejected_count for report in reports),
    }


def run_research_pipeline(run_id: str, worker: str, epoch: int, state: Mapping[str, Any], *,
                          knowledge_needs: Sequence[Any] | None = None,
                          task_id: str = "",
                          existing_reports: Sequence[Mapping[str, Any] | Any] | None = None,
                          materials: Sequence[Mapping[str, Any]] | None = None,
                          external_enabled: bool | None = None,
                          transport=None,
                          search_indexes: Sequence[str] = DEFAULT_SEARCH_INDEXES,
                          candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
                          max_reads_per_need: int = DEFAULT_MAX_READS_PER_NEED,
                          register: bool = True,
                          knowledge_search: Callable[..., Any] | None = None,
                          report_registration: Callable[..., Any] | None = None,
                          provider_factory=None) -> dict:
    """Resolve all knowledge needs and return reports plus the sanitized bundle.

    ``provider_factory`` is accepted for worker call-site compatibility. This
    stage makes no model call; external work is limited to validated public
    indexes and direct public URL reads.
    """
    if not isinstance(state, Mapping):
        raise TypeError("state must be a mapping")
    if not isinstance(run_id, str) or not run_id:
        raise DomainError("RESEARCH_RUN_ID_INVALID", 422)
    if not isinstance(worker, str) or not worker:
        raise DomainError("RESEARCH_WORKER_INVALID", 422)
    if type(epoch) is not int or epoch < 0:
        raise DomainError("RESEARCH_EPOCH_INVALID", 422)

    context = state.get("context") if isinstance(state.get("context"), Mapping) else {}
    resolved_task_id = task_id or str(state.get("goal_id") or context.get("task_id") or "")
    request = context.get("research_request") if isinstance(context.get("research_request"), Mapping) else {}
    if external_enabled is None:
        resolved_external = request.get("enabled") is True
    elif type(external_enabled) is bool:
        resolved_external = external_enabled
    else:
        raise DomainError("RESEARCH_REQUEST_INVALID", 422)

    domain_keys = [str(value) for value in ([context.get("domain_key")] if context.get("domain_key") else [])]
    scenes = [str(context.get("scene"))] if context.get("scene") else []
    needs = _needs_from_input(knowledge_needs, state)
    materials_value = _load_task_materials(state, materials)
    cached = _existing_reports(existing_reports)
    search = knowledge_search or _default_search_knowledge
    register_report = report_registration or _default_register_research_report

    reports = []
    for need in needs:
        cached_report = cached.get(need.need_id)
        if cached_report is not None:
            if ((cached_report.task_id and resolved_task_id and cached_report.task_id != resolved_task_id)
                    or (cached_report.run_id and cached_report.run_id != run_id)):
                cached_report = None
            elif cached_report.report_hash != report_hash(cached_report):
                raise DomainError("RESEARCH_REPORT_CACHE_INVALID", 409, report_id=cached_report.report_id)
        if cached_report is not None:
            report = cached_report
        else:
            local_hits = search_task_materials(need, materials_value)
            kb_rows = search(
                need,
                domain_keys=domain_keys,
                scenes=scenes,
                limit=max(1, min(20, candidate_limit * 4)),
            )
            local_hits.extend(_normalize_knowledge_hits(_knowledge_rows(kb_rows), need))
            local_trace = {
                "local_queried": True,
                "external_enabled": resolved_external,
                "external_attempted": False,
                "queries": [],
                "indexes": ["task_materials", "knowledge_base"],
                "failures": [],
            }
            gaps = []
            if suffices(local_hits, need):
                report = build_report(
                    task_id=resolved_task_id, run_id=run_id, need=need,
                    hits=local_hits, trace=local_trace, gaps=gaps,
                )
            elif not resolved_external:
                gaps.append(_gap("RESEARCH_EXTERNAL_DISABLED",
                                 "Local evidence was insufficient and online research is disabled.", need))
                report = build_report(
                    task_id=resolved_task_id, run_id=run_id, need=need,
                    hits=local_hits, trace=local_trace, gaps=gaps,
                )
            else:
                external_hits, external_trace, external_gaps = _resolve_external_research(
                    need,
                    local_hits,
                    transport=transport,
                    search_indexes=search_indexes,
                    candidate_limit=candidate_limit,
                    max_reads=max_reads_per_need,
                )
                external_trace["indexes"] = list(dict.fromkeys([
                    "task_materials", "knowledge_base", *external_trace.get("indexes", []),
                ]))
                report = build_report(
                    task_id=resolved_task_id, run_id=run_id, need=need,
                    hits=[*local_hits, *external_hits],
                    trace=external_trace,
                    gaps=[*gaps, *external_gaps],
                )

        if register and report.registration.status != "registered":
            try:
                registered = _call_report_registration(
                    register_report,
                    report=deepcopy(report.model_dump(mode="json")),
                    domain_keys=domain_keys,
                    scenes=scenes,
                )
            except DomainError:
                raise
            report = registration_with_report(report, registered)
            if report.registration.status == "failed":
                raise DomainError("KNOWLEDGE_REGISTRATION_FAILED", 409, report_id=report.report_id)
        elif not register and report.registration.status not in {"registered", "failed"}:
            report = report.model_copy(update={"registration": report.registration.model_copy(update={"status": "not_required"})})
        reports.append(report)

    bundle = build_bundle(reports)
    return {
        "research_pipeline_version": "knowledge-need-local-first.v1",
        "reports": [report.model_dump(mode="json") for report in reports],
        "bundle": bundle.model_dump(mode="json"),
        "registration": _registration_summary(reports),
        "research_limitations": list(bundle.limitations),
    }


def run_knowledge_research(run_id: str, worker: str, epoch: int, provider_factory=None) -> dict:
    """Worker entrypoint: resolve needs, register reports and freeze the A1 bundle."""
    from ..db import SessionLocal
    from .runtime import dump, fence, job, load, write

    with SessionLocal() as db:
        obj = job(db, run_id)
        task_id = obj.goal_id
        state = load(obj.state_json)
    result = run_research_pipeline(
        run_id, worker, epoch, state,
        task_id=task_id,
        existing_reports=state.get("research_reports"),
        provider_factory=provider_factory,
    )
    reports = result["reports"]
    statuses = {report.get("answer_status") for report in reports}
    if not reports:
        research_status = "not_needed"
    elif statuses <= {"answered"}:
        research_status = "completed"
    else:
        research_status = "partial"
    with write() as db:
        obj = job(db, run_id)
        fence(obj, worker, epoch)
        current = load(obj.state_json)
        current["research_reports"] = reports
        current["research_bundle"] = result["bundle"]
        current["research_registration"] = result["registration"]
        current["research_limitations"] = result["research_limitations"]
        current["research_binding_frozen"] = True
        current["research_result"] = {
            "schema_version": "aiedu.research-result.v3",
            "status": research_status,
            "research_mode": "knowledge_need_local_first",
            "report_count": len(reports),
            "calibration_status": "not_calibrated",
            "professional_certification": "not_calibrated",
        }
        current.setdefault("stages", {})["researching"] = "done"
        obj.state_json, obj.state_revision = dump(current), obj.state_revision + 1
    return result


__all__ = [
    "DEFAULT_SEARCH_INDEXES",
    "run_knowledge_research",
    "run_research_pipeline",
    "search_task_materials",
]
