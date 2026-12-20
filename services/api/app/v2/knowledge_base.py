"""Local-first research knowledge base.

The service is intentionally additive: legacy Concept/Relation/Proposal tables are
only projected for reading and are never promoted into this store.  Knowledge
asset identity is stable per family, while content is stored in immutable
versions.  Research reports are registered atomically with their sources,
evidence, assets, conflicts and search index rows.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import ValidationError
from sqlalchemy import func, or_, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ..learning.disciplines import canonical_domain_key
from ..models import (
    KBAsset,
    KBAssetEvidence,
    KBAssetVersion,
    KBConflict,
    KBEvidence,
    KBResearchReport,
    KBResearchReportLink,
    KBSearchDocument,
    KBSource,
)
from .contracts import DomainError, canonical, digest, sha
from .knowledge_assets import legacy_knowledge_asset_projections
from .knowledge_quality import assess_claim_quality
from .research_contracts import ResearchReport


ASSET_TYPES = frozenset({
    "concept", "fact_standard", "theorem_rule", "method", "example",
    "counterexample", "misconception", "relation", "pedagogical_asset",
    "assessment_asset",
})
TRUTH_ASSET_TYPES = frozenset({"concept", "fact_standard", "theorem_rule", "relation"})
STATUS_ORDER = {"active": 0, "candidate": 1, "contested": 2, "superseded": 3}
TRACKING_QUERY_KEYS = {
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "_ga", "_gl",
}
FTS_TABLE = "kb_search_fts"
MAX_LIMIT = 100


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load(value: str | None, default: Any) -> Any:
    try:
        return json.loads(value or "")
    except (TypeError, ValueError, json.JSONDecodeError):
        return default


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _normal_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip()


def _normal_key(value: Any) -> str:
    return _normal_text(value).casefold()


def _clean_list(values: Iterable[Any] | None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text_value = _normal_text(value)
        key = text_value.casefold()
        if text_value and key not in seen:
            seen.add(key)
            result.append(text_value)
    return result


def _canonical_domains(values: Iterable[str] | None) -> list[str]:
    return sorted({canonical_domain_key(value) for value in _clean_list(values)}) or ["general"]


def _limit(value: int, *, default: int = 20) -> int:
    limit = default if value is None else int(value)
    if not 1 <= limit <= MAX_LIMIT:
        raise DomainError("KNOWLEDGE_LIMIT_INVALID", 422, limit=limit, maximum=MAX_LIMIT)
    return limit


def normalize_url(url: str) -> str:
    """Remove identity-neutral URL noise while preserving the resource identity."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    hostname = (parts.hostname or "").lower()
    port = parts.port
    if port and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
        hostname = f"{hostname}:{port}"
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.casefold()
        if lowered.startswith("utm_") or lowered in TRACKING_QUERY_KEYS:
            continue
        query.append((key, value))
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    return urlunsplit(((parts.scheme or "https").lower(), hostname, path, urlencode(query, doseq=True), ""))


def _source_canonical_key(ref: Mapping[str, Any]) -> str:
    kind = _normal_text(ref.get("source_kind")) or "local_source"
    kind_group = "local" if kind in {"user_file", "local_source"} else "public"
    url = normalize_url(str(ref.get("url") or ""))
    raw_hash = _normal_text(ref.get("raw_hash"))
    text_hash = _normal_text(ref.get("text_hash"))
    if url or raw_hash or text_hash:
        basis = {"kind": kind_group, "url": url, "raw_hash": raw_hash, "text_hash": text_hash}
    else:
        basis = {"kind": kind_group, "external_source_id": _normal_text(ref.get("source_id"))}
    return "kb-src:" + sha(canonical(basis))


def _asset_type(claim: Mapping[str, Any]) -> str:
    explicit = _normal_text(claim.get("claim_type")).casefold()
    if explicit in ASSET_TYPES:
        return explicit
    aliases = {
        "definition": "concept", "fact": "fact_standard", "official_behavior": "fact_standard",
        "curriculum_scope": "fact_standard", "version_difference": "fact_standard",
        "assessment_rule": "assessment_asset", "pedagogy": "pedagogical_asset",
        "theorem": "theorem_rule", "rule": "theorem_rule", "example": "example",
        "counterexample": "counterexample", "misconception": "misconception",
        "method": "method",
    }
    return aliases.get(explicit, "concept")


def _claim_scope(claim: Mapping[str, Any], report: ResearchReport) -> str:
    return _normal_text(claim.get("scope")) or _normal_text(report.scope)


def _conditions(claim: Mapping[str, Any]) -> list[str]:
    return _clean_list(claim.get("conditions"))


def _limitations(claim: Mapping[str, Any]) -> list[str]:
    return _clean_list(claim.get("limitations"))


def _topic_key(claim: Mapping[str, Any]) -> str:
    paths = _clean_list(claim.get("field_paths"))
    basis = paths[0] if paths else _normal_text(claim.get("claim_type")) or _normal_text(claim.get("statement"))
    return basis[:255]


def _asset_key(asset_type: str, domains: list[str], topic_key: str, scope_hash: str) -> str:
    basis = {
        "asset_type": asset_type,
        "domains": sorted(domains),
        "topic_key": _normal_key(topic_key),
        "scope_hash": scope_hash,
    }
    return sha(canonical(basis))


def _claim_content(claim: Mapping[str, Any], report: ResearchReport, asset_type: str,
                   scenes: Iterable[str] | None = None) -> dict[str, Any]:
    # Report/run identifiers remain outside content identity. Scene hints are
    # retained as retrieval provenance, but their projection is excluded from
    # the content hash so observing the same claim in another task does not
    # create a spurious version.
    structured = {
        "statement": _normal_text(claim.get("statement")),
        "claim_type": _normal_text(claim.get("claim_type")),
        "_asset_type": asset_type,
        "_field_paths": _clean_list(claim.get("field_paths")),
        "_scenes": _clean_list(scenes),
        "scope": _claim_scope(claim, report),
        "conditions": _conditions(claim),
        "limitations": _limitations(claim),
    }
    return {
        "statement": structured["statement"],
        "structured_content": structured,
        "conditions": structured["conditions"],
        "limitations": structured["limitations"],
        "scope": structured["scope"],
    }

def _ensure_source(db: Session, ref: Mapping[str, Any], *, reuse_scope: str | None = None) -> KBSource:
    canonical_key = _source_canonical_key(ref)
    row = db.query(KBSource).filter(KBSource.canonical_key == canonical_key).one_or_none()
    if row is None:
        row = KBSource(
            canonical_key=canonical_key,
            source_kind=_normal_text(ref.get("source_kind"))[:40] or "local_source",
            raw_hash=_normal_text(ref.get("raw_hash"))[:64],
            text_hash=_normal_text(ref.get("text_hash"))[:64],
            title=_normal_text(ref.get("title"))[:500],
            url=str(ref.get("url") or ""),
            publisher=_normal_text(ref.get("publisher"))[:300],
            access_level=_normal_text(ref.get("access_level"))[:40] or "metadata",
            license=_normal_text(ref.get("license"))[:300],
            retrieved_at=_normal_text(ref.get("retrieved_at")) or _now(),
            reuse_scope=reuse_scope or ("task" if ref.get("source_kind") in {"user_file", "local_source"} else "global"),
            metadata_json=_dump({"external_source_id": _normal_text(ref.get("source_id"))}),
        )
        db.add(row)
        db.flush()
        return row
    if not row.title and ref.get("title"):
        row.title = _normal_text(ref.get("title"))[:500]
    if not row.url and ref.get("url"):
        row.url = str(ref.get("url") or "")
    if not row.publisher and ref.get("publisher"):
        row.publisher = _normal_text(ref.get("publisher"))[:300]
    if not row.license and ref.get("license"):
        row.license = _normal_text(ref.get("license"))[:300]
    return row


def _ensure_evidence(db: Session, *, source: KBSource, claim: Mapping[str, Any],
                     evidence_ref: Mapping[str, Any], asset_type: str,
                     report: ResearchReport) -> KBEvidence:
    quote = str(evidence_ref.get("quote") or "")
    quote_hash = _normal_text(evidence_ref.get("quote_hash")) or sha(quote or _normal_text(claim.get("statement")))
    scope = _claim_scope(claim, report)
    fingerprint = sha(canonical({
        "source": source.canonical_key,
        "quote_hash": quote_hash,
        "scope_hash": sha(_normal_key(scope)),
        "claim_hash": sha(_normal_key(claim.get("statement"))),
    }))
    row = db.query(KBEvidence).filter(KBEvidence.fingerprint == fingerprint).one_or_none()
    if row is None:
        row = KBEvidence(
            source_id=source.id,
            quote=quote,
            quote_hash=quote_hash,
            locator=str(evidence_ref.get("locator") or ""),
            claim=_normal_text(claim.get("statement")),
            claim_type=asset_type,
            scope=scope,
            conditions_json=_dump(_conditions(claim)),
            limitations_json=_dump(_limitations(claim)),
            confidence=_normal_text(claim.get("confidence")) or "unknown",
            status=_normal_text(evidence_ref.get("status")) or "candidate",
            fingerprint=fingerprint,
        )
        db.add(row)
        db.flush()
    elif row.source_id != source.id:
        raise DomainError("KB_EVIDENCE_FINGERPRINT_COLLISION", 409, fingerprint=fingerprint)
    return row


def _link_evidence(db: Session, version: KBAssetVersion, evidence: KBEvidence) -> None:
    exists = db.query(KBAssetEvidence).filter(
        KBAssetEvidence.asset_version_id == version.id,
        KBAssetEvidence.evidence_id == evidence.id,
    ).one_or_none()
    if exists is None:
        db.add(KBAssetEvidence(asset_version_id=version.id, evidence_id=evidence.id, relation="supports"))
        db.flush()


def _ensure_conflict(db: Session, *, asset_id: str, left: KBAssetVersion,
                     right: KBAssetVersion, scope: str, reason: str,
                     status: str = "preserved") -> KBConflict:
    if left.id == right.id:
        raise DomainError("KB_CONFLICT_SAME_VERSION", 422, version_id=left.id)
    row = db.query(KBConflict).filter(
        KBConflict.asset_id == asset_id,
        or_(
            (KBConflict.left_version_id == left.id) & (KBConflict.right_version_id == right.id),
            (KBConflict.left_version_id == right.id) & (KBConflict.right_version_id == left.id),
        ),
    ).one_or_none()
    if row is None:
        row = KBConflict(
            asset_id=asset_id,
            left_version_id=left.id,
            right_version_id=right.id,
            scope=scope,
            reason=reason,
            status=status,
        )
        db.add(row)
        db.flush()
    left.status = "contested"
    right.status = "contested"
    for version in (left, right):
        for link in db.query(KBAssetEvidence).filter(
                KBAssetEvidence.asset_version_id == version.id).all():
            evidence = db.get(KBEvidence, link.evidence_id)
            if evidence is not None:
                evidence.status = "conflicted"
    return row


def _upsert_asset_version_document(db: Session, version: KBAssetVersion) -> KBSearchDocument:
    asset = db.get(KBAsset, version.asset_id)
    structured = _load(version.structured_content_json, {})
    field_paths = _clean_list(structured.get("_field_paths"))
    scenes = _clean_list(structured.get("_scenes")) or _clean_list([asset.scope if asset else ""])
    values = {
        "title": version.title,
        "body": "\n".join(filter(None, [
            version.statement,
            version.retrieval_text,
            _normal_text(structured.get("claim_type")),
            " ".join(field_paths),
        ])),
        "domain_text": " ".join(_load(asset.domain_keys_json, []) if asset else []),
        "scene_text": " ".join(scenes),
        "asset_type": asset.asset_type if asset else "",
        "status": version.status,
    }
    doc = db.query(KBSearchDocument).filter_by(
        entity_kind="asset_version", entity_id=version.id).one_or_none()
    if doc is None:
        doc = KBSearchDocument(entity_kind="asset_version", entity_id=version.id, **values)
        db.add(doc)
    else:
        for key, value in values.items():
            setattr(doc, key, value)
    db.flush()
    _upsert_fts(db, doc)
    return doc


def _upsert_report_document(db: Session, row: KBResearchReport) -> KBSearchDocument:
    payload = _load(row.report_json, {})
    claims = payload.get("claims") or []
    values = {
        "title": row.question[:500],
        "body": "\n".join(filter(None, [
            row.answer, row.field_path, row.answer_status,
            *[str(claim.get("statement") or "") for claim in claims if isinstance(claim, dict)],
        ])),
        "domain_text": "",
        "scene_text": row.scope,
        "asset_type": "research_report",
        "status": payload.get("registration", {}).get("status", "pending"),
    }
    doc = db.query(KBSearchDocument).filter_by(
        entity_kind="research_report", entity_id=row.id).one_or_none()
    if doc is None:
        doc = KBSearchDocument(entity_kind="research_report", entity_id=row.id, **values)
        db.add(doc)
    else:
        for key, value in values.items():
            setattr(doc, key, value)
    db.flush()
    _upsert_fts(db, doc)
    return doc


def _upsert_auxiliary_document(db: Session, *, kind: str, entity_id: str, title: str,
                               body: str, domains: list[str] | None = None,
                               asset_type: str = "", status: str = "candidate") -> KBSearchDocument:
    values = {
        "title": title, "body": body, "domain_text": " ".join(domains or []),
        "scene_text": "", "asset_type": asset_type, "status": status,
    }
    doc = db.query(KBSearchDocument).filter_by(entity_kind=kind, entity_id=entity_id).one_or_none()
    if doc is None:
        doc = KBSearchDocument(entity_kind=kind, entity_id=entity_id, **values)
        db.add(doc)
    else:
        for key, value in values.items():
            setattr(doc, key, value)
    db.flush()
    _upsert_fts(db, doc)
    return doc


def _fts_available(db: Session) -> bool:
    try:
        row = db.execute(text(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=:name"
        ), {"name": FTS_TABLE}).first()
        return row is not None
    except OperationalError:
        return False


def _upsert_fts(db: Session, doc: KBSearchDocument) -> bool:
    try:
        db.execute(text(
            f'DELETE FROM {FTS_TABLE} WHERE entity_kind=:entity_kind AND entity_id=:entity_id'
        ), {"entity_kind": doc.entity_kind, "entity_id": doc.entity_id})
        db.execute(text(
            f'INSERT INTO {FTS_TABLE} '
            '(entity_kind, entity_id, title, body, domain_text, scene_text, asset_type, status) '
            'VALUES (:entity_kind, :entity_id, :title, :body, :domain_text, :scene_text, :asset_type, :status)'
        ), {key: getattr(doc, key) or "" for key in (
            "entity_kind", "entity_id", "title", "body", "domain_text",
            "scene_text", "asset_type", "status",
        )})
        return True
    except OperationalError:
        return False


def _fts_match_ids(db: Session, query: str) -> tuple[dict[str, int], bool]:
    if not _fts_available(db):
        return {}, False
    escaped = query.replace('"', '""')
    try:
        rows = db.execute(text(
            f"SELECT entity_kind, entity_id, bm25({FTS_TABLE}) AS score "
            f"FROM {FTS_TABLE} WHERE {FTS_TABLE} MATCH :query ORDER BY score, rowid LIMIT 1000"
        ), {"query": f'"{escaped}"'}).mappings().all()
        return {f"{row['entity_kind']}:{row['entity_id']}": index for index, row in enumerate(rows)}, True
    except OperationalError:
        return {}, False

def _like_documents(db: Session, query: str, *, entity_kind: str) -> list[KBSearchDocument]:
    needle = _normal_key(query)
    return db.query(KBSearchDocument).filter(
        KBSearchDocument.entity_kind == entity_kind,
        or_(
            func.lower(KBSearchDocument.title).contains(needle, autoescape=True),
            func.lower(KBSearchDocument.body).contains(needle, autoescape=True),
            func.lower(KBSearchDocument.domain_text).contains(needle, autoescape=True),
            func.lower(KBSearchDocument.scene_text).contains(needle, autoescape=True),
            func.lower(KBSearchDocument.asset_type).contains(needle, autoescape=True),
        ),
    ).order_by(KBSearchDocument.id).all()


def _candidate_documents(db: Session, query: str) -> tuple[list[tuple[KBSearchDocument, int]], str, list[str]]:
    normalized = _normal_text(query)
    if not normalized:
        docs = db.query(KBSearchDocument).filter(
            KBSearchDocument.entity_kind == "asset_version"
        ).order_by(KBSearchDocument.id).all()
        return [(doc, 0) for doc in docs], "all", []
    if len(normalized) >= 3:
        ranks, available = _fts_match_ids(db, normalized)
        if available:
            docs = db.query(KBSearchDocument).filter(
                KBSearchDocument.entity_kind == "asset_version"
            ).order_by(KBSearchDocument.id).all()
            matched = [(doc, ranks[f"asset_version:{doc.entity_id}"]) for doc in docs
                       if f"asset_version:{doc.entity_id}" in ranks]
            return matched, "fts_trigram", []
        return ([(doc, 0) for doc in _like_documents(db, normalized, entity_kind="asset_version")],
                "like", ["FTS_UNAVAILABLE_OR_FAILED"])
    return ([(doc, 0) for doc in _like_documents(db, normalized, entity_kind="asset_version")],
            "like_short", [])


def _version_field_paths(version: KBAssetVersion) -> list[str]:
    structured = _load(version.structured_content_json, {})
    return _clean_list(structured.get("_field_paths"))


def _version_scenes(version: KBAssetVersion, doc: KBSearchDocument | None = None) -> list[str]:
    structured = _load(version.structured_content_json, {})
    return _clean_list(structured.get("_scenes")) or _clean_list([doc.scene_text if doc else ""])


def _family_domains(asset: KBAsset) -> list[str]:
    return _clean_list(_load(asset.domain_keys_json, []))


def _matches_filters(asset: KBAsset, version: KBAssetVersion, doc: KBSearchDocument,
                     *, domain_keys: list[str], scenes: list[str], asset_types: list[str],
                     statuses: list[str], field_paths: list[str]) -> bool:
    domains = {value.casefold() for value in _family_domains(asset)}
    if domain_keys and not domains.intersection({value.casefold() for value in domain_keys}):
        return False
    if asset_types and asset.asset_type.casefold() not in {value.casefold() for value in asset_types}:
        return False
    if statuses and version.status.casefold() not in {value.casefold() for value in statuses}:
        return False
    if field_paths:
        actual = {value.casefold() for value in _version_field_paths(version)}
        if not actual.intersection({value.casefold() for value in field_paths}):
            return False
    if scenes:
        actual = {_normal_key(value) for value in _version_scenes(version, doc)}
        actual.add(_normal_key(version.structured_content_json))
        if not any(value in actual for value in map(_normal_key, scenes)):
            return False
    return True


def _conflicts_for_versions(db: Session, version_ids: list[str]) -> list[KBConflict]:
    if not version_ids:
        return []
    return db.query(KBConflict).filter(
        or_(KBConflict.left_version_id.in_(version_ids), KBConflict.right_version_id.in_(version_ids))
    ).order_by(KBConflict.created_at.desc()).all()


def _version_payload(db: Session, version: KBAssetVersion, asset: KBAsset,
                     *, include_evidence: bool = False) -> dict[str, Any]:
    links = db.query(KBAssetEvidence).filter(
        KBAssetEvidence.asset_version_id == version.id).all()
    evidence_ids = [link.evidence_id for link in links]
    conflicts = _conflicts_for_versions(db, [version.id])
    report_links = db.query(KBResearchReportLink).filter(
        KBResearchReportLink.entity_type == "asset_version",
        KBResearchReportLink.entity_id == version.id,
    ).order_by(KBResearchReportLink.created_at.desc()).all()
    report_rows = [db.get(KBResearchReport, link.report_id) for link in report_links]
    reports = [{
        "report_id": row.report_id,
        "title": row.question or row.need_id or row.report_id,
        "status": row.answer_status,
        "field_path": row.field_path,
    } for row in report_rows if row is not None]
    payload = {
        "asset_id": asset.id, "asset_key": asset.asset_key, "asset_type": asset.asset_type,
        "domain_keys": _family_domains(asset), "topic_key": asset.topic_key,
        "scenes": _version_scenes(version),
        "scope": asset.scope, "version_id": version.id, "version": version.version,
        "title": version.title, "statement": version.statement,
        "structured_content": _load(version.structured_content_json, {}),
        "conditions": _load(version.conditions_json, []),
        "limitations": _load(version.limitations_json, []),
        "source_refs": _load(version.source_refs_json, []), "status": version.status,
        "content_hash": version.content_hash, "supersedes": _load(version.supersedes_json, []),
        "related_asset_ids": _load(version.related_asset_ids_json, []),
        "evidence_count": len(evidence_ids), "evidence_ids": evidence_ids,
        "report_count": len(reports), "report_ids": [row["report_id"] for row in reports],
        "reports": reports,
        "conflicts": [{
            "conflict_id": row.id, "left_version_id": row.left_version_id,
            "right_version_id": row.right_version_id, "scope": row.scope,
            "reason": row.reason, "status": row.status,
        } for row in conflicts],
        "calibration_status": "not_calibrated", "professional_certification": False,
    }
    if include_evidence:
        evidence_rows = [db.get(KBEvidence, evidence_id) for evidence_id in evidence_ids]
        payload["evidence"] = [{
            "evidence_id": row.id, "source_id": row.source_id, "quote": row.quote,
            "quote_hash": row.quote_hash, "locator": row.locator, "claim": row.claim,
            "claim_type": row.claim_type, "scope": row.scope,
            "conditions": _load(row.conditions_json, []),
            "limitations": _load(row.limitations_json, []),
            "confidence": row.confidence, "status": row.status,
        } for row in evidence_rows if row is not None]
    return payload


def _legacy_high_quality(item: Mapping[str, Any]) -> bool:
    statement = _normal_text(item.get("statement"))
    title = _normal_text(item.get("title"))
    if len(statement) < 12 or statement.casefold() == title.casefold():
        return False
    refs = [row for row in [*(item.get("evidence_refs") or []), *(item.get("source_refs") or [])]
            if isinstance(row, Mapping)]
    return any(_normal_text(row.get("url")) or _normal_text(row.get("quote"))
               or _normal_text(row.get("verification_level")) for row in refs)


def _legacy_matches(item: Mapping[str, Any], query: str, *, domain_keys: list[str],
                    scenes: list[str], asset_types: list[str], statuses: list[str],
                    field_paths: list[str]) -> bool:
    haystack = _normal_key(" ".join(str(item.get(key) or "") for key in (
        "title", "statement", "domain_keys", "scope", "asset_type", "legacy_status",
    )))
    if query and _normal_key(query) not in haystack:
        return False
    if domain_keys and not set(map(str.casefold, item.get("domain_keys") or [])).intersection(
            {value.casefold() for value in domain_keys}):
        return False
    if asset_types and str(item.get("asset_type") or "").casefold() not in {value.casefold() for value in asset_types}:
        return False
    if statuses and str(item.get("status") or "").casefold() not in {value.casefold() for value in statuses}:
        return False
    if field_paths:
        actual = {value.casefold() for value in item.get("field_paths") or []}
        if not actual.intersection({value.casefold() for value in field_paths}):
            return False
    if scenes and not any(_normal_key(scene) in haystack for scene in scenes):
        return False
    return True


def search_knowledge(db: Session, query: str = "", *, domain_keys: Iterable[str] | None = None,
                     scenes: Iterable[str] | None = None, asset_types: Iterable[str] | None = None,
                     statuses: Iterable[str] | None = None, field_paths: Iterable[str] | None = None,
                     limit: int = 20, offset: int = 0, include_legacy: bool = True,
                     latest_only: bool = False) -> dict[str, Any]:
    """Search registered assets and optional read-only legacy projections."""
    limit = _limit(limit)
    offset = max(0, int(offset or 0))
    docs, mode, limitations = _candidate_documents(db, query)
    domains = _clean_list(domain_keys)
    scenes_clean = _clean_list(scenes)
    types_clean = _clean_list(asset_types)
    statuses_clean = _clean_list(statuses)
    paths_clean = _clean_list(field_paths)
    rows: list[dict[str, Any]] = []
    for doc, rank in docs:
        version = db.get(KBAssetVersion, doc.entity_id)
        asset = db.get(KBAsset, version.asset_id) if version else None
        if version is None or asset is None:
            continue
        if not _matches_filters(asset, version, doc, domain_keys=domains, scenes=scenes_clean,
                                asset_types=types_clean, statuses=statuses_clean, field_paths=paths_clean):
            continue
        item = _version_payload(db, version, asset)
        item["_rank"] = rank
        item["_field_exact"] = bool(paths_clean and set(map(str.casefold, paths_clean)).intersection(
            {value.casefold() for value in _version_field_paths(version)}))
        rows.append(item)
    rows.sort(key=lambda item: (
        0 if item.pop("_field_exact", False) else 1,
        STATUS_ORDER.get(str(item.get("status")), 9),
        item.pop("_rank", 10000),
        -int(item.get("version") or 0),
        item.get("title") or "",
    ))
    if latest_only:
        latest: dict[str, dict[str, Any]] = {}
        for item in rows:
            current = latest.get(item["asset_id"])
            if current is None or item["version"] > current["version"]:
                latest[item["asset_id"]] = item
        rows = sorted(latest.values(), key=lambda item: (
            STATUS_ORDER.get(str(item.get("status")), 9), item.get("title") or ""))
    if include_legacy:
        legacy = [item for item in legacy_knowledge_asset_projections(db)
                  if item.get("legacy_retrieval_eligible") is True
                  and _legacy_high_quality(item)
                  and _legacy_matches(item, query, domain_keys=domains, scenes=scenes_clean,
                                      asset_types=types_clean, statuses=statuses_clean,
                                      field_paths=paths_clean)]
        legacy.sort(key=lambda item: (item.get("title") or "", item.get("asset_id") or ""))
        deduped_legacy, seen_legacy = [], set()
        for item in legacy:
            identity = (
                str(item.get("asset_type") or ""),
                tuple(item.get("domain_keys") or []),
                _normal_key(item.get("title")),
                _normal_key(item.get("statement")),
            )
            if identity in seen_legacy:
                continue
            seen_legacy.add(identity)
            deduped_legacy.append(item)
        rows.extend(deduped_legacy)
    total = len(rows)
    return {
        "items": rows[offset:offset + limit], "total": total, "limit": limit,
        "offset": offset, "query": query, "query_mode": mode,
        "legacy_included": include_legacy, "limitations": limitations,
        "read_only": True, "calibration_status": "not_calibrated",
        "professional_certification": False,
    }


def list_knowledge_assets(db: Session, *, limit: int = 20, offset: int = 0,
                          include_legacy: bool = True, **filters: Any) -> dict[str, Any]:
    return search_knowledge(db, "", limit=limit, offset=offset,
                            include_legacy=include_legacy, latest_only=True, **filters)


def get_asset_detail(db: Session, asset_ref: str, *, include_legacy: bool = True) -> dict[str, Any]:
    if asset_ref.startswith("legacy:"):
        if not include_legacy:
            raise DomainError("KB_ASSET_NOT_FOUND", 404, asset_id=asset_ref)
        for item in legacy_knowledge_asset_projections(db):
            if item.get("asset_id") == asset_ref:
                return {**item, "versions": [item], "read_only": True,
                        "calibration_status": "not_calibrated",
                        "professional_certification": False}
        raise DomainError("KB_ASSET_NOT_FOUND", 404, asset_id=asset_ref)
    asset = db.get(KBAsset, asset_ref) or db.query(KBAsset).filter(
        KBAsset.asset_key == asset_ref).one_or_none()
    if asset is None:
        raise DomainError("KB_ASSET_NOT_FOUND", 404, asset_id=asset_ref)
    versions = db.query(KBAssetVersion).filter(
        KBAssetVersion.asset_id == asset.id).order_by(KBAssetVersion.version.desc()).all()
    payloads = [_version_payload(db, version, asset, include_evidence=True) for version in versions]
    return {
        "asset_id": asset.id, "asset_key": asset.asset_key, "asset_type": asset.asset_type,
        "domain_keys": _family_domains(asset), "topic_key": asset.topic_key,
        "scope": asset.scope, "versions": payloads, "read_only": True,
        "calibration_status": "not_calibrated", "professional_certification": False,
    }

def _merge_report_provenance(db: Session, row: KBResearchReport, *, domains: list[str],
                             scenes: list[str]) -> None:
    """Enrich idempotently reused report bindings without changing content identity."""
    payload = _load(row.report_json, {})
    refs = (payload.get("registration") or {}).get("asset_refs") or []
    for ref in refs if isinstance(refs, list) else []:
        if not isinstance(ref, Mapping):
            continue
        asset = db.get(KBAsset, str(ref.get("asset_id") or ""))
        if asset is not None and domains:
            merged_domains = _canonical_domains([*_load(asset.domain_keys_json, []), *domains])
            if merged_domains != _load(asset.domain_keys_json, []):
                asset.domain_keys_json = _dump(merged_domains)
        version = db.get(KBAssetVersion, str(ref.get("version_id") or ""))
        if version is not None and scenes:
            structured = _load(version.structured_content_json, {})
            stored_scenes = _clean_list(structured.get("_scenes"))
            merged_scenes = list(dict.fromkeys([*stored_scenes, *scenes]))
            if merged_scenes != stored_scenes:
                structured["_scenes"] = merged_scenes
                version.structured_content_json = _dump(structured)
                _upsert_asset_version_document(db, version)
    db.flush()


def _registration_receipt(row: KBResearchReport, *, reused: bool = False) -> dict[str, Any]:
    payload = _load(row.report_json, {})
    registration = payload.get("registration") or {}
    return {
        "status": "registered", "report_id": row.report_id, "report_row_id": row.id,
        "report_hash": row.report_hash,
        "source_ids": registration.get("source_ids", []),
        "evidence_ids": registration.get("evidence_ids", []),
        "asset_refs": registration.get("asset_refs", []),
        "quality_audit": payload.get("quality_audit", {}), "reused": reused,
    }


def _report_identity(report: ResearchReport) -> str:
    core = report.model_dump(exclude={"registration", "quality_audit", "report_hash", "created_at"})
    return digest(core)


def register_research_report(db: Session, report: ResearchReport | Mapping[str, Any], *,
                             domain_keys: Iterable[str] | None = None,
                             scenes: Iterable[str] | None = None,
                             supersedes_by_claim: Mapping[str, Iterable[str]] | None = None,
                             commit: bool = True) -> dict[str, Any]:
    """Atomically register one Research Report and return durable identifiers.

    The same report hash is idempotent. Changed truth claims in one family/scope
    create a new immutable version and preserve both sides as a conflict;
    pedagogical/example variants create versions without a conflict.
    """
    raw = report.model_dump() if isinstance(report, ResearchReport) else dict(report)
    try:
        value = ResearchReport.model_validate(raw)
    except ValidationError as exc:
        raise DomainError("RESEARCH_REPORT_INVALID", 422, errors=exc.errors(include_url=False)) from exc
    report_hash = _report_identity(value)
    if value.report_hash and value.report_hash != report_hash:
        raise DomainError("RESEARCH_REPORT_HASH_MISMATCH", 422,
                          expected=report_hash, received=value.report_hash)
    domains = _canonical_domains(domain_keys)
    scene_keys = _clean_list(scenes)
    existing = db.query(KBResearchReport).filter(KBResearchReport.report_hash == report_hash).one_or_none()
    if existing is not None:
        _merge_report_provenance(db, existing, domains=domains, scenes=scene_keys)
        if commit:
            db.commit()
        else:
            db.flush()
        return _registration_receipt(existing, reused=True)
    same_id = db.query(KBResearchReport).filter(KBResearchReport.report_id == value.report_id).first()
    if same_id is not None:
        raise DomainError("RESEARCH_REPORT_ID_CONFLICT", 409, report_id=value.report_id)
    try:
        source_by_external: dict[str, KBSource] = {}
        evidence_ids: list[str] = []
        asset_refs: list[dict[str, Any]] = []
        claim_versions: dict[str, KBAssetVersion] = {}
        touched_versions: dict[str, KBAssetVersion] = {}
        rejected_claims: list[dict[str, Any]] = []
        accepted_claim_ids: list[str] = []
        for claim in value.claims:
            claim_data = claim.model_dump()
            decision = assess_claim_quality(claim)
            if not decision["accepted"]:
                rejected_claims.append({
                    "claim_id": decision.get("claim_id") or claim.claim_id,
                    "reasons": list(decision.get("reasons") or []),
                })
                continue
            accepted_claim_ids.append(claim.claim_id)
            source_refs = list(claim.source_refs)
            source_ids = {ref.source_id for ref in source_refs}
            for evidence_ref in claim.evidence_refs:
                if evidence_ref.source_id not in source_ids:
                    source_refs.append({"source_id": evidence_ref.source_id, "source_kind": "local_source"})
                    source_ids.add(evidence_ref.source_id)
            for source_ref in source_refs:
                if hasattr(source_ref, "model_dump"):
                    source_data = source_ref.model_dump()
                else:
                    source_data = dict(source_ref)
                source_row = _ensure_source(db, source_data)
                source_by_external[source_data.get("source_id") or source_row.id] = source_row
            evidence_rows: list[KBEvidence] = []
            for evidence_ref in claim.evidence_refs:
                source_row = source_by_external.get(evidence_ref.source_id)
                if source_row is None:
                    source_row = _ensure_source(db, {
                        "source_id": evidence_ref.source_id, "source_kind": "local_source",
                    })
                    source_by_external[evidence_ref.source_id] = source_row
                evidence_row = _ensure_evidence(
                    db, source=source_row, claim=claim_data,
                    evidence_ref=evidence_ref.model_dump(),
                    asset_type=_asset_type(claim_data), report=value,
                )
                evidence_rows.append(evidence_row)
                if evidence_row.id not in evidence_ids:
                    evidence_ids.append(evidence_row.id)
            asset_type = _asset_type(claim_data)
            topic_key = _topic_key(claim_data)
            scope = _claim_scope(claim_data, value)
            scope_hash = sha(_normal_key(scope))
            family_key = _asset_key(asset_type, domains, topic_key, scope_hash)
            family = db.query(KBAsset).filter(KBAsset.asset_key == family_key).one_or_none()
            if family is None:
                family = KBAsset(
                    asset_key=family_key, asset_type=asset_type,
                    domain_keys_json=_dump(domains), topic_key=topic_key,
                    scope=scope, scope_hash=scope_hash,
                )
                db.add(family)
                db.flush()
            content = _claim_content(claim_data, value, asset_type, scene_keys)
            identity_content = {
                **content,
                "structured_content": {
                    key: item for key, item in content["structured_content"].items()
                    if key != "_scenes"
                },
            }
            content_hash = digest(identity_content)
            versions = db.query(KBAssetVersion).filter(
                KBAssetVersion.asset_id == family.id).order_by(KBAssetVersion.version.desc()).all()
            same_version = next((row for row in versions if row.content_hash == content_hash), None)
            if same_version is None:
                previous = versions[0] if versions else None
                supersedes = list((supersedes_by_claim or {}).get(claim.claim_id, []))
                known_version_ids = {row.id for row in versions}
                unknown_supersedes = sorted(set(supersedes) - known_version_ids)
                if unknown_supersedes:
                    raise DomainError("KB_SUPERSEDES_VERSION_UNKNOWN", 422,
                                      claim_id=claim.claim_id,
                                      version_ids=unknown_supersedes)
                version = KBAssetVersion(
                    asset_id=family.id,
                    version=(previous.version + 1) if previous else 1,
                    title=(_clean_list(claim_data.get("field_paths")) or [claim.statement])[0][:500],
                    statement=_normal_text(claim.statement),
                    structured_content_json=_dump(content["structured_content"]),
                    conditions_json=_dump(content["conditions"]),
                    limitations_json=_dump(content["limitations"]),
                    source_refs_json=_dump([
                        source.model_dump() for source in source_refs
                        if hasattr(source, "model_dump")
                    ]),
                    status="active", content_hash=content_hash,
                    supersedes_json=_dump(supersedes), related_asset_ids_json="[]",
                    retrieval_text="\n".join(filter(None, [
                        claim.statement, scope, claim.claim_type,
                        " ".join(_conditions(claim_data)), " ".join(_limitations(claim_data)),
                    ])),
                )
                db.add(version)
                db.flush()
                if supersedes:
                    for old in versions:
                        if old.id in supersedes:
                            old.status = "superseded"
                elif previous is not None and asset_type in TRUTH_ASSET_TYPES:
                    previous_conditions = [item.casefold() for item in _clean_list(
                        _load(previous.conditions_json, []))]
                    new_conditions = [item.casefold() for item in _conditions(claim_data)]
                    if previous_conditions == new_conditions:
                        _ensure_conflict(
                            db, asset_id=family.id, left=previous, right=version,
                            scope=scope, reason="same_scope_incompatible_truth_claim",
                        )
            else:
                version = same_version
                if version.status == "candidate":
                    version.status = "active"
                structured = _load(version.structured_content_json, {})
                stored_scenes = _clean_list(structured.get("_scenes"))
                merged_scenes = list(dict.fromkeys([*stored_scenes, *scene_keys]))
                if merged_scenes != stored_scenes:
                    structured["_scenes"] = merged_scenes
                    version.structured_content_json = _dump(structured)
            touched_versions[version.id] = version
            for evidence_row in evidence_rows:
                _link_evidence(db, version, evidence_row)
            claim_versions.setdefault(claim.claim_id, version)
            asset_refs.append({
                "claim_id": claim.claim_id, "asset_id": family.id,
                "asset_key": family.asset_key, "version_id": version.id,
                "version": version.version, "content_hash": version.content_hash,
                "status": version.status,
            })
        for conflict in value.conflicts:
            pair_versions = [claim_versions.get(claim_id) for claim_id in conflict.claim_ids]
            pair_versions = [row for row in pair_versions if row is not None]
            for index, left in enumerate(pair_versions):
                for right in pair_versions[index + 1:]:
                    if left.id != right.id:
                        _ensure_conflict(
                            db, asset_id=left.asset_id, left=left, right=right,
                            scope=conflict.scope or value.scope,
                            reason=conflict.reason, status=conflict.status,
                        )
        registration = {
            "status": "registered",
            "source_ids": sorted({row.id for row in source_by_external.values()}),
            "evidence_ids": evidence_ids, "asset_refs": asset_refs, "error_code": "",
        }
        stored = value.model_dump()
        quality_audit = {
            "policy_version": "knowledge-acceptance.v1",
            "accepted_claim_ids": accepted_claim_ids,
            "rejected_claims": rejected_claims,
            "accepted_count": len(accepted_claim_ids),
            "rejected_count": len(rejected_claims),
        }
        stored["registration"] = registration
        stored["quality_audit"] = quality_audit
        stored["report_hash"] = report_hash
        stored["created_at"] = value.created_at or _now()
        report_row = KBResearchReport(
            report_id=value.report_id, task_id=value.task_id, run_id=value.run_id,
            need_id=value.need_id, binding_id=value.binding_id,
            field_path=value.field_path, question=value.question, scope=value.scope,
            answer=value.answer, answer_status=value.answer_status,
            report_json=_dump(stored), report_hash=report_hash,
        )
        db.add(report_row)
        db.flush()
        for kind, ids in (
            ("source", registration["source_ids"]),
            ("evidence", evidence_ids),
            ("asset_version", [ref["version_id"] for ref in asset_refs]),
        ):
            for entity_id in dict.fromkeys(ids):
                db.add(KBResearchReportLink(
                    report_id=report_row.id, entity_type=kind,
                    entity_id=entity_id, relation="registers",
                ))
        for source in {row.id: row for row in source_by_external.values()}.values():
            _upsert_auxiliary_document(
                db, kind="source", entity_id=source.id,
                title=source.title or source.url or source.id,
                body="\n".join(filter(None, [source.publisher, source.canonical_key])),
                domains=domains, asset_type="source", status="candidate",
            )
        for evidence_id in evidence_ids:
            evidence = db.get(KBEvidence, evidence_id)
            if evidence is not None:
                _upsert_auxiliary_document(
                    db, kind="evidence", entity_id=evidence.id,
                    title=evidence.claim[:500], body=evidence.quote,
                    domains=domains, asset_type=evidence.claim_type, status=evidence.status,
                )
        for version in touched_versions.values():
            _upsert_asset_version_document(db, version)
        _upsert_report_document(db, report_row)
        if commit:
            db.commit()
        else:
            db.flush()
        return _registration_receipt(report_row)
    except BaseException:
        db.rollback()
        raise

def get_research_report(db: Session, report_ref: str) -> dict[str, Any]:
    row = db.query(KBResearchReport).filter(KBResearchReport.report_id == report_ref).order_by(
        KBResearchReport.created_at.desc()).first()
    if row is None:
        row = db.get(KBResearchReport, report_ref)
    if row is None:
        raise DomainError("KB_REPORT_NOT_FOUND", 404, report_id=report_ref)
    payload = _load(row.report_json, {})
    links = db.query(KBResearchReportLink).filter(
        KBResearchReportLink.report_id == row.id).all()
    return {
        "report_id": row.report_id, "report_row_id": row.id, "report_hash": row.report_hash,
        "task_id": row.task_id, "run_id": row.run_id, "need_id": row.need_id,
        "field_path": row.field_path, "question": row.question, "scope": row.scope,
        "answer": row.answer, "answer_status": row.answer_status, "report": payload,
        "links": [{"entity_type": link.entity_type, "entity_id": link.entity_id,
                   "relation": link.relation} for link in links],
        "read_only": True, "calibration_status": "not_calibrated",
        "professional_certification": False,
    }


def knowledge_summary(db: Session, *, include_legacy: bool = True) -> dict[str, Any]:
    legacy = ([row for row in legacy_knowledge_asset_projections(db) if _legacy_high_quality(row)]
              if include_legacy else [])
    by_type = dict(db.query(KBAsset.asset_type, func.count(KBAsset.id)).group_by(KBAsset.asset_type).all())
    by_status = dict(db.query(KBAssetVersion.status, func.count(KBAssetVersion.id))
                     .group_by(KBAssetVersion.status).all())
    return {
        "sources": db.query(KBSource).count(), "evidence": db.query(KBEvidence).count(),
        "assets": db.query(KBAsset).count(), "asset_versions": db.query(KBAssetVersion).count(),
        "reports": db.query(KBResearchReport).count(), "conflicts": db.query(KBConflict).count(),
        "legacy_projection_count": len(legacy), "by_asset_type": by_type,
        "by_version_status": by_status, "fts_available": _fts_available(db),
        "read_only": True, "calibration_status": "not_calibrated",
        "professional_certification": False,
    }


def rebuild_knowledge_index(db: Session) -> dict[str, Any]:
    """Rebuild search documents and trigram rows from durable KB content."""
    db.query(KBSearchDocument).delete()
    db.flush()
    try:
        db.execute(text(f"DELETE FROM {FTS_TABLE}"))
        fts_cleared = True
    except OperationalError:
        fts_cleared = False
    counts = {"asset_version": 0, "research_report": 0, "source": 0, "evidence": 0}
    for asset in db.query(KBAsset).order_by(KBAsset.id).all():
        for version in db.query(KBAssetVersion).filter(
                KBAssetVersion.asset_id == asset.id).order_by(KBAssetVersion.version).all():
            _upsert_asset_version_document(db, version)
            counts["asset_version"] += 1
    for report in db.query(KBResearchReport).order_by(KBResearchReport.id).all():
        _upsert_report_document(db, report)
        counts["research_report"] += 1
    for source in db.query(KBSource).order_by(KBSource.id).all():
        _upsert_auxiliary_document(
            db, kind="source", entity_id=source.id,
            title=source.title or source.url or source.id,
            body="\n".join(filter(None, [source.publisher, source.canonical_key])),
            asset_type="source", status="candidate",
        )
        counts["source"] += 1
    for evidence in db.query(KBEvidence).order_by(KBEvidence.id).all():
        _upsert_auxiliary_document(
            db, kind="evidence", entity_id=evidence.id,
            title=evidence.claim[:500], body=evidence.quote,
            asset_type=evidence.claim_type, status=evidence.status,
        )
        counts["evidence"] += 1
    db.flush()
    return {
        "status": "rebuilt" if _fts_available(db) else "content_only_fts_unavailable",
        "fts_cleared": fts_cleared, "documents": counts,
        "fts_available": _fts_available(db),
    }
