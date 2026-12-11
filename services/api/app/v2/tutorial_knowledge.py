"""Promote structured conclusions from a completed tutorial into the local KB.

This is deliberately not a free-form body scraper. Only frozen A1 unit fields
(``knowledge_chain`` and ``misconceptions``) become claims. Each claim is bound
to the final TutorialVersion hash and a field-level quote, then goes through the
same strict acceptance gate as external research. The KB may legitimately
accept zero claims.
"""
from __future__ import annotations

from typing import Any, Mapping

from sqlalchemy.orm import Session

from ..models import TutorialVersion
from .contracts import digest, sha
from .knowledge_quality import QUALITY_POLICY_VERSION, audit_claims
from .research_contracts import RESEARCH_REPORT_VERSION, ResearchReport


def _report_id(task_id: str, version_id: str) -> str:
    return "tutorial:" + digest({"task_id": task_id, "version_id": version_id})[:24]


def _source(version: TutorialVersion, unit_title: str, unit_hash: str) -> dict[str, Any]:
    return {
        "source_id": f"tutorial:{version.id}",
        "source_kind": "tutorial_version",
        "title": unit_title[:500],
        "url": "",
        "publisher": "",
        "access_level": "final_version",
        "license": "internal_generated_uncalibrated",
        "raw_hash": version.content_hash or "",
        "text_hash": unit_hash,
    }


def _claim(
    *, version: TutorialVersion, unit: Mapping[str, Any], index: int,
    field_name: str, statement: str, claim_type: str, conditions: list[str] | None = None,
) -> dict[str, Any]:
    unit_id = str(unit.get("unit_id") or "")
    unit_title = str(unit.get("title") or "未命名单元")
    unit_hash = digest({"unit": unit, "version": version.content_hash})
    source = _source(version, unit_title, unit_hash)
    statement = " ".join(statement.split()).strip()
    topic_suffix = digest([field_name, statement])[:16]
    evidence_id = "tutorial-evidence:" + digest([version.id, unit_id, field_name, index])[:24]
    return {
        "claim_id": "tutorial-claim:" + digest([version.id, unit_id, field_name, index, statement])[:24],
        "statement": statement,
        "claim_type": claim_type,
        "field_paths": [f"fields.knowledge_units[].{field_name}.{topic_suffix}"],
        "evidence_level": "full_text",
        "source_refs": [source],
        "evidence_refs": [{
            "evidence_id": evidence_id,
            "source_id": source["source_id"],
            "quote": statement,
            "quote_hash": sha(statement),
            "locator": f"{unit_title}:{field_name}[{index}]",
            "evidence_level": "full_text",
            "status": "supported",
        }],
        "scope": unit_title,
        "conditions": list(conditions or []),
        "limitations": ["tutorial_generated_not_professionally_calibrated"],
        "confidence": "high",
        "conflict_refs": [],
    }


def build_tutorial_report(state: Mapping[str, Any], version: TutorialVersion, *, run_id: str = "") -> ResearchReport:
    context = state.get("context") if isinstance(state.get("context"), Mapping) else {}
    task_id = str(state.get("goal_id") or context.get("task_id") or "")
    run_id = str(run_id or state.get("run_id") or "")
    plan = state.get("plan") if isinstance(state.get("plan"), Mapping) else {}
    units = [row for row in plan.get("units") or [] if isinstance(row, Mapping)]
    claims: list[dict[str, Any]] = []
    for unit in units:
        arrangement = unit.get("teaching_arrangement") if isinstance(unit.get("teaching_arrangement"), Mapping) else {}
        for index, chain in enumerate(arrangement.get("knowledge_chain") or []):
            if not isinstance(chain, Mapping):
                continue
            source_concept = str(chain.get("source_concept") or "").strip()
            target_concept = str(chain.get("target_concept") or "").strip()
            relation = str(chain.get("relation") or "").strip()
            if not source_concept or not target_concept or not relation:
                continue
            statement = f"{source_concept} {relation} {target_concept}"
            condition = str(chain.get("condition") or "").strip()
            if condition:
                statement += f"；条件：{condition}"
            claims.append(_claim(
                version=version, unit=unit, index=index, field_name="knowledge_relations",
                statement=statement, claim_type="relation", conditions=[condition] if condition else [],
            ))
        for index, misconception in enumerate(arrangement.get("misconceptions") or []):
            statement = str(misconception or "").strip()
            if statement:
                claims.append(_claim(
                    version=version, unit=unit, index=index, field_name="misconceptions",
                    statement=statement, claim_type="misconception",
                ))
    audit = audit_claims(claims)
    return ResearchReport.model_validate({
        "contract_version": RESEARCH_REPORT_VERSION,
        "report_id": _report_id(task_id, version.id),
        "task_id": task_id,
        "run_id": run_id,
        "need_id": "tutorial-generation:" + version.id,
        "binding_id": "tutorial:" + version.id,
        "field_path": "tutorial.generated_conclusions",
        "question": "最终教程中可复用的结构化知识结论",
        "scope": str(context.get("title") or context.get("domain_key") or "tutorial"),
        "answer": "最终教程的结构化概念关系与误解边界；不是专业校准结论。",
        "answer_status": "answered" if claims else "insufficient",
        "claims": claims,
        "conflicts": [],
        "gaps": [] if claims else [{
            "code": "TUTORIAL_KB_NO_ELIGIBLE_CONCLUSIONS",
            "message": "最终教程没有可绑定的结构化知识结论。",
            "severity": "limitation",
            "field_paths": ["tutorial.generated_conclusions"],
            "attempted_actions": ["read_frozen_unit_teaching_arrangement"],
        }],
        "search_trace": {"local_queried": False, "external_enabled": False, "external_attempted": False},
        "registration": {"status": "not_required"},
        "quality_audit": audit,
        "report_hash": "",
        "created_at": "",
    })


def promote_tutorial_conclusions(db: Session, state: Mapping[str, Any], version: TutorialVersion, *, run_id: str = "") -> dict[str, Any]:
    """Build and register one deterministic tutorial report; safe to retry."""
    report = build_tutorial_report(state, version, run_id=run_id)
    audit = report.quality_audit.model_dump()
    if not report.claims:
        return {"status": "skipped", "reason": "NO_ELIGIBLE_CONCLUSIONS", "quality_audit": audit,
                "report_id": report.report_id}
    from .knowledge_base import register_research_report
    context = state.get("context") if isinstance(state.get("context"), Mapping) else {}
    receipt = register_research_report(
        db, report,
        domain_keys=[str(context.get("domain_key") or "general")],
        scenes=[str(context.get("scene") or "")],
    )
    return {"status": "registered", "quality_policy_version": QUALITY_POLICY_VERSION,
            "report_id": receipt.get("report_id"), "quality_audit": receipt.get("quality_audit", audit),
            "asset_refs": receipt.get("asset_refs", []), "reused": bool(receipt.get("reused"))}