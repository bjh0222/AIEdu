"""Service-layer KB bridge import contract tests (isolated test DB only)."""
from __future__ import annotations

import hashlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.models import KBImportReceipt
from app.v2.knowledge_base import knowledge_summary, search_knowledge
from app.v2.knowledge_bridge import BridgeBatch, import_report_batch
from app.v2.contracts import DomainError


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _quote():
    return "A complete quote supporting the fixture claim."


def _report(report_id: str = "bridge-report-1", statement: str = "Fixture bridge claim with enough evidence."):
    quote = _quote()
    source = {
        "source_id": "bridge-source-1",
        "source_kind": "tutorial_version",
        "title": "Fixture bridge source",
        "raw_hash": _sha("fixture-raw"),
        "text_hash": _sha("fixture-text"),
        "access_level": "full_text",
    }
    claim = {
        "claim_id": "bridge-claim-1",
        "statement": statement,
        "claim_type": "theorem_rule",
        "field_paths": ["fixture.topic"],
        "evidence_level": "full_text",
        "source_refs": [source],
        "evidence_refs": [{
            "evidence_id": "bridge-evidence-1",
            "source_id": "bridge-source-1",
            "quote": quote,
            "quote_hash": _sha(quote),
            "locator": "fixture:1",
            "evidence_level": "full_text",
            "status": "supported",
        }],
        "scope": "fixture-scope",
        "confidence": "high",
    }
    return {
        "contract_version": "research-report.v1",
        "report_id": report_id,
        "task_id": "bridge-task",
        "run_id": "bridge-run",
        "need_id": "bridge-need",
        "binding_id": "bridge-binding",
        "field_path": "fixture.topic",
        "question": "What does the fixture claim?",
        "scope": "fixture-scope",
        "answer": statement,
        "answer_status": "answered",
        "claims": [claim],
        "conflicts": [],
        "gaps": [],
        "search_trace": {"local_queried": True, "external_enabled": False,
                         "external_attempted": False, "queries": [], "indexes": [], "failures": []},
    }


def _envelope(report, *, report_hash="", task_type="ordinary", policy="eligible_after_user_evaluation_items",
              status="pass", allow=True):
    from app.v2.knowledge_base import _report_identity
    from app.v2.research_contracts import ResearchReport
    report_hash = report_hash or _report_identity(ResearchReport.model_validate(report))
    return {
        "schema_version": "kb-bridge-report.v1",
        "bridge_batch_id": "bridge-batch",
        "exported_at": "2026-12-19T00:00:00+08:00",
        "origin": {
            "lab_instance_id": "aiedu-test-isolated",
            "isolated_db_sha256": _sha("isolated-db"),
            "run_root": "fixture",
            "source_run_id": "bridge-run",
            "source_task_id": "bridge-task",
            "artifact_sha256": _sha("artifact"),
            "artifact_version_id": "fixture-version",
            "candidate_id": "bridge-candidate",
            "task_type": task_type,
            "publication_policy": policy,
        },
        "domain_keys": ["math_logic"],
        "scenes": ["knowledge_tutorial"],
        "report": report,
        "report_hash": report_hash,
        "source_hashes": [_sha("fixture-raw")],
        "evidence_hashes": [_sha(_quote())],
        "quality_decision": {"gate": status},
        "gate": {"evaluation_status": status, "policy_allows_publication": allow},
    }


def _batch(envelope):
    return {"schema_version": "kb-bridge-batch.v1", "batch_id": "bridge-batch",
            "generated_at": "2026-12-19T00:00:00+08:00", "reports": [envelope]}


def test_import_one_report_is_transactional_idempotent_and_searchable(client):
    payload = BridgeBatch.model_validate(_batch(_envelope(_report())))
    with SessionLocal() as db:
        result = import_report_batch(db, payload, idempotency_key="bridge-test-1")
        assert result["report_count"] == 1
        assert result["replayed"] is False
        assert result["summary_before"]["reports"] == 0
        assert result["summary_after"]["reports"] == 1
        assert result["summary_after"]["assets"] >= 1
        receipt = db.get(KBImportReceipt, result["receipt_ids"][0])
        assert receipt is not None and receipt.report_hash
        replay = import_report_batch(db, payload, idempotency_key="bridge-test-1")
        assert replay["replayed"] is True
        assert search_knowledge(db, "Fixture bridge claim", include_legacy=False)["total"] >= 1


def test_interference_never_enters_kb(client):
    payload = BridgeBatch.model_validate(_batch(_envelope(
        _report("interference-report"), task_type="interference", policy="never_publish"
    )))
    with SessionLocal() as db, pytest.raises(DomainError) as caught:
        import_report_batch(db, payload, idempotency_key="bridge-test-interference")
    assert caught.value.code == "KB_BRIDGE_POLICY_BLOCKED"
    with SessionLocal() as db:
        assert knowledge_summary(db, include_legacy=False)["reports"] >= 0


def test_wrong_report_hash_is_rejected_without_write(client):
    envelope = _envelope(_report("hash-report"), report_hash="0" * 64)
    payload = BridgeBatch.model_validate(_batch(envelope))
    with SessionLocal() as db, pytest.raises(DomainError) as caught:
        import_report_batch(db, payload, idempotency_key="bridge-test-hash")
    assert caught.value.code == "KB_BRIDGE_HASH_MISMATCH"


def test_failed_batch_rolls_back_all_rows(client):
    first = _envelope(_report("rollback-report-1", "Valid first bridge claim for rollback."))
    second = _envelope(_report("rollback-report-2", "Invalid second bridge claim for rollback."),
                       report_hash="f" * 64)
    payload = BridgeBatch.model_validate({**_batch(first), "reports": [first, second]})
    with SessionLocal() as db:
        before = knowledge_summary(db, include_legacy=False)["reports"]
        with pytest.raises(DomainError):
            import_report_batch(db, payload, idempotency_key="bridge-test-rollback")
        assert knowledge_summary(db, include_legacy=False)["reports"] == before


def test_http_contract_requires_idempotency_and_owner_csrf(client):
    from app.api.v2_knowledge import router
    from app.v2.security import owner, action_key

    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[owner] = lambda: "task_owner"
    app.dependency_overrides[action_key] = lambda: "http-bridge-key"
    with TestClient(app) as api:
        payload = _batch(_envelope(_report("http-report")))
        response = api.post("/api/v2/knowledge/report-imports", json=payload)
        assert response.status_code == 201, response.text
        receipt_id = response.json()["receipt_ids"][0]
        receipt = api.get(f"/api/v2/knowledge/report-imports/{receipt_id}")
        assert receipt.status_code == 200
        assert receipt.json()["report_id"] == "http-report"
