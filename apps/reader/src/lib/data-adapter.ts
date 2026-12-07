import type { ImportedTextFile, ReaderBook, ReaderHeading, ReaderUnit, ReaderVersionMeta, ReaderWarning } from "./model";
import {
  buildSearchIndex,
  parseMarkdownLibrary,
  searchIndex,
  type ReaderBook as DataBook,
  type ReaderDiagnostic,
  type ReaderInputFile,
  type ReaderSearchHit,
} from "@aiedu/reader-data";
import type { SearchHit } from "../app/useReader";

function mimeFromPath(path: string): string | undefined {
  const ext = path.split(".").pop()?.toLowerCase();
  return ({
    svg: "image/svg+xml", png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg",
    gif: "image/gif", webp: "image/webp", avif: "image/avif", bmp: "image/bmp",
  } as Record<string, string>)[ext ?? ""];
}

function heading(line: number, text: string, level: number, id: string): ReaderHeading {
  return { id, text, level, line };
}

function versionFrom(book: DataBook): ReaderVersionMeta | undefined {
  const metadata = book.units.find((unit) => unit.frontMatter.metadata)?.frontMatter.metadata;
  if (!metadata) return undefined;
  return {
    schema: metadata.schema,
    taskId: metadata.taskId ?? undefined,
    artifactId: metadata.artifactId ?? undefined,
    versionId: metadata.versionId ?? undefined,
    version: metadata.version ?? undefined,
    contentHash: metadata.contentHash ?? undefined,
    sourceContentHash: metadata.sourceContentHash ?? undefined,
    qualityScope: metadata.qualityScope ?? undefined,
    deliveryStatus: metadata.deliveryStatus ?? undefined,
    history: metadata.deliveryStatus === "history" || metadata.deliveryStatus === "historical",
  };
}

function warnings(diagnostics: readonly ReaderDiagnostic[]): ReaderWarning[] {
  return diagnostics
    .filter((item) => item.severity !== "info")
    .map((item) => ({ code: item.code, message: item.message, path: item.path }));
}

function normalizedPath(path: string): string {
  return path.replace(/\\/g, "/").replace(/^\.\//, "");
}

function bookPrefix(book: DataBook): string {
  const source = normalizedPath(book.sourcePath);
  if (source.toLowerCase().endsWith(".md")) return source.includes("/") ? source.slice(0, source.lastIndexOf("/")) : "";
  return source;
}

function findResourceBytes(
  book: DataBook,
  resourcePath: string,
  files: readonly { path: string; bytes: Uint8Array }[],
): Uint8Array | null {
  const selected = normalizedPath(resourcePath);
  const candidates = files.filter((file) => {
    const path = normalizedPath(file.path);
    return path === selected || path.endsWith(`/${selected}`);
  });
  if (!candidates.length) return null;
  const prefix = bookPrefix(book);
  const preferred = prefix
    ? candidates.find((file) => normalizedPath(file.path).startsWith(`${prefix}/`))
    : null;
  return (preferred ?? candidates[0]).bytes;
}

function convertBook(
  book: DataBook,
  files: readonly { path: string; bytes: Uint8Array }[],
): ReaderBook {
  const diagnostics = warnings(book.diagnostics);
  const assets = book.resources.map((resource) => {
    const bytes = findResourceBytes(book, resource.path, files);
    if (!bytes) {
      diagnostics.push({ code: "resource_payload_missing", message: "图片资源未能载入", path: resource.path });
    }
    return {
      path: resource.path,
      mime: resource.mediaType ?? mimeFromPath(resource.path) ?? "application/octet-stream",
      bytes: bytes ?? new Uint8Array(),
      hash: resource.sha256,
    };
  });
  return {
    id: book.id,
    title: book.title,
    rootName: bookPrefix(book) || book.title,
    importedAt: new Date().toISOString(),
    contentHash: book.contentHash,
    units: book.units.map((unit): ReaderUnit => ({
      id: unit.id,
      title: unit.title,
      order: unit.order,
      sourceName: unit.relativePath,
      markdown: unit.markdown,
      contentHash: unit.contentHash,
      headings: unit.headings.map((item) => heading(item.line, item.text, item.level, item.anchor)),
    })),
    assets,
    version: versionFrom(book),
    warnings: diagnostics,
    sourceFiles: book.units.map((unit) => unit.sourcePath),
  };
}
export async function parseImportedLibrary(files: readonly ImportedTextFile[]): Promise<ReaderBook[]> {
  const input: ReaderInputFile[] = files.map((file) => ({
    path: file.path.replace(/\\/g, "/"),
    content: file.bytes,
    mediaType: mimeFromPath(file.path),
  }));
  const library = await parseMarkdownLibrary({ files: input, rootName: input[0]?.path.split("/")[0] }, { mode: "auto" });
  return library.books.map((book) => convertBook(book, files));
}

export function searchImportedLibrary(books: readonly ReaderBook[], query: string): SearchHit[] {
  if (!query.trim()) return [];
  const dataBooks: DataBook[] = books.map((book) => ({
    id: book.id,
    title: book.title,
    sourcePath: book.rootName,
    contentHash: book.contentHash,
    verificationStatus: book.version ? "verified" : "not_declared",
    diagnostics: book.warnings.map((warning) => ({ code: warning.code, severity: "warning", message: warning.message, path: warning.path })),
    resources: book.assets.map((asset) => ({
      path: asset.path, mediaType: asset.mime, sizeBytes: asset.bytes.byteLength, sha256: asset.hash ?? "", referencedBy: [],
    })),
    units: book.units.map((unit) => ({
      id: unit.id, bookId: book.id, sourcePath: unit.sourceName, relativePath: unit.sourceName,
      order: unit.order, title: unit.title, titleAnchor: unit.headings[0]?.id ?? null,
      rawHash: unit.contentHash, contentHash: unit.contentHash, sizeBytes: unit.markdown.length,
      markdown: unit.markdown,
      frontMatter: {
        present: false, raw: "", body: unit.markdown, bodyOffset: 0, data: {}, metadata: null,
        metadataStatus: "absent", verification: { status: "not_declared", declaredHash: null, computedHash: unit.contentHash, matches: null }, diagnostics: [],
      },
      headings: unit.headings.map((item, index) => ({
        id: item.id, level: Math.min(6, Math.max(1, item.level)) as 1 | 2 | 3 | 4 | 5 | 6,
        text: item.text, rawText: item.text, anchor: item.id, order: index,
        startOffset: 0, endOffset: 0, line: item.line, column: 1,
      })),
      chapters: [], resourceReferences: [],
      verificationStatus: book.version ? "verified" : "not_declared", diagnostics: [],
    })),
  }));
  const index = buildSearchIndex(dataBooks);
  return searchIndex(index, query, { limit: 60, matchesPerDocument: 2 }).hits.map((hit: ReaderSearchHit) => ({
    bookId: hit.bookId,
    bookTitle: hit.bookTitle,
    unitId: hit.unitId,
    unitTitle: hit.unitTitle,
    headingId: hit.headingAnchor ?? undefined,
    snippet: hit.snippet.text,
    score: hit.score,
  }));
}
