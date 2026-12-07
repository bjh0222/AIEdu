import { useEffect, useState } from "react";
import type { ReaderMaterial } from "./lib/model";
import { normalizeReaderError, type ReaderSyncError, type ReaderSyncState, type SyncAttemptResult } from "./lib/sync";

const SERVER_KEY = "aiedu.reader.sync.server.v1";
const DEVICE_KEY = "aiedu.reader.sync.device-name.v1";

function read(key: string): string {
  try { return localStorage.getItem(key) ?? ""; } catch { return ""; }
}

function write(key: string, value: string): void {
  try { localStorage.setItem(key, value); } catch { /* optional */ }
}

function visibleError(error: ReaderSyncError | null): string {
  if (!error) return "";
  if (/UNAUTHORIZED|REVOKED|INVALID|EXPIRED/.test(error.code.toUpperCase())) return "需要重新配对";
  if (!error.retryable) return "需要处理后再同步";
  return "同步失败，可重试";
}

export type ReaderSyncSheetProps = {
  open: boolean;
  state: ReaderSyncState | null;
  materials: readonly ReaderMaterial[];
  syncing: boolean;
  onClose: () => void;
  onPair: (serverUrl: string, code: string, deviceName: string) => Promise<ReaderSyncState>;
  onSync: () => Promise<SyncAttemptResult>;
  onLogout: () => Promise<void>;
  onMaterialOpen: (material: ReaderMaterial) => void;
};

export function ReaderSyncSheet({
  open, state, materials, syncing, onClose, onPair, onSync, onLogout, onMaterialOpen,
}: ReaderSyncSheetProps) {
  const [serverUrl, setServerUrl] = useState("");
  const [code, setCode] = useState("");
  const [deviceName, setDeviceName] = useState("");
  const [busy, setBusy] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [error, setError] = useState<ReaderSyncError | null>(null);

  useEffect(() => {
    if (!open) return;
    setServerUrl(state?.status.serverUrl || read(SERVER_KEY));
    setDeviceName(state?.status.deviceName || read(DEVICE_KEY) || "我的 Reader");
    setCode("");
    setRepairing(false);
    setError(state?.lastError ?? null);
  }, [open, state?.status.deviceName, state?.status.serverUrl]);

  useEffect(() => {
    if (open) setError(state?.lastError ?? null);
  }, [open, state?.lastError]);

  if (!open) return null;
  const configured = Boolean(state?.status.configured);
  const online = state?.online ?? navigator.onLine;
  const showPairForm = !configured || repairing;
  const statusText = !configured
    ? "未配对"
    : state?.lastError
      ? visibleError(state.lastError)
      : state?.lastSyncAt
        ? "已同步"
        : "已配对，尚未同步";
  const issueCount = state?.issueCount ?? 0;

  const pair = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const next = await onPair(serverUrl, code, deviceName);
      write(SERVER_KEY, next.status.serverUrl);
      write(DEVICE_KEY, next.status.deviceName);
      setCode("");
      setRepairing(false);
    } catch (reason) {
      setError(normalizeReaderError(reason, "pairing"));
    } finally {
      setBusy(false);
    }
  };

  const sync = async () => {
    setError(null);
    const result = await onSync();
    if (!result.ok) setError(result.error);
  };

  const logout = async () => {
    if (!window.confirm("解除配对？本地书架、资料和阅读进度会保留。")) return;
    setBusy(true);
    setError(null);
    try { await onLogout(); } catch (reason) { setError(normalizeReaderError(reason, "device-revoke")); }
    finally { setBusy(false); }
  };

  return (
    <div className="reader-dialog-backdrop" role="presentation" onMouseDown={onClose}>
      <section className="reader-sync-sheet" role="dialog" aria-modal="true" aria-labelledby="reader-sync-title" onMouseDown={(event) => event.stopPropagation()}>
        <header>
          <div>
            <small>{online ? statusText : "离线，正在使用本地缓存"}</small>
            <h2 id="reader-sync-title">设备与同步</h2>
          </div>
          <button type="button" className="reader-icon-button" onClick={onClose} aria-label="关闭设备与同步">×</button>
        </header>

        {configured && !showPairForm ? (
          <>
            <div className="reader-sync-account">
              <strong>{state?.status.ownerDisplayName || "当前用户"}</strong>
              <span>{state?.status.deviceName} · {state?.status.serverUrl}</span>
              <small>{state?.lastSyncAt ? `上次同步 ${state.lastSyncAt}` : "尚未完成首次同步"}</small>
              {issueCount > 0 ? <small className="reader-sync-partial">部分完成：{issueCount} 项待处理</small> : null}
            </div>
            <div className="reader-sync-actions">
              <button type="button" className="reader-primary-button" disabled={syncing || !online} onClick={() => void sync()}>{syncing ? "同步中" : online ? "立即同步" : "离线可用"}</button>
              <button type="button" className="reader-quiet-button" disabled={busy || syncing} onClick={() => setRepairing(true)}>修改连接</button>
              <button type="button" className="reader-quiet-button" disabled={busy || syncing} onClick={() => void logout()}>解除配对</button>
            </div>
          </>
        ) : (
          <form className="reader-sync-form" onSubmit={(event) => void pair(event)}>
            <p className="reader-sync-form-intro">在电脑 Web 设置页生成一次性配对码。重新配对失败不会替换现有连接。</p>
            <label>电脑地址<input type="url" inputMode="url" autoComplete="url" value={serverUrl} onChange={(event) => setServerUrl(event.currentTarget.value)} placeholder="http://192.168.1.100:8010" required /></label>
            <label>配对码<input value={code} onChange={(event) => setCode(event.currentTarget.value.toUpperCase())} autoCapitalize="characters" autoComplete="one-time-code" required /></label>
            <label>设备名称<input value={deviceName} onChange={(event) => setDeviceName(event.currentTarget.value)} maxLength={120} /></label>
            <button type="submit" className="reader-primary-button" disabled={busy || !online}>{busy ? "配对中" : "配对设备"}</button>
            {configured ? <button type="button" className="reader-quiet-button" disabled={busy} onClick={() => setRepairing(false)}>取消重新配对</button> : null}
          </form>
        )}

        {error ? (
          <div className="reader-sync-error" role="alert">
            <strong>{visibleError(error)}</strong>
            <p>{error.message}</p>
            <p>错误码 <code>{error.code}</code> · 阶段 <code>{error.stage}</code> · 原生码 <code>{error.nativeCode ?? error.code}</code></p>
            <details>
              <summary>诊断信息</summary>
              <pre>{JSON.stringify(error, null, 2)}</pre>
            </details>
            {error.retryable && configured && online ? <button type="button" className="reader-quiet-button" disabled={syncing} onClick={() => void sync()}>重试同步</button> : null}
          </div>
        ) : null}

        {materials.length ? (
          <div className="reader-sync-materials">
            <h3>已同步资料</h3>
            {materials.map((material) => (
              <button key={material.id} type="button" className="reader-sync-material" onClick={() => onMaterialOpen(material)}>
                <strong>{material.filename}</strong>
                <span>{material.taskTitle || material.kind} · {material.remoteMissing ? "远端缺失，本机缓存" : material.integrity === "verified" ? "已校验" : material.integrity === "unverified" ? "未验证" : "离线缓存"}</span>
              </button>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
