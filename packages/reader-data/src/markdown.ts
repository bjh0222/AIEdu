import { materializeInputBytes } from "./bytes";
import { appendDiagnostic } from "./diagnostics";
import { ReaderDataError, readerError } from "./errors";
import { parseFrontMatter } from "./frontmatter";
import { extractMarkdownHeadings } from "./headings";
import { deterministicBookId, deterministicChapterId, deterministicUnitId } from "./ids";
import { assertWithinLimit, resolveReaderDataLimits } from "./limits";
import {
  assertDistinctPaths,
  isMarkdownPath,
  normalizeRelativePath,
  safeFileStem,
} from "./paths";
import { extractResourceReferences } from "./resources";
import { sha256Hex } from "./sha256";
import { decodeUtf8Strict } from "./utf8";
import type {
  ReaderChapter,
  ReaderDiagnostic,
  ReaderDocumentOptions,
  ReaderHeading,
  ReaderInputFile,
  ReaderMarkdownSlice,
  ReaderResourceReference,
  ReaderSplitMarkdownOptions,
  ReaderUnit,
} from "./types";

function validateSymlinkInput(file: ReaderInputFile, normalizedPath: string): void {
  if (file.entryType === "symlink" || file.symlinkTarget !== undefined) {
    throw readerError("symlink_rejected", "Symbolic links are not allowed in Reader imports.", {
      path: normalizedPath,
      details: { symlinkTarget: file.symlinkTarget ?? null },
    });
  }
  if (file.entryType === "directory") {
    throw readerError("invalid_input", "Directory entries must be provided as files.", {
      path: normalizedPath,
    });
  }
}

function frontMatterTitle(data: Readonly<Record<string, unknown>>): string | null {
  const value = data.title;
  return typeof value === "string" && value.trim().length > 0 ? value.trim() : null;
}

function buildChapters(
  markdown: string,
  unitId: string,
  unitTitle: string,
  titleAnchor: string | null,
  headings: readonly ReaderHeading[],
): ReaderChapter[] {
  const chapterHeadings = headings.filter((heading) => heading.level === 2);
  if (chapterHeadings.length === 0) {
    return [
      Object.freeze({
        id: deterministicChapterId(unitId, 1, titleAnchor),
        title: unitTitle,
        anchor: titleAnchor,
        order: 1,
        startOffset: 0,
        endOffset: markdown.length,
        markdown,
        headings: Object.freeze([...headings]),
      }),
    ];
  }

  return chapterHeadings.map((heading, index) => {
    const startOffset = heading.startOffset;
    const endOffset =
      index + 1 < chapterHeadings.length
        ? chapterHeadings[index + 1].startOffset
        : markdown.length;
    return Object.freeze({
      id: deterministicChapterId(unitId, index + 1, heading.anchor),
      title: heading.text,
      anchor: heading.anchor,
      order: index + 1,
      startOffset,
      endOffset,
      markdown: markdown.slice(startOffset, endOffset),
      headings: Object.freeze(
        headings.filter(
          (candidate) =>
            candidate.level >= 2 &&
            candidate.startOffset >= startOffset &&
            candidate.startOffset < endOffset,
        ),
      ),
    });
  });
}

function resourceDiagnostic(
  reference: ReaderResourceReference,
  sourcePath: string,
): ReaderDiagnostic | null {
  const base = {
    path: sourcePath,
    startOffset: reference.startOffset,
    line: reference.line,
    column: reference.column,
    details: {
      referenceId: reference.id,
      target: reference.rawTarget,
      resolvedPath: reference.resolvedPath,
    },
  } as const;

  switch (reference.status) {
    case "available":
      return null;
    case "missing":
      return {
        ...base,
        code: "resource_missing",
        severity: "warning",
        message: `Referenced local resource is missing: ${reference.rawTarget}`,
      };
    case "external_blocked":
      return {
        ...base,
        code: "resource_external_blocked",
        severity: "warning",
        message: `External resource is blocked: ${reference.rawTarget}`,
      };
    case "unsafe_path_blocked":
      return {
        ...base,
        code: "resource_path_blocked",
        severity: "warning",
        message: `Unsafe resource path is blocked: ${reference.rawTarget}`,
      };
    case "unsupported_type":
      return {
        ...base,
        code: "resource_type_blocked",
        severity: "warning",
        message: `Resource type is not safe for offline reading: ${reference.rawTarget}`,
      };
  }
}
export function parseMarkdownDocument(
  input: ReaderInputFile,
  options: ReaderDocumentOptions = {},
): ReaderUnit {
  const limits = resolveReaderDataLimits(options.limits);
  const normalized = normalizeRelativePath(input.path, { maxPathLength: limits.maxPathLength });
  validateSymlinkInput(input, normalized.path);

  if (!isMarkdownPath(normalized.path)) {
    throw readerError("invalid_input", "parseMarkdownDocument accepts .md files only.", {
      path: normalized.path,
    });
  }

  const bytes = materializeInputBytes(input.content);
  assertWithinLimit("maxMarkdownFileBytes", bytes.byteLength, limits.maxMarkdownFileBytes, normalized.path);
  const rawHash = sha256Hex(bytes);

  let source: string;
  try {
    source = decodeUtf8Strict(bytes);
  } catch (error) {
    if (error instanceof ReaderDataError && error.code === "invalid_utf8") {
      throw readerError("invalid_utf8", error.message, {
        path: normalized.path,
        details: error.details,
        cause: error,
      });
    }
    throw error;
  }

  const frontMatter = parseFrontMatter(source, { limits });
  const markdown = frontMatter.body;
  const diagnostics: ReaderDiagnostic[] = [];
  for (const diagnostic of frontMatter.diagnostics) {
    appendDiagnostic(diagnostics, { ...diagnostic, path: normalized.path }, limits);
  }

  let headings: ReaderHeading[];
  try {
    headings = extractMarkdownHeadings(markdown, {
      maxHeadings: limits.maxHeadingsPerDocument,
      maxHeadingTextLength: limits.maxHeadingTextLength,
    });
  } catch (error) {
    if (error instanceof ReaderDataError) {
      throw readerError(error.code, error.message, {
        path: normalized.path,
        details: error.details,
        cause: error,
      });
    }
    throw error;
  }

  if (headings.length === 0) {
    appendDiagnostic(
      diagnostics,
      {
        code: "document_has_no_headings",
        severity: "info",
        message: "Document has no Markdown headings; filename is used as the title.",
        path: normalized.path,
      },
      limits,
    );
  }

  const resourcePaths = [];
  for (const resource of options.resources ?? []) {
    const resourcePath = normalizeRelativePath(resource.path, {
      maxPathLength: limits.maxPathLength,
    });
    validateSymlinkInput(resource, resourcePath.path);
    resourcePaths.push(resourcePath);
  }
  assertDistinctPaths(resourcePaths);
  const availablePaths = new Set(resourcePaths.map((resourcePath) => resourcePath.path));

  let resourceReferences: ReaderResourceReference[];
  try {
    resourceReferences = extractResourceReferences(markdown, {
      markdownPath: normalized.path,
      availablePaths,
      maxReferences: limits.maxResourceReferencesPerDocument,
      maxPathLength: limits.maxPathLength,
    });
  } catch (error) {
    if (error instanceof ReaderDataError) {
      throw readerError(error.code, error.message, {
        path: normalized.path,
        details: error.details,
        cause: error,
      });
    }
    throw error;
  }

  for (const reference of resourceReferences) {
    const diagnostic = resourceDiagnostic(reference, normalized.path);
    if (diagnostic !== null) {
      appendDiagnostic(diagnostics, diagnostic, limits);
    }
  }

  const declaredTitle = frontMatterTitle(frontMatter.data);
  const firstH1 = headings.find((heading) => heading.level === 1) ?? null;
  const title = declaredTitle ?? firstH1?.text ?? safeFileStem(normalized.fileName);
  if (title.length > limits.maxHeadingTextLength) {
    throw readerError(
      "limit_exceeded",
      `Document title exceeds the ${limits.maxHeadingTextLength}-character limit.`,
      {
        path: normalized.path,
        details: {
          limit: "maxHeadingTextLength",
          actual: title.length,
          maximum: limits.maxHeadingTextLength,
        },
      },
    );
  }

  const bookId = options.bookId ?? deterministicBookId(normalized.path);
  const unitId = deterministicUnitId(bookId, normalized.path);
  const order = options.order ?? 1;
  if (!Number.isSafeInteger(order) || order <= 0) {
    throw readerError("invalid_input", "Document order must be a positive safe integer.");
  }

  const titleAnchor = firstH1?.anchor ?? null;
  const chapters = buildChapters(markdown, unitId, title, titleAnchor, headings);
  const verificationStatus =
    frontMatter.verification.status === "verified"
      ? "verified"
      : frontMatter.verification.status === "unverified_import"
        ? "unverified_import"
        : "not_declared";

  return Object.freeze({
    id: unitId,
    bookId,
    sourcePath: normalized.path,
    relativePath: normalized.path,
    order,
    title,
    titleAnchor,
    rawHash,
    contentHash: frontMatter.verification.computedHash,
    sizeBytes: bytes.byteLength,
    markdown,
    frontMatter,
    headings: Object.freeze(headings),
    chapters: Object.freeze(chapters),
    resourceReferences: Object.freeze(resourceReferences),
    verificationStatus,
    diagnostics: Object.freeze(diagnostics),
  });
}
/**
 * Splits a Markdown body into navigation slices at a chosen heading level. A non-whitespace
 * preamble is retained as its own slice. If no matching heading exists, the whole body is returned.
 */
export function splitMarkdownUnits(
  markdown: string,
  options: ReaderSplitMarkdownOptions = {},
): ReaderMarkdownSlice[] {
  if (typeof markdown !== "string") {
    throw readerError("invalid_input", "splitMarkdownUnits expects a string.");
  }
  const level = options.headingLevel ?? 1;
  if (!Number.isSafeInteger(level) || level < 1 || level > 6) {
    throw readerError("invalid_input", "headingLevel must be between 1 and 6.");
  }
  const headings = extractMarkdownHeadings(markdown, options);
  const boundaries = headings.filter((heading) => heading.level === level);
  const fallbackTitle = options.fallbackTitle?.trim() || "Markdown";
  const slices: ReaderMarkdownSlice[] = [];

  const appendSlice = (
    title: string,
    anchor: string | null,
    startOffset: number,
    endOffset: number,
  ): void => {
    const order = slices.length + 1;
    slices.push(
      Object.freeze({
        id: `markdown-slice-${order}`,
        title,
        anchor,
        order,
        startOffset,
        endOffset,
        markdown: markdown.slice(startOffset, endOffset),
        headings: Object.freeze(
          headings.filter(
            (heading) => heading.startOffset >= startOffset && heading.startOffset < endOffset,
          ),
        ),
      }),
    );
  };

  if (boundaries.length === 0) {
    appendSlice(fallbackTitle, null, 0, markdown.length);
    return slices;
  }

  const firstStart = boundaries[0].startOffset;
  if (markdown.slice(0, firstStart).trim().length > 0) {
    appendSlice(fallbackTitle, null, 0, firstStart);
  }

  for (let index = 0; index < boundaries.length; index += 1) {
    const heading = boundaries[index];
    const endOffset = index + 1 < boundaries.length ? boundaries[index + 1].startOffset : markdown.length;
    appendSlice(heading.text, heading.anchor, heading.startOffset, endOffset);
  }
  return slices;
}