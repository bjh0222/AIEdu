export type * from "./types";

export { ReaderDataError, readerError } from "./errors";
export type { ReaderDataErrorCode, ReaderDataErrorOptions } from "./errors";
export { DEFAULT_READER_DATA_LIMITS, resolveReaderDataLimits } from "./limits";
export { decodeUtf8Strict } from "./utf8";
export { encodeUtf8, materializeInputBytes } from "./bytes";
export { sha256Hex, sha256Text, sha256Text as computeMarkdownContentHash } from "./sha256";
export { naturalCompare, naturalSort } from "./natural";
export {
  normalizeRelativePath,
  validateRelativeAssetPath,
  assertDistinctPaths,
  isMarkdownPath,
  isSafeImagePath,
  isCodeLikePath,
  isExternalReference,
  resolveRelativeAssetPath,
} from "./paths";
export type { NormalizedReaderPath, PathValidationOptions } from "./paths";
export { parseFrontMatter } from "./frontmatter";
export { extractMarkdownHeadings, slugifyHeading } from "./headings";
export { parseMarkdownDocument, splitMarkdownUnits } from "./markdown";
export { parseMarkdownLibrary } from "./library";
export { buildSearchIndex, searchIndex } from "./search";
export { extractResourceReferences } from "./resources";
export type { ExtractResourceReferencesOptions } from "./resources";