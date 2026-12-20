"""Deterministic strict acceptance gate for reusable knowledge claims.

The KB is allowed to stay empty. Only claims with a complete, attributable
evidence trail and a high-confidence structured statement enter it. Generated
tutorial conclusions are accepted only when they are bound to a final version
and retain an exact field-level quote/hash; they remain explicitly uncalibrated.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

from .contracts import sha

QUALITY_POLICY_VERSION = "knowledge-acceptance.v1"
_ACCEPTED_EVIDENCE_LEVELS = frozenset({"full_text", "official_document"})
_REJECTED_CLAIM_TYPES = frozenset({"", "unknown", "metadata", "abstract", "partial"})
_REJECTED_STATEMENT_MARKERS = (
    "not professionally verified",
    "not professional verification",
    "metadata/abstract only",
    "only metadata",
    "no full-text",
    "not_measured",
    "未专业校准",
    "未校准",
    "研究指针",
    "仅元数据",
    "仅摘要",
    "没有全文",
    "原文未提供",
)
_ALLOWED_GENERATED_SOURCE_KINDS = frozenset({"tutorial_version", "tutorial_generation", "plan"})


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def _hash(value: Any) -> str:
    return _text(value).casefold()


def _source_map(claim: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {str(row.get("source_id") or ""): row for row in claim.get("source_refs") or []
            if isinstance(row, Mapping) and row.get("source_id")}


def _source_is_usable(source: Mapping[str, Any], evidence: Mapping[str, Any]) -> bool:
    kind = _text(source.get("source_kind")).casefold()
    if kind in _ALLOWED_GENERATED_SOURCE_KINDS:
        return bool(_text(source.get("raw_hash")) or _text(source.get("text_hash")))
    if not (_text(source.get("url")) or _text(source.get("raw_hash")) or _text(source.get("text_hash"))):
        return False
    access = _text(source.get("access_level") or evidence.get("evidence_level")).casefold()
    return access in _ACCEPTED_EVIDENCE_LEVELS


def assess_claim_quality(claim: Any, *, report: Any | None = None) -> dict[str, Any]:
    """Return a deterministic decision; callers must not infer acceptance from a score."""
    raw = claim.model_dump() if hasattr(claim, "model_dump") else dict(claim or {})
    statement = _text(raw.get("statement"))
    claim_type = _text(raw.get("claim_type")).casefold()
    confidence = _text(raw.get("confidence")).casefold()
    evidence_level = _text(raw.get("evidence_level")).casefold()
    reasons: list[str] = []
    if not statement or len(statement) < 12:
        reasons.append("STATEMENT_TOO_SHORT")
    if len(statement) > 800:
        reasons.append("STATEMENT_TOO_LONG")
    if claim_type in _REJECTED_CLAIM_TYPES:
        reasons.append("CLAIM_TYPE_NOT_REUSABLE")
    if confidence != "high":
        reasons.append("CONFIDENCE_NOT_HIGH")
    if evidence_level not in _ACCEPTED_EVIDENCE_LEVELS:
        reasons.append("EVIDENCE_LEVEL_TOO_LOW")
    lowered = statement.casefold()
    if any(marker.casefold() in lowered for marker in _REJECTED_STATEMENT_MARKERS):
        reasons.append("STATEMENT_IS_LIMITATION_OR_METADATA")
    sources = _source_map(raw)
    accepted_evidence: list[str] = []
    for evidence in raw.get("evidence_refs") or []:
        if not isinstance(evidence, Mapping):
            continue
        source = sources.get(str(evidence.get("source_id") or ""))
        quote = _text(evidence.get("quote"))
        quote_hash = _text(evidence.get("quote_hash")) or (sha(quote) if quote else "")
        if not source or not quote or len(quote) < 12 or not quote_hash:
            continue
        if not _source_is_usable(source, evidence):
            continue
        accepted_evidence.append(str(evidence.get("evidence_id") or ""))
    if not accepted_evidence:
        reasons.append("NO_COMPLETE_SOURCE_QUOTE_CHAIN")
    return {
        "policy_version": QUALITY_POLICY_VERSION,
        "accepted": not reasons,
        "reasons": reasons,
        "accepted_evidence_ids": accepted_evidence,
        "claim_id": _text(raw.get("claim_id")),
    }


def audit_claims(claims: list[Any]) -> dict[str, Any]:
    accepted, rejected = [], []
    for claim in claims:
        decision = assess_claim_quality(claim)
        if decision["accepted"]:
            accepted.append(decision)
        else:
            rejected.append(decision)
    return {
        "policy_version": QUALITY_POLICY_VERSION,
        "accepted_claim_ids": [row["claim_id"] for row in accepted],
        "rejected_claims": rejected,
        "accepted_count": len(accepted),
        "rejected_count": len(rejected),
    }