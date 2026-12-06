import { materializeInputBytes } from "./bytes";
import { appendDiagnostic } from "./diagnostics";
import { readerError } from "./errors";
import { deterministicBookId } from "./ids";
import { assertWithinLimit, resolveReaderDataLimits } from "./limits";
import { parseMarkdownDocument } from "./markdown";
import { naturalSort } from "./natural";
import {
  assertDistinctPaths,
  isCodeLikePath,
  isHiddenFilePath,
  isMarkdownPath,
  normalizeRelativePath,
} from "./paths";
import { sha256Hex, sha256Text } from "./sha256";
import type {
  ReaderBook,
  ReaderDataLimits,
  ReaderDiagnostic,
  ReaderIgnoredFile,
  ReaderImportInput,
  ReaderImportMode,
  ReaderInputFile,
  ReaderLibrary,
  ReaderLibraryOptions,
  ReaderResource,
  ReaderUnit,
  ReaderVerificationStatus,
} from "./types";

interface PreparedMarkdown {
  readonly file: ReaderInputFile;
  readonly normalized: ReturnType<typeof normalizeRelativePath>;
  readonly bytes: Uint8Array;
  readonly rawHash: string;
}

interface PreparedResource {
  readonly file: ReaderInputFile;
  readonly normalized: ReturnType<typeof normalizeRelativePath>;
  readonly bytes: Uint8Array;
  readonly rawHash: string;
  readonly mediaType: string | null;
}

interface BookBlueprint {
  readonly identity: string;
  readonly sourcePath: string;
  readonly titleHint: string | null;
  readonly documents: readonly PreparedMarkdown[];
  readonly resources: readonly PreparedResource[];
}

function aggregateVerification(statuses: readonly ReaderVerificationStatus[]): ReaderVerificationStatus {
  if (statuses.length === 0) {
    return "not_declared";
  }
  const unique = new Set(statuses);
  if (unique.size === 1) {
    return statuses[0];
  }
  if (unique.has("unverified_import")) {
    return unique.has("verified") ? "partial" : "unverified_import";
  }
  if (unique.has("verified")) {
    return "partial";
  }
  return "not_declared";
}

function mediaTypeFromPath(path: string): string | null {
  const lower = path.toLowerCase();
  if (/\.(?:png)$/u.test(lower)) return "image/png";
  if (/\.(?:jpe?g)$/u.test(lower)) return "image/jpeg";
  if (/\.(?:gif)$/u.test(lower)) return "image/gif";
  if (/\.(?:webp)$/u.test(lower)) return "image/webp";
  if (/\.(?:avif)$/u.test(lower)) return "image/avif";
  if (/\.(?:bmp)$/u.test(lower)) return "image/bmp";
  if (/\.(?:svg)$/u.test(lower)) return "image/svg+xml";
  if (/\.(?:mp3)$/u.test(lower)) return "audio/mpeg";
  if (/\.(?:m4a)$/u.test(lower)) return "audio/mp4";
  if (/\.(?:mp4)$/u.test(lower)) return "video/mp4";
  if (/\.(?:webm)$/u.test(lower)) return "video/webm";
  return null;
}

function hashBookContent(units: readonly ReaderUnit[], resources: readonly ReaderResource[]): string {
  const unitLines = units
    .slice()
    .sort((left, right) => left.relativePath.localeCompare(right.relativePath, "en"))
    .map((unit) => `unit\0${unit.relativePath}\0${unit.rawHash}`);
  const resourceLines = resources
    .slice()
    .sort((left, right) => left.path.localeCompare(right.path, "en"))
    .map((resource) => `resource\0${resource.path}\0${resource.sha256}`);
  return sha256Text([...unitLines, ...resourceLines].join("\n"));
}

function validateInputFile(file: ReaderInputFile, maxPathLength: number): ReturnType<typeof normalizeRelativePath> {
  const normalized = normalizeRelativePath(file.path, { maxPathLength });
  if (file.entryType === "symlink" || file.symlinkTarget !== undefined) {
    throw readerError("symlink_rejected", "Symbolic links are not allowed in Reader imports.", {
      path: normalized.path,
      details: { symlinkTarget: file.symlinkTarget ?? null },
    });
  }
  if (file.entryType === "directory") {
    throw readerError("invalid_input", "Directory entries must be provided as files.", {
      path: normalized.path,
    });
  }
  return normalized;
}

function normalizeInput(
  input: ReaderImportInput | readonly ReaderInputFile[],
): { readonly files: readonly ReaderInputFile[]; readonly rootName: string | undefined } {
  if (Array.isArray(input)) {
    return { files: input as readonly ReaderInputFile[], rootName: undefined };
  }
  const objectInput = input as ReaderImportInput | null;
  if (
    objectInput === null ||
    typeof objectInput !== "object" ||
    !Array.isArray(objectInput.files)
  ) {
    throw readerError("invalid_input", "parseMarkdownLibrary expects files or an import input object.");
  }
  return { files: objectInput.files, rootName: objectInput.rootName };
}
function resolveImportMode(
  requested: ReaderImportMode,
  documents: readonly PreparedMarkdown[],
): Exclude<ReaderImportMode, "auto"> {
  if (requested === "single") {
    if (documents.length !== 1) {
      throw readerError("invalid_mode", "Single-file mode requires exactly one Markdown file.", {
        details: { markdownCount: documents.length },
      });
    }
    return "single";
  }
  if (requested !== "auto") {
    return requested;
  }
  if (documents.length === 1) {
    return documents[0].normalized.segments.length === 1 ? "single" : "library";
  }
  return documents.some((document) => document.normalized.segments.length > 1)
    ? "library"
    : "tutorial-folder";
}

function sortDocuments(documents: readonly PreparedMarkdown[]): PreparedMarkdown[] {
  return naturalSort(documents, (document) => document.normalized.path);
}

function makeBlueprints(
  mode: Exclude<ReaderImportMode, "auto">,
  documents: readonly PreparedMarkdown[],
  resources: readonly PreparedResource[],
  rootName: string | undefined,
): BookBlueprint[] {
  const orderedDocuments = sortDocuments(documents);

  if (mode === "single") {
    const document = orderedDocuments[0];
    return [
      {
        identity: document.normalized.path,
        sourcePath: document.normalized.path,
        titleHint: null,
        documents: [document],
        resources,
      },
    ];
  }

  if (mode === "files") {
    return orderedDocuments.map((document) => ({
      identity: document.normalized.path,
      sourcePath: document.normalized.path,
      titleHint: null,
      documents: [document],
      resources: resources.filter(
        (resource) =>
          resource.normalized.directory === document.normalized.directory ||
          (document.normalized.directory.length > 0 &&
            resource.normalized.path.startsWith(`${document.normalized.directory}/`)),
      ),
    }));
  }

  if (mode === "tutorial-folder") {
    const identity =
      rootName ?? `folder:${orderedDocuments.map((document) => document.normalized.path).join("|")}`;
    return [
      {
        identity,
        sourcePath: rootName ?? "",
        titleHint: rootName ?? null,
        documents: orderedDocuments,
        resources,
      },
    ];
  }

  const groupNames = [
    ...new Set(
      orderedDocuments
        .filter((document) => document.normalized.segments.length > 1)
        .map((document) => document.normalized.segments[0]),
    ),
  ].sort((left, right) => left.localeCompare(right, "en"));
  const groupSet = new Set(groupNames);
  const rootResources = resources.filter(
    (resource) => !groupSet.has(resource.normalized.segments[0]),
  );
  const blueprints: BookBlueprint[] = [];

  for (const groupName of groupNames) {
    blueprints.push({
      identity: `library:${groupName}`,
      sourcePath: groupName,
      titleHint: groupName,
      documents: orderedDocuments.filter(
        (document) => document.normalized.segments[0] === groupName,
      ),
      resources: resources.filter(
        (resource) => resource.normalized.segments[0] === groupName,
      ),
    });
  }

  for (const document of orderedDocuments.filter(
    (candidate) => candidate.normalized.segments.length === 1,
  )) {
    blueprints.push({
      identity: `library-root:${document.normalized.path}`,
      sourcePath: document.normalized.path,
      titleHint: null,
      documents: [document],
      resources: rootResources,
    });
  }

  return blueprints.sort((left, right) => {
    const bySource = left.sourcePath.localeCompare(right.sourcePath, "en");
    if (bySource !== 0) return bySource;
    return left.identity.localeCompare(right.identity, "en");
  });
}

function makeBook(
  blueprint: BookBlueprint,
  limits: ReaderDataLimits,
  libraryDiagnostics: ReaderDiagnostic[],
): ReaderBook {
  const bookId = deterministicBookId(blueprint.identity);
  const units = blueprint.documents.map((document, index) =>
    parseMarkdownDocument(
      {
        path: document.normalized.path,
        content: document.bytes,
        ...(document.file.mediaType === undefined ? {} : { mediaType: document.file.mediaType }),
      },
      {
        bookId,
        order: index + 1,
        resources: blueprint.resources.map((resource) => ({
          path: resource.normalized.path,
          content: resource.bytes,
          ...(resource.file.mediaType === undefined ? {} : { mediaType: resource.file.mediaType }),
        })),
        limits,
      },
    ),
  );

  const referencedBy = new Map<string, Set<string>>();
  for (const unit of units) {
    for (const reference of unit.resourceReferences) {
      if (reference.status !== "available" || reference.resolvedPath === null) {
        continue;
      }
      const set = referencedBy.get(reference.resolvedPath) ?? new Set<string>();
      set.add(unit.id);
      referencedBy.set(reference.resolvedPath, set);
    }
  }

  const bookResources: ReaderResource[] = blueprint.resources.map((resource) =>
    Object.freeze({
      path: resource.normalized.path,
      mediaType: resource.mediaType,
      sizeBytes: resource.bytes.byteLength,
      sha256: resource.rawHash,
      referencedBy: Object.freeze([...(referencedBy.get(resource.normalized.path) ?? [])].sort()),
    }),
  );
  const diagnostics: ReaderDiagnostic[] = [];
  for (const unit of units) {
    for (const diagnostic of unit.diagnostics) {
      appendDiagnostic(diagnostics, diagnostic, limits);
    }
  }

  const verificationStatus = aggregateVerification(units.map((unit) => unit.verificationStatus));
  const title = blueprint.titleHint ?? units[0]?.title ?? blueprint.sourcePath ?? "Markdown";
  const contentHash = hashBookContent(units, bookResources);

  for (const diagnostic of diagnostics) {
    appendDiagnostic(libraryDiagnostics, diagnostic, limits);
  }

  return Object.freeze({
    id: bookId,
    title,
    sourcePath: blueprint.sourcePath,
    contentHash,
    units: Object.freeze(units),
    resources: Object.freeze(bookResources),
    verificationStatus,
    diagnostics: Object.freeze(diagnostics),
  });
}
export function parseMarkdownLibrary(
  input: ReaderImportInput | readonly ReaderInputFile[],
  options: ReaderLibraryOptions = {},
): ReaderLibrary {
  const limits = resolveReaderDataLimits(options.limits);
  const normalizedInput = normalizeInput(input);
  assertWithinLimit("maxFiles", normalizedInput.files.length, limits.maxFiles);

  const normalizedFiles = normalizedInput.files.map((file) => ({
    file,
    normalized: validateInputFile(file, limits.maxPathLength),
  }));
  assertDistinctPaths(normalizedFiles.map((entry) => entry.normalized));

  const documents: PreparedMarkdown[] = [];
  const resources: PreparedResource[] = [];
  const ignoredFiles: ReaderIgnoredFile[] = [];
  let totalMarkdownBytes = 0;
  let totalResourceBytes = 0;
  let totalInputBytes = 0;

  for (const entry of normalizedFiles) {
    const path = entry.normalized.path;
    if (isHiddenFilePath(path)) {
      ignoredFiles.push({ path, reason: "hidden_file" });
      continue;
    }
    if (!isMarkdownPath(path) && isCodeLikePath(path)) {
      ignoredFiles.push({ path, reason: "code_file" });
      continue;
    }

    let bytes: Uint8Array;
    try {
      bytes = materializeInputBytes(entry.file.content);
    } catch (error) {
      if (error && typeof error === "object" && "code" in error && error.code === "invalid_utf8") {
        throw readerError("invalid_utf8", "Input string contains invalid UTF-16 surrogates.", {
          path,
          cause: error,
        });
      }
      throw error;
    }

    totalInputBytes += bytes.byteLength;
    assertWithinLimit("maxTotalInputBytes", totalInputBytes, limits.maxTotalInputBytes, path);

    if (isMarkdownPath(path)) {
      assertWithinLimit("maxMarkdownFileBytes", bytes.byteLength, limits.maxMarkdownFileBytes, path);
      totalMarkdownBytes += bytes.byteLength;
      assertWithinLimit(
        "maxTotalMarkdownBytes",
        totalMarkdownBytes,
        limits.maxTotalMarkdownBytes,
        path,
      );
      documents.push({
        file: entry.file,
        normalized: entry.normalized,
        bytes,
        rawHash: sha256Hex(bytes),
      });
    } else {
      assertWithinLimit("maxResourceFileBytes", bytes.byteLength, limits.maxResourceFileBytes, path);
      totalResourceBytes += bytes.byteLength;
      assertWithinLimit(
        "maxTotalResourceBytes",
        totalResourceBytes,
        limits.maxTotalResourceBytes,
        path,
      );
      resources.push({
        file: entry.file,
        normalized: entry.normalized,
        bytes,
        rawHash: sha256Hex(bytes),
        mediaType: entry.file.mediaType ?? mediaTypeFromPath(path),
      });
    }
  }

  if (ignoredFiles.length > limits.maxIgnoredFiles) {
    throw readerError(
      "limit_exceeded",
      `Import exceeds the ${limits.maxIgnoredFiles}-ignored-file limit.`,
      {
        details: {
          limit: "maxIgnoredFiles",
          actual: ignoredFiles.length,
          maximum: limits.maxIgnoredFiles,
        },
      },
    );
  }
  assertWithinLimit("maxMarkdownFiles", documents.length, limits.maxMarkdownFiles);
  if (documents.length === 0) {
    throw readerError("no_markdown", "The selected import contains no .md documents.");
  }

  const requestedMode = options.mode ?? "auto";
  const validModes: readonly ReaderImportMode[] = [
    "auto",
    "single",
    "tutorial-folder",
    "library",
    "files",
  ];
  if (!validModes.includes(requestedMode)) {
    throw readerError("invalid_mode", `Unsupported import mode: ${String(requestedMode)}.`);
  }

  const mode = resolveImportMode(requestedMode, documents);
  const rootName = options.rootName ?? normalizedInput.rootName;
  const blueprints = makeBlueprints(mode, documents, resources, rootName);
  assertWithinLimit("maxBooks", blueprints.length, limits.maxBooks);
  if (blueprints.length === 0) {
    throw readerError("no_markdown", "No Markdown books could be recognized.");
  }

  const libraryDiagnostics: ReaderDiagnostic[] = [];
  const books = blueprints.map((blueprint) => makeBook(blueprint, limits, libraryDiagnostics));
  const verificationStatus = aggregateVerification(
    books.map((book) => book.verificationStatus),
  );
  const contentHash = sha256Text(
    books
      .map((book) => `${book.id}\0${book.contentHash}`)
      .sort((left, right) => left.localeCompare(right, "en"))
      .join("\n"),
  );
  const allUnits = books.flatMap((book) => book.units);
  const missingResourceCount = allUnits.reduce(
    (count, unit) =>
      count + unit.resourceReferences.filter((reference) => reference.status === "missing").length,
    0,
  );
  const chapterCount = allUnits.reduce((count, unit) => count + unit.chapters.length, 0);

  return Object.freeze({
    schemaVersion: "aiedu.reader.library.v1",
    name: rootName ?? (mode === "single" ? books[0].title : "Reader Library"),
    contentHash,
    books: Object.freeze(books),
    ignoredFiles: Object.freeze(ignoredFiles),
    verificationStatus,
    diagnostics: Object.freeze(libraryDiagnostics),
    stats: Object.freeze({
      bookCount: books.length,
      unitCount: allUnits.length,
      chapterCount,
      resourceCount: books.reduce((count, book) => count + book.resources.length, 0),
      missingResourceCount,
      ignoredFileCount: ignoredFiles.length,
      totalMarkdownBytes,
      totalResourceBytes,
    }),
  });
}