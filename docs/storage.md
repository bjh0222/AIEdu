# 存储与数据维护

本文只覆盖运行审计与存储生命周期。教程正文、题答、资料原文件、固定版本、导出、配置和未隔离调用仍受 `AGENTS.md` 第 9 节保护。

## 数据域

| 域 | 内容 | 策略 |
| --- | --- | --- |
| `user_assets` | 教程、版本、资料、导出、引用 blob | 永不自动删除；只能由用户显式操作 |
| `run_artifacts` | `migration_delta_log`、分析产物、日志、备份、未引用运行副产物 | 按保留期由用户显式裁剪 |
| `config` | 模型配置、`retention.json`、资源策略 | 不参与统计清理 |

设置页的占用统计分为总占用、用户数据和运行记录。数据库内容可能包含页开销，因此其中 `user_database_estimate` 与 `audit_database_estimate` 明确标记为估算；文件目录使用实际文件字节。

## Delta 摘要模式

默认：

```text
AIEDU_DELTA_MODE=summary
```

- `generation_jobs`、`generation_call_dispatches`、`tutorial_versions`、`learning_goals`、`proposition_config`、`goal_materials` 记录 `payload_state=summary`、`schema_version=aiedu.delta.v2`，只保留实体、操作、变更列名与变更值字节数。
- 其他表继续保留 v1 全量 JSON。
- `AIEDU_DELTA_MODE=full` 只用于隔离审计库或需要完整逐字段回放的场景。切换环境变量后必须重启后端；启动时会重建自有触发器，并在部署不完整时拒绝继续启动。
- 历史 v1 与大表旧行不会被静默改写；迁移回放会严格校验 v2 摘要，并在 receipt 中标记 `summary_only`。

`migration_delta_log.payload_state` 对新库为 `NOT NULL DEFAULT 'full'`。旧库无法用 `ALTER TABLE` 补 NOT NULL，因此启动时安装 INSERT/UPDATE 护栏，拒绝写入 NULL。

## 保留策略

设置页默认 14 天并默认只保留 1 份 `delta-prune-*.db` 保护表备份。执行 `GET /api/v2/storage/retention` 可读取，`PUT /api/v2/storage/retention` 可保存。策略存入私有目录的 `retention.json`，不自动执行清理。旧 `delta-prune` 备份只在下一次成功清理、新备份通过校验后按份数删除；其他历史备份不受影响。

保留策略只决定下一次显式清理的候选窗口；真正执行前还必须满足：

- `generation_jobs` 与命题分析任务没有 `queued/running`；
- 没有 `sent/authorized/unknown` 等未隔离调用；
- 没有仍在有效期内的 lease；
- 已有新的数据库备份、元数据归档和恢复副本校验。

历史 `quarantined + outcome=unknown` 是已隔离记录，不再占用执行队列，也不应阻断维护；它仍然保留，不能被改写为成功或已结算。

## 离线清理

先做只读报告：

```powershell
python scripts/prune_storage.py --database <主库路径> --keep-days 14
```

旧库存在 `created_at IS NULL` 的历史行时，默认会把它们纳入候选，但仍受最近 24 小时和最近 500 行的硬保护；需要排除时使用 `--exclude-untimestamped`。

确认后必须停服务，并显式执行：

```powershell
python scripts/prune_storage.py `
  --database <主库路径> `
  --keep-days 14 `
  --execute --offline-confirmed --allow-production-database `
  --backup <不存在的备份路径.db> `
  --archive <不存在的归档路径.csv.gz> `
  --backup-mode protected `
  --compact --enable-incremental-auto-vacuum
```

默认 `protected` 备份只复制除 `migration_delta_log` 外的所有表数据、索引和约束；delta 本身不进入整库副本，而是以自校验 CSV.gz + manifest 保留元数据。这样不会为了删除 46 GB 审计行再复制一份 46 GB 数据库。`--backup-mode full` 保留旧的整库备份行为，只应在明确需要整库回放时使用。

执行过程会：

1. 在 `BEGIN IMMEDIATE` 下快照、校验活动任务和重算计划；
2. 创建保护表备份并做恢复副本、integrity 和表计数校验；默认不复制 `migration_delta_log`；
3. 从受锁源库导出并自校验 CSV.gz + manifest（只含 delta 元数据，不含整行 JSON）；
4. 删除候选 delta 行并核对受保护表计数；
5. 使用 `VACUUM INTO` 创建压缩副本，校验后再原子替换主库；
6. 输出 receipt、前后大小、warnings 和 `production_restore=not_run`。

可选压缩失败不会把删除结果伪装成“体积已下降”：直接 CLI 会以非零状态退出，receipt 中保留 `compaction=failed` 或 `skipped_insufficient_space`，但原库已提交的删除事实仍保留。

## HTTP API

- `GET /api/v2/storage/usage`：只读占用、分区、blockers、保留策略与估算依据。
- `GET /api/v2/storage/retention`：当前保留策略与 `policy_hash`。
- `PUT /api/v2/storage/retention`：保存策略，要求 `Idempotency-Key` 与 `expected_hash`。
- `POST /api/v2/storage/prune`：只返回只读预览和离线命令；`dry_run=false` 会以 `OFFLINE_PRUNE_REQUIRED` 拒绝，因为运行中的 Web 进程不得直接删除或 VACUUM 主库。返回命令默认使用 `--backup-mode protected`。

`storage/usage` 的 `total_bytes` 始终等于三个数据域之和。目录文件是精确值；数据库内容中的用户/审计拆分是逻辑估算，执行清理前由离线 CLI 做精确行数与载荷校验。

## 首次部署顺序

1. 启动一次新版本后端，让 SQLite 补列、安装触发器与 `payload_state` 护栏；确认日志无 `DELTA_TRIGGER_DEPLOYMENT_INCOMPLETE`。
2. 停止后端。
3. 运行只读报告，确认没有 blockers、候选行和归档路径。
4. 执行离线清理；失败时先看 receipt，不重复使用旧输出路径。
5. 重启后端，检查 health、任务页、阅读页和固定版本导出。
