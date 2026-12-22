"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { act, explain, isUnknownActionOutcome, sha256Hex } from "@/lib/v2/client";
import { useActionReceipts } from "@/lib/v2/use-action-receipt";
import ActionReceiptNotice from "@/components/ui/ActionReceiptNotice";

type ImportAsset = { original_ref: string; resolved_path?: string; blob_hash: string | null; media_type?: string; status: string };
type ImportResult = {
  task_id: string;
  run_id: string | null;
  artifact_id: string | null;
  version_id: string | null;
  title: string;
  source_hash: string;
  raw_hash?: string;
  converted_markdown_hash?: string;
  source_format?: string;
  converter_version?: string;
  extractor_version?: string;
  conversion_policy?: Record<string, string | number>;
  parser: { parser_mode: string; split_level: number; confidence: number; ai_assist_candidate: boolean; ai_used?: boolean; ai_outcome?: string; ai_assumptions?: string[]; warnings?: string[] };
  warnings?: string[];
  assets?: ImportAsset[];
  unit_count: number;
};
type TrainingImport = {
  source_format: "aiedu-training.v1"; task_id: string; title: string; run_id: string|null;
  unit_count: number; language: string|null; trainable: boolean;
};
const MAIN_FILE = /\.(md|markdown|docx|pptx|pdf|aiedu-training)$/i;
const isTraining = (value: ImportResult|TrainingImport): value is TrainingImport =>
  value.source_format === "aiedu-training.v1";

const MODE_LABEL: Record<string, string> = {
  atx_headings: "Markdown 标题层级",
  setext_headings: "Setext 标题层级",
  pseudo_headings: "编号 / 加粗标题",
  plain_document: "普通长文",
  ai_assisted_headings: "答疑AI确认标题",
};

const SOURCE_LABEL: Record<string, string> = {
  md: "Markdown",
  markdown: "Markdown",
  docx: "Word DOCX",
  pptx: "PowerPoint PPTX",
  pdf: "文字型 PDF",
  "aiedu-training": "编程仿真训练包",
};

function sourceFormat(file: File | null): string {
  if (!file) return "";
  const match = file.name.match(/\.([^.]+)$/);
  return (match?.[1] ?? "").toLowerCase();
}

function taskNameFromFile(file: File): string {
  return file.name.replace(/\.[^.]+$/, "").trim() || "外部任务";
}

export default function ImportExternal() {
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<ImportResult | TrainingImport | null>(null);
  const [aiAssist, setAiAssist] = useState(true);
  const receipts = useActionReceipts({
    kinds: ["external_import"],
    taskId: null,
    receiptKeyCandidates: (key) => [key, `${key}:import_request`],
    onCompleted: ({ response }) => setResult(response as ImportResult|TrainingImport),
  });

  const mainFiles = useMemo(() => files.filter((f) => MAIN_FILE.test(f.name)), [files]);
  const mainFile = mainFiles[0] ?? null;
  const legacyFile = useMemo(() => files.find((f) => /\.(doc|ppt)$/i.test(f.name)) ?? null, [files]);
  const attachments = useMemo(() => files.filter((f) => /\.(png|jpe?g|webp|gif|svg)$/i.test(f.name)), [files]);
  const format = sourceFormat(mainFile);
  const isConverted = /^(docx|pptx|pdf)$/.test(format);
  const isPack = format === "aiedu-training";
  const canImport = Boolean(mainFile) && mainFiles.length === 1 && !legacyFile
    && (!isPack || files.length === 1) && !busy && !receipts.isBlocked("external_import");

  function pick(next: FileList | null) {
    const selected = Array.from(next ?? []);
    setFiles(selected);
    setResult(null);
    const legacy = selected.find((f) => /\.(doc|ppt)$/i.test(f.name));
    const mains = selected.filter((f) => MAIN_FILE.test(f.name));
    if (legacy) setError(`暂不支持旧版 ${legacy.name}。请先在 Office 中另存为 .docx 或 .pptx。`);
    else if (mains.length > 1) setError("一次只能选择一个主文档；可附带图片附件。");
    else if (mains[0] && sourceFormat(mains[0]) === "aiedu-training" && selected.length > 1) setError("请单独选择训练包。");
    else setError("");
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!mainFile || !canImport) return;
    setBusy(true); setError(""); setResult(null);
    let key = "";
    try {
      const selected = [mainFile, ...attachments];
      const fingerprints = await Promise.all(selected.map(async (file) => ({
        name: file.name,
        sha256: await sha256Hex(new Uint8Array(await file.arrayBuffer())),
      })));
      const assist = !isPack && !isConverted && aiAssist;
      key = `external-import:${(await sha256Hex(JSON.stringify({ assist, files: fingerprints }))).slice(0, 32)}`;
      const form = new FormData();
      form.append("ai_assist", assist ? "true" : "false");
      for (const file of selected) form.append("files", file, file.name);
      receipts.begin("external_import", key, null);
      const body = await act<ImportResult|TrainingImport>("POST", "/external-imports", null,
        { kind: "external_import", key }, { rawBody: form, bodyForHash: { assist, files: fingerprints } });
      receipts.markCompleted("external_import", key, body, null);
      setResult(body);
    } catch (err) {
      if (!key) setError(explain(err));
      else if (isUnknownActionOutcome(err)) receipts.markUnknown("external_import", key, "导入结果未知，可能已经完成。", null);
      else receipts.markFailed("external_import", key, explain(err), null);
    } finally { setBusy(false); }
  }

  const assets = result && !isTraining(result) ? result.assets ?? [] : [];
  const unresolved = assets.filter(a => a.status !== "stored" && a.status !== "stored_unreferenced");
  const unreferenced = assets.filter(a => a.status === "stored_unreferenced");
  const resultFormat = result?.source_format ?? "";
  return (
    <>
      <div className="crumbs"><Link href="/">任务</Link><span aria-hidden="true">/</span><span aria-current="page">导入外部任务</span></div>
      <h1 className="title">导入外部任务</h1>
      <p className="muted">把 Markdown、DOCX、PPTX 或文字型 PDF 保存为只读学习任务。文档先在隔离子进程转换为 Markdown 和本地资源；扫描 PDF 没有文字层时不会冒充成功，需要先 OCR。</p>

      <form className="panel panel-pad" style={{ marginTop: 16, display: "grid", gap: 16 }} onSubmit={submit}>
        <div className="field">
          <label htmlFor="external-document">主文档</label>
          <input id="external-document" type="file" multiple disabled={busy}
            accept=".md,.markdown,.docx,.pptx,.pdf,.aiedu-training,.doc,.ppt,.png,.jpg,.jpeg,.webp,.gif,.svg"
            onChange={(e) => pick(e.target.files)} />
          <p className="hint">选择 1 个主文档或 .aiedu-training 训练包。主文档可附同目录图片。</p>
          {mainFile && <p className="hint">主文件：{mainFile.name}（{SOURCE_LABEL[format] ?? format}）· {attachments.length} 个图片附件</p>}
          {mainFile && <p className="hint" role="note">任务名：{taskNameFromFile(mainFile)}（取自主文件名，不含扩展名）</p>}
        </div>

        {!isPack && <div className="field">
          <label>识别与降级</label>
          <ul className="muted" style={{ margin: 0, paddingLeft: 20 }}>
            <li>Markdown 优先按标题 AST 识别；DOCX/PPTX/PDF 由确定性转换器生成 Markdown。</li>
            <li>PPTX 默认按演示文稿“节”分组；没有节时保留整份内容并显式告警，不会把每一页自动变成独立单元。</li>
            <li>原文和转换结果均保存校验值；未识别标题、无文字层的扫描 PDF、图表语义损失会进入告警。</li>
          </ul>
          {isConverted ? (
            <p className="hint" role="note">转换文档的结构由确定性规则生成，不调用答疑模型复核标题。</p>
          ) : (
            <>
              <label><input type="checkbox" checked={aiAssist} onChange={(e) => setAiAssist(e.target.checked)} /> 低置信度时让当前答疑模型复核标题行（仅 Markdown）</label>
              <p className="hint">模型只确认原文中已存在的标题行号；标题文本仍取自原文，不会新增或改写内容。</p>
            </>
          )}
        </div>}

        {error && (
          <div className="banner banner-danger" role="alert">
            <div>{error}</div>
          </div>
        )}
        <div style={{ display: "grid", gap: 8 }}>
          {receipts.entries.map((entry) => <ActionReceiptNotice key={`${entry.kind}:${entry.key}`} kind={entry.kind} state={entry.state} onCheck={() => void receipts.check(entry.kind, entry.key)} onDismiss={() => receipts.dismiss(entry.kind, entry.key)} />)}
        </div>

        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
          <button className="btn btn-primary" type="submit" disabled={!canImport} aria-busy={busy}>{isPack?"导入训练包":"导入并阅读"}</button>
          <Link className="btn" href="/new">去新建生成任务</Link>
        </div>
      </form>

      {result && isTraining(result) && (
        <section className="panel panel-pad" style={{ marginTop: 16 }}>
          <h2 className="sub">{result.title}</h2>
          <p>编程仿真训练 · {result.unit_count} 题 · {result.language ?? "Python 整数子集"}</p>
          <Link className="btn btn-primary" href={result.trainable
            ? `/tasks/${result.task_id}/train?run=${result.run_id}` : `/tasks/${result.task_id}`}>
            {result.trainable?"进入训练":"打开任务并复核"}
          </Link>
        </section>
      )}
      {result && !isTraining(result) && (
        <section className="panel panel-pad" style={{ marginTop: 16 }} aria-labelledby="import-result">
          <h2 className="sub" id="import-result">导入结果</h2>
          <dl className="kv" style={{ gridTemplateColumns: "auto 1fr" }}>
            <dt>任务名</dt><dd>{result.title}</dd>
            <dt>来源格式</dt><dd>{SOURCE_LABEL[resultFormat] ?? resultFormat ?? "Markdown"}</dd>
            <dt>结构</dt><dd>{MODE_LABEL[result.parser.parser_mode] ?? result.parser.parser_mode}</dd>
            <dt>章节数</dt><dd>{result.unit_count}</dd>
            <dt>规则置信度</dt><dd>{Math.round(result.parser.confidence * 100)}%</dd>
            <dt>原始文件校验值</dt><dd className="mono">{result.raw_hash ?? result.source_hash}</dd>
            <dt>转换 Markdown 校验值</dt><dd className="mono">{result.converted_markdown_hash ?? result.source_hash}</dd>
            {result.converter_version && <><dt>转换器版本</dt><dd className="mono">{result.converter_version}</dd></>}
            {result.conversion_policy?.policy_version && <><dt>资源策略</dt><dd className="mono">{String(result.conversion_policy.policy_version)}</dd></>}
          </dl>
          {result.parser.ai_assist_candidate && !result.parser.ai_used && !isConverted && (
            <p className="hint" role="note">规则识别置信度较低；{result.parser.ai_outcome ? `答疑模型状态：${result.parser.ai_outcome}。` : ""}本次已按保守结构保存，可先阅读，若结构不合预期再人工拆分或补充标准标题。</p>
          )}
          {resultFormat && /^(docx|pptx|pdf)$/.test(resultFormat) && (
            <p className="hint" role="note">转换审计：{result.parser.ai_outcome === "not_applicable_converted_document" ? "未调用答疑模型。" : "转换记录见下方。"} 原文件与转换后的 Markdown 均按校验值保留。</p>
          )}
          {(result.warnings ?? []).length > 0 && (
            <ul className="hint"><li>转换 / 识别警告：{(result.warnings ?? []).join("；")}</li></ul>
          )}
          {unreferenced.length > 0 && (
            <p className="hint">已保存 {unreferenced.length} 个转换器提取但正文未引用的资源，保留在审计清单中。</p>
          )}
          {unresolved.length > 0 && (
            <div className="banner banner-warn" style={{ marginTop: 12 }}>
              <div><b>有 {unresolved.length} 个本地资源未随文件上传。</b> 原文引用保留，不会静默丢失；补充选择附件后重新导入。</div>
            </div>
          )}
          <div style={{ marginTop: 16, display: "flex", gap: 10, flexWrap: "wrap" }}>
            <Link className="btn btn-primary" href={`/tasks/${result.task_id}/read`}>打开阅读页</Link>
            <Link className="btn" href="/">回到任务列表</Link>
          </div>
        </section>
      )}
    </>
  );
}
