# AI Edu 本地桥接与订阅通道（services/bridge）

本目录是 AI Edu「零 key 订阅通道」的本地侧组件（S12 方案，`子方案/S12_20261220_零Key订阅通道接入_三任务执行方案.md`）：

- `bridge.py` — WorkBuddy 积分通道：OpenAI 兼容作业队列桥（从 `代码工作树/wb-bridge/` 归位，行为不变）。
- `tools/wb_answer.py` — 桥接作业应答助手（WorkBuddy 会话使用）。
- `tools/probe8010.py` — AI Edu 实例只读探针（状态/模型档/质检独立性/auth 写出）。
- `tools/probe_transports.py` — 单调用验证工装（zcode 通道自足；wb-bridge 通道对接运行中的桥）。
- `templates/model-settings.wb.json` — 隔离实例模型配置模板（active_id=wb-bridge）。

## bridge.py（WorkBuddy 积分通道）

AI Edu 的 provider 只会 POST `{base_url}/chat/completions`（非流式 Chat Completions），
本桥把每次调用落成 `jobs/<id>.request.json`，由 WorkBuddy 会话按 aiedu-driver skill
应答为 `jobs/<id>.result.json`，桥轮询到结果后返回标准响应。

协议语义（与 AI Edu 真实链路对齐，不得破坏）：

- 只实现非流式；返回标准 `choices[0].message.content`；
- 未收到结果返回非 2xx（AI Edu 记为真实失败），**绝不伪造成功内容**；
- 不返回 usage 时 AI Edu 按字符估算并标 `estimated`；桥不编造 token 计量；
- 只绑定 `127.0.0.1`，不做跨机暴露。

```bash
# 启动（后台）；--timeout 必须小于 AI Edu profile timeout（≤1800s）
python bridge.py --port 8787 --timeout 1700 --jobs-dir <运行目录>/jobs
curl -s http://127.0.0.1:8787/v1/health     # 判据：返回 ok
```

模型设置 profile（隔离实例 `model-settings.json`，或用户实例加新 profile）：

```json
{
  "id": "wb-bridge",
  "base_url": "http://127.0.0.1:8787/v1",
  "model": "wb-bridge",
  "api_key": "",
  "timeout": 1800,
  "json_mode": true,
  "model_family": "workbuddy-bridge"
}
```

容量条目：`app/v2/model_capacities.json` 的 `http://127.0.0.1:8787/v1|wb-bridge`
（operator-declared envelope）。**并发上限是运行配置**（`profile.provider_concurrency` /
`AIEDU_PROVIDER_CONCURRENCY`），按账号实际限额设置，不写死。

## zcode 通道（无需本目录组件）

ZCode 账号走 AI Edu provider 层的 `local_cli` 传输（`app/llm/transports.py`），
不经桥。profile 形态：

```json
{
  "id": "zcode-account",
  "base_url": "cli://zcode",
  "model": "GLM-5.3-Flash",
  "api_key": "",
  "transport": "local_cli",
  "cli_provider_id": "account:bigmodel-start-plan",
  "model_family": "glm-5.3-flash",
  "llm_supports_json_object": false
}
```

前置条件：`zcode login bigmodel` 完成一次浏览器授权（CLI 与桌面端登录态不共享；
账号 provider 只存在于桌面端桥接会话或 CLI 自身登录后的注册表，未登录时调用返回
401 语义的明确错误）。传输层 spawn CLI 时自动注入桌面端 provider 配置路径
（`ZCODE_BUILTIN_PROVIDER_CONFIG_FILE` + `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` 成对；
发现顺序：装目录 `resources/glm/provider/` → `~/.zcode/v2/runtime/provider/` 下最新
`zcode-builtin.json` 与 `~/.zcode/v2/provider_config.json`；已显式设置的环境变量不覆盖。
2026-12-20 实测：不注入时 CLI 在桌面端安装布局下启动即报"无法定位 CLI ZCode Built-in
Provider Config"，login 亦被同一问题阻断）。CLI 未在 PATH 时，用 `cli_command`
指定完整启动命令（如 `node C:\...\ZCode\resources\glm\zcode.cjs`）。

诚实边界（所有通道通用）：CLI 会注入自身系统指令（`harness_wrapped=true`）；
上游模型身份 operator-declared（`upstream_identity_not_verified=true`），均随
`call_request.transport` 落库；usage 有则 `provider`、无则 `estimated`；订阅消耗
价格照旧"未知"，不写 0 元；进程被杀/超时 = `unknown`，隔离、不自动重试。

## 工具

```bash
# 应答助手（WorkBuddy 会话内按 aiedu-driver skill 使用）
python tools/wb_answer.py list --jobs-dir <运行目录>/jobs
python tools/wb_answer.py show <job_id> --jobs-dir <运行目录>/jobs
python tools/wb_answer.py answer <job_id> --file reply.json --jobs-dir <运行目录>/jobs

# 实例探针（只读；--write-auth 才写 cookies/csrf）
python tools/probe8010.py --port 8010 --write-auth
python tools/probe8010.py --port 8012 --db <运行目录>/aiedu.db

# 单调用验证工装（证据落 评测/运行记录/2026-12-20-zero-key-transports/）
cd ../../services/api   # 需要 app 包在 sys.path
python ../bridge/tools/probe_transports.py --channel zcode \
    --provider-id "account:bigmodel-start-plan" --model "GLM-5.3-Flash" \
    --prompt-file <冻结prompt.txt> --out <证据.jsonl>
python ../bridge/tools/probe_transports.py --channel wb-bridge \
    --base-url http://127.0.0.1:8787/v1 --prompt-file <冻结prompt.txt> --out <证据.jsonl>
```

## 自测

```bash
python test_bridge.py   # 临时目录起桥 + 假应答，验证协议四路径，退出码 0 = 通过
```

历史运行证据（`代码工作树/wb-bridge/` 的 runs/output/审校）保留原处，不迁移；
本目录只承载版本化代码。运行目录一律放工作区内（如 `归档/临时核验缓存/S12/<tag>/`）。
