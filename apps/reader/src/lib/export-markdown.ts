import { sha256Text } from "@aiedu/reader-data";
import type { ReaderBook } from "./model";

export type BuiltExportFile = { path: string; bytes: Uint8Array };

function safeName(value: string): string {
  return value.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "-").replace(/\.+$/g, "").trim() || "Reader";
}

function escapeYaml(value: string): string {
  return JSON.stringify(value);
}

function assetBase(book: ReaderBook): string {
  return `${safeName(book.title)}.assets`;
}

export function rewriteAssetLinks(markdown: string, assetPaths: ReadonlySet<string>, base: string): string {
  if (!assetPaths.size) return markdown;
  return markdown.replace(/(!?\[[^\]]*\]\()([^) \t]+)(\s+["'][^"']*["'])?\)/g, (whole, open: string, href: string, title = "") => {
    if (/^(?:[a-z]+:|#|\/)/i.test(href)) return whole;
    let decoded = href;
    try { decoded = decodeURIComponent(href); } catch { return whole; }
    const normalized = decoded.replace(/^\.\//, "").replace(/\\/g, "/");
    if (!assetPaths.has(normalized) || normalized.split("/").includes("..")) return whole;
    return `${open}${encodeURI(`${base}/${normalized}`)}${title})`;
  });
}

function frontMatter(book: ReaderBook, contentHash: string): string {
  const version = book.version;
  if (!version) return "";
  const lines = [
    "---",
    "aiedu_reader:",
    `  schema: ${escapeYaml(version.schema)}`,
    version.taskId ? `  task_id: ${escapeYaml(version.taskId)}` : null,
    version.artifactId ? `  artifact_id: ${escapeYaml(version.artifactId)}` : null,
    version.versionId ? `  version_id: ${escapeYaml(version.versionId)}` : null,
    version.version !== undefined ? `  version: ${version.version}` : null,
    `  content_hash: ${escapeYaml(contentHash)}`,
    version.sourceContentHash ? `  source_content_hash: ${escapeYaml(version.sourceContentHash)}` : null,
    version.qualityScope ? `  quality_scope: ${escapeYaml(version.qualityScope)}` : null,
    version.deliveryStatus ? `  delivery_status: ${escapeYaml(version.deliveryStatus)}` : null,
    version.history ? "  history: true" : null,
    "---",
  ];
  return lines.filter((line): line is string => line !== null).join("\n");
}

export function buildBookMarkdown(book: ReaderBook): string {
  const base = assetBase(book);
  const paths = new Set(book.assets.map((asset) => asset.path));
  const body = book.units
    .slice()
    .sort((a, b) => a.order - b.order)
    .map((unit) => rewriteAssetLinks(unit.markdown.trim(), paths, base))
    .filter(Boolean)
    .join("\n\n---\n\n");
  const contentBody = `# ${book.title}\n\n${body}\n`;
  return `${frontMatter(book, sha256Text(contentBody))}\n${contentBody}`;
}

export function buildBookExport(book: ReaderBook): BuiltExportFile[] {
  const text = buildBookMarkdown(book);
  const base = assetBase(book);
  const files: BuiltExportFile[] = [{
    path: `${safeName(book.title)}.md`,
    bytes: new TextEncoder().encode(text),
  }];
  for (const asset of book.assets) {
    if (!asset.path || asset.path.split("/").includes("..")) continue;
    files.push({ path: `${base}/${asset.path}`, bytes: asset.bytes });
  }
  return files;
}
