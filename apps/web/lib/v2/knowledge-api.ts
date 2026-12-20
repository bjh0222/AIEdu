import { get } from "./client";

export type KnowledgeCountMap = Record<string, number>;

export type KnowledgeSummary = {
  asset_count?: number;
  source_count?: number;
  evidence_count?: number;
  report_count?: number;
  conflict_count?: number;
  asset_versions?: number;
  legacy_projection_count?: number;
  by_version_status?: KnowledgeCountMap;
  by_asset_type?: KnowledgeCountMap;
  fts_available?: boolean;
  status_counts?: KnowledgeCountMap;
  status_distribution?: KnowledgeCountMap;
  domains?: string[];
  scenes?: string[];
  asset_types?: string[];
  statuses?: string[];
  warnings?: string[];
  assets?: number | Record<string, unknown>;
  sources?: number | Record<string, unknown>;
  evidence?: number | Record<string, unknown>;
  reports?: number | Record<string, unknown>;
  conflicts?: number | Record<string, unknown>;
};

export type KnowledgeReportRef = {
  report_id?: string;
  id?: string;
  title?: string;
  status?: string;
};

export type KnowledgeAsset = {
  asset_id?: string;
  id?: string;
  asset_key?: string;
  asset_type?: string;
  domain_keys?: string[];
  domain_key?: string;
  scene?: string;
  scenes?: string[];
  scope?: string;
  version?: number;
  title?: string;
  statement?: string;
  status?: string;
  content_hash?: string;
  evidence_count?: number;
  source_count?: number;
  report_count?: number;
  evidence_refs?: unknown[];
  source_refs?: unknown[];
  report_ids?: string[];
  research_report_ids?: string[];
  reports?: Array<KnowledgeReportRef | string>;
  conflicts?: unknown[];
  conflict_count?: number;
  content?: Record<string, unknown>;
  current_version?: Record<string, unknown>;
};

export type KnowledgeAssetPage = {
  items?: KnowledgeAsset[];
  assets?: KnowledgeAsset[];
  total?: number;
  offset?: number;
  limit?: number;
  next_offset?: number | null;
  warnings?: string[];
  limitations?: string[];
  query_mode?: string;
};

export type KnowledgeReport = Record<string, unknown>;

export type KnowledgeFilters = {
  domain: string;
  scene: string;
  assetType: string;
  status: string;
};

function withFilters(params: URLSearchParams, filters: KnowledgeFilters): URLSearchParams {
  if (filters.domain.trim()) params.set("domain_keys", filters.domain.trim());
  if (filters.scene.trim()) params.set("scenes", filters.scene.trim());
  if (filters.assetType.trim()) params.set("asset_types", filters.assetType.trim());
  if (filters.status.trim()) params.set("statuses", filters.status.trim());
  return params;
}

export const knowledgeApi = {
  summary(signal?: AbortSignal) {
    return get<KnowledgeSummary>("/knowledge/summary?include_legacy=false", { signal });
  },
  assets(filters: KnowledgeFilters, offset: number, limit: number, signal?: AbortSignal) {
    const params = withFilters(new URLSearchParams({ offset: String(offset), limit: String(limit), include_legacy: "false" }), filters);
    return get<KnowledgeAssetPage>(`/knowledge/assets?${params}`, { signal });
  },
  search(query: string, filters: KnowledgeFilters, offset: number, limit: number, signal?: AbortSignal) {
    const params = withFilters(new URLSearchParams({ q: query, offset: String(offset), limit: String(limit), include_legacy: "false" }), filters);
    return get<KnowledgeAssetPage>(`/knowledge/search?${params}`, { signal });
  },
  report(reportId: string, signal?: AbortSignal) {
    return get<KnowledgeReport>(`/knowledge/reports/${encodeURIComponent(reportId)}`, { signal });
  },
};
