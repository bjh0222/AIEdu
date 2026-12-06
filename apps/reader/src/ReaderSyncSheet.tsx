import { useEffect, useState } from "react";
import type { ReaderMaterial } from "./lib/model";
import type { ReaderSyncState } from "./lib/sync";

const SERVER_KEY = "aiedu.reader.sync.server.v1";
const DEVICE_KEY = "aiedu.reader.sync.device-name.v1";

function read(key: string): string {
  try { return localStorage.getItem(key) ?? ""; } catch { return ""; }
}

function write(key: string, value: string): void {
  try { localStorage.setItem(key, value); } catch { /* optional */ }
}

export type ReaderSyncSheetProps = {
  open: boolean;
  state: ReaderSyncState | null;
  materials: readonly ReaderMaterial[];
  syncing: boolean;
  onClose: () => void;
  onPair: (serverUrl: string, code: string, deviceName: string) => Promise<ReaderSyncState>;
  onSync: () => Promise<void>;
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
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setServerUrl(state?.status.serverUrl || read(SERVER_KEY));
    setDeviceName(state?.status.deviceName || read(DEVICE_KEY) || "我的 Reader");
    setCode("");
    setError("");
  }, [open, state?.status.deviceName, state?.status.serverUrl]);

  if (!open) return null;
  const configured = Boolean(state?.status.configured);
  const online = state?.online ?? navigator.onLine;

  const pair = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const next = await onPair(serverUrl, code, deviceName);
      write(SERVER_KEY, next.status.serverUrl);
      write(DEVICE_KEY, next.status.deviceName);
      setCode("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "配对失败");
    } finally {
      setBusy(false);
    }
  };

  const sync = async () => {
    setError("");
    try { await onSync(); } catch (reason) { setError(reason instanceof Error ? reason.message : "同步失败"); }
  };

  const logout = async () => {
    setBusy(true);
    setError("");
    try { await onLogout(); } catch (reason) { setError(reason instanceof Error ? reason.message : "解除失败"); }
    finally { setBusy(false); }
  };

  return (
    <div className="reader-dialog-backdrop" role="presentation" onMouseDown={onClose}>
      <section className="reader-sync-sheet" role="dialog" aria-modal="true" aria-labelledby="reader-sync-title" onMouseDown={(event) => event.stopPropagation()}>
        <header>
          <div>
            <small>{online ? "已联网" : "离线阅读"}</small>
            <h2 id="reader-sync-title">设备与同步</h2>
          </div>
          <button type="button" className="reader-icon-button" onClick={onClose} aria-label="关闭设备与同步">×</button>
        </header>

        {configured ? (
          <>
            <div className="reader-sync-account">
              <strong>{state?.status.ownerDisplayName || "当前用户"}</strong>
              <span>{state?.status.deviceName} · {state?.status.serverUrl}</span>
              <small>{state?.lastSyncAt ? `上次同步 ${state.lastSyncAt}` : state?.lastError || "尚未同步"}</small>
            </div>
            <div className="reader-sync-actions">
              <button type="button" className="reader-primary-button" disabled={syncing || !online} onClick={() => void sync()}>{syncing ? "同步中" : "立即同步"}</button>
              <button type="button" className="reader-quiet-button" disabled={busy || syncing} onClick={() => void logout()}>解除配对</button>
            </div>
          </>
        ) : (
          <form className="reader-sync-form" onSubmit={(event) => void pair(event)}>
            <p className="reader-sync-form-intro">在电脑 Web 设置页生成配对码，然后在此完成配对。</p>
            <label>电脑地址<input type="url" inputMode="url" autoComplete="url" value={serverUrl} onChange={(event) => setServerUrl(event.currentTarget.value)} placeholder="http://192.168.1.100:8010" required /></label>
            <label>配对码<input value={code} onChange={(event) => setCode(event.currentTarget.value.toUpperCase())} autoCapitalize="characters" autoComplete="one-time-code" required /></label>
            <label>设备名称<input value={deviceName} onChange={(event) => setDeviceName(event.currentTarget.value)} maxLength={120} /></label>
            <button type="submit" className="reader-primary-button" disabled={busy || !online}>{busy ? "配对中" : "配对设备"}</button>
          </form>
        )}

        {error ? <p className="reader-sync-error" role="alert">{error}</p> : null}

        {materials.length ? (
          <div className="reader-sync-materials">
            <h3>已同步资料</h3>
            {materials.map((material) => (
              <button key={material.id} type="button" className="reader-sync-material" onClick={() => onMaterialOpen(material)}>
                <strong>{material.filename}</strong>
                <span>{material.taskTitle || material.kind} · {material.integrity === "verified" ? "已校验" : material.integrity === "unverified" ? "未验证" : "离线缓存"}</span>
              </button>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
