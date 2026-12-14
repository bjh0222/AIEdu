"""Versioned contracts for A knowledge needs, Research Reports and KB registration."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


TASK_CONTRACT_VERSION = "A-task-contract.v1"
SPEC_PROFILE_VERSION = "spec-extraction.v1"
RESEARCH_REPORT_VERSION = "research-report.v1"
RESEARCH_BUNDLE_VERSION = "A1-research-bundle.v1"
RESEARCH_PIPELINE_VERSION = "knowledge-need-local-first.v1"
RESEARCH_POLICY_VERSION = "task-research-policy.v2"


class StrictContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FieldResolution(StrictContract):
    field_path: str = Field(min_length=1)
    basis: Literal["explicit_user", "material", "derived", "assumption", "unknown"]
    source_ref: str = ""
    quote: str = ""
    rationale: str = ""
    conditions: list[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low", "unknown"] = "unknown"
    limitations: list[str] = Field(default_factory=list)


class ArtifactContract(StrictContract):
    binding_id: str = Field(min_length=1)
    spec_id: str = ""
    spec_version: int | None = Field(default=None, ge=1)
    spec_snapshot_hash: str = ""
    profile_id: str = Field(min_length=1)
    profile_version: Literal["spec-extraction.v1"] = SPEC_PROFILE_VERSION
    profile_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    scene: str = Field(min_length=1)
    artifact_role: str = Field(min_length=1)
    fields: dict = Field(default_factory=dict)
    field_resolution: list[FieldResolution] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)


class KnowledgeNeed(StrictContract):
    need_id: str = Field(min_length=1)
    binding_id: str = Field(min_length=1)
    field_path: str = Field(min_length=1)
    need_kind: Literal[
        "definition", "fact", "theorem_rule", "official_behavior",
        "curriculum_scope", "assessment_rule", "pedagogy", "context",
        "version_difference",
    ]
    question: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    required_evidence_level: Literal[
        "metadata", "abstract", "full_text", "official_document", "partial_text",
    ] = "full_text"
    sufficiency_rule: Literal[
        "one_official", "one_primary", "one_primary_or_two_secondary",
        "two_independent", "best_available",
    ] = "one_primary_or_two_secondary"
    public_query_hint: str = ""
    priority: Literal["critical", "useful", "background"] = "useful"


class TaskCommon(StrictContract):
    user_goal: str = ""
    target_learner: str = ""
    learner_start: str = ""
    desired_outcomes: list[str] = Field(default_factory=list)
    in_scope: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    hard_constraints: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)


class TaskContract(StrictContract):
    contract_version: Literal["A-task-contract.v1"] = TASK_CONTRACT_VERSION
    domain_key: str = Field(min_length=1)
    branch: str = ""
    scene: str = Field(min_length=1)
    artifact_role: str = Field(min_length=1)
    generation_scope: Literal["focused", "system"]
    task_common: TaskCommon
    artifact_contracts: list[ArtifactContract] = Field(min_length=1)
    knowledge_need_map: list[KnowledgeNeed] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)


class ResearchSourceRef(StrictContract):
    source_id: str = Field(min_length=1)
    source_kind: str = ""
    title: str = ""
    url: str = ""
    publisher: str = ""
    access_level: str = ""
    license: str = ""
    raw_hash: str = ""
    text_hash: str = ""


class ResearchEvidenceRef(StrictContract):
    evidence_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    quote: str = ""
    quote_hash: str = ""
    locator: str = ""
    evidence_level: str = "full_text"
    status: Literal["candidate", "supported", "conflicted"] = "candidate"


class ResearchClaim(StrictContract):
    claim_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    claim_type: str = ""
    field_paths: list[str] = Field(default_factory=list)
    evidence_level: Literal["metadata", "abstract", "full_text", "official_document", "partial_text"]
    source_refs: list[ResearchSourceRef] = Field(default_factory=list)
    evidence_refs: list[ResearchEvidenceRef] = Field(default_factory=list)
    scope: str = ""
    conditions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low", "unknown"] = "unknown"
    conflict_refs: list[str] = Field(default_factory=list)


class ResearchGap(StrictContract):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    severity: Literal["info", "warning", "limitation"] = "limitation"
    field_paths: list[str] = Field(default_factory=list)
    attempted_actions: list[str] = Field(default_factory=list)


class ResearchConflict(StrictContract):
    conflict_id: str = Field(min_length=1)
    claim_ids: list[str] = Field(min_length=1)
    scope: str = ""
    reason: str = Field(min_length=1)
    status: Literal["open", "preserved", "resolved"] = "preserved"


class ResearchSearchTrace(StrictContract):
    local_queried: bool = False
    external_enabled: bool = False
    external_attempted: bool = False
    queries: list[str] = Field(default_factory=list)
    indexes: list[str] = Field(default_factory=list)
    failures: list[dict] = Field(default_factory=list)


class ResearchRegistration(StrictContract):
    status: Literal["not_required", "pending", "registered", "failed"] = "not_required"
    source_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    asset_refs: list[dict] = Field(default_factory=list)
    error_code: str = ""


class ResearchQualityAudit(StrictContract):
    policy_version: str = "knowledge-acceptance.v1"
    accepted_claim_ids: list[str] = Field(default_factory=list)
    rejected_claims: list[dict] = Field(default_factory=list)
    accepted_count: int = 0
    rejected_count: int = 0


class ResearchReport(StrictContract):
    contract_version: Literal["research-report.v1"] = RESEARCH_REPORT_VERSION
    report_id: str = Field(min_length=1)
    task_id: str = ""
    run_id: str = ""
    need_id: str = Field(min_length=1)
    binding_id: str = ""
    field_path: str = ""
    question: str = ""
    scope: str = ""
    answer: str = ""
    answer_status: Literal["answered", "partial", "insufficient", "no_relevant_evidence", "conflicting"]
    claims: list[ResearchClaim] = Field(default_factory=list)
    conflicts: list[ResearchConflict] = Field(default_factory=list)
    gaps: list[ResearchGap] = Field(default_factory=list)
    search_trace: ResearchSearchTrace = Field(default_factory=ResearchSearchTrace)
    registration: ResearchRegistration = Field(default_factory=ResearchRegistration)
    quality_audit: ResearchQualityAudit = Field(default_factory=ResearchQualityAudit)
    report_hash: str = ""
    created_at: str = ""


class ResearchBundle(StrictContract):
    contract_version: Literal["A1-research-bundle.v1"] = RESEARCH_BUNDLE_VERSION
    report_refs: list[dict] = Field(default_factory=list)
    usable_claims: list[ResearchClaim] = Field(default_factory=list)
    gaps: list[ResearchGap] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    has_raw_web_text: Literal[False] = False
    has_source_urls: Literal[False] = False

    @model_validator(mode="after")
    def reject_source_urls(self):
        if any(ref.url for claim in self.usable_claims for ref in claim.source_refs):
            raise ValueError("RESEARCH_BUNDLE_SOURCE_URL_FORBIDDEN")
        return self


def validate_task_contract(value: dict) -> TaskContract:
    return TaskContract.model_validate(value)


def validate_research_report(value: dict) -> ResearchReport:
    return ResearchReport.model_validate(value)


def validate_research_bundle(value: dict) -> ResearchBundle:
    return ResearchBundle.model_validate(value)
