"""Deterministic Research Report and A1 Bundle construction.

The report layer keeps bounded, traceable evidence references. The A1 bundle is
deliberately narrower: it carries claim statements, gaps and limitations but no
raw page text, URLs, source lists or evidence quotations.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from html import unescape
import re
import unicodedata
from typing import Any, Iterable, Mapping, Sequence

from .contracts import digest, sha
from .knowledge_quality import assess_claim_quality
from .research_contracts import (
    RESEARCH_BUNDLE_VERSION,
    RESEARCH_REPORT_VERSION,
    ResearchBundle,
    ResearchClaim,
    ResearchConflict,
    ResearchEvidenceRef,
    ResearchGap,
    ResearchQualityAudit,
    ResearchRegistration,
    ResearchReport,
    ResearchSearchTrace,
    ResearchSourceRef,
)


EVIDENCE_LEVELS = ("metadata", "abstract", "partial_text", "full_text", "official_document")
_LEVEL_RANK = {level: index for index, level in enumerate(EVIDENCE_LEVELS)}
_PRIMARY_SOURCE_KINDS = {
    "official", "official_document", "paper", "primary", "primary_source",
    "local_source", "user_file",
}
_QUOTE_LIMIT = 1600
_STATEMENT_LIMIT = 1200
_ANSWER_LIMIT = 6000


def _text(value: Any, limit: int | None = None) -> str:
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).strip()
    if limit is not None:
        value = value[:limit]
    return value


def _normalized(value: Any) -> str:
    return _text(value).casefold()


def _list_text(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple, set)) and not hasattr(value, "__iter__"):
        return []
    result = []
    for item in value:
        text = _text(item)
        if text and text not in result:
            result.append(text)
    return result


def _plain_statement(value: Any, limit: int = _STATEMENT_LIMIT) -> str:
    text = _text(value, limit * 2)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _strip_urls(value: Any) -> str:
    return re.sub(r"https?://\S+", "[url removed]", _text(value))


def _scope_compatible(hit_scope: Any, need_scope: Any) -> bool:
    left, right = _normalized(hit_scope), _normalized(need_scope)
    if not left or not right:
        return True
    if left in {"all", "general", "global", "task"} or right in {"all", "general", "global", "task"}:
        return True
    return left in right or right in left


def normalize_evidence_level(value: Any) -> str:
    text = _text(value).lower()
    aliases = {
        "": "metadata",
        "metadata": "metadata",
        "metadata_api": "metadata",
        "abstract": "abstract",
        "partial_text": "partial_text",
        "full_text": "full_text",
        "selected_html_or_text_page": "full_text",
        "official_document": "official_document",
        "official": "official_document",
    }
    if text not in aliases:
        raise ValueError(f"unsupported evidence level: {value!r}")
    return aliases[text]


def _confidence(value: Any) -> str:
    text = _text(value).lower()
    return text if text in {"high", "medium", "low", "unknown"} else "unknown"


def _evidence_status(value: Any, conflicted: bool = False) -> str:
    if conflicted:
        return "conflicted"
    return value if value in {"candidate", "supported", "conflicted"} else "candidate"


def _source_ref(raw: Mapping[str, Any] | ResearchSourceRef | None) -> ResearchSourceRef | None:
    if isinstance(raw, ResearchSourceRef):
        return raw
    if not isinstance(raw, Mapping):
        return None
    source_id = _text(raw.get("source_id"), 240)
    if not source_id:
        return None
    return ResearchSourceRef(
        source_id=source_id,
        source_kind=_text(raw.get("source_kind"), 80),
        title=_text(raw.get("title"), 500),
        url=_text(raw.get("url"), 2048),
        publisher=_text(raw.get("publisher"), 300),
        access_level=_text(raw.get("access_level"), 80),
        license=_text(raw.get("license"), 400),
        raw_hash=_text(raw.get("raw_hash"), 64),
        text_hash=_text(raw.get("text_hash"), 64),
    )


def _evidence_ref(raw: Mapping[str, Any] | ResearchEvidenceRef | None, source_id: str,
                  level: str, conflicted: bool, fallback: Mapping[str, Any]) -> ResearchEvidenceRef:
    if isinstance(raw, ResearchEvidenceRef):
        evidence_id = raw.evidence_id
        quote = raw.quote[:_QUOTE_LIMIT]
        quote_hash = raw.quote_hash or (sha(quote) if quote else "")
        locator = _text(raw.locator, 500)
        status = _evidence_status(raw.status, conflicted)
    else:
        raw = raw if isinstance(raw, Mapping) else {}
        evidence_id = _text(raw.get("evidence_id"), 240)
        quote = raw["quote"][:_QUOTE_LIMIT] if isinstance(raw.get("quote"), str) else ""
        quote_hash = _text(raw.get("quote_hash"), 64) or (sha(quote) if quote else "")
        locator = _text(raw.get("locator"), 500)
        status = _evidence_status(raw.get("status"), conflicted)
    if not evidence_id:
        evidence_id = "evidence:" + digest({
            "source_id": source_id,
            "quote_hash": quote_hash,
            "statement": fallback.get("statement"),
            "scope": fallback.get("scope"),
        })[:24]
    return ResearchEvidenceRef(
        evidence_id=evidence_id,
        source_id=source_id,
        quote=quote,
        quote_hash=quote_hash,
        locator=locator,
        evidence_level=level,
        status=status,
    )


def hit_from_raw(raw: Mapping[str, Any], need: Any, *, default_source_kind: str = "unknown") -> dict | None:
    """Normalize one evidence hit without promoting it to a truth claim."""
    if not isinstance(raw, Mapping):
        return None
    source_raw = raw.get("source") or next(iter(raw.get("source_refs") or []), None)
    source = _source_ref(source_raw)
    if source is None:
        source_id = _text(raw.get("source_id"), 240)
        if source_id:
            source = ResearchSourceRef(
                source_id=source_id,
                source_kind=_text(raw.get("source_kind"), 80) or default_source_kind,
                title=_text(raw.get("source_title") or raw.get("title"), 500),
                url=_text(raw.get("source_url") or raw.get("url"), 2048),
                publisher=_text(raw.get("publisher"), 300),
                access_level=_text(raw.get("access_level"), 80),
                license=_text(raw.get("license"), 400),
                raw_hash=_text(raw.get("raw_hash"), 64),
                text_hash=_text(raw.get("text_hash"), 64),
            )
        else:
            return None
    if not source.source_kind:
        source = source.model_copy(update={"source_kind": default_source_kind})

    conflicted = bool(raw.get("conflicted") or raw.get("conflict_status") == "conflicted"
                      or raw.get("status") == "conflicted")
    try:
        level = normalize_evidence_level(raw.get("evidence_level") or raw.get("access_level")
                                         or source.access_level)
    except ValueError:
        return None
    statement = _plain_statement(raw.get("statement") or raw.get("claim") or raw.get("title"))
    evidence_raw = raw.get("evidence") or next(iter(raw.get("evidence_refs") or []), None)
    # Literal evidence is byte-sensitive. Never normalize an anchor with NFKC.
    if isinstance(evidence_raw, ResearchEvidenceRef):
        evidence_raw = evidence_raw.model_dump()
    nested = evidence_raw if isinstance(evidence_raw, Mapping) else {}
    keys = ("quote", "quote_hash", "locator", "evidence_id", "source_id")
    anchor_conflict = any(k in raw and k in nested and raw[k] != nested[k] for k in keys)
    evidence_raw = {k: raw[k] for k in keys if k in raw} | dict(nested)
    literal = evidence_raw.get("quote")
    if (anchor_conflict or evidence_raw.get("source_id", source.source_id) != source.source_id
            or (isinstance(literal, str) and (len(literal) > _QUOTE_LIMIT
                or (evidence_raw.get("quote_hash") and evidence_raw["quote_hash"] != sha(literal))))):
        conflicted = True
        raw = {**raw, "conflict_reason": "RESEARCH_EVIDENCE_ANCHOR_CONFLICT"}
    if not statement:
        evidence_quote = _text((evidence_raw or {}).get("quote") if isinstance(evidence_raw, Mapping) else "", _STATEMENT_LIMIT)
        statement = _plain_statement(evidence_quote)
    if not statement:
        statement = _plain_statement(raw.get("text"))
    if not statement:
        return None

    field_paths = _list_text(raw.get("field_paths") or raw.get("field_path"))
    field_path_matches = raw.get("field_path_matches") is not False
    if not field_paths and field_path_matches:
        field_paths = [need.field_path]
    evidence = _evidence_ref(evidence_raw, source.source_id, level, conflicted, {
        "statement": statement,
        "scope": raw.get("scope"),
    })
    return {
        "source": source,
        "evidence": evidence,
        "statement": statement,
        "field_paths": field_paths,
        "field_path_matches": field_path_matches,
        "claim_type": _text(raw.get("claim_type"), 80),
        "scope": _text(raw.get("scope")) or _text(getattr(need, "scope", "")),
        "conditions": _list_text(raw.get("conditions")),
        "limitations": _list_text(raw.get("limitations")),
        "confidence": _confidence(raw.get("confidence")),
        "conflict_refs": _list_text(raw.get("conflict_refs")),
        "conflicted": conflicted,
        "conflict_reason": _text(raw.get("conflict_reason")),
        "source_text": _text(raw.get("source_text"), None),
    }


def dedupe_hits(hits: Iterable[dict]) -> list[dict]:
    result, seen = [], set()
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        source = hit.get("source")
        evidence = hit.get("evidence")
        if not isinstance(source, ResearchSourceRef) or not isinstance(evidence, ResearchEvidenceRef):
            continue
        key = (
            source.source_id,
            evidence.quote_hash,
            digest(_plain_statement(hit.get("statement"))),
            digest(_list_text(hit.get("field_paths"))),
            _text(hit.get("scope")),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(hit)
    return result


def _bound_hits(hits: Sequence[dict], need: Any) -> list[dict]:
    return [
        hit for hit in hits
        if hit.get("field_path_matches") is not False
        and (not hit.get("field_paths") or need.field_path in hit["field_paths"])
        and _scope_compatible(hit.get("scope"), need.scope)
    ]


def _at_required_level(hit: dict, need: Any) -> bool:
    evidence = hit["evidence"]
    return _LEVEL_RANK[evidence.evidence_level] >= _LEVEL_RANK[need.required_evidence_level]


def _is_primary(hit: dict) -> bool:
    source = hit["source"]
    return source.source_kind in _PRIMARY_SOURCE_KINDS or hit["evidence"].evidence_level == "official_document"


def _is_official(hit: dict) -> bool:
    return (hit["source"].source_kind in {"official", "official_document"}
            or hit["evidence"].evidence_level == "official_document")


def suffices(hits: Sequence[dict], need: Any) -> bool:
    hits = [hit for hit in hits if not hit.get("conflicted") and hit["evidence"].status != "conflicted"]
    bound = [hit for hit in _bound_hits(hits, need) if _at_required_level(hit, need)]
    if need.sufficiency_rule == "best_available":
        return bool(_bound_hits(hits, need))
    if not bound:
        return False
    if need.sufficiency_rule == "one_official":
        return any(_is_official(hit) for hit in bound)
    if need.sufficiency_rule == "one_primary":
        return any(_is_primary(hit) for hit in bound)
    if need.sufficiency_rule == "one_primary_or_two_secondary":
        if any(_is_primary(hit) for hit in bound):
            return True
        return len({hit["source"].source_id for hit in bound if not _is_primary(hit)}) >= 2
    if need.sufficiency_rule == "two_independent":
        return len({hit["source"].source_id for hit in bound}) >= 2
    return False


def _claim_id(need: Any, hit: dict) -> str:
    return "claim:" + digest({
        "need_id": need.need_id,
        "source_id": hit["source"].source_id,
        "evidence_id": hit["evidence"].evidence_id,
        "statement": hit["statement"],
    })[:24]


def claims_from_hits(hits: Sequence[dict], need: Any) -> list[ResearchClaim]:
    claims, seen = [], set()
    for hit in dedupe_hits(hits):
        claim_id = _claim_id(need, hit)
        if claim_id in seen:
            continue
        seen.add(claim_id)
        field_paths = list(hit.get("field_paths") or [])
        if need.field_path in field_paths:
            field_paths = [need.field_path] + [path for path in field_paths if path != need.field_path]
        claims.append(ResearchClaim(
            claim_id=claim_id,
            statement=hit["statement"],
            claim_type=hit.get("claim_type") or _text(hit["evidence"].evidence_level),
            field_paths=field_paths,
            evidence_level=hit["evidence"].evidence_level,
            source_refs=[hit["source"]],
            evidence_refs=[hit["evidence"]],
            scope=_text(hit.get("scope")),
            conditions=_list_text(hit.get("conditions")),
            limitations=_list_text(hit.get("limitations")),
            confidence=_confidence(hit.get("confidence")),
            conflict_refs=_list_text(hit.get("conflict_refs")),
        ))
    return claims


def _conflicts_from_hits(hits: Sequence[dict], claims: Sequence[ResearchClaim], need: Any) -> list[ResearchConflict]:
    conflicted_claims = [claim for claim in claims if claim.evidence_refs and claim.evidence_refs[0].status == "conflicted"]
    if not conflicted_claims:
        return []
    reasons = _list_text([hit.get("conflict_reason") for hit in hits if hit.get("conflicted")])
    reason = reasons[0] if reasons else "Incompatible evidence was retained without choosing a winner."
    return [ResearchConflict(
        conflict_id="conflict:" + digest([need.need_id, [claim.claim_id for claim in conflicted_claims]])[:24],
        claim_ids=[claim.claim_id for claim in conflicted_claims],
        scope=need.scope,
        reason=reason,
        status="preserved",
    )]


def dedupe_gaps(gaps: Iterable[ResearchGap | Mapping[str, Any]]) -> list[ResearchGap]:
    result, seen = [], set()
    for gap in gaps:
        try:
            value = gap if isinstance(gap, ResearchGap) else ResearchGap.model_validate(gap)
        except Exception:
            continue
        key = (value.code, value.message, tuple(value.field_paths))
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def _gap(code: str, message: str, need: Any, *, severity: str = "limitation",
         attempted_actions: Sequence[str] = ()) -> ResearchGap:
    return ResearchGap(
        code=code,
        message=message,
        severity=severity if severity in {"info", "warning", "limitation"} else "limitation",
        field_paths=[need.field_path],
        attempted_actions=list(attempted_actions),
    )


def _report_core(report: ResearchReport) -> dict:
    value = report.model_dump(mode="json")
    for key in ("report_hash", "registration", "quality_audit", "created_at"):
        value.pop(key, None)
    return value


def report_hash(report: ResearchReport) -> str:
    return digest(_report_core(report))


def build_report(*, task_id: str, run_id: str, need: Any, hits: Sequence[dict],
                 trace: Mapping[str, Any], gaps: Iterable[ResearchGap | Mapping[str, Any]] = (),
                 created_at: str | None = None) -> ResearchReport:
    normalized_hits = dedupe_hits(hits)
    bound_hits = _bound_hits(normalized_hits, need)
    claims = claims_from_hits(bound_hits, need)
    conflicts = _conflicts_from_hits(bound_hits, claims, need)
    gap_values = list(dedupe_gaps(gaps))

    if conflicts:
        status = "conflicting"
        gap_values = dedupe_gaps([*gap_values, _gap(
            "RESEARCH_EVIDENCE_CONFLICT",
            "Conflicting evidence was retained; planning must stay conservative.",
            need,
            severity="warning",
        )])
    elif claims and suffices(normalized_hits, need):
        status = "answered"
    elif claims or bound_hits:
        status = "partial"
        gap_values = dedupe_gaps([*gap_values, _gap(
            "RESEARCH_EVIDENCE_INSUFFICIENT",
            "Available evidence did not meet the frozen sufficiency rule.",
            need,
        )])
    else:
        status = "no_relevant_evidence" if not normalized_hits else "insufficient"
        gap_values = dedupe_gaps([*gap_values, _gap(
            "RESEARCH_NO_RELEVANT_EVIDENCE",
            "No traceable evidence was bound to this knowledge need.",
            need,
        )])

    if not claims and status == "answered":
        status = "partial"
        gap_values = dedupe_gaps([*gap_values, _gap(
            "RESEARCH_REPORT_CONTRACT_INCOMPLETE",
            "The report could not provide a bound claim and was downgraded.",
            need,
        )])

    statements = []
    for claim in claims:
        if claim.statement not in statements:
            statements.append(claim.statement)
    answer = " | ".join(statements)[:_ANSWER_LIMIT]
    report = ResearchReport(
        contract_version=RESEARCH_REPORT_VERSION,
        report_id="report:" + digest({
            "task_id": task_id,
            "run_id": run_id,
            "need_id": need.need_id,
            "field_path": need.field_path,
            "question": need.question,
            "scope": need.scope,
        })[:24],
        task_id=task_id,
        run_id=run_id,
        need_id=need.need_id,
        binding_id=need.binding_id,
        field_path=need.field_path,
        question=need.question,
        scope=need.scope,
        answer=answer,
        answer_status=status,
        claims=claims,
        conflicts=conflicts,
        gaps=gap_values,
        search_trace=ResearchSearchTrace.model_validate(dict(trace)),
        registration=ResearchRegistration(status="not_required"),
        report_hash="",
        created_at=created_at or datetime.now(timezone.utc).isoformat(),
    )
    report = report.model_copy(update={"report_hash": report_hash(report)})
    return ResearchReport.model_validate(report.model_dump(mode="python"))


def _sanitize_claim(claim: ResearchClaim) -> ResearchClaim:
    source_refs = [ResearchSourceRef(
        source_id=source.source_id,
        source_kind=source.source_kind,
        title="",
        url="",
        publisher=_strip_urls(source.publisher),
        access_level=source.access_level,
        license=_strip_urls(source.license),
        raw_hash="",
        text_hash="",
    ) for source in claim.source_refs]
    evidence_refs = [ResearchEvidenceRef(
        evidence_id=evidence.evidence_id,
        source_id=evidence.source_id,
        quote="",
        quote_hash="",
        locator="",
        evidence_level=evidence.evidence_level,
        status=evidence.status,
    ) for evidence in claim.evidence_refs]
    return ResearchClaim(
        claim_id=claim.claim_id,
        statement=_strip_urls(claim.statement),
        claim_type=claim.claim_type,
        field_paths=list(claim.field_paths),
        evidence_level=claim.evidence_level,
        source_refs=source_refs,
        evidence_refs=evidence_refs,
        scope=_strip_urls(claim.scope),
        conditions=[_strip_urls(value) for value in claim.conditions],
        limitations=[_strip_urls(value) for value in claim.limitations],
        confidence=claim.confidence,
        conflict_refs=list(claim.conflict_refs),
    )


def build_bundle(reports: Sequence[ResearchReport | Mapping[str, Any]]) -> ResearchBundle:
    valid_reports = [report if isinstance(report, ResearchReport) else ResearchReport.model_validate(report)
                     for report in reports]
    report_refs, claims, gaps, limitations = [], [], [], []
    for report in valid_reports:
        report_refs.append({
            "report_id": report.report_id,
            "need_id": report.need_id,
            "field_path": report.field_path,
            "answer_status": report.answer_status,
            "report_hash": report.report_hash,
        })
        if report.answer_status in {"answered", "partial"}:
            claims.extend(_sanitize_claim(claim) for claim in report.claims
                          if assess_claim_quality(claim)["accepted"])
        gaps.extend(ResearchGap(
            code=gap.code,
            message=_strip_urls(gap.message),
            severity=gap.severity,
            field_paths=list(gap.field_paths),
            attempted_actions=[_strip_urls(value) for value in gap.attempted_actions],
        ) for gap in report.gaps)
        for gap in report.gaps:
            limitation = f"{gap.code}: {_strip_urls(gap.message)}"
            if limitation not in limitations:
                limitations.append(limitation)
        for conflict in report.conflicts:
            limitation = f"RESEARCH_EVIDENCE_CONFLICT: {_strip_urls(conflict.reason)}"
            if limitation not in limitations:
                limitations.append(limitation)

    deduped_claims, seen_claims = [], set()
    for claim in claims:
        if claim.claim_id in seen_claims:
            continue
        seen_claims.add(claim.claim_id)
        deduped_claims.append(claim)
    if valid_reports:
        limitations.append("Research Bundle excludes raw web text, page bodies, source URLs, and unbounded source lists.")
    bundle = ResearchBundle(
        contract_version=RESEARCH_BUNDLE_VERSION,
        report_refs=report_refs,
        usable_claims=deduped_claims,
        gaps=dedupe_gaps(gaps),
        limitations=list(dict.fromkeys(limitations)),
        has_raw_web_text=False,
        has_source_urls=False,
    )
    return ResearchBundle.model_validate(bundle.model_dump(mode="python"))


def report_from_existing(value: Mapping[str, Any] | ResearchReport) -> ResearchReport:
    return value if isinstance(value, ResearchReport) else ResearchReport.model_validate(value)


def registration_with_report(report: ResearchReport, value: Mapping[str, Any] | None) -> ResearchReport:
    quality_audit = report.quality_audit
    if value is None:
        registration = ResearchRegistration(status="registered")
    elif isinstance(value, ResearchRegistration):
        registration = value
    elif isinstance(value, Mapping):
        allowed = set(ResearchRegistration.model_fields)
        filtered = {key: item for key, item in value.items() if key in allowed}
        registration = ResearchRegistration.model_validate(filtered)
        if not filtered.get("status"):
            registration = ResearchRegistration(status="registered", **registration.model_dump(exclude={"status"}))
        if isinstance(value.get("quality_audit"), Mapping):
            quality_audit = ResearchQualityAudit.model_validate(value["quality_audit"])
    else:
        raise ValueError("register_research_report must return a mapping, registration or None")
    updated = report.model_copy(update={"registration": registration, "quality_audit": quality_audit})
    return ResearchReport.model_validate(updated.model_dump(mode="python"))


__all__ = [
    "build_bundle",
    "build_report",
    "claims_from_hits",
    "dedupe_gaps",
    "dedupe_hits",
    "hit_from_raw",
    "normalize_evidence_level",
    "registration_with_report",
    "report_from_existing",
    "report_hash",
    "suffices",
]
