"""Deterministic material claim ledger and claim-identity citation regression."""
from copy import deepcopy
import json

import pytest

from app.v2.contracts import DomainError, sha


SOURCE = """# 工程契约

## 12.3 租约与 fencing

状态迁移必须由确定性程序完成；租约到期后，新的 worker 必须使用 fencing token 拒绝旧写入。

## 12.4 未知结果

远端结果 unknown 时必须隔离，不得自动重放。
"""


def _analysis():
    return {
        "method_version": "A-material-analysis.v1",
        "decisions": [{
            "source_id": "source-a",
            "detected_role": "engineering contract",
            "applicability": "primary",
            "assessment": "The source defines deterministic state and unknown isolation.",
            "utilized_value": ["deterministic transitions", "unknown isolation"],
            "applied_to_units": ["租约与恢复", "未知隔离"],
            "limitations": ["No empirical capacity measurements."],
        }],
        "cross_material_findings": [],
        "unresolved": [],
    }


def _materials():
    return [{
        "source_id": "source-a",
        "filename": "contract.md",
        "title": "contract.md",
        "source_hash": sha(SOURCE),
        "text": SOURCE,
    }]


def _units():
    return [
        {"unit_id": "u1", "title": "租约与恢复", "concepts": ["fencing", "租约"],
         "generation_requirements": ["说明确定性状态迁移"], "acceptance_criteria": ["引用工程契约"]},
        {"unit_id": "u2", "title": "未知隔离", "concepts": ["unknown", "重放"],
         "generation_requirements": ["区分 unknown 与失败"], "acceptance_criteria": ["禁止自动重放"]},
    ]


def _ledger():
    from app.v2.material_evidence import build_material_claim_ledger
    return build_material_claim_ledger(_materials(), _units(), _analysis())


def _blueprint(claim=None):
    if claim is None:
        claim = _ledger()["source_claims"][0]
    return {
        "method_version": "A1-blueprint.v1",
        "task_understanding": {
            "task_type": "knowledge tutorial",
            "audience": "engineers",
            "goals": ["Explain recoverable generation workflows"],
            "constraints": ["Separate material facts, advice and unknown"],
        },
        "research_summary": {
            "key_findings": ["Lease fencing prevents stale writes."],
            "evidence_ids": ["e1"],
            "unresolved_questions": [],
        },
        "structure": {
            "units": [{
                "blueprint_unit_id": "bu1",
                "title": "租约与恢复",
                "purpose": "Explain lease fencing.",
                "required_content": ["Fencing token"],
                "depends_on_titles": [],
                "knowledge_relations": ["lease -> fencing"],
            }],
        },
        "design": {
            "difficulty_strategy": ["Explain failure modes"],
            "teaching_or_assessment_strategy": ["Contract first, then examples"],
            "required_methods": ["state transition table"],
            "avoid": ["claiming production verification"],
        },
        "acceptance": {
            "hard_requirements": ["Cite exact material heading"],
            "quality_requirements": ["Do not invent unknown facts"],
            "verification_methods": ["Claim-id citation validation"],
        },
        "flexibility": {
            "b_may_decide": ["Examples"],
            "must_return_to_a_if_changed": ["Claims and headings"],
        },
        "decisions": [{
            "decision_id": "d1",
            "statement": "Use only the frozen source claim for material facts.",
            "requirement": "must_follow",
            "evidence_requirement": "material",
            "blueprint_unit_ids": ["bu1"],
            "evidence_ids": ["e1"],
            "acceptance_method": "Every material fact has a resolved claim id.",
        }],
    }


def _evidence(claim):
    return {
        "evidence_id": "e1",
        "source": {
            "source_id": claim["source_id"],
            "url": None,
            "title": claim["document_title"],
            "source_hash": claim["source_hash"],
        },
        "claim": claim["quote"],
        "location": {
            "locator": claim["claim_id"],
            "quote_hash": claim["quote_hash"],
            "start_byte": None,
            "end_byte": None,
        },
        "scope": "lease recovery",
        "confidence": "high",
        "limitation": "Task-local engineering contract.",
        "used_for": ["d1"],
    }


def test_ledger_is_exact_hashed_and_unit_mapped():
    from app.v2.material_evidence import validate_material_claim_ledger

    ledger = _ledger()
    validate_material_claim_ledger(ledger)
    assert ledger["coverage"]["complete"] is True
    assert ledger["coverage"]["claim_count"] >= 2
    assert {claim["claim_type"] for claim in ledger["source_claims"]} >= {"advice", "unknown"}
    claim = ledger["source_claims"][0]
    start, end = map(int, claim["locator"].split(":")[1:])
    assert SOURCE[start:end].strip() == claim["quote"]
    assert claim["quote_hash"] == sha(claim["quote"])
    assert claim["heading_number"] == "12.3"
    assert claim["heading_title"] == "租约与 fencing"
    assert claim["unit_titles"] == ["租约与恢复"]


def test_unsatisfiable_ledger_fails_closed_before_blueprint_dispatch():
    from app.v2.material_evidence import build_material_claim_ledger, validate_material_claim_ledger

    ledger = build_material_claim_ledger(
        [{"source_id": "source-a", "filename": "empty.md", "source_hash": sha("empty"), "text": "# Empty\n"}],
        _units(), _analysis(),
    )
    with pytest.raises(DomainError) as exc:
        validate_material_claim_ledger(ledger)
    assert exc.value.code == "MATERIAL_CITATION_UNSATISFIABLE"


def test_a1_binds_only_existing_claim_identity_and_preserves_exact_quote():
    from app.v2.planning import bind_a1_artifact

    ledger = _ledger()
    claim = ledger["source_claims"][0]
    artifact = bind_a1_artifact(
        {"blueprint": _blueprint(claim), "evidence_records": [_evidence(claim)]},
        teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
        context={"context_hash": "c" * 64, "material_ids": ["source-a"]},
        state={"research_result": {"sources": []}, "plan": {}},
        material_claim_ledger=ledger,
    )
    record = artifact["evidence_records"][0]
    assert record["location"]["locator"] == claim["claim_id"]
    assert record["claim"] == claim["quote"]
    assert record["source"]["title"] == claim["document_title"]

    unknown = deepcopy(_evidence(claim))
    unknown["location"]["locator"] = "material-claim:unknown"
    with pytest.raises(DomainError, match="MATERIAL_CLAIM_UNBOUND"):
        bind_a1_artifact(
            {"blueprint": _blueprint(claim), "evidence_records": [unknown]},
            teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
            context={"context_hash": "c" * 64}, state={"research_result": {"sources": []}, "plan": {}},
            material_claim_ledger=ledger,
        )

    forged = deepcopy(_evidence(claim))
    forged["source"]["title"] = "伪造文档"
    with pytest.raises(DomainError, match="MATERIAL_CLAIM_FORGED_HEADING"):
        bind_a1_artifact(
            {"blueprint": _blueprint(claim), "evidence_records": [forged]},
            teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
            context={"context_hash": "c" * 64}, state={"research_result": {"sources": []}, "plan": {}},
            material_claim_ledger=ledger,
        )


def test_b_payload_carries_claim_identity_not_source_body_and_renders_citation():
    from app.v2.planning import bind_a1_artifact
    from app.v2.material_evidence import render_material_claim_citations
    from app.v2.worker import generation_user_payload

    ledger = _ledger()
    claim = ledger["source_claims"][0]
    artifact = bind_a1_artifact(
        {"blueprint": _blueprint(claim), "evidence_records": [_evidence(claim)]},
        teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
        context={"context_hash": "c" * 64, "material_ids": ["source-a"]},
        state={"research_result": {"sources": []}, "plan": {}},
        material_claim_ledger=ledger,
    )
    teaching = {
        "hash": "a" * 64,
        "content": {
            "units": [{"title": "租约与恢复", "artifact_role": "tutorial", "quantity": None}],
            "goals": ["Explain leases"],
        },
    }
    state = {
        "context": {
            "material_ids": ["source-a"], "raw_input": "Explain leases", "hard_constraints": [],
            "domain_key": "cs_it", "branch": "", "runtime_target": "", "spec_bindings": [],
            "subject_bindings": [],
        },
        "plan": {
            "blueprint": artifact,
            "teaching_arrangement": teaching,
            "material_claim_ledger": ledger,
        },
    }
    payload = generation_user_payload(
        state,
        {"unit_id": "u1", "title": "租约与恢复", "artifact_role": "tutorial",
         "output_design": None, "subject_bindings": [], "depends_on": []},
        upstream=[],
        material_chunks=None,
        knowledge_text="",
        material_policy="full_text_planning_only.v1",
    )
    serialized = json.dumps(payload, ensure_ascii=False)
    assert SOURCE not in serialized
    assert "material_ids" not in payload["context"]
    assert payload["material_claim_bindings"][0]["claim_id"] == claim["claim_id"]
    assert payload["material_claim_bindings"][0]["heading_title"] == claim["heading_title"]

    rendered = render_material_claim_citations(
        f"状态迁移必须由程序完成。[[claim:{claim['claim_id']}]]",
        payload["material_claim_bindings"],
    )
    assert rendered["text"].endswith(
        f"〔材料事实｜{claim['document_title']} > {claim['heading_number']} {claim['heading_title']}〕"
    )
    with pytest.raises(DomainError, match="MATERIAL_CLAIM_UNBOUND"):
        render_material_claim_citations("事实。[[claim:material-claim:unknown]]", payload["material_claim_bindings"])
    with pytest.raises(DomainError, match="MATERIAL_CLAIM_FORGED_HEADING"):
        render_material_claim_citations(
            "事实。〔材料事实｜伪造文档 > 99 假标题〕", payload["material_claim_bindings"]
        )


def test_a1_rejects_empty_evidence_or_decision_bindings_when_ledger_claims_exist():
    from app.v2.planning import bind_a1_artifact

    ledger = _ledger()
    claim = ledger["source_claims"][0]
    teaching = {"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]}
    context = {"context_hash": "c" * 64, "material_ids": ["source-a"]}

    empty_evidence = _blueprint(claim)
    empty_evidence["research_summary"]["evidence_ids"] = []
    empty_evidence["decisions"][0]["evidence_ids"] = []
    with pytest.raises(DomainError) as exc:
        bind_a1_artifact(
            {"blueprint": empty_evidence, "evidence_records": []},
            teaching_content=teaching, context=context,
            state={"research_result": {"sources": []}, "plan": {}},
            material_claim_ledger=ledger,
        )
    assert exc.value.code == "MATERIAL_CLAIM_REQUIRED"

    empty_decision = _blueprint(claim)
    empty_decision["decisions"][0]["evidence_requirement"] = "material"
    empty_decision["decisions"][0]["evidence_ids"] = []
    with pytest.raises(DomainError) as exc:
        bind_a1_artifact(
            {"blueprint": empty_decision, "evidence_records": [_evidence(claim)]},
            teaching_content=teaching, context=context,
            state={"research_result": {"sources": []}, "plan": {}},
            material_claim_ledger=ledger,
        )
    assert exc.value.code == "MATERIAL_CLAIM_REQUIRED"


def test_context_projection_preserves_claim_identity_source_and_location(monkeypatch):
    from app.v2.planning import bind_a1_artifact
    from app.v2.worker import generation_user_payload

    ledger = _ledger()
    claim = ledger["source_claims"][0]
    artifact = bind_a1_artifact(
        {"blueprint": _blueprint(claim), "evidence_records": [_evidence(claim)]},
        teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
        context={"context_hash": "c" * 64, "material_ids": ["source-a"]},
        state={"research_result": {"sources": []}, "plan": {}},
        material_claim_ledger=ledger,
    )
    state = {
        "context": {
            "raw_input": "Explain leases", "hard_constraints": [], "domain_key": "cs_it",
            "branch": "", "runtime_target": "", "spec_bindings": [], "subject_bindings": [],
        },
        "plan": {
            "blueprint": artifact,
            "teaching_arrangement": {
                "hash": "a" * 64,
                "content": {
                    "goals": ["Explain leases"],
                    "units": [{"title": "租约与恢复", "artifact_role": "tutorial", "quantity": None}],
                },
            },
            "material_claim_ledger": ledger,
        },
    }
    monkeypatch.setenv("AIEDU_CONTEXT_PROJECTION_V1", "1")
    payload = generation_user_payload(
        state,
        {"unit_id": "u1", "title": "租约与恢复", "artifact_role": "tutorial",
         "output_design": None, "subject_bindings": [], "depends_on": []},
        upstream=[],
        material_chunks=None,
        knowledge_text="",
        material_policy="full_text_planning_only.v1",
    )
    assert len(payload["material_claim_bindings"]) == 1
    assert payload["material_claim_bindings"][0]["claim_id"] == claim["claim_id"]
    evidence = payload["blueprint"]["evidence_records"][0]
    assert evidence["source"]["source_id"] == claim["source_id"]
    assert evidence["source"]["title"] == claim["document_title"]
    assert evidence["location"]["locator"] == claim["claim_id"]
    assert evidence["location"]["quote_hash"] == claim["quote_hash"]


def test_b_material_unit_requires_a_frozen_claim_citation_marker():
    from app.v2.material_evidence import render_material_claim_citations

    ledger = _ledger()
    claim = ledger["source_claims"][0]
    bindings = [{
        "claim_id": claim["claim_id"], "document_title": claim["document_title"],
        "heading_number": claim["heading_number"], "heading_title": claim["heading_title"],
    }]
    with pytest.raises(DomainError) as exc:
        render_material_claim_citations("这一段没有任何冻结 claim 标识。", bindings)
    assert exc.value.code == "MATERIAL_CITATION_REQUIRED"


@pytest.mark.parametrize(("task_type", "decision_statement"), [
    ("exercise", "Keep the frozen item count and question-form structure."),
    ("reading_guide", "Keep the frozen difficulty and reading depth."),
])
def test_nonmaterial_decision_may_have_empty_evidence(task_type, decision_statement):
    from app.v2.planning import bind_a1_artifact

    ledger = _ledger()
    claim = ledger["source_claims"][0]
    blueprint = _blueprint(claim)
    blueprint["task_understanding"]["task_type"] = task_type
    blueprint["decisions"][0].update({
        "statement": decision_statement,
        "evidence_requirement": "none",
        "evidence_ids": [],
    })
    artifact = bind_a1_artifact(
        {"blueprint": blueprint, "evidence_records": [_evidence(claim)]},
        teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
        context={"context_hash": "c" * 64, "material_ids": ["source-a"]},
        state={"research_result": {"sources": []}, "plan": {}},
        material_claim_ledger=ledger,
    )
    assert artifact["evidence_records"]


def _multiline_ledger_claim():
    from app.v2.material_evidence import build_material_claim_ledger

    text = "# Contract\n\n## 1.1 Durable rule\n\nFirst durable rule line.\nSecond durable rule line."
    units = [{"unit_id": "u1", "title": "租约与恢复", "concepts": ["durable rule"]}]
    analysis = {"decisions": [{
        "source_id": "source-a", "applicability": "primary",
        "applied_to_units": ["租约与恢复"],
    }]}
    ledger = build_material_claim_ledger(
        [{"source_id": "source-a", "source_hash": sha(text), "text": text}],
        units, analysis,
    )
    return ledger, ledger["source_claims"][0]


def test_claim_text_lf_crlf_only_difference_is_normalized_to_ledger():
    from app.v2.planning import bind_a1_artifact

    ledger, claim = _multiline_ledger_claim()
    evidence = _evidence(claim)
    evidence["claim"] = claim["quote"].replace("\n", "\r\n")
    evidence["location"]["quote_hash"] = sha(evidence["claim"])
    artifact = bind_a1_artifact(
        {"blueprint": _blueprint(claim), "evidence_records": [evidence]},
        teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
        context={"context_hash": "c" * 64, "material_ids": ["source-a"]},
        state={"research_result": {"sources": []}, "plan": {}},
        material_claim_ledger=ledger,
    )
    record = artifact["evidence_records"][0]
    assert record["claim"] == claim["quote"]
    assert record["location"]["quote_hash"] == claim["quote_hash"]


def test_claim_text_tex_backslash_run_collapse_is_normalized_to_ledger():
    from app.v2.contracts import digest
    from app.v2.planning import bind_a1_artifact

    ledger, claim = _multiline_ledger_claim()
    claim["quote"] = r"First durable rule \\\beta_k and second durable rule."
    claim["quote_hash"] = sha(claim["quote"])
    ledger["ledger_hash"] = digest({key: value for key, value in ledger.items() if key != "ledger_hash"})
    evidence = _evidence(claim)
    evidence["claim"] = claim["quote"].replace(r"\\\beta_k", r"\\beta_k")
    artifact = bind_a1_artifact(
        {"blueprint": _blueprint(claim), "evidence_records": [evidence]},
        teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
        context={"context_hash": "c" * 64, "material_ids": ["source-a"]},
        state={"research_result": {"sources": []}, "plan": {}},
        material_claim_ledger=ledger,
    )
    assert artifact["evidence_records"][0]["claim"] == claim["quote"]


def test_claim_text_ordinary_space_change_still_fails():
    from app.v2.planning import bind_a1_artifact

    ledger, claim = _multiline_ledger_claim()
    evidence = _evidence(claim)
    evidence["claim"] = claim["quote"].replace("durable rule", "durable  rule", 1)
    evidence["location"]["quote_hash"] = sha(evidence["claim"])
    with pytest.raises(DomainError) as exc:
        bind_a1_artifact(
            {"blueprint": _blueprint(claim), "evidence_records": [evidence]},
            teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
            context={"context_hash": "c" * 64, "material_ids": ["source-a"]},
            state={"research_result": {"sources": []}, "plan": {}},
            material_claim_ledger=ledger,
        )
    assert exc.value.code == "MATERIAL_CLAIM_TEXT_MISMATCH"


def test_claim_text_change_with_correct_quote_hash_is_canonicalized():
    from app.v2.planning import bind_a1_artifact

    ledger, claim = _multiline_ledger_claim()
    evidence = _evidence(claim)
    evidence["claim"] = claim["quote"].replace("First", "Second", 1)
    artifact = bind_a1_artifact(
        {"blueprint": _blueprint(claim), "evidence_records": [evidence]},
        teaching_content={"units": [{"title": "租约与恢复", "artifact_role": "tutorial"}]},
        context={"context_hash": "c" * 64, "material_ids": ["source-a"]},
        state={"research_result": {"sources": []}, "plan": {}},
        material_claim_ledger=ledger,
    )
    assert artifact["evidence_records"][0]["claim"] == claim["quote"]
    assert any(
        row.get("reason") == "material_claim_text_canonicalized_from_hash_bound_ledger"
        for row in artifact["normalizations"]
    )


def test_generation_correction_citation_instruction_is_preserved():
    from app.v2.worker import material_claim_citation_instruction

    bindings = [{"claim_id": "material-claim:known"}]
    instruction = material_claim_citation_instruction(bindings)
    assert "[[claim:<claim_id>]]" in instruction
    assert "user.material_claim_bindings" in instruction
    assert material_claim_citation_instruction([]) == ""


def test_exercise_planning_prompt_allows_bound_claim_ids_without_raw_attachment_access():
    from app.v2.worker import exercise_source_instruction

    text = exercise_source_instruction({}, [], planning_only=True)
    assert "不得引用、索取或声称看过附件" not in text
    assert "材料证据已在A阶段单独冻结并审计" in text


def test_planning_only_exercise_and_paper_bodies_do_not_require_inline_claim_markers():
    from app.v2.worker import material_body_citation_required

    bindings = [{"claim_id": "material-claim:known"}]
    assert not material_body_citation_required(bindings, "exercise", True)
    assert not material_body_citation_required(bindings, "paper", True)
    assert material_body_citation_required(bindings, "tutorial", True)
