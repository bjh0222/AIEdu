"use client";

import { useEffect, useState } from "react";
import { api, type ExportManifest, type VersionBinding, type VersionRead } from "@/lib/v2/api";
import {
  ApiError,
  UnknownOutcomeError,
  clearPending,
  downloadBlob,
  explain,
  getReceipt,
  isUnknownActionOutcome,
  newKey,
} from "@/lib/v2/client";
import { Dialog } from "@/components/ui/Dialog";
import EvidenceNotice from "@/components/ui/EvidenceNotice";
import { useToast } from "@/components/ui/Toast";
import { calibrationText } from "@/lib/v2/status";
import { synthesis, exportSelection, type SynthesisRead } from "@/lib/v2/synthesis-api";

type CommonProps = {
  open: boolean;
  onClose: () => void;
  versionLabel: string;
  deliveryDecision: Record<string, unknown>;
  refresh?: () => Promise<unknown>;
};

type Props = CommonProps & { binding: VersionBinding };

type PendingExportAction = {
  key: string;
  action: "build" | "accept" | "decline" | "revoke";
};

type WaiverRequirement = {
  binding: VersionBinding;
  softItemIds: string[];
};

const ROLE = { tutorial: "教程", exercise: "练习", answer: "参考答案", paper: "试卷", cheatsheet: "速查", chapter: "章节", book_level: "全书层" } as Record<string, string>;
const SOFT_ITEM_LABEL: Record<string, string> = {
  "C3.correctness": "专业正确性：无法判定",
  "G2.knowledge_integration": "知识整合：仍需人工确认",
};
const STABLE_FIELDS = [
  "task_id",
  "artifact_id",
  "version_id",
  "run_id",
  "checkpoint_hash",
  "content_hash",
  "quality_hash",
  "current_version_id",
  "is_current",
] as const;
const fmtSize = (n: number) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`);
const shortHash = (value: string) => (value.length > 16 ? `${value.slice(0, 12)}…${value.slice(-4)}` : value);

function isUnknownExportOutcome(error: unknown): boolean {
  if (error instanceof UnknownOutcomeError) return true;
  return error instanceof ApiError && (error.status >= 500 || isUnknownActionOutcome(error));
}

function isDefinite4xx(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status >= 400 && error.status < 500 && !isUnknownActionOutcome(error);
}

function receiptError(receipt: Record<string, unknown>): string {
  if (receipt.error && typeof receipt.error === "object" && "message" in receipt.error) {
    const message = (receipt.error as { message?: unknown }).message;
    if (typeof message === "string" && message.trim()) return message;
  }
  return "导出操作已明确失败。";
}

function manifestFromReceipt(value: unknown): ExportManifest {
  if (!value || typeof value !== "object") throw new Error("回执缺少下载包结果。");
  const body = value as Record<string, unknown>;
  if (typeof body.bundle_id !== "string" || !Array.isArray(body.files)) {
    throw new Error("回执中的下载包结果不完整。");
  }
  return value as ExportManifest;
}

async function freshBinding(read: VersionRead, entry: VersionBinding): Promise<VersionBinding> {
  if (read.artifact_id !== entry.artifact_id || read.version_id !== entry.version_id) {
    throw new Error("固定版本的导出绑定无效：版本读取身份已变化。");
  }
  const fresh = read.export_binding;
  if (!fresh) throw new Error("固定版本的导出绑定无效：服务端未返回完整绑定。");
  for (const field of STABLE_FIELDS) {
    if (entry[field] !== fresh[field]) {
      throw new Error("固定版本的导出绑定无效：稳定绑定字段已变化。");
    }
  }
  if (read.content_hash !== fresh.content_hash || read.quality_hash !== fresh.quality_hash) {
    throw new Error("固定版本的导出绑定无效：正文或质量校验值不一致。");
  }
  if (!Number.isSafeInteger(fresh.state_revision) || fresh.state_revision < 0) {
    throw new Error("固定版本的导出绑定无效：状态修订号无效。");
  }
  return fresh;
}

export default function ExportDialog(props: Props) {
  return <FixedExportDialog key={`${props.binding.artifact_id}:${props.binding.version_id}`} {...props} />;
}

function FixedExportDialog({ open, onClose, binding, versionLabel, deliveryDecision, refresh }: CommonProps & { binding: VersionBinding }) {
  const toast = useToast();
  const [manifest, setManifest] = useState<ExportManifest | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [missing, setMissing] = useState<string[] | null>(null);
  const [finalRejected, setFinalRejected] = useState(false);
  const [key, setKey] = useState(() => newKey());
  const [integration, setIntegration] = useState<SynthesisRead | null>(null);
  const [includeIntegration, setIncludeIntegration] = useState(false);
  const [integrationError, setIntegrationError] = useState("");
  const [waiverRequired, setWaiverRequired] = useState<WaiverRequirement | null>(null);
  const [waiverAck, setWaiverAck] = useState(false);
  const [pendingReceipt, setPendingReceipt] = useState<PendingExportAction | null>(null);
  const [receiptBusy, setReceiptBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    synthesis.read(binding.task_id, binding.version_id, controller.signal).then((value) => {
      if (!controller.signal.aborted) { setIntegration(value); setIntegrationError(""); }
    }).catch((e) => { if (!controller.signal.aborted) setIntegrationError(explain(e)); });
    return () => controller.abort();
  }, [open, binding.task_id, binding.version_id]);

  async function loadFresh(entry: VersionBinding = binding): Promise<{ read: VersionRead; binding: VersionBinding }> {
    const read = await api.version(entry.artifact_id, entry.version_id);
    return { read, binding: await freshBinding(read, entry) };
  }

  function markUnknown(action: PendingExportAction["action"], actionKey: string, cause: unknown) {
    setPendingReceipt({ key: actionKey, action });
    setError(explain(cause));
  }

  async function build(kind: "complete" | "available_draft") {
    if (pendingReceipt) return;
    const actionKey = key;
    const requestedKind = binding.is_current ? kind : "available_draft";
    setBusy(true);
    setError("");
    if (requestedKind === "complete") setFinalRejected(false);
    let loaded: { read: VersionRead; binding: VersionBinding };
    try {
      loaded = await loadFresh();
    } catch (e) {
      setError(explain(e));
      setBusy(false);
      return;
    }
    try {
      const selected = exportSelection(integration, loaded.read);
      if (includeIntegration && !selected) throw new Error("整合与当前固定版本不匹配，请重新读取后选择。");
      const result = await api.createExport(loaded.binding.artifact_id, {
        expected_revision: loaded.binding.state_revision,
        version_id: loaded.binding.version_id,
        kind: requestedKind,
        ...(includeIntegration ? { options: { synthesis: selected } } : {}),
      }, actionKey, loaded.binding.task_id);
      setManifest(result);
      setMissing(null);
      setFinalRejected(false);
      setWaiverRequired(null);
      setKey(newKey());
      toast("下载包已生成");
    } catch (e) {
      if (isUnknownExportOutcome(e)) {
        markUnknown("build", actionKey, e);
      } else {
        if (e instanceof ApiError && e.code === "INCOMPLETE_REQUEST") {
          setMissing(((e.details.missing_required as string[]) ?? []).map((role) => ROLE[role] ?? role));
        } else if (e instanceof ApiError && e.code === "FINAL_EXPORT_NOT_PASSED") {
          setFinalRejected(true);
          const decision = e.details.delivery_decision as { hard_blockers?: unknown[] } | undefined;
          setError(decision?.hard_blockers?.length
            ? "仍有结构、覆盖、材料、绑定或校准证书问题，不能作为最终交付。可以先下载明确标注的草稿。"
            : "质量门未通过或尚未完成专业校准，不能作为最终交付。可以先下载明确标注的草稿。");
        } else if (e instanceof ApiError && e.code === "FINAL_WAIVER_CONFIRM_REQUIRED") {
          const decision = e.details.delivery_decision as { hard_blockers?: unknown[]; soft_item_ids?: string[] } | undefined;
          if (!loaded.binding.is_current || decision?.hard_blockers?.length || !decision?.soft_item_ids?.length) {
            setFinalRejected(true);
            setError(!loaded.binding.is_current
              ? "历史版本只能下载草稿，最终交付请切换到当前版本。"
              : "仍有不能放行的硬问题，只能下载草稿。");
          } else {
            setWaiverRequired({ binding: loaded.binding, softItemIds: decision.soft_item_ids });
            setWaiverAck(false);
            setError("");
          }
        } else if (e instanceof ApiError && e.code === "PROFILE_BINDING_STALE") {
          setFinalRejected(true);
          setError("导入理解 profile 已更新，不能继续作为最终交付。可以先下载明确标注的草稿。");
        } else if (e instanceof ApiError && e.code === "REVISION_STALE") {
          await refresh?.();
          setError(explain(e));
        } else {
          setError(explain(e));
        }
        if (isDefinite4xx(e)) setKey(newKey());
      }
    } finally {
      setBusy(false);
    }
  }

  async function acceptWaiver() {
    if (!waiverRequired || !waiverAck || pendingReceipt || !binding.is_current) return;
    const actionKey = key;
    setBusy(true);
    setError("");
    let loaded: { read: VersionRead; binding: VersionBinding };
    try {
      loaded = await loadFresh(waiverRequired.binding);
    } catch (e) {
      setError(explain(e));
      setBusy(false);
      return;
    }
    try {
      await api.deliveryWaiver(loaded.binding.task_id, loaded.binding.run_id, {
        expected_revision: loaded.binding.state_revision,
        checkpoint_hash: loaded.binding.checkpoint_hash,
        version_id: loaded.binding.version_id,
        artifact_id: loaded.binding.artifact_id,
        content_hash: loaded.binding.content_hash,
        quality_hash: loaded.binding.quality_hash,
        current_version_id: loaded.binding.current_version_id,
        is_current: loaded.binding.is_current,
        action: "accept",
        soft_item_ids: waiverRequired.softItemIds as ("C3.correctness" | "G2.knowledge_integration")[],
        acknowledge_professional_uncertainty: true,
      }, actionKey);
      setWaiverRequired(null);
      setWaiverAck(false);
      setKey(newKey());
      await refresh?.();
      toast("已记录你的交付确认");
    } catch (e) {
      if (isUnknownExportOutcome(e)) {
        markUnknown("accept", actionKey, e);
      } else {
        setError(explain(e));
        if (isDefinite4xx(e)) setKey(newKey());
      }
    } finally {
      setBusy(false);
    }
  }

  async function declineWaiver() {
    if (!waiverRequired || pendingReceipt) return;
    const actionKey = key;
    setBusy(true);
    setError("");
    let loaded: { read: VersionRead; binding: VersionBinding };
    try {
      loaded = await loadFresh(waiverRequired.binding);
    } catch (e) {
      setError(explain(e));
      setBusy(false);
      return;
    }
    try {
      await api.deliveryWaiver(loaded.binding.task_id, loaded.binding.run_id, {
        expected_revision: loaded.binding.state_revision,
        checkpoint_hash: loaded.binding.checkpoint_hash,
        version_id: loaded.binding.version_id,
        artifact_id: loaded.binding.artifact_id,
        content_hash: loaded.binding.content_hash,
        quality_hash: loaded.binding.quality_hash,
        current_version_id: loaded.binding.current_version_id,
        is_current: loaded.binding.is_current,
        action: "decline",
      }, actionKey);
      setWaiverRequired(null);
      setWaiverAck(false);
      setKey(newKey());
      await refresh?.();
      toast("已选择仅下载草稿");
    } catch (e) {
      if (isUnknownExportOutcome(e)) {
        markUnknown("decline", actionKey, e);
      } else {
        setError(explain(e));
        if (isDefinite4xx(e)) setKey(newKey());
      }
    } finally {
      setBusy(false);
    }
  }

  async function revokeWaiver() {
    if (pendingReceipt || !binding.is_current) return;
    const actionKey = key;
    setBusy(true);
    setError("");
    let loaded: { read: VersionRead; binding: VersionBinding };
    try {
      loaded = await loadFresh();
    } catch (e) {
      setError(explain(e));
      setBusy(false);
      return;
    }
    try {
      await api.deliveryWaiver(loaded.binding.task_id, loaded.binding.run_id, {
        expected_revision: loaded.binding.state_revision,
        checkpoint_hash: loaded.binding.checkpoint_hash,
        version_id: loaded.binding.version_id,
        artifact_id: loaded.binding.artifact_id,
        content_hash: loaded.binding.content_hash,
        quality_hash: loaded.binding.quality_hash,
        current_version_id: loaded.binding.current_version_id,
        is_current: loaded.binding.is_current,
        action: "revoke",
      }, actionKey);
      setKey(newKey());
      await refresh?.();
      toast("已撤销交付放行；后续不会自动重建");
    } catch (e) {
      if (isUnknownExportOutcome(e)) {
        markUnknown("revoke", actionKey, e);
      } else {
        setError(explain(e));
        if (isDefinite4xx(e)) setKey(newKey());
      }
    } finally {
      setBusy(false);
    }
  }

  async function queryReceipt() {
    if (!pendingReceipt || receiptBusy) return;
    setReceiptBusy(true);
    setError("");
    try {
      const receipt = await getReceipt(pendingReceipt.key);
      if (receipt.status === "completed") {
        if (pendingReceipt.action === "build") {
          const result = manifestFromReceipt(receipt.response);
          setManifest(result);
          setMissing(null);
          setFinalRejected(false);
          setWaiverRequired(null);
          toast("下载包已生成");
        } else if (pendingReceipt.action === "accept") {
          setWaiverRequired(null);
          setWaiverAck(false);
          await refresh?.();
          toast("已记录你的交付确认");
        } else {
          if (pendingReceipt.action === "decline") {
            setWaiverRequired(null);
            setWaiverAck(false);
          }
          await refresh?.();
          toast(pendingReceipt.action === "decline" ? "已选择仅下载草稿" : "已撤销交付放行；后续不会自动重建");
        }
        clearPending(pendingReceipt.key);
        setPendingReceipt(null);
        setKey(newKey());
      } else if (receipt.status === "failed") {
        clearPending(pendingReceipt.key);
        setPendingReceipt(null);
        setKey(newKey());
        setError(receiptError(receipt));
      } else if (receipt.status === "running") {
        setError("导出操作仍在处理中，请稍后再次查询。");
      } else {
        setError("尚未查到已完成回执，仍不能断定操作未执行。");
      }
    } catch (e) {
      setError(`回执查询失败：${explain(e)}`);
    } finally {
      setReceiptBusy(false);
    }
  }

  async function download(fileId: string) {
    if (!manifest) return;
    try {
      const { blob, name } = await downloadBlob(`/export-sets/${manifest.bundle_id}/files/${fileId}`);
      const file = manifest.files.find((item) => item.file_id === fileId);
      const downloadName = (file as { download_name?: string } | undefined)?.download_name ?? name;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = downloadName;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (e) {
      setError(explain(e));
    }
  }

  const locked = busy || Boolean(pendingReceipt);
  const professionalCertified = Boolean(manifest && (manifest.quality as unknown as Record<string, unknown>).professional_certification);

  return (
    <Dialog open={open} onClose={onClose} title={`下载 ${versionLabel}`}>
      <p className="muted">下载的是固定版本，字节和校验值不会变化，也不会调用模型。</p>
      <details className="panel panel-pad" style={{ marginBottom: 10, fontSize: 12 }}>
        <summary style={{ cursor: "pointer" }}>固定版本绑定</summary>
        <dl className="kv" style={{ gridTemplateColumns: "max-content minmax(0, 1fr)", marginTop: 8 }}>
          <dt>任务</dt><dd className="mono" style={{ textAlign: "left" }}>{binding.task_id}</dd>
          <dt>产物</dt><dd className="mono" style={{ textAlign: "left" }}>{binding.artifact_id}</dd>
          <dt>版本</dt><dd className="mono" style={{ textAlign: "left" }}>{binding.version_id}</dd>
          <dt>来源运行</dt><dd className="mono" style={{ textAlign: "left" }}>{binding.run_id}</dd>
          <dt>状态修订</dt><dd className="num" style={{ textAlign: "left" }}>{binding.state_revision}</dd>
          <dt>检查点</dt><dd className="mono" style={{ textAlign: "left" }} title={binding.checkpoint_hash}>{shortHash(binding.checkpoint_hash)}</dd>
          <dt>正文校验值</dt><dd className="mono" style={{ textAlign: "left" }} title={binding.content_hash}>{shortHash(binding.content_hash)}</dd>
          <dt>质量校验值</dt><dd className="mono" style={{ textAlign: "left" }} title={binding.quality_hash}>{shortHash(binding.quality_hash)}</dd>
          <dt>当前版本</dt><dd className="mono" style={{ textAlign: "left" }}>{binding.current_version_id}</dd>
        </dl>
      </details>
      {!binding.is_current && (
        <EvidenceNotice kind="draft" detail="历史版本只能下载草稿，最终交付请切换到当前版本。" />
      )}
      {!manifest && (
        <>
          {missing && (
            <div className="banner banner-warn" role="alert">
              <div><b>原请求尚未完整。</b> 还缺：{missing.join("、") || "部分产物"}。可以先下载已有草稿。</div>
            </div>
          )}
          {finalRejected && (
            <div className="banner banner-warn" role="alert">
              <div><b>不能作为最终交付。</b> 质量门未通过或绑定已过期。可以先下载明确标注的草稿。</div>
            </div>
          )}
          {waiverRequired && binding.is_current && (
            <EvidenceNotice
              kind="uncalibrated"
              role="alert"
              detail={<>
                <b>以下专业项尚未完成独立校准：</b>
                <ul>{waiverRequired.softItemIds.map((item) => <li key={item}>{SOFT_ITEM_LABEL[item] ?? "专业项仍需确认"}</li>)}</ul>
                放行只记录你的确认，不改变质检结果、校准状态或导出正文。
              </>}
            >
              <label style={{ display: "flex", gap: 8, marginTop: 10, alignItems: "center" }}>
                <input type="checkbox" checked={waiverAck} onChange={(e) => setWaiverAck(e.target.checked)} />
                我理解上述专业限制，并要求按当前固定版本生成最终交付
              </label>
            </EvidenceNotice>
          )}
          {pendingReceipt && (
            <div className="banner banner-warn" role="alert">
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <span>导出操作结果未知，可能已经生效。原幂等键已保留。</span>
                <button className="btn btn-sm" type="button" aria-busy={receiptBusy} disabled={receiptBusy} onClick={() => void queryReceipt()}>查询回执</button>
              </div>
            </div>
          )}
          {error && <div className="banner banner-danger" role="alert"><div>{error}</div></div>}
          {binding.is_current && deliveryDecision.waiver_status === "active" && (
            <EvidenceNotice kind="user_confirmed" detail="当前版本存在你的交付放行记录，只记录你的确认，不等于专业认证。撤销后会再次要求确认。">
              <div style={{ marginTop: 8 }}><button className="btn btn-sm" disabled={locked} onClick={() => void revokeWaiver()}>撤销交付放行</button></div>
            </EvidenceNotice>
          )}
          {binding.is_current && integration?.status === "candidate" && integration.source_is_current && (
            <>
              <EvidenceNotice kind="candidate" compact detail="跨章整合仍是候选；并入后只生成草稿，不代表教程质量提升。" />
              <label>
                <input type="checkbox" checked={includeIntegration} disabled={locked} onChange={(e) => setIncludeIntegration(e.target.checked)} />
                将此版本的知识与方法整合并入同一文件（未校准，仅草稿）
              </label>
            </>
          )}
          {integrationError && <p className="hint">未能读取整合：{integrationError}。仍可仅导出已保存章节。</p>}
          {!binding.is_current ? (
            <div className="dlg-actions">
              <button className="btn" onClick={onClose}>取消</button>
              <button className="btn btn-primary" aria-busy={busy} disabled={locked} onClick={() => void build("available_draft")}>下载草稿</button>
            </div>
          ) : waiverRequired ? (
            <div className="dlg-actions">
              <button className="btn" onClick={onClose}>取消</button>
              <button className="btn" aria-busy={busy} disabled={locked} onClick={() => void declineWaiver()}>只下载草稿</button>
              <button className="btn btn-primary" aria-busy={busy} disabled={locked || !waiverAck} onClick={() => void acceptWaiver()}>放行并生成最终交付</button>
            </div>
          ) : (
            <div className="dlg-actions">
              <button className="btn" onClick={onClose}>取消</button>
              {missing || finalRejected || includeIntegration ? (
                <button className="btn btn-primary" aria-busy={busy} disabled={locked} onClick={() => void build("available_draft")}>下载已有草稿</button>
              ) : (
                <button className="btn btn-primary" aria-busy={busy} disabled={locked} onClick={() => void build("complete")}>生成下载包</button>
              )}
            </div>
          )}
        </>
      )}
      {manifest && (
        <>
          {manifest.demo && <p><span className="demo-tag">演示</span> 文件由演示模式生成，不是真实模型输出。</p>}
          {manifest.delivery_status === "draft" && (
            <EvidenceNotice kind="draft" detail="这不是质量通过的最终版本，请勿当作已完成教程使用。" />
          )}
          {manifest.delivery_status === "final" && (
            <EvidenceNotice kind="final_delivery" />
          )}
          {professionalCertified && <EvidenceNotice kind="professional_certified" />}
          {manifest.profile_binding?.status === "stale" && (
            <EvidenceNotice kind="draft" detail="Profile 绑定已过期，只能作为历史草稿查看，不能当作最终交付。" />
          )}
          {manifest.missing_required.length > 0 && (
            <div className="banner banner-warn"><div><b>缺项：</b>{manifest.missing_required.map((role) => ROLE[role] ?? role).join("、")}。原请求尚未完整。</div></div>
          )}
          <p className="hint">质量：{manifest.quality.tqi_verdict} · {calibrationText(manifest.quality.calibration_status)}。下载包可用不等于质量通过。</p>
          <ul>
            {manifest.files.map((file) => (
              <li key={file.file_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, padding: "6px 0", borderBottom: "1px solid var(--line)" }}>
                <span>
                  {file.file_id === "bundle" ? "全部文件（zip）" : file.file_id === "main" ? "全部章节（一份 Markdown）" : file.file_id === "answers" ? "参考答案（一份 Markdown）" : ROLE[file.artifact_role ?? ""] ?? file.name}
                  <span className="hint num"> {fmtSize(file.size)}</span>
                </span>
                <button className="btn btn-sm" onClick={() => void download(file.file_id)}>下载</button>
              </li>
            ))}
          </ul>
          {error && <div className="banner banner-danger" role="alert"><div>{error}</div></div>}
          <div className="dlg-actions"><button className="btn" onClick={onClose}>完成</button></div>
        </>
      )}
    </Dialog>
  );
}
