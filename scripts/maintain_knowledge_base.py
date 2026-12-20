"""Maintenance for additive KB provenance and strict quality cleanup.

Usage:
    python scripts/maintain_knowledge_base.py --dry-run --purge-task-id ...
    python scripts/maintain_knowledge_base.py --purge-run-id ... --rebuild-index

The script never touches legacy concept/framework tables. It removes only KB
records explicitly selected by report task/run provenance and orphaned KB
dependencies, then optionally rebuilds the FTS index.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_ROOT = ROOT / "services" / "api"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--purge-task-id", action="append", default=[])
    parser.add_argument("--purge-run-id", action="append", default=[])
    parser.add_argument("--purge-report-id", action="append", default=[])
    parser.add_argument("--clear-kb", action="store_true")
    parser.add_argument("--rebuild-index", action="store_true")
    args = parser.parse_args()
    if not (args.clear_kb or args.purge_task_id or args.purge_run_id or args.purge_report_id):
        parser.error("at least one clear or purge selector is required")
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url

    from sqlalchemy import or_, text
    from app.db import SessionLocal, init_db
    from app.models import (
        KBAsset, KBAssetEvidence, KBAssetVersion, KBConflict, KBEvidence,
        KBResearchReport, KBResearchReportLink, KBSearchDocument, KBSource,
    )
    from app.v2.knowledge_base import knowledge_summary, rebuild_knowledge_index

    init_db()
    with SessionLocal() as db:
        if args.clear_kb:
            before = knowledge_summary(db)
            if args.dry_run:
                print(json.dumps({"dry_run": True, "clear_kb": True, "database_url": str(db.bind.url),
                                  "before": before}, ensure_ascii=False, indent=2, sort_keys=True))
                return 0
            for model in (KBAssetEvidence, KBConflict, KBResearchReportLink, KBSearchDocument,
                          KBAssetVersion, KBAsset, KBEvidence, KBSource, KBResearchReport):
                db.query(model).delete(synchronize_session=False)
            db.execute(text("DELETE FROM kb_search_fts"))
            db.commit()
            rebuilt = rebuild_knowledge_index(db)
            db.commit()
            print(json.dumps({"dry_run": False, "clear_kb": True, "database_url": str(db.bind.url),
                              "before": before, "rebuilt": rebuilt,
                              "after": knowledge_summary(db)}, ensure_ascii=False, indent=2, sort_keys=True))
            return 0
        query = db.query(KBResearchReport)
        clauses = []
        if args.purge_task_id:
            clauses.append(KBResearchReport.task_id.in_(args.purge_task_id))
        if args.purge_run_id:
            clauses.append(KBResearchReport.run_id.in_(args.purge_run_id))
        if args.purge_report_id:
            clauses.append(KBResearchReport.report_id.in_(args.purge_report_id))
        reports = query.filter(or_(*clauses)).order_by(KBResearchReport.id).all() if clauses else []
        before = knowledge_summary(db)
        if args.dry_run:
            print(json.dumps({
                "dry_run": True, "database_url": str(db.bind.url),
                "selected_reports": [{"report_id": row.report_id, "task_id": row.task_id, "run_id": row.run_id}
                                     for row in reports],
                "before": before,
            }, ensure_ascii=False, indent=2, sort_keys=True))
            return 0

        deleted_versions: set[str] = set()
        for report in reports:
            links = db.query(KBResearchReportLink).filter_by(report_id=report.id).all()
            version_ids = [link.entity_id for link in links if link.entity_type == "asset_version"]
            db.query(KBResearchReportLink).filter_by(report_id=report.id).delete(synchronize_session=False)
            db.flush()
            for version_id in version_ids:
                remaining = db.query(KBResearchReportLink).filter_by(
                    entity_type="asset_version", entity_id=version_id).first()
                if remaining is not None:
                    continue
                version = db.get(KBAssetVersion, version_id)
                if version is None:
                    continue
                db.query(KBConflict).filter(or_(
                    KBConflict.left_version_id == version_id,
                    KBConflict.right_version_id == version_id,
                )).delete(synchronize_session=False)
                db.query(KBAssetEvidence).filter_by(asset_version_id=version_id).delete(synchronize_session=False)
                db.query(KBSearchDocument).filter_by(
                    entity_kind="asset_version", entity_id=version_id).delete(synchronize_session=False)
                db.delete(version)
                deleted_versions.add(version_id)
            db.query(KBSearchDocument).filter_by(
                entity_kind="research_report", entity_id=report.id).delete(synchronize_session=False)
            db.delete(report)
            db.flush()

        db.flush()
        for asset in db.query(KBAsset).all():
            if not any(row.asset_id == asset.id for row in db.query(KBAssetVersion).all()):
                db.delete(asset)
        db.flush()

        linked_evidence = {row.evidence_id for row in db.query(KBAssetEvidence).all()}
        report_evidence = {row.entity_id for row in db.query(KBResearchReportLink).filter_by(entity_type="evidence").all()}
        for evidence in db.query(KBEvidence).all():
            if evidence.id not in linked_evidence and evidence.id not in report_evidence:
                db.query(KBSearchDocument).filter_by(entity_kind="evidence", entity_id=evidence.id).delete(synchronize_session=False)
                db.delete(evidence)
        db.flush()
        linked_sources = {row.source_id for row in db.query(KBEvidence).all()}
        report_sources = {row.entity_id for row in db.query(KBResearchReportLink).filter_by(entity_type="source").all()}
        for source in db.query(KBSource).all():
            if source.id not in linked_sources and source.id not in report_sources:
                db.query(KBSearchDocument).filter_by(entity_kind="source", entity_id=source.id).delete(synchronize_session=False)
                db.delete(source)
        db.commit()
        rebuilt = rebuild_knowledge_index(db) if args.rebuild_index else None
        if rebuilt is not None:
            db.commit()
        print(json.dumps({
            "dry_run": False, "database_url": str(db.bind.url),
            "deleted_report_ids": [row.report_id for row in reports],
            "deleted_versions": sorted(deleted_versions),
            "rebuilt": rebuilt, "after": knowledge_summary(db),
        }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())