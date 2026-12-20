"""Local-first Research Report pipeline boundaries and degradation paths."""
from __future__ import annotations

import json

import pytest

from app.v2.contracts import DomainError


def need(**overrides):
    value = {
        "need_id": "need:1",
        "binding_id": "binding:1",
        "field_path": "lesson.objective",
        "need_kind": "fact",
        "question": "牛顿第二定律的内容是什么",
        "scope": "高中物理力学",
        "required_evidence_level": "full_text",
        "sufficiency_rule": "one_primary",
        "public_query_hint": "Newton second law mechanics",
        "priority": "critical",
    }
    value.update(overrides)
    return value


def knowledge_hit(field_path, *, quote="牛顿第二定律说明加速度与合外力成正比。",
                  statement=None, conflicted=False, **overrides):
    value = {
        "source_id": "kb:source:1",
        "source_kind": "local_source",
        "title": "本地知识卡片",
        "url": "https://private.example.invalid/source",
        "access_level": "full_text",
        "evidence_level": "full_text",
        "evidence_id": "kb:evidence:1",
        "quote": quote,
        "statement": statement or quote,
        "field_paths": [field_path],
        "scope": "高中物理力学",
        "confidence": "medium",
        "conflicted": conflicted,
        "conflict_reason": "Same scope has incompatible claims." if conflicted else "",
    }
    value.update(overrides)
    return value


def candidate():
    return {
        "status": "ok",
        "index": "crossref",
        "query": "Newton second law mechanics",
        "candidates": [{
            "candidate_id": "doi:10.1/example",
            "doi": "10.1/example",
            "title": "Newton's second law in mechanics",
            "abstract": "The second law relates net force, mass and acceleration.",
            "publisher": "Example Publisher",
            "url": "https://example.org/article",
            "open_urls": [],
            "metadata_hash": "a" * 64,
        }],
        "api_source": {"access_level": "metadata_api"},
    }


def run(need_value, *, knowledge=None, external=False, register=False, registration=None,
        materials=None, monkeypatch=None, context=None):
    from app.v2.research_pipeline import run_research_pipeline
    task_context = {"research_request": {"enabled": external}}
    task_context.update(context or {})
    return run_research_pipeline(
        "run:1",
        "worker:1",
        0,
        {
            "goal_id": "task:1",
            "context": task_context,
            "raw_input": "private raw request sentinel",
        },
        knowledge_needs=[need_value],
        materials=materials or [],
        knowledge_search=knowledge or (lambda need, **kwargs: []),
        register=register,
        report_registration=registration,
        search_indexes=("crossref",),
    )


def test_closed_and_local_sufficient_makes_no_external_request(monkeypatch):
    from app.v2 import research_pipeline
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", lambda *a, **k: pytest.fail("network used"))
    result = run(need(), knowledge=lambda need, **kwargs: [knowledge_hit(need.field_path)])
    report = result["reports"][0]
    assert report["answer_status"] == "answered"
    assert report["search_trace"]["external_enabled"] is False
    assert report["search_trace"]["external_attempted"] is False
    assert report["gaps"] == []


def test_closed_and_local_insufficient_returns_gap_report(monkeypatch):
    from app.v2 import research_pipeline
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", lambda *a, **k: pytest.fail("network used"))
    result = run(need())
    report = result["reports"][0]
    assert report["answer_status"] in {"insufficient", "no_relevant_evidence"}
    assert report["search_trace"]["external_attempted"] is False
    assert {gap["code"] for gap in report["gaps"]} >= {"RESEARCH_EXTERNAL_DISABLED"}


def test_open_and_local_sufficient_still_makes_no_external_request(monkeypatch):
    from app.v2 import research_pipeline
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", lambda *a, **k: pytest.fail("network used"))
    result = run(need(), external=True, knowledge=lambda need, **kwargs: [knowledge_hit(need.field_path)])
    report = result["reports"][0]
    assert report["answer_status"] == "answered"
    assert report["search_trace"]["external_enabled"] is True
    assert report["search_trace"]["external_attempted"] is False


def test_open_and_local_insufficient_uses_only_public_hint(monkeypatch):
    from app.v2 import research_pipeline
    seen = []
    def search(query, **kwargs):
        seen.append(query)
        return candidate()
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", search)
    result = run(
        need(required_evidence_level="metadata"),
        external=True,
        materials=[{"source_id": "material:1", "text": "private material sentinel unrelated"}],
    )
    report = result["reports"][0]
    assert report["answer_status"] == "answered"
    assert report["search_trace"]["external_attempted"] is True
    assert report["search_trace"]["queries"] == ["Newton second law mechanics"]
    assert seen == ["Newton second law mechanics"]
    assert "private raw request sentinel" not in seen[0]
    assert "private material sentinel" not in seen[0]


def test_external_no_results_and_http_failure_become_gap_reports(monkeypatch):
    from app.v2 import research_pipeline
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", lambda *a, **k: {
        "status": "failed", "reason": "PUBLIC_SOURCE_HTTP_UNAVAILABLE", "http_status": 503,
        "candidates": [],
    })
    result = run(need(required_evidence_level="metadata"), external=True)
    report = result["reports"][0]
    assert report["answer_status"] in {"insufficient", "no_relevant_evidence"}
    codes = {gap["code"] for gap in report["gaps"]}
    assert "PUBLIC_SOURCE_HTTP_UNAVAILABLE" in codes
    assert "RESEARCH_EXTERNAL_NO_RESULTS" in codes


def test_incomplete_external_report_downgrades_to_partial(monkeypatch):
    from app.v2 import research_pipeline
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", lambda *a, **k: candidate())
    monkeypatch.setattr(research_pipeline.public_sources, "read_source", lambda *a, **k: {
        "status": "failed", "reason": "PUBLIC_SOURCE_MEDIA_UNSUPPORTED",
    })
    result = run(need(required_evidence_level="full_text"), external=True)
    report = result["reports"][0]
    assert report["answer_status"] == "partial"
    assert {gap["code"] for gap in report["gaps"]} >= {"RESEARCH_EVIDENCE_INSUFFICIENT"}


def test_conflicting_evidence_is_preserved_as_gap_not_truth(monkeypatch):
    from app.v2 import research_pipeline
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", lambda *a, **k: pytest.fail("network used"))
    hit = knowledge_hit("lesson.objective", conflicted=True, conflict_reason="Same scope has incompatible claims.")
    result = run(need(), knowledge=lambda need, **kwargs: [hit])
    report = result["reports"][0]
    assert report["answer_status"] == "conflicting"
    assert report["conflicts"][0]["status"] == "preserved"
    assert "RESEARCH_EVIDENCE_CONFLICT" in {gap["code"] for gap in report["gaps"]}


@pytest.mark.parametrize("code", ["UNKNOWN_CALL", "RUN_CANCELLED", "LEASE_LOST", "PRIVATE_DATA_SENT"])
def test_hard_guard_errors_are_not_downgraded(monkeypatch, code):
    from app.v2 import research_pipeline
    def fail(*args, **kwargs):
        raise DomainError(code)
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", fail)
    with pytest.raises(DomainError, match=code):
        run(need(), external=True)


def test_database_registration_failure_is_not_downgraded():
    def fail_registration(report):
        raise DomainError("DATABASE_WRITE_FAILED")
    with pytest.raises(DomainError, match="DATABASE_WRITE_FAILED"):
        run(need(), knowledge=lambda need, **kwargs: [knowledge_hit(need.field_path)],
            register=True, registration=fail_registration)


def test_private_query_is_blocked_before_network(monkeypatch):
    from app.v2 import research_pipeline
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", lambda *a, **k: pytest.fail("network used"))
    result = run(need(public_query_hint=r"C:\private\material.txt"), external=True)
    report = result["reports"][0]
    assert report["search_trace"]["external_attempted"] is False
    assert "RESEARCH_PRIVATE_QUERY_BLOCKED" in {gap["code"] for gap in report["gaps"]}


def test_bundle_has_no_raw_page_text_or_source_urls():
    secret_text = "raw public page body sentinel that must not enter the bundle"
    result = run(
        need(),
        knowledge=lambda need, **kwargs: [knowledge_hit(
            need.field_path,
            quote=secret_text,
            statement="Bounded claim statement at https://example.org/private-page.",
            source_url="https://example.org/private-page",
            text_hash="b" * 64,
        )],
    )
    encoded = json.dumps(result["bundle"], ensure_ascii=False, sort_keys=True)
    assert secret_text not in encoded
    assert "https://example.org/private-page" not in encoded
    assert result["bundle"]["has_raw_web_text"] is False
    assert result["bundle"]["has_source_urls"] is False
    assert '"text":' not in encoded


def test_lazy_knowledge_base_calls_and_registration_are_mockable(monkeypatch):
    from app.v2 import research_pipeline
    monkeypatch.setattr(research_pipeline.public_sources, "search_sources", lambda *a, **k: pytest.fail("network used"))
    report_calls = []
    def registration(report):
        report_calls.append(report["report_id"])
        return {"status": "registered", "source_ids": ["kb:source:1"], "evidence_ids": ["kb:evidence:1"]}
    result = run(
        need(),
        knowledge=lambda need, **kwargs: [knowledge_hit(need.field_path)],
        register=True,
        registration=registration,
    )
    assert report_calls == [result["reports"][0]["report_id"]]
    assert result["reports"][0]["registration"]["status"] == "registered"

def test_external_full_text_preserves_quote_and_passes_strict_gate(monkeypatch):
    from app.v2 import research_pipeline
    from app.v2.contracts import sha
    text = ("The pathlib.Path.walk method yields directory paths and file paths. "
            "This official documentation sentence can be quoted as bounded evidence.")
    monkeypatch.setattr(research_pipeline.public_sources, "read_source", lambda *a, **k: {
        "status": "ok",
        "source_id": "public:test-doc",
        "url": "https://docs.python.org/3/library/pathlib.html",
        "final_url": "https://docs.python.org/3/library/pathlib.html",
        "source_hash": "a" * 64,
        "text_hash": sha(text),
        "text": text,
        "access_level": "full_text",
    })
    result = run(
        need(
            need_kind="official_behavior",
            question="What is the documented pathlib.Path.walk behavior?",
            required_evidence_level="full_text",
            sufficiency_rule="best_available",
            public_query_hint="https://docs.python.org/3/library/pathlib.html",
        ),
        external=True,
    )
    report = result["reports"][0]
    assert report["answer_status"] == "answered"
    claim = report["claims"][0]
    assert claim["confidence"] == "high"
    assert claim["claim_type"] == "quotation"
    assert claim["evidence_refs"][0]["quote"] == claim["statement"]
    assert claim["evidence_refs"][0]["quote_hash"] == sha(claim["statement"])
    assert len(result["bundle"]["usable_claims"]) == 1

def test_external_full_text_claim_registers_and_is_searchable(client, monkeypatch):
    from app.db import SessionLocal
    from app.v2 import research_pipeline
    from app.v2.contracts import sha
    from app.v2.knowledge_base import register_research_report, search_knowledge

    text = ("The pathlib.Path.walk method yields directory paths and file paths. "
            "This official documentation sentence can be quoted as bounded evidence.")
    monkeypatch.setattr(research_pipeline.public_sources, "read_source", lambda *a, **k: {
        "status": "ok",
        "source_id": "public:registration-test",
        "url": "https://docs.python.org/3/library/pathlib.html",
        "final_url": "https://docs.python.org/3/library/pathlib.html",
        "source_hash": "b" * 64,
        "text_hash": sha(text),
        "text": text,
        "access_level": "full_text",
    })
    observed = {}

    def registration(report):
        with SessionLocal() as db:
            receipt = register_research_report(
                db, report, domain_keys=["cs_it"], scenes=["knowledge_tutorial"],
            )
            observed["receipt"] = receipt
            observed["search"] = search_knowledge(
                db, "pathlib", domain_keys=["cs_it"],
                scenes=["knowledge_tutorial"], include_legacy=False,
            )
            return receipt

    result = run(
        need(
            need_kind="official_behavior",
            question="What is the documented pathlib.Path.walk behavior?",
            required_evidence_level="full_text",
            sufficiency_rule="best_available",
            public_query_hint="https://docs.python.org/3/library/pathlib.html",
        ),
        external=True,
        register=True,
        registration=registration,
    )
    assert result["reports"][0]["quality_audit"]["accepted_count"] == 1
    assert observed["receipt"]["asset_refs"]
    assert observed["search"]["total"] >= 1

def test_default_registration_preserves_context_domain_and_scene(client, monkeypatch):
    from app.db import SessionLocal
    from app.v2 import research_pipeline
    from app.v2.contracts import sha
    from app.v2.knowledge_base import search_knowledge

    text = ("The pathlib.Path.walk method yields directory paths and file paths. "
            "This official documentation sentence can be quoted as bounded evidence.")
    monkeypatch.setattr(research_pipeline.public_sources, "read_source", lambda *a, **k: {
        "status": "ok",
        "source_id": "public:default-registration-test",
        "url": "https://docs.python.org/3/library/pathlib.html",
        "final_url": "https://docs.python.org/3/library/pathlib.html",
        "source_hash": "c" * 64,
        "text_hash": sha(text),
        "text": text,
        "access_level": "full_text",
    })
    result = run(
        need(
            need_kind="official_behavior",
            question="What is the documented pathlib.Path.walk behavior?",
            required_evidence_level="full_text",
            sufficiency_rule="best_available",
            public_query_hint="https://docs.python.org/3/library/pathlib.html",
        ),
        external=True,
        register=True,
        context={"domain_key": "cs_it", "scene": "knowledge_tutorial"},
    )
    assert result["reports"][0]["quality_audit"]["accepted_count"] == 1
    with SessionLocal() as db:
        search = search_knowledge(
            db, "pathlib", domain_keys=["cs_it"],
            scenes=["knowledge_tutorial"], include_legacy=False,
        )
    assert search["total"] >= 1

def test_idempotent_registration_enriches_domain_and_scene(client, monkeypatch):
    from app.db import SessionLocal
    from app.v2 import research_pipeline
    from app.v2.contracts import sha
    from app.v2.knowledge_base import register_research_report, search_knowledge

    text = ("The pathlib.Path.walk method yields directory paths and file paths. "
            "This official documentation sentence can be quoted as bounded evidence.")
    monkeypatch.setattr(research_pipeline.public_sources, "read_source", lambda *a, **k: {
        "status": "ok",
        "source_id": "public:provenance-test",
        "url": "https://docs.python.org/3/library/pathlib.html",
        "final_url": "https://docs.python.org/3/library/pathlib.html",
        "source_hash": "d" * 64,
        "text_hash": sha(text),
        "text": text,
        "access_level": "full_text",
    })
    result = run(
        need(
            need_kind="official_behavior",
            question="What is the documented pathlib.Path.walk behavior?",
            required_evidence_level="full_text",
            sufficiency_rule="best_available",
            public_query_hint="https://docs.python.org/3/library/pathlib.html",
        ),
        external=True,
    )
    report = result["reports"][0]
    with SessionLocal() as db:
        first = register_research_report(db, report, domain_keys=["general"])
    with SessionLocal() as db:
        second = register_research_report(
            db, report, domain_keys=["cs_it"], scenes=["knowledge_tutorial"],
        )
    with SessionLocal() as db:
        search = search_knowledge(
            db, "pathlib", domain_keys=["cs_it"],
            scenes=["knowledge_tutorial"], include_legacy=False,
        )
    assert first["asset_refs"] and second["reused"] is True
    assert search["total"] >= 1
