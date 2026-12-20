# AI Edu MCP Adapter

Standalone stdio MCP server over the existing AI Edu v2 service layer.

## Start

Run from `services/api` so `app` and `integrations` are importable:

```powershell
$env:AIEDU_INSTANCE_ID = "aiedu-local-1"
$env:AIEDU_ALLOW_PAID = "0"
$env:AIEDU_LAB_ISOLATED_DB = "1"
$env:DATABASE_URL = "sqlite:///D:/lab-data/aiedu-isolated.db"
$env:AIEDU_BLOB_DIR = "D:/lab-data/blobs"
$env:AIEDU_EXPORT_DIR = "D:/lab-data/exports"
& "$env:LOCALAPPDATA\AI Edu 2.0\venv\Scripts\python.exe" -m integrations.mcp
```

The server refuses to initialize or execute tools unless `AIEDU_LAB_ISOLATED_DB=1`,
a matching non-empty `DATABASE_URL`, a unique non-empty `AIEDU_INSTANCE_ID`, and
explicit `AIEDU_BLOB_DIR` / `AIEDU_EXPORT_DIR` values are present. The default AI Edu
production database at `<LOCALAPPDATA>/AI Edu 2.0/aiedu.db` and storage paths under
the AI Edu production data root are rejected even when explicitly supplied. The
explicit environment values must also match the paths loaded by the server process.
Use an isolated database, blob directory, export directory and unique instance id for
every Lab instance.

The MCP process starts the existing durable v2 dispatcher in the background. Set
`AIEDU_MCP_AUTOSTART_WORKER=0` only for tests or when another process owns the
same database queue.

## Lab configuration example

```json
{
  "instance_id": "aiedu-local-1",
  "transport": "stdio",
  "command": "C:\\Users\\BJH\\AppData\\Local\\AI Edu 2.0\\venv\\Scripts\\python.exe",
  "args": ["-m", "integrations.mcp"],
  "cwd": "D:\\桌面\\AI Edu 2.0\\github\\services\\api",
  "env": {
    "AIEDU_INSTANCE_ID": "aiedu-local-1",
    "AIEDU_ALLOW_PAID": "0",
    "AIEDU_LAB_ISOLATED_DB": "1",
    "DATABASE_URL": "sqlite:///D:/lab-data/aiedu-isolated.db",
    "AIEDU_BLOB_DIR": "D:/lab-data/blobs",
    "AIEDU_EXPORT_DIR": "D:/lab-data/exports",
    "AIEDU_MCP_AUTOSTART_WORKER": "1"
  }
}
```

For multiple AI Edu instances, start one stdio MCP process per instance and give
each process a unique `AIEDU_INSTANCE_ID`. Do not point multiple Lab instances at
different databases while claiming the same instance ID.

## Tools

- `create_task` (create and freeze task input only; no run)
- `start_task` (confirm if needed, start an existing task, dispatch its run)
- `research_and_import` (run real AI Edu generation pipeline with research enabled)
- `get_research_result`
- `import_research_report`
- `import_knowledge_batch`
- `get_knowledge_batch`
- `list_knowledge_assets`
- `search_knowledge`
- `knowledge_summary`
- `create_generation`
- `get_generation_status`
- `get_generation_result`
- `get_generation_logs`
- `cancel_generation`
- `list_generations`
- `import_external`

`create_generation` delegates to `app.v2.tasks.task_start`; idempotency and
conflict checks remain in the backend. `cancel_generation` delegates to
`app.v2.tasks.pause`, which advances `cancel_epoch` and fences stale provider
calls. `import_external` delegates to `app.v2.external_imports.import_markdown`
and does not write product database tables or invent a publication path.

`create_task` and `start_task` expose the existing two-step task contract instead
of introducing a second task system. `research_and_import` starts the normal
AI Edu generation pipeline with `research_request.enabled=true`; the existing
research pipeline calls `app.v2.knowledge_base.register_research_report` before
content generation. `import_research_report` is the explicit idempotent fallback
for a complete Research Report or the stored reports of a run. `import_knowledge_batch`
exposes the existing `/api/v2/knowledge/batches/import` service contract for
Markdown question/reference batches; it preserves source identity and does not
auto-start analysis. `get_knowledge_batch` reads the imported batch back. The
remaining knowledge read tools delegate only to the existing read-only
knowledge-base service.

## Resources

- `ai-edu://capabilities`
- `ai-edu://build-info`
- `ai-edu://generation-modes`
- `ai-edu://tutorial-rubric`
- `ai-edu://exercise-rubric`
- `ai-edu://task-schema`
- `ai-edu://research-schema`

All tools publish closed structured-output schemas with a required `ok` field and
the stable error envelope (`category`, `code`, `status`, `message`, `retryable`,
`details`). Quality eligibility is not asserted by this adapter. The calling Lab
must run its independent quality gate and call `import_external` only after that
gate passes. The adapter does not modify AI Edu generation, cancellation, research
or knowledge-base service logic.
