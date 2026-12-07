import { readerError } from "./errors";
import type { ReaderDataLimits } from "./types";

export const DEFAULT_READER_DATA_LIMITS: ReaderDataLimits = Object.freeze({
  maxFiles: 5_000,
  maxBooks: 1_000,
  maxMarkdownFiles: 1_000,
  maxMarkdownFileBytes: 8 * 1024 * 1024,
  maxTotalMarkdownBytes: 64 * 1024 * 1024,
  maxResourceFileBytes: 24 * 1024 * 1024,
  maxTotalResourceBytes: 256 * 1024 * 1024,
  maxTotalInputBytes: 320 * 1024 * 1024,
  maxPathLength: 1_024,
  maxHeadingsPerDocument: 10_000,
  maxHeadingTextLength: 2_048,
  maxResourceReferencesPerDocument: 20_000,
  maxSearchDocuments: 50_000,
  maxSearchDocumentChars: 16 * 1024 * 1024,
  maxSearchResults: 200,
  maxSearchQueryLength: 256,
  maxSnippetChars: 320,
  maxDiagnostics: 10_000,
  maxIgnoredFiles: 10_000,
});

const INTEGER_LIMIT_KEYS = Object.keys(DEFAULT_READER_DATA_LIMITS) as Array<
  keyof ReaderDataLimits
>;

export function resolveReaderDataLimits(
  overrides: Partial<ReaderDataLimits> | undefined,
): ReaderDataLimits {
  const merged: ReaderDataLimits = {
    ...DEFAULT_READER_DATA_LIMITS,
    ...(overrides ?? {}),
  };

  for (const key of INTEGER_LIMIT_KEYS) {
    const value = merged[key];
    if (!Number.isSafeInteger(value) || value <= 0) {
      throw readerError(
        "invalid_input",
        `Reader data limit "${key}" must be a positive safe integer.`,
        { details: { limit: key, value } },
      );
    }
  }

  return Object.freeze(merged);
}

export function assertWithinLimit(
  name: keyof ReaderDataLimits,
  actual: number,
  limit: number,
  path?: string,
): void {
  if (actual <= limit) {
    return;
  }

  throw readerError(
    "limit_exceeded",
    `Reader data limit "${name}" was exceeded: ${actual} > ${limit}.`,
    {
      path,
      details: { limit: name, actual, maximum: limit },
    },
  );
}