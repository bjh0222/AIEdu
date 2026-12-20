"""Validated full-text material evidence for C->B->C repair loops.

The helper never trusts a path, filename, excerpt or count supplied by a model.
It binds the complete extracted UTF-8 source, its original container hash, and
the frozen plan's exact chunk identities. Missing/corrupt/unmapped evidence is
rejected before any model dispatch. The package is evidence for generation and
review; it is not registered as a candidate document that can independently
prove a learner-facing claim.
"""
from __future__ import annotations

import json
import re

from .contracts import DomainError, digest, sha

SCHEMA_VERSION = "aiedu.material-evidence.v1"


def _goal_id_for_state(db, state, supplied=None):
    if supplied:
        return supplied
    if state.get("goal_id"):
        return state["goal_id"]
    artifact_id = state.get("artifact_id")
    if not artifact_id:
        raise DomainError("MATERIAL_EVIDENCE_TASK_UNBOUND", 422)
    from ..models import Tutorial
    tutorial = db.get(Tutorial, artifact_id)
    if tutorial is None:
        raise DomainError("MATERIAL_EVIDENCE_TASK_UNBOUND", 422)
    return tutorial.goal_id


def _manifest(material):
    from .runtime import load
    try:
        value = load(material.manifest_json)
    except (TypeError, ValueError) as exc:
        raise DomainError("MATERIAL_EVIDENCE_MANIFEST_INVALID", 422, source_id=material.id) from exc
    if not isinstance(value, dict):
        raise DomainError("MATERIAL_EVIDENCE_MANIFEST_INVALID", 422, source_id=material.id)
    return value


def _chunk_identity(source_id, chunk, text):
    raw = text.encode("utf-8")
    required = {"chunk_id", "source_id", "revision", "sha256", "start_byte", "end_byte", "source_locator"}
    if not isinstance(chunk, dict) or not required <= set(chunk):
        raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id)
    if chunk.get("source_id") != source_id:
        raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="source_id")
    if type(chunk.get("revision")) is not int or type(chunk.get("start_byte")) is not int or type(chunk.get("end_byte")) is not int:
        raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="offsets")
    start, end = chunk["start_byte"], chunk["end_byte"]
    if not 0 <= start < end <= len(raw):
        raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="bounds")
    fragment = raw[start:end]
    try:
        fragment.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="utf8") from exc
    if chunk.get("sha256") != sha(fragment):
        raise DomainError("MATERIAL_EVIDENCE_HASH_MISMATCH", 422, source_id=source_id, field="chunk_sha256")
    expected_id = digest([source_id, chunk["revision"], start, end, sha(fragment)])
    if chunk.get("chunk_id") != expected_id:
        raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="chunk_id")
    return expected_id


def selected_material_evidence(state, *, db=None, goal_id=None, store=None):
    """Return a complete, hash-bound package for every selected source.

    ``None`` is returned for a source-free task so historical request identities
    and exact data/system/entries are unchanged. For a sourced task every error
    is fail-closed before the caller invokes a model.
    """
    from .materials import planning_only_material_policy
    if planning_only_material_policy(state):
        # A consumed the source semantically into a self-contained plan. Later
        # roles must not receive or independently re-derive source text.
        return None
    context = state.get("context", {}) if isinstance(state, dict) else {}
    ids = list(context.get("material_ids", []) or [])
    if not ids:
        return None
    if any(not isinstance(source_id, str) or not source_id for source_id in ids):
        raise DomainError("MATERIAL_EVIDENCE_UNBOUND", 422)

    from ..db import SessionLocal
    from ..models import GoalMaterial
    from .materials import verify_coverage
    from .runtime import load
    from .storage import BlobStore

    owns_db = db is None
    if owns_db:
        db = SessionLocal()
    try:
        expected_goal = _goal_id_for_state(db, state, goal_id)
        blob = store or BlobStore()
        sources = []
        all_chunks = {}
        for source_id in ids:
            material = db.get(GoalMaterial, source_id)
            if material is None or material.goal_id != expected_goal:
                raise DomainError("MATERIAL_EVIDENCE_UNBOUND", 422, source_id=source_id)
            if material.status != "ready" or material.extract_status != "ok":
                raise DomainError("MATERIAL_INCOMPLETE", 422, source_id=source_id)
            extracted_hash = material.extracted_hash
            if not isinstance(extracted_hash, str) or len(extracted_hash) != 64:
                raise DomainError("MATERIAL_EVIDENCE_HASH_MISMATCH", 422, source_id=source_id, field="extracted_hash")
            manifest = _manifest(material)
            if manifest.get("source_id") != source_id or manifest.get("extracted_hash") != extracted_hash:
                raise DomainError("MATERIAL_EVIDENCE_UNBOUND", 422, source_id=source_id, field="manifest")
            raw_hash = manifest.get("raw_hash")
            if not isinstance(raw_hash, str) or len(raw_hash) != 64:
                raise DomainError("MATERIAL_EVIDENCE_HASH_MISMATCH", 422, source_id=source_id, field="raw_hash")
            extracted = blob.get(extracted_hash)
            if sha(extracted) != extracted_hash:
                raise DomainError("MATERIAL_EVIDENCE_HASH_MISMATCH", 422, source_id=source_id, field="extracted_blob")
            try:
                text = extracted.decode("utf-8", errors="strict")
            except UnicodeDecodeError as exc:
                raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="utf8") from exc
            raw = blob.get(raw_hash)
            if sha(raw) != raw_hash:
                raise DomainError("MATERIAL_EVIDENCE_HASH_MISMATCH", 422, source_id=source_id, field="raw_blob")
            chunks = manifest.get("chunks")
            if not isinstance(chunks, list) or (text and not chunks):
                raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="chunks")
            revision = manifest.get("revision")
            if type(revision) is not int or revision < 1:
                raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="revision")
            seen = set()
            for chunk in chunks:
                if not isinstance(chunk, dict) or chunk.get("revision") != revision:
                    raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="revision")
                chunk_id = _chunk_identity(source_id, chunk, text)
                if chunk_id in seen or chunk_id in all_chunks:
                    raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id, field="duplicate_chunk")
                seen.add(chunk_id)
                all_chunks[chunk_id] = source_id
            coverage = verify_coverage(text, chunks)
            if not coverage.get("complete"):
                raise DomainError("MATERIAL_EVIDENCE_CHUNK_INVALID", 422, source_id=source_id,
                                  field="coverage", errors=coverage.get("errors", []))
            source = {
                "source_id": source_id,
                "source_hash": extracted_hash,
                "raw_hash": raw_hash,
                "revision": revision,
                "manifest_hash": digest(manifest),
                "text": text,
                "text_bytes": len(extracted),
                "chunks": chunks,
                "coverage": coverage,
            }
            # Preserve the exact manifest metadata needed to identify the
            # source format without exposing host paths or raw container bytes.
            for key in ("extractor_version", "encoding", "policy_version", "source_segments"):
                if key in manifest:
                    source[key] = manifest[key]
            sources.append(source)

        plan_units = state.get("plan", {}).get("units", []) if isinstance(state, dict) else []
        if not isinstance(plan_units, list) or not plan_units:
            raise DomainError("MATERIAL_EVIDENCE_PLAN_UNBOUND", 422)
        mappings = []
        mapped = set()
        for unit in plan_units:
            if not isinstance(unit, dict) or not unit.get("unit_id"):
                raise DomainError("MATERIAL_EVIDENCE_PLAN_UNBOUND", 422)
            chunk_ids = unit.get("material_chunk_ids", [])
            if chunk_ids is None:
                chunk_ids = []
            if not isinstance(chunk_ids, list) or any(not isinstance(c, str) for c in chunk_ids):
                raise DomainError("MATERIAL_EVIDENCE_PLAN_COVERAGE", 422, unit_id=unit.get("unit_id"))
            if any(c not in all_chunks for c in chunk_ids):
                raise DomainError("MATERIAL_EVIDENCE_PLAN_COVERAGE", 422, unit_id=unit.get("unit_id"))
            if not chunk_ids and unit.get("artifact_role") != "book_level":
                raise DomainError("MATERIAL_EVIDENCE_PLAN_COVERAGE", 422, unit_id=unit.get("unit_id"),
                                  field="missing_unit_mapping")
            mapped.update(chunk_ids)
            mappings.append({"unit_id": unit["unit_id"], "material_chunk_ids": list(chunk_ids),
                             "source_ids": sorted({all_chunks[c] for c in chunk_ids})})
        out_of_scope = sorted(set(all_chunks) - mapped)
        package = {
            "schema_version": SCHEMA_VERSION,
            "plan_hash": state.get("plan", {}).get("plan_hash"),
            "context_hash": context.get("context_hash"),
            "sources": sources,
            "plan_bindings": mappings,
            "coverage": {
                "complete": True,
                "source_count": len(sources),
                "chunk_count": len(all_chunks),
                "plan_mapped_chunk_count": len(mapped),
                "out_of_scope_chunk_count": len(out_of_scope),
                "out_of_scope_chunk_ids": out_of_scope,
            },
        }
        package["package_hash"] = digest(package)
        return package
    finally:
        if owns_db:
            db.close()

CLAIM_LEDGER_SCHEMA_VERSION = "aiedu.material-claim-ledger.v1"
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", __import__("re").MULTILINE)
_CJK_OR_WORD = re.compile(r"[A-Za-z]{3,}|[\u3400-\u9fff]{2,}")


def _heading_parts(title):
    value = str(title or "").strip()
    match = re.match(
        r"^\s*((?:\d+(?:\.\d+)*)|(?:[一二三四五六七八九十百]+))(?:[、.．])?\s*(.*)$",
        value,
    )
    if not match:
        return "", value
    number = match.group(1)
    return number, match.group(2).strip()


def _claim_kind(text):
    value = str(text or "").casefold()
    if re.search(r"(未知|待定|待确认|未验证|无法确认|尚不明确|unknown|not verified|not yet|tbd)", value):
        return "unknown"
    if re.search(r"(必须|应当|需要|不得|禁止|要求|建议|应|should|must|required|recommended|do not|forbidden)", value):
        return "advice"
    return "fact"


def _terms(text):
    return {
        token.casefold() for token in _CJK_OR_WORD.findall(str(text or ""))
        if len(token) >= 2
    }


def _unit_text(unit):
    values = [
        unit.get("title", ""),
        *(unit.get("concepts") or []),
        *(unit.get("generation_requirements") or []),
        *(unit.get("acceptance_criteria") or []),
        *(unit.get("required_sections") or []),
    ]
    return " ".join(str(value) for value in values if value)


def _claim_units(text, heading, units, allowed_titles=None):
    allowed = {str(value) for value in (allowed_titles or [])}
    candidates = [unit for unit in units if not allowed or str(unit.get("title")) in allowed]
    if allowed and not candidates:
        # A's material analysis is checked against teaching-arrangement titles;
        # the final plan may rename a unit through its frozen layout mapping.
        candidates = list(units)
    claim_terms = _terms(text) | _terms(heading)
    scored = []
    for unit in candidates:
        overlap = claim_terms & _terms(_unit_text(unit))
        if overlap:
            scored.append((len(overlap), len(str(unit.get("title", ""))), unit))
    scored.sort(key=lambda row: (-row[0], -row[1], str(row[2].get("title", ""))))
    selected = [row[2] for row in scored[:3]]
    if not selected:
        selected = candidates
    return selected


def _section_blocks(text, start, end):
    body = text[start:end]
    leading_newlines = len(body) - len(body.lstrip("\n"))
    body = body[leading_newlines:]
    base = start + leading_newlines
    blocks = []
    for match in re.finditer(r"(?:^|\n[ \t]*\n)([^\n].*?)(?=\n[ \t]*\n|\Z)", body, re.DOTALL):
        raw = match.group(1)
        leading = len(raw) - len(raw.lstrip())
        trailing = len(raw) - len(raw.rstrip())
        block = raw.strip()
        if len(block) < 12 or not _CJK_OR_WORD.search(block):
            continue
        absolute_start = base + match.start(1) + leading
        absolute_end = base + match.start(1) + len(raw) - trailing
        blocks.append((absolute_start, absolute_end, block))
    return blocks


def _bounded_excerpt(text, start, end, limit):
    fragment = text[start:end]
    if len(fragment) <= limit:
        return start, end, fragment
    cut = limit
    window = fragment[:limit]
    boundary = max(window.rfind("\n"), window.rfind("。"), window.rfind("！"), window.rfind("？"), window.rfind("."))
    if boundary >= limit // 2:
        cut = boundary + 1
    while cut > 0 and fragment[cut - 1].isspace():
        cut -= 1
    return start, start + cut, fragment[:cut].rstrip()


def build_material_claim_ledger(materials, units, material_analysis=None, *, max_quote_chars=1400,
                                max_claims_per_section=1, max_claims=240):
    """Build exact, source-bound claim identities from A-visible material text.

    The model may select which claims support a blueprint decision, but it never
    authors the locator, quote hash, document title or heading. Unit assignment
    combines A's explicit applied_to_units decision with deterministic lexical
    matching and a conservative fallback to the A-approved unit set.
    """
    normalized_units = [dict(unit) for unit in (units or []) if isinstance(unit, dict) and unit.get("title")]
    if not normalized_units:
        raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="no_plan_units")
    decisions = {}
    for row in (material_analysis or {}).get("decisions", []):
        if isinstance(row, dict) and row.get("source_id"):
            decisions[str(row["source_id"])] = row

    sources, claims = [], []
    for material in materials or []:
        if not isinstance(material, dict):
            continue
        source_id = str(material.get("source_id") or "").strip()
        text_value = material.get("text")
        if not source_id or not isinstance(text_value, str) or not text_value.strip():
            continue
        source_hash = str(material.get("source_hash") or sha(text_value))
        headings = list(_HEADING.finditer(text_value))
        document_title = str(material.get("title") or material.get("filename") or "").strip()
        if headings:
            first_h1 = next((match for match in headings if len(match.group(1)) == 1), None)
            if first_h1:
                document_title = first_h1.group(2).strip()
        if not document_title:
            document_title = source_id
        decision = decisions.get(source_id) or {}
        allowed_titles = [str(value) for value in (decision.get("applied_to_units") or []) if value]
        source_row = {
            "source_id": source_id,
            "document_title": document_title,
            "filename": str(material.get("filename") or ""),
            "source_hash": source_hash,
            "raw_hash": str(material.get("raw_hash") or ""),
            "revision": int(material.get("revision") or 1),
            "text_chars": len(text_value),
            "text_bytes": len(text_value.encode("utf-8")),
            "material_analysis_applicability": decision.get("applicability"),
        }
        sources.append(source_row)

        if headings:
            stack = []
            sections = []
            for index, match in enumerate(headings):
                level = len(match.group(1))
                title = match.group(2).strip()
                number, clean_title = _heading_parts(title)
                while stack and stack[-1][0] >= level:
                    stack.pop()
                path = [row[2] for row in stack] + [clean_title]
                end = headings[index + 1].start() if index + 1 < len(headings) else len(text_value)
                sections.append({
                    "level": level,
                    "heading_number": number,
                    "heading_title": clean_title,
                    "heading_path": path,
                    "body_start": match.end(),
                    "end": end,
                })
                stack.append((level, number, clean_title))
        else:
            sections = [{
                "level": 0,
                "heading_number": "",
                "heading_title": document_title,
                "heading_path": [document_title],
                "body_start": 0,
                "end": len(text_value),
            }]

        source_claims = []
        for section in sections:
            blocks = _section_blocks(text_value, section["body_start"], section["end"])
            ranked = []
            for block_start, block_end, block in blocks:
                matched_units = _claim_units(block, section["heading_title"], normalized_units, allowed_titles)
                ranked.append((len(matched_units), block_start, block_end, block, matched_units))
            ranked.sort(key=lambda row: (-row[0], row[1]))
            for _, start, end, block, matched_units in ranked[:max_claims_per_section]:
                start, end, quote = _bounded_excerpt(text_value, start, end, max_quote_chars)
                if not quote:
                    continue
                quote_hash = sha(quote.encode("utf-8"))
                unit_ids = [str(unit.get("unit_id") or unit.get("title")) for unit in matched_units]
                unit_titles = [str(unit.get("title")) for unit in matched_units]
                claim_id = "material-claim:" + digest({
                    "source_id": source_id,
                    "source_hash": source_hash,
                    "locator": f"text:{start}:{end}",
                    "quote_hash": quote_hash,
                    "heading_path": section["heading_path"],
                    "unit_ids": unit_ids,
                })[:24]
                source_claims.append({
                    "claim_id": claim_id,
                    "source_id": source_id,
                    "source_hash": source_hash,
                    "document_title": document_title,
                    "heading_number": section["heading_number"],
                    "heading_title": section["heading_title"],
                    "heading_path": list(section["heading_path"]),
                    "locator": f"text:{start}:{end}",
                    "quote": quote,
                    "quote_hash": quote_hash,
                    "claim_type": _claim_kind(quote),
                    "classification_basis": "deterministic_modal_marker.v1",
                    "unit_ids": unit_ids,
                    "unit_titles": unit_titles,
                    "material_analysis_applicability": decision.get("applicability"),
                    "status": "candidate",
                })
        claims.extend(source_claims[:max(0, max_claims - len(claims))])
        if len(claims) >= max_claims:
            break

    unit_bindings = []
    for unit in normalized_units:
        unit_id = str(unit.get("unit_id") or unit.get("title"))
        title = str(unit.get("title"))
        claim_ids = [claim["claim_id"] for claim in claims if unit_id in claim["unit_ids"] or title in claim["unit_titles"]]
        unit_bindings.append({"unit_id": unit_id, "unit_title": title, "claim_ids": claim_ids})
    actual_titles = {str(unit.get("title")) for unit in normalized_units}
    required_titles = {
        str(value)
        for decision in decisions.values()
        if decision.get("applicability") in {"primary", "supporting", "example", "constraint", "data", "conflicting"}
        for value in (decision.get("applied_to_units") or [])
    } & actual_titles
    if not required_titles:
        required_titles = actual_titles
    missing = sorted(
        title for title in required_titles
        if not any(binding["unit_title"] == title and binding["claim_ids"] for binding in unit_bindings)
    )
    ledger = {
        "schema_version": CLAIM_LEDGER_SCHEMA_VERSION,
        "method_version": "deterministic_markdown_claim_ledger.v1",
        "sources": sources,
        "source_claims": claims,
        "unit_bindings": unit_bindings,
        "coverage": {
            "complete": bool(claims) and not missing,
            "claim_count": len(claims),
            "source_count": len(sources),
            "required_unit_titles": sorted(required_titles),
            "missing_unit_titles": missing,
        },
    }
    ledger["ledger_hash"] = digest(ledger)
    return ledger


def validate_material_claim_ledger(ledger, *, required_unit_titles=None, require_claims=True):
    if not isinstance(ledger, dict):
        raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="ledger_missing")
    declared_hash = ledger.get("ledger_hash")
    hash_input = {key: value for key, value in ledger.items() if key != "ledger_hash"}
    if not declared_hash or digest(hash_input) != declared_hash:
        raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="ledger_hash_invalid")
    claims = ledger.get("source_claims")
    if not isinstance(claims, list):
        raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="claims_missing")
    if require_claims and not claims:
        raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="no_bound_claims")
    source_ids = {
        row.get("source_id") for row in ledger.get("sources", [])
        if isinstance(row, dict) and row.get("source_id")
    }
    seen = set()
    for claim in claims:
        if not isinstance(claim, dict) or not claim.get("claim_id") or claim.get("claim_id") in seen:
            raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="claim_identity_invalid")
        seen.add(claim["claim_id"])
        if claim.get("source_id") not in source_ids:
            raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="claim_source_unbound",
                              claim_id=claim.get("claim_id"))
        quote = claim.get("quote")
        if not isinstance(quote, str) or not quote or sha(quote.encode("utf-8")) != claim.get("quote_hash"):
            raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="claim_quote_hash_invalid",
                              claim_id=claim.get("claim_id"))
        if not str(claim.get("locator", "")).startswith("text:"):
            raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="claim_locator_invalid",
                              claim_id=claim.get("claim_id"))
        if not claim.get("document_title") or not claim.get("heading_title"):
            raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="claim_heading_invalid",
                              claim_id=claim.get("claim_id"))
    required = set(required_unit_titles or ledger.get("coverage", {}).get("required_unit_titles", []))
    missing = sorted(
        title for title in required
        if not any(binding.get("unit_title") == title and binding.get("claim_ids")
                   for binding in ledger.get("unit_bindings", []) if isinstance(binding, dict))
    )
    if missing:
        raise DomainError("MATERIAL_CITATION_UNSATISFIABLE", 422, reason="unit_claim_coverage_missing",
                          missing_unit_titles=missing)
    return ledger


def claim_bindings_view(ledger, claims=None):
    rows = claims if claims is not None else (ledger or {}).get("source_claims", [])
    return [
        {key: row.get(key) for key in (
            "claim_id", "source_id", "document_title", "heading_number", "heading_title",
            "claim_type", "quote_hash", "locator",
        )}
        for row in rows if isinstance(row, dict) and row.get("claim_id")
    ]


def validate_material_claim_citations(text, bindings, *, require_citation=True):
    if not isinstance(text, str):
        raise DomainError("MATERIAL_CLAIM_UNBOUND", 422, reason="body_invalid")
    if "〔材料事实｜" in text:
        raise DomainError("MATERIAL_CLAIM_FORGED_HEADING", 422,
                          reason="manual_material_citation_forbidden")
    known = {row["claim_id"] for row in bindings if isinstance(row, dict) and row.get("claim_id")}
    used = re.findall(r"\[\[claim:([^\]]+)\]\]", text)
    unknown = sorted({value for value in used if value not in known})
    if unknown:
        raise DomainError("MATERIAL_CLAIM_UNBOUND", 422, claim_ids=unknown)
    if require_citation and not used:
        raise DomainError("MATERIAL_CITATION_REQUIRED", 422,
                          reason="unit_requires_material_claim_citation")
    return list(dict.fromkeys(used))


def render_material_claim_citations(text, bindings):
    used = validate_material_claim_citations(text, bindings)
    by_id = {row["claim_id"]: row for row in bindings if isinstance(row, dict) and row.get("claim_id")}

    def replace(match):
        claim = by_id[match.group(1)]
        heading = " ".join(value for value in (claim.get("heading_number"), claim.get("heading_title")) if value)
        return f"〔材料事实｜{claim['document_title']} > {heading}〕"

    return {"text": re.sub(r"\[\[claim:([^\]]+)\]\]", replace, text), "claim_ids": used,
            "citation_count": len(used)}

