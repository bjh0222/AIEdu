import { readerError } from "./errors";

export interface NormalizedReaderPath {
  readonly path: string;
  readonly segments: readonly string[];
  readonly fileName: string;
  readonly directory: string;
  readonly extension: string;
  readonly stem: string;
  readonly foldedKey: string;
}

export interface PathValidationOptions {
  readonly maxPathLength?: number;
}

const CONTROL_CHARACTERS = /[\u0000-\u001f\u007f-\u009f]/u;
const WINDOWS_RESERVED = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$/iu;
const CODE_EXTENSIONS = new Set([
  ".bat", ".c", ".cc", ".cjs", ".cmd", ".cpp", ".cs", ".css", ".dart", ".dll",
  ".dylib", ".exe", ".go", ".h", ".hpp", ".htm", ".html", ".java", ".js", ".jsx",
  ".kt", ".kts", ".mjs", ".php", ".ps1", ".py", ".rb", ".rs", ".sh", ".so",
  ".svelte", ".swift", ".ts", ".tsx", ".vue", ".wasm", ".xml",
]);
const SAFE_IMAGE_EXTENSIONS = new Set([
  ".avif", ".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp",
]);

function requireString(value: unknown, label: string): string {
  if (typeof value !== "string") {
    throw readerError("invalid_path", `${label} must be a string.`, {
      details: { valueType: typeof value },
    });
  }
  return value;
}

export function normalizeRelativePath(
  input: string,
  options: PathValidationOptions = {},
): NormalizedReaderPath {
  const raw = requireString(input, "Path");
  if (raw.length === 0) {
    throw readerError("invalid_path", "Path must not be empty.");
  }

  const maxPathLength = options.maxPathLength ?? 1_024;
  if (!Number.isSafeInteger(maxPathLength) || maxPathLength <= 0) {
    throw readerError("invalid_input", "maxPathLength must be a positive safe integer.");
  }
  if (raw.length > maxPathLength) {
    throw readerError("limit_exceeded", `Path exceeds the ${maxPathLength}-character limit.`, {
      path: raw,
      details: { limit: "maxPathLength", actual: raw.length, maximum: maxPathLength },
    });
  }

  if (CONTROL_CHARACTERS.test(raw)) {
    throw readerError("path_control_character", "Path contains a NUL or control character.", {
      path: raw,
    });
  }

  const portable = raw.replace(/\\/gu, "/");
  if (portable.startsWith("/") || portable.startsWith("//")) {
    throw readerError("absolute_path", "Absolute paths are not allowed.", { path: raw });
  }
  if (/^[a-z]:/iu.test(portable)) {
    throw readerError("absolute_path", "Drive-letter paths are not allowed.", { path: raw });
  }
  if (/^[a-z][a-z0-9+.-]*:/iu.test(portable)) {
    throw readerError("absolute_path", "URI-style paths are not allowed.", { path: raw });
  }

  const normalizedSegments: string[] = [];
  for (const segment of portable.split("/")) {
    if (segment === "" || segment === ".") {
      continue;
    }
    if (segment === "..") {
      throw readerError("path_traversal", "Parent-directory traversal is not allowed.", {
        path: raw,
      });
    }
    if (segment.includes(":")) {
      throw readerError("invalid_path", "Path segments must not contain a colon.", { path: raw });
    }
    if (segment.endsWith(".") || segment.endsWith(" ")) {
      throw readerError(
        "invalid_path",
        "Path segments must not end with a dot or space for cross-platform safety.",
        { path: raw },
      );
    }
    if (WINDOWS_RESERVED.test(segment)) {
      throw readerError("invalid_path", "Path uses a reserved Windows file name.", { path: raw });
    }
    const normalizedSegment = segment.normalize("NFC");
    if (normalizedSegment.length === 0) {
      throw readerError("invalid_path", "Path contains an empty normalized segment.", { path: raw });
    }
    normalizedSegments.push(normalizedSegment);
  }

  if (normalizedSegments.length === 0) {
    throw readerError("invalid_path", "Path does not contain a file name.", { path: raw });
  }

  const normalized = normalizedSegments.join("/");
  if (normalized.length > maxPathLength) {
    throw readerError("limit_exceeded", `Path exceeds the ${maxPathLength}-character limit.`, {
      path: raw,
      details: { limit: "maxPathLength", actual: normalized.length, maximum: maxPathLength },
    });
  }

  const fileName = normalizedSegments[normalizedSegments.length - 1];
  const dot = fileName.lastIndexOf(".");
  const extension = dot > 0 ? fileName.slice(dot).toLowerCase() : "";
  const stem = dot > 0 ? fileName.slice(0, dot) : fileName;

  return Object.freeze({
    path: normalized,
    segments: Object.freeze([...normalizedSegments]),
    fileName,
    directory: normalizedSegments.slice(0, -1).join("/"),
    extension,
    stem,
    foldedKey: normalizedSegments.map((segment) => segment.toLowerCase()).join("/"),
  });
}
export function validateRelativeAssetPath(
  input: string,
  options: PathValidationOptions = {},
): string {
  return normalizeRelativePath(input, options).path;
}

export function assertDistinctPaths(paths: readonly NormalizedReaderPath[]): void {
  const exact = new Map<string, string>();
  const folded = new Map<string, string>();

  for (const candidate of paths) {
    if (exact.has(candidate.path)) {
      throw readerError("duplicate_path", `Duplicate import path: ${candidate.path}.`, {
        path: candidate.path,
      });
    }
    exact.set(candidate.path, candidate.path);

    const foldedPrevious = folded.get(candidate.foldedKey);
    if (foldedPrevious !== undefined && foldedPrevious !== candidate.path) {
      throw readerError(
        "case_collision",
        `Paths differ only by case or Unicode normalization: ${foldedPrevious} and ${candidate.path}.`,
        {
          path: candidate.path,
          details: { firstPath: foldedPrevious, secondPath: candidate.path },
        },
      );
    }
    folded.set(candidate.foldedKey, candidate.path);
  }
}

export function isMarkdownPath(path: string): boolean {
  return /\.md$/iu.test(path);
}

export function isSafeImagePath(path: string): boolean {
  const dot = path.lastIndexOf(".");
  return dot >= 0 && SAFE_IMAGE_EXTENSIONS.has(path.slice(dot).toLowerCase());
}

export function isCodeLikePath(path: string): boolean {
  const dot = path.lastIndexOf(".");
  return dot >= 0 && CODE_EXTENSIONS.has(path.slice(dot).toLowerCase());
}

export function isHiddenFilePath(path: string): boolean {
  return path.split("/").some((segment) => segment.startsWith(".") || segment === "__MACOSX");
}

export function isExternalReference(target: string): boolean {
  const trimmed = target.trim();
  return (
    /^(?:https?:|data:|blob:|file:|ftp:|wss?:|mailto:|tel:)/iu.test(trimmed) ||
    trimmed.startsWith("//")
  );
}

export function splitReferenceTarget(target: string): {
  readonly path: string;
  readonly suffix: string;
} {
  const trimmed = target.trim();
  const hashIndex = trimmed.indexOf("#");
  const queryIndex = trimmed.indexOf("?");
  const cutCandidates = [hashIndex, queryIndex].filter((index) => index >= 0);
  const cut = cutCandidates.length === 0 ? trimmed.length : Math.min(...cutCandidates);
  return {
    path: trimmed.slice(0, cut),
    suffix: trimmed.slice(cut),
  };
}

export function decodeReferencePath(target: string): string {
  try {
    return decodeURIComponent(target);
  } catch {
    throw readerError("invalid_path", "Resource reference contains invalid percent encoding.", {
      path: target,
    });
  }
}

export function resolveRelativeAssetPath(
  fromMarkdownPath: string,
  target: string,
  options: PathValidationOptions = {},
): string | null {
  const parts = splitReferenceTarget(target);
  if (parts.path.length === 0) {
    return null;
  }

  const decoded = decodeReferencePath(parts.path);
  if (isExternalReference(decoded) || decoded.startsWith("/") || decoded.startsWith("\\")) {
    throw readerError("absolute_path", "External and absolute resource paths are blocked.", {
      path: target,
    });
  }

  const source = normalizeRelativePath(fromMarkdownPath, options);
  const asset = validateRelativeAssetPath(decoded, options);
  return source.directory.length === 0 ? asset : `${source.directory}/${asset}`;
}

export function safeFileStem(fileName: string): string {
  const dot = fileName.lastIndexOf(".");
  return dot > 0 ? fileName.slice(0, dot) : fileName;
}