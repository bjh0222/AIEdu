"""Rebuild the additive knowledge-base FTS index.

Usage:
    python scripts/rebuild_knowledge_index.py --database-url sqlite:///.../aiedu.db
    python scripts/rebuild_knowledge_index.py --database-url ... --dry-run

The script has no network or model access. It updates only kb_search_documents
and the FTS5 virtual table; source/evidence/asset content is not changed.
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
    parser.add_argument("--database-url", default="", help="SQLite URL; defaults to DATABASE_URL/app settings")
    parser.add_argument("--dry-run", action="store_true", help="report counts without changing the index")
    args = parser.parse_args()
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url

    from app.config import settings
    from app.db import SessionLocal, init_db
    from app.v2.knowledge_base import knowledge_summary, rebuild_knowledge_index

    init_db()
    with SessionLocal() as db:
        before = knowledge_summary(db)
        if args.dry_run:
            result = {"dry_run": True, "database_url": settings.database_url, "before": before}
        else:
            rebuilt = rebuild_knowledge_index(db)
            db.commit()
            result = {"dry_run": False, "database_url": settings.database_url,
                      "before": before, "rebuilt": rebuilt, "after": knowledge_summary(db)}
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
