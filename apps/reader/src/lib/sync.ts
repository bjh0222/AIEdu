import { sha256Hex } from "@aiedu/reader-data";
import type { ReaderBook, ReaderMaterial, ReaderUnit } from "./model";
import {
  readerSyncAsset,
  readerSyncLogin,
  readerSyncMaterialContent,
  readerSyncMaterialText,
  readerSyncSnapshot,
  readerSyncStatus,
  type NativeSyncStatus,
} from "./platform";
import {
  normalizeSyncMetadata,
  type ReaderRepository,
  type ReaderSyncMetadata,
  type ReaderSyncTombstone,
} from "./storage";

export const SYNC_ETAG_KEY = "aiedu.reader.sync.etag.v1";
const SYNC_OWNER_KEY = "aiedu.reader.sync.owner.v1";

export type ReaderSyncState = {
  status: NativeSyncStatus;
  lastSyncAt: string;
  lastError: string;
  online: boolean;
};

export type RemoteAsset = {
  original_ref?: string;
  resolved_path?: string;
  blob_hash?: string | null;
  status?: string;
  mime?: string;
};

export type RemoteUnit = {
  unit_id?: string;
  source_unit_id?: string;
  title?: string;
  order?: number;
  body?: string;
  content_hash?: string;
  assets?: RemoteAsset[];
};

export type RemoteTutorial = {
  task_id?: string;
  artifact_id?: string;
  version_id?: string;
  version?: number;
  title?: string;
  content_hash?: string;
  quality_scope?: string;
  quality_status?: string;
  calibration_status?: string;
  professional_certification?: boolean;
  delivery_status?: string;
  updated_at?: string;
  units?: RemoteUnit[];
};

export type RemoteMaterial = Record<string, unknown>;

export type ReaderSyncSnapshot = {
  schema?: string;
  snapshot_id?: string;
  tutorials?: RemoteTutorial[];
  materials?: RemoteMaterial[];
  issues?: unknown[];
  owner?: { id?: string };
};

export function readSyncEtag(): string {
  try { return localStorage.getItem(SYNC_ETAG_KEY) ?? ""; } catch { return ""; }
}

export function rememberSyncEtag(etag: string, ownerId: string): void {
  try {
    localStorage.setItem(SYNC_ETAG_KEY, etag);
    localStorage.setItem(SYNC_OWNER_KEY, ownerId);
  } catch { /* optional cache */ }
}

export function syncTombstones(metadata?: ReaderSyncMetadata | null): ReaderSyncTombstone[] {
  return normalizeSyncMetadata(metadata ?? undefined).tombstones;
}

export function syncTombstoneIds(metadata?: ReaderSyncMetadata | null): string[] {
  return [...new Set(syncTombstones(metadata).map((item) => item.artifactId))];
}

export async function loadReaderSyncStatus(): Promise<ReaderSyncState> {
  let status: NativeSyncStatus = {
    configured: false, serverUrl: "", deviceId: "", deviceName: "", ownerId: "", ownerDisplayName: "", lastSyncAt: "",
  };
  let lastError = "";
  try {
    status = await readerSyncStatus();
  } catch (error) {
    lastError = error instanceof Error ? error.message : "同步不可用";
  }
  return {
    status,
    lastSyncAt: status.lastSyncAt,
    lastError,
    online: typeof navigator === "undefined" ? true : navigator.onLine,
  };
}

export async function pairReader(serverUrl: string, code: string, deviceName: string): Promise<ReaderSyncState> {
  const status = await readerSyncLogin(serverUrl.trim(), code.trim(), deviceName.trim());
  return { status, lastSyncAt: status.lastSyncAt, lastError: "", online: navigator.onLine };
}

function headingsFromMarkdown(markdown: string): ReaderUnit["headings"] {
  const headings: ReaderUnit["headings"] = [];
  let inFence = false;
  let line = 1;
  for (const raw of markdown.split("\n")) {
    const text = raw.replace(/\r$/, "");
    if (/^ {0,3}(`{3,}|~{3,})/.test(text)) inFence = !inFence;
    if (!inFence) {
      const match = /^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$/.exec(text);
      if (match) {
        const label = match[2].trim();
        const anchor = label.toLowerCase().replace(/[^\p{L}\p{N}\s-]/gu, "").trim().replace(/\s+/g, "-");
        headings.push({ id: anchor || `heading-${line}`, text: label, level: match[1].length, line });
      }
    }
    line += 1;
  }
  return headings;
}

function toReaderUnit(unit: RemoteUnit, index: number): ReaderUnit {
  const markdown = (unit.body ?? "").replace(/\r\n?/g, "\n");
  return {
    id: unit.unit_id || unit.source_unit_id || `remote-unit-${index + 1}`,
    title: unit.title || `第 ${index + 1} 章`,
    order: index + 1,
    sourceName: `synced/${index + 1}.md`,
    markdown,
    headings: headingsFromMarkdown(markdown),
    contentHash: unit.content_hash || "",
  };
}

function tutorialArtifactId(tutorial: RemoteTutorial): string {
  return tutorial.artifact_id || tutorial.task_id || "";
}

async function stableBookId(serverUrl: string, ownerId: string, artifactId: string): Promise<string> {
  return `sync_book_${await sha256Hex(new TextEncoder().encode(`${serverUrl}\0${ownerId}\0${artifactId}`))}`;
}

async function materializeTutorial(tutorial: RemoteTutorial, status: NativeSyncStatus, existing?: ReaderBook): Promise<ReaderBook> {
  const artifactId = tutorialArtifactId(tutorial);
  if (!artifactId) throw new Error("远端教程缺少 artifact_id");
  const units = (tutorial.units ?? []).map(toReaderUnit);
  if (!units.length) throw new Error(`教程《${tutorial.title ?? "未命名"}》没有章节`);
  const bookTitle = tutorial.title?.trim() || "同步教程";
  const rootName = `sync-${artifactId}`;
  const existingAssets = new Map((existing?.assets ?? []).map((asset) => [asset.hash ?? asset.path, asset]));
  const assets: ReaderBook["assets"] = [];
  const seen = new Set<string>();
  for (const unit of tutorial.units ?? []) {
    for (const asset of unit.assets ?? []) {
      const blobHash = asset.blob_hash?.toLowerCase();
      const originalPath = (asset.resolved_path || asset.original_ref || `assets/${blobHash ?? "missing"}`).replace(/\\/g, "/").replace(/^\/+/, "");
      if (!blobHash || seen.has(`${blobHash}\0${originalPath}`)) continue;
      seen.add(`${blobHash}\0${originalPath}`);
      const cached = existingAssets.get(blobHash);
      if (cached && cached.bytes.byteLength > 0) {
        assets.push({ ...cached, path: originalPath, mime: asset.mime || cached.mime });
        continue;
      }
      try {
        const payload = await readerSyncAsset(blobHash);
        assets.push({
          path: originalPath,
          mime: payload.mime || asset.mime || "application/octet-stream",
          bytes: Uint8Array.from(atob(payload.content), (character) => character.charCodeAt(0)),
          hash: payload.sha256,
        });
      } catch { /* missing image remains visibly missing */ }
    }
  }
  const body = units.map((unit) => unit.markdown).join("\n\n");
  const bodyHash = await sha256Hex(new TextEncoder().encode(body));
  return {
    id: await stableBookId(status.serverUrl, status.ownerId, artifactId),
    title: bookTitle,
    subtitle: tutorial.quality_status || undefined,
    rootName,
    importedAt: existing?.importedAt ?? new Date().toISOString(),
    contentHash: bodyHash,
    units,
    assets,
    version: {
      schema: "aiedu.reader.markdown.v1",
      taskId: tutorial.task_id,
      artifactId,
      versionId: tutorial.version_id,
      version: tutorial.version,
      contentHash: tutorial.content_hash || bodyHash,
      sourceContentHash: tutorial.content_hash,
      qualityScope: tutorial.quality_scope,
      qualityStatus: tutorial.quality_status,
      calibrationStatus: tutorial.calibration_status,
      professionalCertification: tutorial.professional_certification,
      deliveryStatus: tutorial.delivery_status,
    },
    source: "sync",
    remoteArtifactId: artifactId,
    remoteUpdatedAt: tutorial.updated_at,
    warnings: [],
    sourceFiles: units.map((unit) => unit.sourceName),
  };
}

async function hydrateMaterials(remote: RemoteMaterial[], previous: readonly ReaderMaterial[]): Promise<ReaderMaterial[]> {
  const previousById = new Map(previous.map((item) => [item.id, item]));
  const result: ReaderMaterial[] = [];
  for (const item of remote) {
    const materialId = String(item.id ?? item.material_id ?? "");
    if (!materialId) continue;
    const prior = previousById.get(materialId);
    const field = (snake: string, camel: string) => item[snake] ?? item[camel];
    const remoteExtractedHash = String(field("extracted_sha256", "extractedSha256") ?? "");
    const remoteHash = String(field("sha256", "sha256") ?? "");
    const remoteUpdatedAt = String(field("updated_at", "updatedAt") ?? "");
    const priorMatches = Boolean(prior && prior.text !== undefined && (
      remoteExtractedHash ? prior.extractedSha256 === remoteExtractedHash
        : remoteHash ? prior.sha256 === remoteHash
          : remoteUpdatedAt ? prior.updatedAt === remoteUpdatedAt
            : true
    ));
    let text = prior?.text;
    let integrity = prior?.integrity;
    if (!priorMatches || integrity === "unavailable") {
      try {
        const payload = await readerSyncMaterialText(materialId);
        text = payload.text;
        integrity = payload.integrity;
      } catch {
        integrity = "unavailable";
      }
    }
    let rawBytes = prior?.rawBytes;
    let rawMime = prior?.rawMime;
    let contentIntegrity = prior?.contentIntegrity;
    const priorContentMatches = Boolean(prior?.rawBytes && (
      remoteHash ? prior.sha256 === remoteHash : !remoteUpdatedAt || prior.updatedAt === remoteUpdatedAt
    ));
    if (!priorContentMatches || contentIntegrity === "unavailable") {
      try {
        const payload = await readerSyncMaterialContent(materialId);
        const binary = atob(payload.content);
        const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
        rawBytes = bytes;
        rawMime = payload.mime;
        contentIntegrity = payload.integrity;
      } catch {
        contentIntegrity = "unavailable";
      }
    }
    result.push({
      id: materialId,
      goalId: String(field("goal_id", "goalId") ?? ""),
      taskTitle: String(field("task_title", "taskTitle") ?? ""),
      kind: String(field("kind", "kind") ?? "reference"),
      filename: String(field("filename", "filename") ?? ""),
      ext: String(field("ext", "ext") ?? ""),
      contentType: String(field("content_type", "contentType") ?? ""),
      size: Number(field("size", "size") ?? 0),
      status: String(field("status", "status") ?? "ready"),
      extractStatus: String(field("extract_status", "extractStatus") ?? "pending"),
      errorMessage: String(field("error_message", "errorMessage") ?? ""),
      charCount: Number(field("char_count", "charCount") ?? 0),
      sourceCharCount: Number(field("source_char_count", "sourceCharCount") ?? 0),
      sha256: String(field("sha256", "sha256") ?? ""),
      extractedSha256: String(field("extracted_sha256", "extractedSha256") ?? ""),
      note: String(field("note", "note") ?? ""),
      createdAt: String(field("created_at", "createdAt") ?? ""),
      updatedAt: String(field("updated_at", "updatedAt") ?? ""),
      text,
      integrity,
      rawBytes,
      rawMime,
      contentIntegrity,
    });
  }
  return result;
}

export type SyncMergeResult = {
  books: ReaderBook[];
  syncedBooks: ReaderBook[];
  materials: ReaderMaterial[];
  status: NativeSyncStatus;
  etag: string;
  notModified: boolean;
  issues: unknown[];
  tombstones: ReaderSyncTombstone[];
};

function normalizeTombstoneList(values: readonly ReaderSyncTombstone[] = []): ReaderSyncTombstone[] {
  const seen = new Set<string>();
  return values.filter((item) => {
    if (!item.artifactId || seen.has(item.artifactId)) return false;
    seen.add(item.artifactId);
    return true;
  }).map((item) => ({ ...item, removedAt: item.removedAt || new Date(0).toISOString() }));
}

function issueArtifactIds(issues: readonly unknown[]): Set<string> {
  const result = new Set<string>();
  for (const item of issues) {
    if (!item || typeof item !== "object") continue;
    const record = item as Record<string, unknown>;
    const value = record.artifact_id ?? record.artifactId;
    if (typeof value === "string" && value) result.add(value);
  }
  return result;
}

function visibleBooks(existing: readonly ReaderBook[], tombstones: readonly ReaderSyncTombstone[]): ReaderBook[] {
  const blocked = new Set(tombstones.map((item) => item.artifactId));
  return existing.filter((book) => !(book.source === "sync" && book.remoteArtifactId && blocked.has(book.remoteArtifactId)));
}

/** Pure-enough merge boundary used by tests and by the native sync command. */
export async function mergeReaderSnapshot(
  snapshot: ReaderSyncSnapshot,
  status: NativeSyncStatus,
  existing: readonly ReaderBook[],
  previousMaterials: readonly ReaderMaterial[] = [],
  tombstones: readonly ReaderSyncTombstone[] = [],
  etag = "",
): Promise<SyncMergeResult> {
  const normalizedTombstones = normalizeTombstoneList(tombstones);
  const blocked = new Set(normalizedTombstones.map((item) => item.artifactId));
  const issues = Array.isArray(snapshot.issues) ? snapshot.issues : [];
  const failedArtifacts = issueArtifactIds(issues);
  const localBooks = existing.filter((book) => book.source !== "sync");
  const oldSynced = new Map<string, ReaderBook>();
  for (const book of existing) {
    if (book.source === "sync" && book.remoteArtifactId) oldSynced.set(book.remoteArtifactId, book);
  }
  const syncedBooks: ReaderBook[] = [];
  const seenArtifacts = new Set<string>();
  for (const tutorial of snapshot.tutorials ?? []) {
    const artifactId = tutorialArtifactId(tutorial);
    if (!artifactId || blocked.has(artifactId) || seenArtifacts.has(artifactId)) continue;
    seenArtifacts.add(artifactId);
    const prior = oldSynced.get(artifactId);
    try {
      syncedBooks.push(await materializeTutorial(tutorial, status, prior));
    } catch {
      if (prior) syncedBooks.push(prior);
      failedArtifacts.add(artifactId);
    }
  }
  for (const artifactId of failedArtifacts) {
    const prior = oldSynced.get(artifactId);
    if (prior && !blocked.has(artifactId) && !syncedBooks.some((book) => book.remoteArtifactId === artifactId)) {
      syncedBooks.push(prior);
    }
  }
  const materials = await hydrateMaterials(snapshot.materials ?? [], previousMaterials);
  return {
    books: [...localBooks, ...syncedBooks],
    syncedBooks,
    materials,
    status,
    etag,
    notModified: false,
    issues,
    tombstones: normalizedTombstones,
  };
}

export async function syncReaderLibrary(
  existing: readonly ReaderBook[],
  previousMaterials: readonly ReaderMaterial[] = [],
  tombstones: readonly ReaderSyncTombstone[] = [],
  etag = readSyncEtag(),
): Promise<SyncMergeResult> {
  const status = await readerSyncStatus();
  const response = await readerSyncSnapshot(etag);
  const normalizedTombstones = normalizeTombstoneList(tombstones);
  if (response.notModified) {
    const books = visibleBooks(existing, normalizedTombstones);
    return {
      books,
      syncedBooks: books.filter((book) => book.source === "sync"),
      materials: [...previousMaterials],
      status,
      etag: response.etag || etag,
      notModified: true,
      issues: [],
      tombstones: normalizedTombstones,
    };
  }
  const snapshot = (response.snapshot ?? {}) as ReaderSyncSnapshot;
  if (snapshot.schema !== "aiedu.reader.sync.v1") throw new Error("同步快照 schema 无效");
  if (!snapshot.snapshot_id || snapshot.owner?.id !== status.ownerId) throw new Error("同步快照不属于当前已配对用户");
  return mergeReaderSnapshot(snapshot, status, existing, previousMaterials, normalizedTombstones, response.etag);
}

export async function commitReaderSync(repository: ReaderRepository, result: SyncMergeResult): Promise<void> {
  const metadata: ReaderSyncMetadata = {
    schema: "aiedu.reader.sync.local.v1",
    etag: result.etag,
    ownerId: result.status.ownerId,
    syncedAt: new Date().toISOString(),
    issues: result.issues,
    tombstones: result.tombstones,
  };
  await repository.commitSync({
    books: result.books,
    materials: result.materials,
    metadata,
  });
  rememberSyncEtag(result.etag, result.status.ownerId);
}

export function qualityLabel(scope?: string, calibration?: string, professional?: boolean): string | undefined {
  if (!scope && !calibration) return "质量范围未声明";
  const base = scope === "correctness_only.v1" ? "题答检查" : scope;
  return [base, calibration === "not_calibrated" ? "未校准" : calibration, professional === false ? "未专业认证" : undefined]
    .filter(Boolean).join(" · ") || undefined;
}
