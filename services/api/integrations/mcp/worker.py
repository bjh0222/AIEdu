"""Detached AI Edu v2 dispatcher for long-lived MCP-created runs."""
from __future__ import annotations

import os
import time

from app.db import init_db
from app.v2.worker import dispatch_once


def main() -> None:
    init_db()
    idle_limit = max(1, int(os.getenv("AIEDU_MCP_WORKER_IDLE_LIMIT", "20")))
    poll_seconds = max(0.1, float(os.getenv("AIEDU_MCP_WORKER_POLL_SECONDS", "0.5")))
    idle = 0
    while idle < idle_limit:
        run_id = dispatch_once()
        if run_id:
            idle = 0
        else:
            idle += 1
            time.sleep(poll_seconds)


if __name__ == "__main__":
    main()