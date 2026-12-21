"use client";

import { useEffect, useRef, useState } from "react";
import { post } from "@/lib/v2/client";
import type { Channel } from "./accountChannels";

type Model = { id: string; efforts: string[]; context?: number; output?: number; registered: boolean };
type Result = { state: "waiting" | "login" | "ready" | "failed" | "login_required"; token: string; models?: Model[]; url?: string };
const services = { codex: "ChatGPT", workbuddy: "WorkBuddy", zcode: "ZCode" };
const hints = {
  codex: "通过本机 Codex 连接 ChatGPT。未登录时将打开官方授权页。",
  workbuddy: "在本机 WorkBuddy 登录后，点击「连接 WorkBuddy」读取模型。",
  zcode: "通过 ZCode 打开智谱授权页，完成后自动返回模型选择。",
};
const failures = {
  codex: "无法读取 ChatGPT 账号或模型。请检查 Codex CLI 和登录方式，或重新授权。",
  workbuddy: "未能读取模型，请检查 WorkBuddy 桌面端和内置 CLI。",
  zcode: "智谱授权未完成。请检查本机 ZCode 安装和登录状态。",
};
const labels: Record<string, string> = { low: "低", medium: "中", high: "高", xhigh: "极高", max: "最大", minimal: "最低", none: "关闭" };

export default function Subscription({ busy, save }: { busy: boolean; save: (value: Record<string, unknown>) => Promise<boolean> }) {
  const [channel, setChannel] = useState<Channel>("codex");
  const [result, setResult] = useState<Result>();
  const [model, setModel] = useState("");
  const [effort, setEffort] = useState("");
  const seq = useRef(0);
  const popup = useRef<Window | null>(null);
  useEffect(() => () => { seq.current++; popup.current?.close(); }, []);
  const selected = result?.models?.find(m => m.id === model);
  const waiting = result?.state === "waiting" || result?.state === "login";

  function reset() {
    seq.current++;
    popup.current?.close();
    popup.current = null;
    setResult(undefined);
    setEffort("");
    setModel("");
  }

  async function connect(relogin = false) {
    reset();
    const id = seq.current;
    const tab = channel === "codex" ? window.open("about:blank", "_blank") : null;
    if (tab) tab.opener = null;
    popup.current = tab;
    setResult({ state: "waiting", token: "" });
    let token = "", opened = false;
    try {
      while (id === seq.current) {
        const r = await post<Result>("/model-settings/subscription", { channel, action: token ? "poll" : relogin ? "relogin" : "start", token });
        if (id !== seq.current) return;
        token = r.token;
        setResult(r);
        if (r.url && !opened && tab && !tab.closed) {
          tab.location.href = r.url;
          opened = true;
        }
        if (r.state === "failed" || r.state === "ready" || r.state === "login_required") {
          setModel(r.models?.[0]?.id ?? "");
          break;
        }
        await new Promise(resolve => setTimeout(resolve, 1200));
      }
    } catch {
      if (id === seq.current) setResult({ state: "failed", token: "" });
    } finally {
      tab?.close();
    }
  }

  return <form id="account-fields" className="connection-fields" onSubmit={async e => {
    e.preventDefault();
    if (selected && result && await save({ channel, model, effort: effort || null, token: result.token })) reset();
  }}>
    <div className="service-tabs" role="group" aria-label="订阅服务">
      {(Object.keys(services) as Channel[]).map(key => <button type="button" key={key} disabled={busy}
        aria-pressed={channel === key} onClick={() => { if (channel !== key) { reset(); setChannel(key); } }}>{services[key]}</button>)}
    </div>
    {!selected && <p className="hint">{hints[channel]}</p>}
    <div className="row-actions">
      {channel === "workbuddy" && <a className="btn" href="workbuddy://">打开 WorkBuddy</a>}
      {waiting ? <button type="button" className="btn" onClick={reset}>停止等待</button> :
        <button type="button" className="btn" disabled={busy} onClick={() => void connect()}>
          {selected ? "刷新模型" : channel === "workbuddy" ? "连接 WorkBuddy" : channel === "codex" ? "连接 ChatGPT" : "登录 ZCode"}
        </button>}
      {channel === "codex" && !waiting && <button type="button" className="btn" disabled={busy} onClick={() => void connect(true)}>重新授权</button>}
      {result?.url && <a href={result.url} target="_blank" rel="noreferrer" className="btn">打开授权页</a>}
    </div>
    {waiting && <p role="status">{result.url || channel === "zcode" ? "等待浏览器授权…" : "正在连接…"}</p>}
    {result?.state === "login_required" && <p role="alert" className="err">内置 CLI 未确认登录。请打开 WorkBuddy 登录后重新连接。若仍失败，客户端可能仅向桌面会话授权。</p>}
    {result?.state === "failed" && <p role="alert" className="err">{failures[channel]}</p>}
    {selected && <>
      <p role="status" className="hint">{channel === "workbuddy" ? "已连接本机 WorkBuddy CLI" : channel === "codex" ? "已连接本机 ChatGPT 账号" : "授权完成，以下为本机登记的 ZCode 模型。"}</p>
      <div className="field"><label htmlFor="maccountmodel">模型</label>
        <select id="maccountmodel" value={model} onChange={e => { setModel(e.target.value); setEffort(""); }}>
          {result?.models?.map(m => <option key={m.id}>{m.id}</option>)}
        </select>
      </div>
      {selected.efforts.length > 0 && <div className="field"><label htmlFor="account-effort">思考强度</label>
        <select id="account-effort" value={effort} onChange={e => setEffort(e.target.value)}>
          <option value="">模型默认</option>
          {selected.efforts.map(e => <option key={e} value={e}>{labels[e] || e} · {e}</option>)}
        </select>
      </div>}
      <div className="account-capacity">
        <span>上下文<strong>{selected.context?.toLocaleString() ?? "未知"}</strong></span>
        <span>最大输出<strong>{selected.output?.toLocaleString() ?? "未知"}</strong></span>
      </div>
      {!selected.registered && <p className="err">容量未完整登记，教程任务会被阻止。切换后不会回退到 API Key。</p>}
      <p className="hint">所有新 AI 请求将使用此账号，包括规划、生成、质检、润色和答疑。可恢复原分工。</p>
      <button className="btn btn-primary" type="submit" disabled={busy}>保存并全局启用</button>
    </>}
  </form>;
}
