"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Drawer } from "@/components/ui/Drawer";
import { explain } from "@/lib/v2/client";
import {
  knowledgeApi,
  type KnowledgeAsset,
  type KnowledgeAssetPage,
  type KnowledgeFilters,
  type KnowledgeReport,
  type KnowledgeReportRef,
  type KnowledgeSummary,
} from "@/lib/v2/knowledge-api";

type JsonRecord = Record<string, unknown>;
type ReportRefView = { id: string; title: string; status: string };

const EMPTY_FILTERS: KnowledgeFilters = { domain: "", scene: "", assetType: "", status: "" };
const LIMIT = 20;
const ASSET_TYPES = [
  ["concept", "概念"],
  ["fact_standard", "事实与标准"],
  ["theorem_rule", "定理与规则"],
  ["method", "方法"],
  ["example", "示例"],
  ["counterexample", "反例"],
  ["misconception", "误解"],
  ["relation", "关系"],
  ["pedagogical_asset", "教学资产"],
  ["assessment_asset", "命题资产"],
] as const;
const STATUS_OPTIONS = [
  ["candidate", "候选"],
  ["active", "已登记"],
  ["contested", "存在冲突"],
  ["superseded", "已被替代"],
  ["legacy_unverified", "旧数据投影（未核验）"],
] as const;

function asRecord(value: unknown): JsonRecord {
  return value && typeof value === "object" && !Array.isArray(value) ? value as JsonRecord : {};
}

function asText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function asTextList(value: unknown): string[] {
  if (typeof value === "string") return value.trim() ? [value] : [];
  if (!Array.isArray(value)) return [];
  return value.map(asText).filter((item): item is string => Boolean(item));
}

function firstText(...values: unknown[]): string | null {
  for (const value of values) {
    const text = asText(value);
    if (text) return text;
  }
  return null;
}

function firstNumber(...values: unknown[]): number | null {
  for (const value of values) {
    const number = asNumber(value);
    if (number !== null) return number;
  }
  return null;
}

function compactText(value: string, maxLength = 420): string {
  const normalized = value.replace(/\s+/g, " ").trim();
  return normalized.length > maxLength ? `${normalized.slice(0, maxLength).trimEnd()}…` : normalized;
}
function summaryCount(summary: KnowledgeSummary | null, keys: string[], nestedKey: string): number | null {
  if (!summary) return null;
  const row = summary as JsonRecord;
  for (const key of keys) {
    const value = asNumber(row[key]);
    if (value !== null) return value;
  }
  const nestedNumber = asNumber(row[nestedKey]);
  if (nestedNumber !== null) return nestedNumber;
  const nested = asRecord(row[nestedKey]);
  return firstNumber(nested.total, nested.count);
}

function summaryStatusCounts(summary: KnowledgeSummary | null): Record<string, number> {
  if (!summary) return {};
  const row = summary as JsonRecord;
  const direct = asRecord(row.by_version_status ?? row.status_counts ?? row.status_distribution);
  if (Object.keys(direct).length) {
    return Object.fromEntries(Object.entries(direct).filter((entry): entry is [string, number] => typeof entry[1] === "number"));
  }
  const assets = asRecord(row.assets);
  const nested = asRecord(assets.status_counts ?? assets.status_distribution);
  return Object.fromEntries(Object.entries(nested).filter((entry): entry is [string, number] => typeof entry[1] === "number"));
}

function statusCopy(status: string): { label: string; tone: "neutral" | "warn" | "primary" } {
  if (status === "active") return { label: "已登记（不代表专业认证）", tone: "primary" };
  if (status === "candidate") return { label: "候选，尚未确认", tone: "warn" };
  if (status === "contested") return { label: "存在冲突，双方均保留", tone: "warn" };
  if (status === "superseded") return { label: "已被新版本替代", tone: "neutral" };
  if (status === "legacy_unverified") return { label: "旧数据投影，未核验", tone: "warn" };
  return { label: status || "状态未提供", tone: "neutral" };
}

function typeCopy(type: string | null): string {
  if (!type) return "类型未提供";
  return ASSET_TYPES.find(([value]) => value === type)?.[1] ?? type;
}

function displayCount(value: number | null): string {
  return value === null ? "未提供" : new Intl.NumberFormat("zh-CN").format(value);
}

function assetContent(asset: KnowledgeAsset): JsonRecord {
  const current = asRecord(asset.current_version);
  return asRecord(asset.content ?? current.content);
}

function assetView(asset: KnowledgeAsset) {
  const content = assetContent(asset);
  const current = asRecord(asset.current_version);
  const id = firstText(asset.asset_id, asset.id, asset.asset_key) ?? "未命名资产";
  const title = firstText(asset.title, content.title, current.title, asset.asset_key) ?? "未命名知识资产";
  const statement = compactText(firstText(asset.statement, content.statement, content.summary, current.statement) ?? "内容摘要暂不可用。");
  const status = firstText(asset.status, current.status) ?? "";
  const type = firstText(asset.asset_type, content.asset_type, current.asset_type);
  const version = firstNumber(asset.version, current.version);
  const domains = [...new Set([...asTextList(asset.domain_keys), ...asTextList(asset.domain_key), ...asTextList(content.domain_keys)])];
  const scenes = [...new Set([...asTextList(asset.scenes), ...asTextList(asset.scene), ...asTextList(content.scenes)])];
  const evidenceCount = firstNumber(asset.evidence_count, content.evidence_count, asset.evidence_refs?.length);
  const sourceCount = firstNumber(asset.source_count, content.source_count, asset.source_refs?.length);
  const conflictCount = firstNumber(asset.conflict_count, asset.conflicts?.length);
  return { id, title, statement, status, type, version, domains, scenes, evidenceCount, sourceCount, conflictCount, scope: firstText(asset.scope, content.scope) };
}

function reportRefs(asset: KnowledgeAsset): ReportRefView[] {
  const refs: ReportRefView[] = [];
  const seen = new Set<string>();
  const add = (value: KnowledgeReportRef | string) => {
    const row = typeof value === "string" ? { report_id: value } : value;
    const id = firstText(row.report_id, row.id);
    if (!id || seen.has(id)) return;
    seen.add(id);
    refs.push({ id, title: firstText(row.title, id) ?? id, status: firstText(row.status) ?? "" });
  };
  for (const id of asset.report_ids ?? []) add(id);
  for (const id of asset.research_report_ids ?? []) add(id);
  for (const report of asset.reports ?? []) add(report);
  return refs;
}

function pageItems(page: KnowledgeAssetPage | null): KnowledgeAsset[] {
  return page?.items ?? page?.assets ?? [];
}

function safeHttpUrl(value: unknown): string | null {
  const text = asText(value);
  return text && /^https?:\/\//i.test(text) ? text : null;
}

function reportValue(report: KnowledgeReport | null, keys: string[]): unknown {
  if (!report) return null;
  const scopes = [report, asRecord(report.report)];
  for (const key of keys) {
    for (const scope of scopes) {
      if (scope[key] !== undefined && scope[key] !== null) return scope[key];
    }
  }
  return null;
}

function qualityAuditLabel(report: KnowledgeReport | null): string {
  const audit = asRecord(reportValue(report, ["quality_audit"]));
  const accepted = firstNumber(audit.accepted_count);
  const rejected = firstNumber(audit.rejected_count);
  if (accepted === null && rejected === null) return "未提供";
  return `接受 ${accepted ?? 0} 条；拒绝 ${rejected ?? 0} 条（严格质量门）`;
}

function reportText(report: KnowledgeReport | null, keys: string[]): string | null {
  for (const key of keys) {
    const value = asText(reportValue(report, [key]));
    if (value) return value;
  }
  return null;
}

function reportArray(report: KnowledgeReport | null, keys: string[]): unknown[] {
  for (const key of keys) {
    const value = reportValue(report, [key]);
    if (Array.isArray(value)) return value;
  }
  return [];
}

function reportNestedItems(report: KnowledgeReport | null, key: string): unknown[] {
  const items = reportArray(report, ["claims"]);
  return items.flatMap((item) => {
    const value = asRecord(item)[key];
    return Array.isArray(value) ? value : [];
  });
}

function reportSourceItems(report: KnowledgeReport | null): unknown[] {
  const direct = reportArray(report, ["sources", "source_refs"]);
  const items = direct.length ? direct : reportNestedItems(report, "source_refs");
  const seen = new Set<string>();
  return items.filter((item) => {
    const row = asRecord(item);
    const key = firstText(row.source_id, row.url, row.title, row.id) ?? JSON.stringify(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function reportEvidenceItems(report: KnowledgeReport | null): unknown[] {
  const direct = reportArray(report, ["evidence", "evidence_refs"]);
  return direct.length ? direct : reportNestedItems(report, "evidence_refs");
}

function reportItemLabel(value: unknown): string {
  if (typeof value === "string") return value;
  const row = asRecord(value);
  return firstText(row.title, row.name, row.claim, row.statement, row.quote, row.summary, row.message, row.reason, row.detail, row.id) ?? "审计项内容未提供";
}

function reportItemUrl(value: unknown): string | null {
  return safeHttpUrl(asRecord(value).url);
}
export default function KnowledgeAssets() {
  const [summary, setSummary] = useState<KnowledgeSummary | null>(null);
  const [summaryError, setSummaryError] = useState("");
  const [summaryLoading, setSummaryLoading] = useState(true);
  const [page, setPage] = useState<KnowledgeAssetPage | null>(null);
  const [itemsError, setItemsError] = useState("");
  const [itemsLoading, setItemsLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const [draftFilters, setDraftFilters] = useState<KnowledgeFilters>(EMPTY_FILTERS);
  const [filters, setFilters] = useState<KnowledgeFilters>(EMPTY_FILTERS);
  const [offset, setOffset] = useState(0);
  const [reloadToken, setReloadToken] = useState(0);
  const [reportId, setReportId] = useState("");
  const [report, setReport] = useState<KnowledgeReport | null>(null);
  const [reportError, setReportError] = useState("");
  const [reportLoading, setReportLoading] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    knowledgeApi.summary(controller.signal)
      .then((value) => { if (!controller.signal.aborted) { setSummary(value); setSummaryError(""); } })
      .catch((error) => { if (!controller.signal.aborted) setSummaryError(explain(error)); })
      .finally(() => { if (!controller.signal.aborted) setSummaryLoading(false); });
    return () => controller.abort();
  }, [reloadToken]);

  useEffect(() => {
    const controller = new AbortController();
    const request = submittedQuery
      ? knowledgeApi.search(submittedQuery, filters, offset, LIMIT, controller.signal)
      : knowledgeApi.assets(filters, offset, LIMIT, controller.signal);
    request
      .then((value) => { if (!controller.signal.aborted) { setPage(value); setItemsError(""); } })
      .catch((error) => { if (!controller.signal.aborted) setItemsError(explain(error)); })
      .finally(() => { if (!controller.signal.aborted) setItemsLoading(false); });
    return () => controller.abort();
  }, [filters, offset, reloadToken, submittedQuery]);

  useEffect(() => {
    if (!reportId) return;
    const controller = new AbortController();
    knowledgeApi.report(reportId, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setReport(value); })
      .catch((error) => { if (!controller.signal.aborted) setReportError(explain(error)); })
      .finally(() => { if (!controller.signal.aborted) setReportLoading(false); });
    return () => controller.abort();
  }, [reportId]);

  const closeReport = useCallback(() => setReportId(""), []);
  const items = pageItems(page);
  const statusCounts = useMemo(() => summaryStatusCounts(summary), [summary]);
  const total = firstNumber(page?.total, items.length === 0 ? 0 : undefined);
  const canGoBack = offset > 0;
  const nextOffset = firstNumber(page?.next_offset);
  const canGoNext = nextOffset !== null
    ? nextOffset > offset
    : total !== null && offset + items.length < total;
  const assetCount = summaryCount(summary, ["asset_count", "knowledge_asset_count", "total_assets"], "assets");
  const sourceCount = summaryCount(summary, ["source_count", "total_sources"], "sources");
  const evidenceCount = summaryCount(summary, ["evidence_count", "total_evidence"], "evidence");
  const conflictCount = summaryCount(summary, ["conflict_count", "total_conflicts"], "conflicts");
  const reportCount = summaryCount(summary, ["report_count", "research_report_count", "total_reports"], "reports");
  const legacyCount = firstNumber(summary?.legacy_projection_count);
  const warnings = asTextList(summary?.warnings);
  const pageLimitations = asTextList(page?.limitations);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    setFilters({ ...draftFilters });
    setSubmittedQuery(query.trim());
    setOffset(0);
    setReloadToken((value) => value + 1);
  };

  const reset = () => {
    setQuery("");
    setSubmittedQuery("");
    setDraftFilters(EMPTY_FILTERS);
    setFilters(EMPTY_FILTERS);
    setOffset(0);
    setReloadToken((value) => value + 1);
  };

  return (
    <section className="panel panel-pad" aria-labelledby="knowledge-assets-heading" data-testid="knowledge-assets">
      <div style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "start", flexWrap: "wrap" }}>
        <div>
          <h2 className="sub" id="knowledge-assets-heading" style={{ marginBottom: 4 }}>知识库资产</h2>
          <p className="hint" style={{ margin: 0 }}>教程完成后自动把通过严格质量门、可绑定到最终版本的结构化结论写入本地知识库；未通过的内容不会进入资产，也不代表专业认证。</p>
        </div>
        <button className="btn btn-sm" type="button" onClick={() => { setSummaryLoading(true); setItemsLoading(true); setReloadToken((value) => value + 1); }} disabled={summaryLoading || itemsLoading}>刷新</button>
      </div>

      {summaryLoading && !summary ? <div className="skeleton" style={{ height: 84, marginTop: 14 }} aria-busy="true" /> : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 10, marginTop: 14 }}>
          <div className="panel panel-pad"><div className="hint">本地知识资产</div><strong>{displayCount(assetCount)}</strong></div>
          <div className="panel panel-pad"><div className="hint">来源 / 证据</div><strong>{displayCount(sourceCount)} / {displayCount(evidenceCount)}</strong></div>
          <div className="panel panel-pad"><div className="hint">研究报告</div><strong>{displayCount(reportCount)}</strong></div>
          <div className="panel panel-pad"><div className="hint">冲突</div><strong>{displayCount(conflictCount)}</strong></div>
        </div>
      )}
      {summaryError && <div className="banner banner-danger" role="alert" style={{ marginTop: 12 }}><div>{summaryError}</div><button className="btn btn-sm" type="button" onClick={() => { setSummaryLoading(true); setReloadToken((value) => value + 1); }}>重试统计</button></div>}
      {warnings.length > 0 && <div className="banner banner-warn" role="status" style={{ marginTop: 12 }}><div>{warnings.join("；")}</div></div>}
      {pageLimitations.length > 0 && <div className="banner banner-warn" role="status" style={{ marginTop: 12 }}><div>检索限制：{pageLimitations.join("；")}</div></div>}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 12 }} aria-label="资产状态分布">
        <span className="hint">状态分布</span>
        {legacyCount !== null && <span className="badge tone-warn">旧数据投影：{legacyCount}</span>}
        {Object.entries(statusCounts).length ? Object.entries(statusCounts).map(([status, count]) => {
          const copy = statusCopy(status);
          return <span key={status} className={`badge tone-${copy.tone}`} title={copy.label}>{status}：{count}</span>;
        }) : (legacyCount === null || legacyCount === 0) ? <span className="hint">后端未提供状态分布。</span> : null}
      </div>

      <form onSubmit={submit} style={{ display: "grid", gap: 10, marginTop: 18 }}>
        <div className="field">
          <label htmlFor="knowledge-assets-query">检索知识库</label>
          <input id="knowledge-assets-query" type="search" value={query} maxLength={1000} onChange={(event) => setQuery(event.target.value)} placeholder="按标题、陈述或检索文本查找" />
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(145px, 1fr))", gap: 10 }}>
          <label className="field">领域<input aria-label="领域筛选" value={draftFilters.domain} onChange={(event) => setDraftFilters((value) => ({ ...value, domain: event.target.value }))} placeholder="如 math_logic" /></label>
          <label className="field">场景<input aria-label="场景筛选" value={draftFilters.scene} onChange={(event) => setDraftFilters((value) => ({ ...value, scene: event.target.value }))} placeholder="如 exercise" /></label>
          <label className="field">类型<select aria-label="类型筛选" value={draftFilters.assetType} onChange={(event) => setDraftFilters((value) => ({ ...value, assetType: event.target.value }))}><option value="">全部</option>{ASSET_TYPES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label className="field">状态<select aria-label="状态筛选" value={draftFilters.status} onChange={(event) => setDraftFilters((value) => ({ ...value, status: event.target.value }))}><option value="">全部</option>{STATUS_OPTIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        </div>
        <div className="row-actions">
          <button className="btn btn-primary" type="submit" disabled={itemsLoading}>{query.trim() || submittedQuery ? "搜索资产" : "应用筛选"}</button>
          <button className="btn" type="button" onClick={reset} disabled={itemsLoading}>清除筛选</button>
        </div>
      </form>

      <div style={{ marginTop: 16 }} aria-live="polite">
        {itemsLoading && items.length === 0 && <div className="skeleton" style={{ height: 150 }} aria-busy="true" />}
        {itemsError && <div className="banner banner-danger" role="alert"><div>{itemsError}</div><button className="btn btn-sm" type="button" onClick={() => { setItemsLoading(true); setReloadToken((value) => value + 1); }}>重试资产</button></div>}
        {!itemsLoading && !itemsError && items.length === 0 && <div className="empty panel"><p>{submittedQuery ? "没有匹配的知识资产。" : "还没有通过严格质量门的知识资产。一个都不采纳也是允许的结果。"}</p></div>}
        {items.length > 0 && <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 10 }}>
          {items.map((asset, index) => {
            const view = assetView(asset);
            const status = statusCopy(view.status);
            const reports = reportRefs(asset);
            const reportTotal = firstNumber(asset.report_count, reports.length);
            return <li key={`${view.id}:${view.version ?? index}`} className="panel panel-pad" style={{ display: "grid", gap: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", gap: 10, alignItems: "start", flexWrap: "wrap" }}>
                <div style={{ minWidth: 0 }}>
                  <h3 className="sub" style={{ margin: 0 }}>{view.title}</h3>
                  <p className="hint" style={{ marginTop: 4 }}>{typeCopy(view.type)}{view.version !== null ? ` · v${view.version}` : ""}{view.scope ? ` · ${view.scope}` : ""}</p>
                </div>
                <span className={`badge tone-${status.tone}`}>{status.label}</span>
              </div>
              <p style={{ margin: 0 }}>{view.statement}</p>
              {(view.domains.length > 0 || view.scenes.length > 0) && <div className="hint break-anywhere">{[...view.domains, ...view.scenes].join(" · ")}</div>}
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
                {view.sourceCount !== null && <span className="hint">来源 {view.sourceCount}</span>}
                {view.evidenceCount !== null && <span className="hint">证据 {view.evidenceCount}</span>}
                {reportTotal !== null && <span className="hint">研究报告 {reportTotal}</span>}
                {view.conflictCount !== null && <span className="hint">冲突 {view.conflictCount}</span>}
              </div>
              {reports.length > 0 && <div className="row-actions" aria-label="研究报告来源">
                {reports.map((ref) => <button key={ref.id} className="btn btn-sm" type="button" onClick={() => { setReportLoading(true); setReportError(""); setReport(null); setReportId(ref.id); }}>查看报告：{ref.title}</button>)}
              </div>}
            </li>;
          })}
        </ul>}
      </div>

      <div style={{ display: "flex", gap: 10, justifyContent: "space-between", alignItems: "center", marginTop: 12, flexWrap: "wrap" }}>
        <span className="hint" role="status">{total === null ? `已显示 ${items.length} 项` : `共 ${total} 项，当前 ${items.length} 项`}</span>
        <div className="row-actions">
          <button className="btn btn-sm" type="button" disabled={!canGoBack || itemsLoading} onClick={() => { setItemsLoading(true); setOffset(Math.max(0, offset - LIMIT)); }}>上一页</button>
          <button className="btn btn-sm" type="button" disabled={!canGoNext || itemsLoading} onClick={() => { setItemsLoading(true); setOffset(nextOffset ?? offset + LIMIT); }}>下一页</button>
        </div>
      </div>

      <Drawer open={Boolean(reportId)} onClose={closeReport} title="研究报告来源">
        {reportLoading && <div className="skeleton" style={{ height: 180 }} aria-busy="true" />}
        {reportError && <div className="banner banner-danger" role="alert"><div>{reportError}</div></div>}
        {report && !reportLoading && <div data-testid="knowledge-report" style={{ display: "grid", gap: 14 }}>
          <div>
            <h3 className="sub">{reportText(report, ["question", "field_path", "need_id"]) ?? reportId}</h3>
            <p className="hint">研究报告用于说明证据来源与缺口，不等于专业认证。</p>
            <p>{reportText(report, ["answer", "summary", "abstract", "executive_summary", "conclusion"]) ?? "报告摘要未提供。"}</p>
          </div>
          <dl style={{ display: "grid", gridTemplateColumns: "max-content 1fr", gap: "6px 12px", margin: 0 }}>
            <dt className="hint">报告 ID</dt><dd className="break-anywhere" style={{ margin: 0 }}>{reportText(report, ["report_id", "id"]) ?? reportId}</dd>
            <dt className="hint">状态</dt><dd style={{ margin: 0 }}>{reportText(report, ["answer_status", "status", "completion_status"]) ?? "未提供"}</dd>
            <dt className="hint">需求</dt><dd className="break-anywhere" style={{ margin: 0 }}>{reportText(report, ["need_id", "knowledge_need_id", "field_path"]) ?? "未提供"}</dd>
            <dt className="hint">登记</dt><dd style={{ margin: 0 }}>{reportText(asRecord(reportValue(report, ["registration"])), ["status"]) ?? reportText(report, ["registration_status"]) ?? "未提供"}</dd>
            <dt className="hint">质量门</dt><dd style={{ margin: 0 }}>{qualityAuditLabel(report)}</dd>
          </dl>
          <ReportList title="来源" items={reportSourceItems(report)} />
          <ReportList title="研究结论" items={reportArray(report, ["claims"])} />
          <ReportList title="证据" items={reportEvidenceItems(report)} />
          <ReportList title="冲突" items={reportArray(report, ["conflicts"])} />
          <ReportList title="限制与缺口" items={[...reportArray(report, ["gaps"]), ...reportArray(report, ["limitations"]), ...reportArray(report, ["unknowns"])]} />
        </div>}
      </Drawer>
    </section>
  );
}

function ReportList({ title, items }: { title: string; items: unknown[] }) {
  if (!items.length) return null;
  return <section>
    <h4 className="sub" style={{ marginBottom: 6 }}>{title}（{items.length}）</h4>
    <ul style={{ margin: 0 }}>
      {items.map((item, index) => {
        const url = reportItemUrl(item);
        return <li key={index} className="break-anywhere">{url ? <a href={url} target="_blank" rel="noreferrer">{reportItemLabel(item)}</a> : reportItemLabel(item)}</li>;
      })}
    </ul>
  </section>;
}
