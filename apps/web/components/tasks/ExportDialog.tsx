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
import { useToast } from "@/components/ui/Toast";
import { synthesis, exportSelection, type SynthesisRead } from "@/lib/v2/synthesis-api";

type CommonProps = {
  open: boolean;
  onClose: () => void;
  versionLabel: string;
  title: string;
  deliveryDecision: Record<string, unknown>;
  refresh?: () => Promise<unknown>;
};

type Props = CommonProps & { binding: VersionBinding };
type ExportFormat = "markdown" | "pdf";
type Step = "format" | "confirm";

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
  if (!value || typeof value !== "object") throw new Error("回执缺少导出包结果。");
  const body = value as Record<string, unknown>;
  if (typeof body.bundle_id !== "string" || !Array.isArray(body.files)) {
    throw new Error("回执中的导出包结果不完整。");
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

function exportFile(manifest: ExportManifest) {
  return manifest.files.find((file) => file.file_id === "main")
    ?? manifest.files.find((file) => file.file_id === "answers")
    ?? null;
}

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function markdownName(manifest: ExportManifest, fileId: string, fallbackName: string): string {
  const file = manifest.files.find((item) => item.file_id === fileId) as (ExportManifest["files"][number] & { download_name?: string }) | undefined;
  return file?.download_name ?? file?.name ?? fallbackName;
}

function pdfName(name: string): string {
  return /\.md$/i.test(name) ? name.replace(/\.md$/i, ".pdf") : `${name}.pdf`;
}

async function responseMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { message?: unknown; code?: unknown };
    if (typeof body.message === "string" && body.message.trim()) return body.message;
    if (typeof body.code === "string") return body.code;
  } catch {
    /* 非 JSON 错误体 */
  }
  return `HTTP ${response.status}`;
}

export default function ExportDialog(props: Props) {
  return <FixedExportDialog key={`${props.binding.artifact_id}:${props.binding.version_id}`} {...props} />;
}
function FixedExportDialog({ open, onClose, binding, versionLabel, title, deliveryDecision }: CommonProps & { binding: VersionBinding }) {
  const toast = useToast();
  const [step, setStep] = useState<Step>("format");
  const [format, setFormat] = useState<ExportFormat | null>(null);
  const [wikilinks, setWikilinks] = useState<"relative" | "text">("relative");
  const [manifest, setManifest] = useState<ExportManifest | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [key, setKey] = useState(() => newKey());
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const [receiptBusy, setReceiptBusy] = useState(false);
  const [integration, setIntegration] = useState<SynthesisRead | null>(null);
  const [includeIntegration, setIncludeIntegration] = useState(false);

  useEffect(() => {
    if (!open) return;
    setStep("format");
    setFormat(null);
    setManifest(null);
    setError("");
    setPendingKey(null);
    setIncludeIntegration(false);
    setKey(newKey());
  }, [open, binding.version_id]);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    synthesis.read(binding.task_id, binding.version_id, controller.signal).then((value) => {
      if (!controller.signal.aborted) setIntegration(value);
    }).catch(() => {
      if (!controller.signal.aborted) setIntegration(null);
    });
    return () => controller.abort();
  }, [open, binding.task_id, binding.version_id]);

  const draftOnly = !binding.is_current || deliveryDecision.final_allowed !== true;
  const integrationCandidate = Boolean(integration?.status === "candidate" && integration.source_is_current);
  const locked = busy || Boolean(pendingKey);

  function choose(next: ExportFormat) {
    if (locked) return;
    setFormat(next);
    setStep("confirm");
    setManifest(null);
    setError("");
  }

  async function createExportSet(read: VersionRead): Promise<ExportManifest> {
    const selected = exportSelection(integration, read);
    if (includeIntegration && !selected) throw new Error("整合与当前固定版本不匹配，请重新读取后选择。");
    const requestedKind = draftOnly || includeIntegration ? "available_draft" : "complete";
    return api.createExport(read.artifact_id, {
      expected_revision: read.export_binding.state_revision,
      version_id: read.export_binding.version_id,
      kind: requestedKind,
      options: {
        wikilinks,
        ...(includeIntegration && selected ? { synthesis: selected } : {}),
      },
    }, key, read.export_binding.task_id);
  }

  async function downloadPdf(current: ExportManifest, fileId: string): Promise<Blob> {
    const response = await fetch("/api/export/pdf", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        bundle_id: current.bundle_id,
        file_id: fileId,
        artifact_id: binding.artifact_id,
        version_id: current.version_id,
        title,
      }),
    });
    if (!response.ok) throw new Error(`PDF 导出失败：${await responseMessage(response)}`);
    return response.blob();
  }

  async function finishDownload(current: ExportManifest, nextFormat: ExportFormat) {
    const file = exportFile(current);
    if (!file) throw new Error("导出包中没有可下载的 Markdown 正文。");
    const result = await downloadBlob(`/export-sets/${current.bundle_id}/files/${file.file_id}`);
    const downloadedName = markdownName(current, file.file_id, result.name);
    if (nextFormat === "pdf") {
      const blob = await downloadPdf(current, file.file_id);
      saveBlob(blob, pdfName(downloadedName));
    } else {
      saveBlob(result.blob, downloadedName);
    }
    toast(nextFormat === "pdf" ? "PDF 已下载" : "Markdown 已下载");
    setPendingKey(null);
    clearPending(key);
    setKey(newKey());
    onClose();
  }

  async function confirmDownload() {
    if (!format || locked) return;
    setBusy(true);
    setError("");
    try {
      let current = manifest;
      if (!current) {
        const read = await api.version(binding.artifact_id, binding.version_id);
        const fresh = await freshBinding(read, binding);
        current = await createExportSet({ ...read, export_binding: fresh });
        setManifest(current);
      }
      await finishDownload(current, format);
    } catch (e) {
      if (isUnknownExportOutcome(e) && !manifest) {
        setPendingKey(key);
      } else if (isDefinite4xx(e)) {
        setKey(newKey());
      }
      setError(explain(e));
    } finally {
      setBusy(false);
    }
  }

  async function queryReceipt() {
    if (!pendingKey || receiptBusy || !format) return;
    setReceiptBusy(true);
    setError("");
    try {
      const receipt = await getReceipt(pendingKey);
      if (receipt.status === "completed") {
        const result = manifestFromReceipt(receipt.response);
        clearPending(pendingKey);
        setPendingKey(null);
        setManifest(result);
        setKey(newKey());
        setBusy(true);
        await finishDownload(result, format);
      } else if (receipt.status === "failed") {
        clearPending(pendingKey);
        setPendingKey(null);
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
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onClose={() => { if (!locked) onClose(); }} title={`下载 ${versionLabel}`}>
      {step === "format" ? (
        <>
          <p className="muted">选择导出格式；文件只包含当前固定版本的原文。</p>
          <div className="export-format-grid">
            <button type="button" className="export-format-card" onClick={() => choose("markdown")} disabled={locked}>
              <span className="export-format-kicker">MARKDOWN</span>
              <span className="export-format-title">导出为 Markdown</span>
              <span className="export-format-note">保留标题、表格、公式和链接，适合 Obsidian 或其他 Markdown 编辑器。</span>
            </button>
            <button type="button" className="export-format-card" onClick={() => choose("pdf")} disabled={locked}>
              <span className="export-format-kicker">PDF</span>
              <span className="export-format-title">导出为 PDF</span>
              <span className="export-format-note">按 Reader 阅读版式排版，A4 文字型 PDF，可搜索和复制。</span>
            </button>
          </div>
          {error && <div className="banner banner-danger" role="alert"><div>{error}</div></div>}
          <div className="dlg-actions"><button className="btn" onClick={onClose} disabled={locked}>取消</button></div>
        </>
      ) : (
        <>
          <div className="export-confirm-box">
            <div className="export-confirm-title">{format === "pdf" ? "确认 PDF 导出" : "确认 Markdown 导出"}</div>
            {format === "pdf" ? (
              <>
                <p>使用 Reader 的正文排版生成 PDF；文件只包含原文，不附加状态说明。</p>
                <div className="export-pdf-spec" aria-label="PDF 导出规格">
                  <span>A4</span><span>文字型 PDF</span><span>可搜索</span><span>Reader 版式</span>
                </div>
              </>
            ) : (
              <div className="export-choice-row" role="radiogroup" aria-label="Markdown 链接方式">
                <label><input type="radio" name="wiki-links" checked={wikilinks === "relative"} onChange={() => setWikilinks("relative")} />保留相对链接</label>
                <label><input type="radio" name="wiki-links" checked={wikilinks === "text"} onChange={() => setWikilinks("text")} />仅保留文字</label>
              </div>
            )}
            {integrationCandidate && (
              <label className="export-choice-row">
                <input type="checkbox" checked={includeIntegration} onChange={(event) => setIncludeIntegration(event.target.checked)} />
                并入跨章整合（按草稿导出）
              </label>
            )}
            <p className="hint">{draftOnly || includeIntegration ? "当前按草稿导出；文件本身不附加质量或状态说明。" : "当前版本可作最终交付；文件本身只包含原文。"}</p>
          </div>
          {pendingKey && (
            <div className="banner banner-warn" role="alert">
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <span>导出结果未知，可能已经生效；请先查询回执。</span>
                <button className="btn btn-sm" type="button" aria-busy={receiptBusy} disabled={receiptBusy} onClick={() => void queryReceipt()}>查询回执</button>
              </div>
            </div>
          )}
          {error && <div className="banner banner-danger" role="alert"><div>{error}</div></div>}
          <div className="dlg-actions">
            <button className="btn" onClick={() => { setStep("format"); setError(""); }} disabled={locked}>返回</button>
            <button className="btn btn-primary" aria-busy={busy} disabled={locked} onClick={() => void confirmDownload()}>{busy ? "正在导出…" : manifest ? "重试下载" : "确认并下载"}</button>
          </div>
        </>
      )}
    </Dialog>
  );
}
