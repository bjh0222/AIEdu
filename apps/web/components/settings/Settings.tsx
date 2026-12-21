"use client";

import { accountProfile, channels, profileAccess, type Channel } from "./accountChannels";
import { useEffect, useState } from "react";
import { act, explain, get, getReceipt, newKey, post, UnknownOutcomeError } from "@/lib/v2/client";
import { defaultPrefs, readPrefs, savePrefs, type Prefs } from "@/lib/prefs";
import { useToast } from "@/components/ui/Toast";
import ResourceActions from "@/components/library/ResourceActions";
import ResourceManager from "@/components/library/ResourceManager";

type Profile = { transport?: string; id: string; name: string; model: string; base_url: string; has_key: boolean; thinking?: string | null; reasoning_effort?: string | null; model_family?: string; output_limit_tokens?: number | null; max_context_tokens?: number | null; max_input_tokens?: number | null };
type WorkflowRoleKey = "understanding_planning" | "generation_repair" | "quality" | "chat";
type WorkflowRoleStatus = {
  configured: boolean;
  profile_id?: string | null;
  model?: string | null;
  model_family?: string | null;
  mixed?: boolean;
  source?: string;
  members?: Record<string, { configured: boolean; profile_id?: string | null; model?: string | null; model_family?: string | null; reason?: string }>;
};
type ModelSettings = {
  config: { active_id: string | null; user_profile: string; profiles: Profile[]; max_concurrency?: number; delivery_policy?: { auto_waiver_enabled: boolean; source: string } };
  config_hash: string;
  roles: Record<string, { configured: boolean; model?: string; model_family?: string; reason?: string }>;
  role_assignments?: Record<string, string>;
  role_profiles?: { id: string; name: string; model?: string; model_family?: string }[];
  workflow_roles?: Record<WorkflowRoleKey, WorkflowRoleStatus>;
  workflow_role_assignments?: Partial<Record<WorkflowRoleKey, string>>;
};
type StorageBreakdown = { key: string; label: string; domain: "user_assets" | "run_artifacts" | "config"; bytes: number; estimated: boolean; detail: string };
type Retention = { delta_days: number | null; dispatch_days: number | null; logs_days: number | null; backups_keep: number | null; schema_version: string; policy_hash: string; auto_cleanup: false; updated_at?: string | null; last_prune?: Record<string, unknown> | null };
type StorageUsage = { as_of: string; total_bytes: number; user_assets_bytes: number; run_artifacts_bytes: number; config_bytes: number; database_bytes: number; database_parts: Record<string, number>; breakdown: StorageBreakdown[]; blockers: string[]; growth_per_run_bytes: number | null; growth_basis: string; skipped_reparse_entries: number; retention: Retention };
type ReaderDevice = { id: string; name: string; platform: string; paired_at: string; last_seen_at: string; active: boolean };

type ReaderPairing = { code: string; expires_at: string; owner: { id: string; display_name: string } };

type PrunePreview = { dry_run: true; requires_full_scan: boolean; estimated: boolean; blockers: string[]; deleted_rows: number; will_free_bytes: number | null; retention_days: number | null; database: string; command: string | null; reason: string; execution: "offline_cli_required"; backup_mode: "protected" | "full"; note?: string | null };
const WORKFLOW_ROLE_KEYS: WorkflowRoleKey[] = ["understanding_planning", "generation_repair", "quality", "chat"];
const WORKFLOW_ROLE_TEXT: Record<WorkflowRoleKey, string> = {
  understanding_planning: "理解与规划",
  generation_repair: "生成与修复",
  quality: "质检",
  chat: "答疑",
};
const WORKFLOW_ROLE_HELP: Record<WorkflowRoleKey, string> = {
  understanding_planning: "理解完整需求，决定章节、题量、难度依据与跨章整合。",
  generation_repair: "生成正文和题答，并根据质检意见完成整体优化与修复。",
  quality: "执行复核、盲解、逐题检查、量规检查和整改验收。",
  chat: "用于阅读页围绕当前版本的提问与追问。",
};

type ProfileForm = { name: string; base_url: string; model: string; api_key: string; model_family: string; thinking: string; reasoning_effort: string; output_limit_tokens: string; max_context_tokens: string; max_input_tokens: string; reuse_id: string };
const EMPTY_PROFILE: ProfileForm = { name: "", base_url: "", model: "", api_key: "", model_family: "unknown", thinking: "", reasoning_effort: "", output_limit_tokens: "", max_context_tokens: "", max_input_tokens: "", reuse_id: "" };

function profileId(form: ProfileForm): string {
  const source = (form.model || form.name || "profile").toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "profile";
  return `${source}-${crypto.randomUUID().slice(0, 6)}`;
}

export default function Settings() {
  const toast = useToast();
  const [prefs, setPrefs] = useState<Prefs>(defaultPrefs);
  const [models, setModels] = useState<ModelSettings | null>(null);
  const [error, setError] = useState("");
  const [backendDown, setBackendDown] = useState(false);
  const [channel, setChannel] = useState<Channel>("codex");
  const [openMethod, setOpenMethod] = useState<"account" | "api" | null>(null);
  const [accountDraft, setAccountDraft] = useState({ name: "", model: "" });
  const [provider, setProvider] = useState("account:bigmodel-start-plan");
  const [form, setForm] = useState<ProfileForm>(EMPTY_PROFILE);
  const [fetchedModels, setFetchedModels] = useState<string[] | null>(null);
  const [discovering, setDiscovering] = useState(false);
  const [workflowAssignments, setWorkflowAssignments] = useState<Partial<Record<WorkflowRoleKey, string>>>({});
  const [background, setBackground] = useState("");
  const [maxConcurrency, setMaxConcurrency] = useState(1);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [managementRevision, setManagementRevision] = useState(0);
  const [storage, setStorage] = useState<StorageUsage | null>(null);
  const [retention, setRetention] = useState<Retention | null>(null);
  const [storageBusy, setStorageBusy] = useState(false);
  const [storageError, setStorageError] = useState("");
  const [prunePreview, setPrunePreview] = useState<PrunePreview | null>(null);
  const [readerDevices, setReaderDevices] = useState<ReaderDevice[]>([]);
  const [readerPairing, setReaderPairing] = useState<ReaderPairing | null>(null);
  const [readerBusy, setReaderBusy] = useState(false);
  const [readerError, setReaderError] = useState("");

  const loadReaderDevices = () => {
    get<{ items: ReaderDevice[] }>("/reader/devices").then((result) => { setReaderDevices(result.items); setReaderError(""); }).catch((reason) => setReaderError(explain(reason)));
  };

  const loadStorage = () => {
    Promise.all([get<StorageUsage>("/storage/usage"), get<Retention>("/storage/retention")])
      .then(([u, r]) => { setStorage(u); setRetention(r); setStorageError(""); })
      .catch((e) => setStorageError(explain(e)));
  };

  const load = () => {
    get<ModelSettings>("/model-settings").then((m) => {
      const explicit = m.workflow_role_assignments ?? {};
      const next: Partial<Record<WorkflowRoleKey, string>> = {};
      for (const key of WORKFLOW_ROLE_KEYS) {
        const effective = m.workflow_roles?.[key];
        const value = explicit[key] ?? (!effective?.mixed ? effective?.profile_id ?? "" : "");
        if (value) next[key] = value;
      }
      setWorkflowAssignments(next);
      setModels(m);
      setBackground(m.config.user_profile ?? "");
      setMaxConcurrency(m.config.max_concurrency ?? 1);
      setBackendDown(false);
    }).catch((e) => { setBackendDown(true); setError(explain(e)); });
  };
  useEffect(() => {
    const t = setTimeout(() => { setPrefs(readPrefs()); load(); loadStorage(); loadReaderDevices(); }, 0);
    return () => clearTimeout(t);
  }, []);

  const update = (p: Prefs) => { setPrefs(p); savePrefs(p); };
  async function writeConfig(action: string, value: Record<string, unknown>, message: string) {
    if (!models || pending || busy) return false;
    const key = newKey(); setPending(key); setBusy(true); setError("");
    try {
      await act("PUT", "/model-settings", { expected_config_hash: models.config_hash, action, value }, { kind: "model_settings", key });
      setPending(null); toast(message); load(); return true;
    } catch (err) { if (!(err instanceof UnknownOutcomeError)) setPending(null); setError(explain(err)); return false; }
    finally { setBusy(false); }
  }

  async function discoverModels() {
    if (!/^https?:\/\//i.test(form.base_url.trim())) { setError("请先填写接口地址，再获取模型列表。"); return; }
    setDiscovering(true); setError("");
    try {
      const r = await post<{ models: string[] }>("/model-settings/discover", {
        base_url: form.base_url.trim(), api_key: form.api_key || null, profile_id: form.reuse_id || null,
      });
      setFetchedModels(r.models);
      toast(`获取到 ${r.models.length} 个模型`);
    } catch (err) { setFetchedModels(null); setError(explain(err)); }
    finally { setDiscovering(false); }
  }

  async function saveProfile(e: React.FormEvent, method: "account" | "api") {
    e.preventDefault();
    if (!models) return;
    try {
      if (method === "account") {
        const account = accountProfile(channel, accountDraft.name, accountDraft.model, provider);
        if (!account.model || (channel === "zcode" && !account.cli_provider_id)) throw new Error("请填写模型和账号提供方 ID。");
        const ok = await writeConfig("profile", { id: profileId({ ...EMPTY_PROFILE, model: account.model }), ...account }, "账号配置已保存，未验证登录状态");
        if (ok) { setAccountDraft({ name: "", model: "" }); setProvider("account:bigmodel-start-plan"); }
        return;
      }
      if (/^cli:/i.test(form.base_url.trim())) throw new Error("请在接入方式中选择对应账号。");
      const extraOutput = form.output_limit_tokens.trim() ? Number(form.output_limit_tokens) : null;
      const maxContext = form.max_context_tokens.trim() ? Number(form.max_context_tokens) : null;
      const maxInput = form.max_input_tokens.trim() ? Number(form.max_input_tokens) : null;
      for (const [label, value] of [["额外输出上限", extraOutput], ["最大上下文", maxContext], ["最大输入", maxInput]] as const) {
        if (value !== null && (!Number.isSafeInteger(value) || value <= 0)) throw new Error(`${label}必须是正整数，或留空。`);
      }
      const value: Record<string, unknown> = { id: profileId(form), name: (form.name || form.model).trim(), base_url: form.base_url.trim(), model: form.model.trim(), model_family: form.model_family.trim() || "unknown", thinking: form.thinking || null, reasoning_effort: form.reasoning_effort || null, output_limit_tokens: extraOutput, max_context_tokens: maxContext, max_input_tokens: maxInput };
      if (form.api_key) value.api_key = form.api_key;
      const ok = await writeConfig("profile", value, "模型配置已保存");
      if (ok) { setForm(EMPTY_PROFILE); setFetchedModels(null); } // 密钥保存后立即清空，永不回显
    } catch (err) { setError(explain(err)); }
  }

  async function saveConcurrency() {
    const value = Number(maxConcurrency);
    if (!Number.isSafeInteger(value) || value < 1) {
      setError("最多并发数必须是正整数；上限由当前模型/API key 的实际容量决定。");
      return;
    }
    await writeConfig("concurrency", { max_concurrency: value }, "并发设置已保存");
  }

  async function select(id: string | null) {
    if (!models) return;
    await writeConfig("select", { profile_id: id }, "已切换");
  }

  async function saveRetention() {
    if (!retention || storageBusy) return;
    setStorageBusy(true); setStorageError("");
    try {
      await act("PUT", "/storage/retention", {
        delta_days: retention.delta_days,
        dispatch_days: retention.dispatch_days,
        logs_days: retention.logs_days,
        backups_keep: retention.backups_keep,
        expected_hash: retention.policy_hash,
      }, { kind: "storage_retention" });
      toast("存储保留策略已保存");
      await loadStorage();
    } catch (err) { setStorageError(explain(err)); }
    finally { setStorageBusy(false); }
  }

  async function createReaderPairingCode() {
    setReaderBusy(true); setReaderError("");
    try {
      const result = await act<ReaderPairing>("POST", "/reader/pairing-codes", {}, { kind: "reader_pairing", key: newKey() });
      setReaderPairing(result);
    } catch (reason) { setReaderError(explain(reason)); } finally { setReaderBusy(false); }
  }

  async function revokeReaderDevice(deviceId: string) {
    setReaderBusy(true); setReaderError("");
    try {
      await act("POST", `/reader/devices/${encodeURIComponent(deviceId)}/revoke`, {}, { kind: "reader_revoke", key: newKey() });
      loadReaderDevices();
    } catch (reason) { setReaderError(explain(reason)); } finally { setReaderBusy(false); }
  }

  async function previewPrune() {
    if (!retention || storageBusy) return;
    setStorageBusy(true); setStorageError("");
    try {
      const preview = await post<PrunePreview>("/storage/prune", {
        dry_run: true,
        keep_days: retention.delta_days,
        full_scan: false,
        targets: ["delta"],
      });
      setPrunePreview(preview);
    } catch (err) { setStorageError(explain(err)); }
    finally { setStorageBusy(false); }
  }

  function formatBytes(bytes: number) {
    if (bytes < 1024) return `${bytes} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let value = bytes;
    let index = -1;
    do { value /= 1024; index += 1; } while (value >= 1024 && index < units.length - 1);
    return `${value.toFixed(value >= 10 ? 1 : 2)} ${units[index]}`;
  }

  return (
    <>
      <h1 className="title" style={{ marginBottom: 20 }}>设置</h1>
      {backendDown && <div className="banner banner-danger" role="alert" style={{ marginBottom: 16 }}><div><b>无法连接后端。</b> 外观设置仍然可以修改。{error}</div></div>}

      <div className="settings-grid">
        {/* 右栏：模型与连接 */}
        <section className="panel panel-pad settings-model" style={{ display: "grid", gap: 16 }} aria-labelledby="s-model">
          <h2 className="sub" id="s-model">模型与连接</h2>
          {!models ? (
            <p className="muted">{backendDown ? "后端不可用时无法读取模型配置。" : "正在读取模型配置…"}</p>
          ) : (
            <>
              <div className="connection-methods">
                {(["account", "api"] as const).map((method) => {
                  const expanded = openMethod === method;
                  const subscription = method === "account";
                  return (
                    <div className="connection-method" key={method}>
                      <button type="button" className="connection-toggle" aria-expanded={expanded} aria-controls={method + "-fields"}
                        onClick={() => setOpenMethod(expanded ? null : method)}>
                        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                          {subscription ? <><circle cx="12" cy="7" r="4" /><path d="M4 21v-2a8 6 0 0 1 16 0v2" /></> :
                            <path d="M14 14a6 6 0 1 0-4-4l-8 8v4h4v-3h3v-3h3z M17 7h.1" />}
                        </svg>
                        <span><strong>{subscription ? "账号订阅" : "API Key"}</strong>
                          <small>{subscription ? "ChatGPT · WorkBuddy · ZCode" : "自定义接口与模型"}</small>
                        </span>
                      </button>
                      <form hidden={!expanded} id={method + "-fields"} onSubmit={(e) => void saveProfile(e, method)}>
                        <div className="connection-fields">
                        {subscription ? <>
                          <div className="field">
                            <label htmlFor="mchannel">订阅服务</label>
                            <select id="mchannel" value={channel} disabled={busy || Boolean(pending)} onChange={(e) => {
                              setChannel(e.target.value as Channel);
                              setAccountDraft({ name: "", model: "" });
                              setProvider("account:bigmodel-start-plan");
                              setError("");
                            }}>
                              {Object.entries(channels).map(([key, item]) => <option key={key} value={key}>{item.label}</option>)}
                            </select>
                          </div>
                          <p className="hint">{channels[channel].hint}</p>
                          {channel === "zcode" && <div className="field">
                            <label htmlFor="mprovider">账号提供方 ID</label>
                            <input id="mprovider" required maxLength={200} pattern="account:.+" value={provider} onChange={(e) => setProvider(e.target.value)} />
                          </div>}
                          <div className="field">
                            <label htmlFor="maccountmodel">模型 ID</label>
                            <input id="maccountmodel" required maxLength={200} readOnly={channel !== "codex"}
                              pattern="[a-zA-Z0-9._\-]+" placeholder="输入 Codex 模型 ID"
                              value={channels[channel].model || accountDraft.model} onChange={(e) => setAccountDraft({ ...accountDraft, model: e.target.value })} />
                          </div>
                          <div className="field">
                            <label htmlFor="malias">配置名称（可选）</label>
                            <input id="malias" maxLength={80} value={accountDraft.name} placeholder={channels[channel].label} onChange={(e) => setAccountDraft({ ...accountDraft, name: e.target.value })} />
                          </div>
                          <p className="hint">使用本机当前登录的账号。保存时不验证登录，不消耗额度。</p>
                        </> : <>
                          <div className="field">
                            <label htmlFor="murl">接口地址（Base URL）</label>
                            <input id="murl" type="url" required pattern="https?://.+" disabled={discovering} placeholder="https://api.example.com/v1" value={form.base_url} onChange={(e) => { setFetchedModels(null); setForm({ ...form, base_url: e.target.value, api_key: "", reuse_id: "" }); }} />
                          </div>
                          <div className="field">
                            <label htmlFor="mkey">密钥</label>
                            <input id="mkey" type="password" disabled={discovering} autoComplete="off" value={form.api_key} onChange={(e) => setForm({ ...form, api_key: e.target.value, reuse_id: "" })} placeholder="输入 API Key，免密接口可留空" />
                            <p className="hint">保存后不再显示密钥。修改接口地址会清空密钥。</p>
                          </div>
                          {!form.api_key && models.config.profiles.some((p) => p.has_key && p.base_url === form.base_url.trim().replace(/\/+$/, "")) && <>
                          <div className="field">
                            <label htmlFor="mreuse">仅查询模型列表时借用同地址密钥</label>
                            <select id="mreuse" value={form.reuse_id} onChange={(e) => setForm({ ...form, reuse_id: e.target.value })}>
                              <option value="">不复用，使用上面输入的密钥</option>
                              {models.config.profiles.filter((p) => p.has_key && p.base_url === form.base_url.trim().replace(/\/+$/, "")).map((p) => <option key={p.id} value={p.id}>{p.name} · {p.model}</option>)}
                            </select>
                            <p className="hint">新配置不会继承这把密钥，保存前请填写自己的 API Key。</p>
                          </div>
                          </>}
                          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                            <button className="btn" type="button" disabled={discovering || busy || Boolean(pending)} aria-busy={discovering} onClick={() => void discoverModels()}>获取模型列表</button>
                            {fetchedModels && <span className="hint num">已获取 {fetchedModels.length} 个模型</span>}
                          </div>
                          <div className="field">
                            <label htmlFor="mmodel">模型 ID</label>
                            <input id="mmodel" type="text" required list="model-list" value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} placeholder="从列表选择，或手动输入模型 ID" />
                            <datalist id="model-list">
                              {(fetchedModels ?? []).map((m) => <option key={m} value={m} />)}
                            </datalist>
                          </div>
                          <div className="field">
                            <label htmlFor="mname">配置名称（可选）</label>
                            <input id="mname" type="text" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="留空则使用模型 ID" />
                          </div>
                          <details className="connection-advanced">
                            <summary>高级设置 · 推理与容量</summary>
                            <div className="connection-fields">
                          <div className="field">
                            <label htmlFor="mfamily">模型族（可选，仅用于审计）</label>
                            <input id="mfamily" value={form.model_family} onChange={(e) => setForm({ ...form, model_family: e.target.value })} />
                          </div>
                          <div className="field">
                            <label htmlFor="mthinking">思考模式</label>
                            <select id="mthinking" value={form.thinking} onChange={(e) => setForm({ ...form, thinking: e.target.value })}><option value="">模型默认</option><option value="enabled">启用</option><option value="disabled">关闭</option></select>
                          </div>
                          <div className="field">
                            <label htmlFor="meffort">推理强度</label>
                            <select id="meffort" value={form.reasoning_effort} onChange={(e) => setForm({ ...form, reasoning_effort: e.target.value })}><option value="">模型默认</option><option value="low">低（low）</option><option value="medium">中（medium）</option><option value="high">高（high）</option><option value="max">最大（max）</option></select>
                          </div>
                          <div className="field">
                            <label htmlFor="moutput">额外输出上限（tokens）</label>
                            <input id="moutput" type="number" min={1} step={1} value={form.output_limit_tokens} onChange={(e) => setForm({ ...form, output_limit_tokens: e.target.value })} placeholder="例如 393216" />
                            <p className="hint">留空使用登记上限。未登记容量的模型暂不能派发任务。</p>
                          </div>
                          <div className="field">
                            <label htmlFor="mcontext">最大上下文窗口（tokens）</label>
                            <input id="mcontext" type="number" min={1} step={1} value={form.max_context_tokens} onChange={(e) => setForm({ ...form, max_context_tokens: e.target.value })} placeholder="例如 1048576" />
                            <p className="hint">仅作记录，实际容量以已登记的模型为准。</p>
                          </div>
                          <div className="field">
                            <label htmlFor="minput">最大输入（tokens）</label>
                            <input id="minput" type="number" min={1} step={1} value={form.max_input_tokens} onChange={(e) => setForm({ ...form, max_input_tokens: e.target.value })} placeholder="例如 1048576" />

                          </div>
                            </div>
                          </details>
                        </>}
                          <div><button className="btn btn-primary" type="submit" disabled={busy || Boolean(pending) || (!subscription && (discovering || !!form.reuse_id))}>
                            {subscription ? "保存账号配置" : "保存 API 配置"}
                          </button></div>
                        </div>
                      </form>
                    </div>
                  );
                })}
              </div>
              {error && <p className="err" role="alert">{error}</p>}
              <div>
                <h3 className="sub" style={{ marginBottom: 8 }}>已保存的配置</h3>
                {models.config.profiles.length === 0 ? <p className="muted">暂无配置，请在上方选择接入方式。</p> : (
                  <ul className="profile-list">
                    {models.config.profiles.map((p) => (
                      <li key={p.id} className={`profile-card${models.config.active_id === p.id ? " is-active" : ""}`}>
                        <div className="profile-head">
                          <b>{p.name}</b>
                          {models.config.active_id === p.id && <span className="profile-badge">使用中</span>}
                        </div>
                        <p className="mono profile-meta">{p.model}</p>
                        <p className="muted" style={{ fontSize: 12 }}>{p.model_family || "unknown"} · {profileAccess(p)}{p.output_limit_tokens ? ` · 额外输出上限 ${p.output_limit_tokens}` : ""}{p.max_context_tokens ? ` · 最大上下文 ${p.max_context_tokens}` : ""}{p.max_input_tokens ? ` · 最大输入 ${p.max_input_tokens}` : ""}</p>
                        <div className="row-actions">
                          <button className="btn btn-sm" disabled={busy || Boolean(pending)} aria-pressed={models.config.active_id === p.id} onClick={() => void select(p.id)}>{models.config.active_id === p.id ? "使用中" : "使用"}</button>
                          <ResourceActions kind="model-profiles" id={p.id} label={p.name} onChanged={() => { load(); setManagementRevision((v) => v + 1); }} />
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>



              <div style={{ borderTop: "1px solid var(--line)", paddingTop: 16 }}>
                <h3 className="sub" style={{ marginBottom: 6 }}>接入 AI Edu 任务</h3>
                <p className="hint" style={{ marginTop: 6 }}>
                  同一分工下的所有步骤始终使用同一个模型配置。生成和质检可以使用同一配置。
                </p>
                <div style={{ display: "grid", gap: 8, marginTop: 12 }}>
                  {WORKFLOW_ROLE_KEYS.map((key) => {
                    const status = models.workflow_roles?.[key];
                    return (
                      <div key={key} style={{ display: "grid", gridTemplateColumns: "minmax(110px, 0.8fr) minmax(180px, 1.4fr)", gap: 12, alignItems: "start", padding: "10px 0", borderBottom: "1px solid var(--line)" }}>
                        <div>
                          <b>{WORKFLOW_ROLE_TEXT[key]}</b>
                          <p className="hint" style={{ margin: "3px 0 0" }}>{WORKFLOW_ROLE_HELP[key]}</p>
                        </div>
                        <div>
                          {status?.mixed ? <p className="err" style={{ marginTop: 0 }}>当前各步骤使用了不同配置，请重新选择统一模型。</p>
                            : status?.configured ? <p className="muted" style={{ marginTop: 0 }}>{status.model}（{status.model_family}）</p>
                              : <p className="muted" style={{ marginTop: 0 }}>未配置</p>}
                          <select
                            aria-label={WORKFLOW_ROLE_TEXT[key]}
                            value={workflowAssignments[key] ?? ""}
                            onChange={(e) => {
                              const next = { ...workflowAssignments };
                              if (e.target.value) next[key] = e.target.value;
                              else delete next[key];
                              setWorkflowAssignments(next);
                            }}
                          >
                            <option value="">请选择模型配置</option>
                            {(models.role_profiles ?? models.config.profiles).map((p) => (
                              <option key={p.id} value={p.id}>{p.name} · {p.model} · {p.model_family}</option>
                            ))}
                          </select>
                        </div>
                      </div>
                    );
                  })}
                </div>
                <form className="asset-editor" onSubmit={async (e) => {
                  e.preventDefault();
                  await writeConfig("workflow_roles", Object.fromEntries(WORKFLOW_ROLE_KEYS.map((key) => [
                    key, workflowAssignments[key] || null,
                  ])), "模型分工已保存");
                }} style={{ marginTop: 12 }}>
                  <button className="btn btn-sm" disabled={busy || Boolean(pending)}>保存模型分工</button>
                </form>
                <form onSubmit={(e) => { e.preventDefault(); void saveConcurrency(); }} style={{ marginTop: 12, borderTop: "1px solid var(--line)", paddingTop: 12, display: "grid", gap: 8 }}>
                  <div className="field">
                    <label htmlFor="max-concurrency">并发上限</label>
                    <input id="max-concurrency" type="number" min={1} step={1} value={maxConcurrency} onChange={(e) => setMaxConcurrency(Number(e.target.value))} />
                  </div>
                  <p className="hint">同时用于章节生成和可并行的质检任务。请填写当前模型/API key 的实际并发容量；未声明的容量会按保守的单路准入处理。</p>
                  <div><button className="btn btn-sm" disabled={busy || Boolean(pending)}>保存并发设置</button></div>
                </form>
              </div>
            </>
          )}

          {pending && !busy && <div role="status"><p>配置操作结果尚未确认；不会重复提交。</p><button className="btn" onClick={() => void getReceipt(pending).then((r) => { if (r.status === "completed") { setPending(null); setError(""); toast("配置回执已确认"); load(); } else setError("原操作仍未知，请继续查询回执。"); }).catch((e) => setError(explain(e)))}>查询配置回执</button></div>}
        </section>

        {/* 左栏：其它设置 */}
        <div className="settings-side">
          <section className="panel panel-pad" style={{ display: "grid", gap: 16 }} aria-labelledby="s-look">
            <h2 className="sub" id="s-look">外观与阅读</h2>
            <div className="field">
              <span className="label">主题</span>
              <div className="seg" role="group" aria-label="主题">
                {([["system", "跟随系统"], ["light", "浅色"], ["dark", "深色"]] as const).map(([k, l]) => <button key={k} aria-pressed={prefs.theme === k} onClick={() => update({ ...prefs, theme: k })}>{l}</button>)}
              </div>
            </div>
            <div className="field">
              <span className="label">阅读字体</span>
              <div className="seg" role="group" aria-label="阅读字体">
                <button aria-pressed={prefs.serif} onClick={() => update({ ...prefs, serif: true })}>衬线（宋体系）</button>
                <button aria-pressed={!prefs.serif} onClick={() => update({ ...prefs, serif: false })}>无衬线</button>
              </div>
            </div>
            <div className="field">
              <label htmlFor="size">正文字号：{prefs.size}px</label>
              <input id="size" type="range" min={14} max={22} step={1} value={prefs.size} onChange={(e) => update({ ...prefs, size: Number(e.target.value) })} />
            </div>
            <div className={prefs.serif ? "serif" : ""} style={{ borderLeft: "3px solid var(--primary)", paddingLeft: 12, fontSize: prefs.size, fontFamily: prefs.serif ? "var(--font-serif)" : "var(--font-ui)", lineHeight: prefs.serif ? 1.95 : 1.85 }}>
              把知识用于实践，让每一次学习都有收获。
            </div>
            <div><button className="btn btn-sm" onClick={() => update(defaultPrefs)}>恢复默认外观</button></div>
          </section>

          {models && (
            <section className="panel panel-pad" style={{ display: "grid", gap: 12 }} aria-labelledby="s-bg">
              <h2 className="sub" id="s-bg">我的背景资料</h2>
              <form className="asset-editor" onSubmit={async (e) => { e.preventDefault(); await writeConfig("user_profile", { content: background }, "背景资料已保存"); }}>
                <label htmlFor="user-background">研究当前任务说明（明确自述）</label>
                <textarea id="user-background" value={background} maxLength={4000} onChange={(e) => setBackground(e.target.value)} />
                <p className="hint">背景资料不是掌握程度测量；具体教学偏好和困惑请在阅读页反馈。</p>
                <button className="btn btn-sm" disabled={busy || Boolean(pending)}>保存背景资料</button>
              </form>
            </section>
          )}

          {storage && retention ? (
            <section className="panel panel-pad" style={{ display: "grid", gap: 12 }} aria-labelledby="s-storage">
              <h2 className="sub" id="s-storage">存储与数据</h2>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 8 }}>
                <div><span className="hint">总占用</span><div className="num"><b>{formatBytes(storage.total_bytes)}</b></div></div>
                <div><span className="hint">教程与资料</span><div className="num"><b>{formatBytes(storage.user_assets_bytes)}</b></div></div>
                <div><span className="hint">运行记录</span><div className="num"><b>{formatBytes(storage.run_artifacts_bytes)}</b></div></div>
              </div>
              <p className="hint">运行记录清理不会删除教程、版本、资料和导出。数据库内容按逻辑大小估算；页面不会在运行中直接删除主库。</p>
              <div className="field">
                <label htmlFor="storage-days">运行审计保留期</label>
                <select
                  id="storage-days"
                  value={retention.delta_days ?? 0}
                  disabled={storageBusy}
                  onChange={(e) => setRetention({ ...retention, delta_days: Number(e.target.value) || null })}
                >
                  <option value={7}>7 天</option>
                  <option value={14}>14 天</option>
                  <option value={30}>30 天</option>
                  <option value={0}>永久保留（不自动清理）</option>
                </select>
                <p className="hint">按用户裁定默认 14 天，不自动执行；真正删除必须停服并通过离线 CLI 确认备份与完整性检查。</p>
                <div><button className="btn btn-sm" disabled={storageBusy} onClick={() => void saveRetention()}>保存保留策略</button></div>
              </div>
              <div className="field">
                <label htmlFor="backup-keep">保护表备份保留份数</label>
                <select
                  id="backup-keep"
                  value={retention.backups_keep ?? 0}
                  disabled={storageBusy}
                  onChange={(e) => setRetention({ ...retention, backups_keep: Number(e.target.value) || null })}
                >
                  <option value={1}>1 份（推荐，控制总占用）</option>
                  <option value={2}>2 份</option>
                  <option value={3}>3 份</option>
                  <option value={0}>永久保留，不自动删除旧备份</option>
                </select>
                <p className="hint">只管理 `delta-prune-*.db` 保护表备份；旧备份要等下一次成功清理并验证新备份后才删除。其他历史备份不受影响。</p>
              </div>
              {storage.blockers.length > 0 && <div className="banner banner-warn" role="status"><div><b>当前不可清理。</b> {storage.blockers.join("，")}</div></div>}
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                <button className="btn btn-sm" disabled={storageBusy || retention.delta_days === null || storage.blockers.length > 0} onClick={() => void previewPrune()}>生成清理预览（只读）</button>
                {storageBusy && <span className="hint">读取中…</span>}
              </div>
              {storageError && <p className="err" role="alert">{storageError}</p>}
              {prunePreview && (
                <div className="panel" style={{ padding: 12, display: "grid", gap: 8 }}>
                  <b>{prunePreview.estimated ? "快速行数结果" : "完整读取结果"}</b>
                  <p className="hint" style={{ margin: 0 }}>
                    预计可删行：{prunePreview.deleted_rows}
                    {prunePreview.will_free_bytes !== null ? `；审计载荷约 ${formatBytes(prunePreview.will_free_bytes)}` : "；实际释放字节由离线 CLI 计算"}
                    {prunePreview.requires_full_scan ? "（行数按当前策略统计；释放字节和执行前完整核验由离线 CLI 完成）" : ""}
                  </p>
                  {prunePreview.blockers.length > 0 && <p className="err" style={{ margin: 0 }}>阻断：{prunePreview.blockers.join("，")}</p>}
                  <p className="hint" style={{ margin: 0 }}>备份模式：{prunePreview.backup_mode === "protected" ? "保护表小备份（不复制待删除 delta 大表）" : "整库备份"}</p>
                  {prunePreview.command && <code style={{ display: "block", overflowX: "auto", fontSize: 11, padding: 8, background: "var(--sunk)", borderRadius: 6 }}>{prunePreview.command}</code>}
                  {prunePreview.command && <div><button className="btn btn-sm" onClick={() => void navigator.clipboard?.writeText(prunePreview.command ?? "")}>复制离线命令</button></div>}
                  <p className="hint" style={{ margin: 0 }}>网页只生成命令，不会替你在运行中的实例里执行删除。</p>
                </div>
              )}
              <details>
                <summary>查看空间明细</summary>
                <div style={{ display: "grid", gap: 6, marginTop: 8 }}>
                  {storage.breakdown.map((item) => (
                    <div key={item.key} style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 13 }}>
                      <span title={item.detail}>{item.label}{item.estimated ? "（估算）" : ""}</span>
                      <span className="num">{formatBytes(item.bytes)}</span>
                    </div>
                  ))}
                </div>
              </details>
            </section>
          ) : (
            <section className="panel panel-pad" style={{ display: "grid", gap: 10 }} aria-labelledby="s-storage">
              <h2 className="sub" id="s-storage">存储与数据</h2>
              <p className="muted">{storageError || "正在读取存储信息…"}</p>
            </section>
          )}

          {models && (
            <section className="panel panel-pad" style={{ display: "grid", gap: 12 }} aria-labelledby="s-delivery">
              <h2 className="sub" id="s-delivery">交付与放行</h2>
              <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={models.config.delivery_policy?.auto_waiver_enabled !== false}
                  disabled={busy || Boolean(pending) || models.config.delivery_policy?.source === "environment_disabled"}
                  onChange={(e) => void writeConfig("delivery_policy", { auto_waiver_enabled: e.target.checked }, e.target.checked ? "最终交付时会询问是否放行专业项" : "最终交付不会自动提示放行")}
                />
                签最终交付时提示专业项放行
              </label>
              <p className="hint">开启只表示允许在软阻塞时询问；只有你实际确认后才会生成授权记录。硬问题、结构、覆盖、材料和校准证书缺口永远不能放行。环境变量关闭时此开关只读。</p>
            </section>
          )}

          {/* 2026-11-27 移动端（D2）：外链条从手机底栏移入设置页；桌面侧栏入口不变。 */}
          <section className="panel panel-pad" style={{ display: "grid", gap: 10 }} aria-labelledby="s-external">
            <h2 className="sub" id="s-external">外部提问</h2>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <a className="btn" href="https://chatgpt.com" target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">ChatGPT（新标签页）</a>
              <a className="btn" href="https://chat.deepseek.com" target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">DeepSeek（新标签页）</a>
            </div>
            <p className="hint">桌面端也可从左栏进入（Shift+F8 / Shift+F9）。这些站点不经过本应用，模型调用与费用由对应平台记录。</p>
          </section>
          <details className="panel panel-pad"><summary>模型回收站与恢复</summary><ResourceManager key={managementRevision} initialKind="model-profiles" initialView="trashed" onChanged={load} /></details>
          <section className="panel panel-pad" style={{ display: "grid", gap: 12 }} aria-labelledby="s-reader-sync">
            <h2 className="sub" id="s-reader-sync">Reader 设备</h2>
            <p className="hint" style={{ margin: 0 }}>手机和平板通过一次性配对码连接当前用户数据库；设备只能读取同步内容，不能修改任务或资料。</p>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <button className="btn" disabled={readerBusy} onClick={() => void createReaderPairingCode()}>生成配对码</button>
              <button className="btn btn-sm" disabled={readerBusy} onClick={loadReaderDevices}>刷新设备</button>
            </div>
            {readerPairing ? (
              <div className="panel" style={{ padding: 14, display: "grid", gap: 8 }}>
                <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
                  <strong style={{ fontSize: 24, letterSpacing: "0.08em" }}>{readerPairing.code}</strong>
                  <button className="btn btn-sm" onClick={() => void navigator.clipboard?.writeText(readerPairing.code)}>复制</button>
                </div>
                <span className="hint">15 分钟内有效，仅可使用一次。服务器地址：{typeof window === "undefined" ? "当前站点" : window.location.origin}</span>
              </div>
            ) : null}
            {readerError ? <p className="err" style={{ margin: 0 }}>{readerError}</p> : null}
            <div style={{ display: "grid", gap: 8 }}>
              {readerDevices.length ? readerDevices.map((device) => (
                <div key={device.id} className="panel" style={{ padding: 12, display: "flex", gap: 12, justifyContent: "space-between", alignItems: "center", flexWrap: "wrap" }}>
                  <div><b>{device.name}</b><div className="hint">{device.platform} · {device.active ? "已配对" : "已撤销"} · {device.last_seen_at || device.paired_at}</div></div>
                  {device.active ? <button className="btn btn-sm" disabled={readerBusy} onClick={() => void revokeReaderDevice(device.id)}>撤销</button> : null}
                </div>
              )) : <p className="hint" style={{ margin: 0 }}>暂无已配对设备。</p>}
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
