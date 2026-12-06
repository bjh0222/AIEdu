export type ReaderDiagnosticSeverity = "info" | "warning" | "error";

export interface ReaderDiagnostic {
  code: string;
  severity: ReaderDiagnosticSeverity;
  message: string;
  path?: string;
  startOffset?: number;
  line?: number;
  column?: number;
  details?: Readonly<Record<string, unknown>>;
}

export type ReaderMetadataStatus = "absent" | "valid" | "invalid";
export type ReaderVerificationStatus =
  | "not_declared"
  | "verified"
  | "unverified_import"
  | "partial";

export interface ReaderFrontMatterMetadata {
  readonly schema: "aiedu.reader.markdown.v1";
  readonly taskId: string | null;
  readonly artifactId: string | null;
  readonly versionId: string | null;
  readonly version: number | null;
  readonly contentHash: string | null;
  readonly sourceContentHash: string | null;
  readonly qualityScope: string | null;
  readonly deliveryStatus: string | null;
}

export interface ReaderHashVerification {
  readonly status: ReaderVerificationStatus;
  readonly declaredHash: string | null;
  readonly computedHash: string;
  readonly matches: boolean | null;
}

export interface ReaderFrontMatterResult {
  readonly present: boolean;
  readonly raw: string;
  readonly body: string;
  /** UTF-16 offset in the original source where the body starts. */
  readonly bodyOffset: number;
  readonly data: Readonly<Record<string, unknown>>;
  readonly metadata: ReaderFrontMatterMetadata | null;
  readonly metadataStatus: ReaderMetadataStatus;
  readonly verification: ReaderHashVerification;
  readonly diagnostics: readonly ReaderDiagnostic[];
}

export type ReaderHeadingLevel = 1 | 2 | 3 | 4 | 5 | 6;

export interface ReaderHeading {
  readonly id: string;
  readonly level: ReaderHeadingLevel;
  readonly text: string;
  readonly rawText: string;
  readonly anchor: string;
  readonly order: number;
  /** UTF-16 offset in the parsed Markdown body. */
  readonly startOffset: number;
  /** Exclusive UTF-16 end offset of the heading line or setext underline. */
  readonly endOffset: number;
  readonly line: number;
  readonly column: number;
}

export interface ReaderChapter {
  readonly id: string;
  readonly title: string;
  readonly anchor: string | null;
  readonly order: number;
  readonly startOffset: number;
  readonly endOffset: number;
  readonly markdown: string;
  readonly headings: readonly ReaderHeading[];
}

export type ReaderResourceReferenceKind = "image" | "attachment";
export type ReaderResourceReferenceStatus =
  | "available"
  | "missing"
  | "external_blocked"
  | "unsafe_path_blocked"
  | "unsupported_type";

export interface ReaderResourceReference {
  readonly id: string;
  readonly kind: ReaderResourceReferenceKind;
  readonly rawTarget: string;
  readonly alt: string;
  readonly resolvedPath: string | null;
  readonly status: ReaderResourceReferenceStatus;
  readonly startOffset: number;
  readonly endOffset: number;
  readonly line: number;
  readonly column: number;
}

export interface ReaderResource {
  readonly path: string;
  readonly mediaType: string | null;
  readonly sizeBytes: number;
  readonly sha256: string;
  readonly referencedBy: readonly string[];
}

export interface ReaderUnit {
  readonly id: string;
  readonly bookId: string;
  readonly sourcePath: string;
  readonly relativePath: string;
  readonly order: number;
  readonly title: string;
  readonly titleAnchor: string | null;
  /** SHA-256 of the exact source bytes, including an optional BOM/front matter. */
  readonly rawHash: string;
  /** SHA-256 of the decoded Markdown body after optional front matter removal. */
  readonly contentHash: string;
  readonly sizeBytes: number;
  readonly markdown: string;
  readonly frontMatter: ReaderFrontMatterResult;
  readonly headings: readonly ReaderHeading[];
  readonly chapters: readonly ReaderChapter[];
  readonly resourceReferences: readonly ReaderResourceReference[];
  readonly verificationStatus: ReaderVerificationStatus;
  readonly diagnostics: readonly ReaderDiagnostic[];
}

export interface ReaderBook {
  readonly id: string;
  readonly title: string;
  readonly sourcePath: string;
  readonly contentHash: string;
  readonly units: readonly ReaderUnit[];
  readonly resources: readonly ReaderResource[];
  readonly verificationStatus: ReaderVerificationStatus;
  readonly diagnostics: readonly ReaderDiagnostic[];
}

export interface ReaderIgnoredFile {
  readonly path: string;
  readonly reason: "code_file" | "hidden_file" | "unsupported_file";
}

export interface ReaderLibraryStats {
  readonly bookCount: number;
  readonly unitCount: number;
  readonly chapterCount: number;
  readonly resourceCount: number;
  readonly missingResourceCount: number;
  readonly ignoredFileCount: number;
  readonly totalMarkdownBytes: number;
  readonly totalResourceBytes: number;
}

export interface ReaderLibrary {
  readonly schemaVersion: "aiedu.reader.library.v1";
  readonly name: string;
  readonly contentHash: string;
  readonly books: readonly ReaderBook[];
  readonly ignoredFiles: readonly ReaderIgnoredFile[];
  readonly verificationStatus: ReaderVerificationStatus;
  readonly diagnostics: readonly ReaderDiagnostic[];
  readonly stats: ReaderLibraryStats;
}

export type ReaderInputContent = string | Uint8Array | ArrayBuffer;

export interface ReaderInputFile {
  /** Path relative to the user-selected import root. POSIX and backslash forms are accepted. */
  readonly path: string;
  readonly content: ReaderInputContent;
  readonly mediaType?: string;
  readonly entryType?: "file" | "symlink" | "directory";
  readonly symlinkTarget?: string;
}

export interface ReaderImportInput {
  readonly files: readonly ReaderInputFile[];
  readonly rootName?: string;
}

export type ReaderImportMode =
  | "auto"
  | "single"
  | "tutorial-folder"
  | "library"
  | "files";

export interface ReaderDataLimits {
  readonly maxFiles: number;
  readonly maxBooks: number;
  readonly maxMarkdownFiles: number;
  readonly maxMarkdownFileBytes: number;
  readonly maxTotalMarkdownBytes: number;
  readonly maxResourceFileBytes: number;
  readonly maxTotalResourceBytes: number;
  readonly maxTotalInputBytes: number;
  readonly maxPathLength: number;
  readonly maxHeadingsPerDocument: number;
  readonly maxHeadingTextLength: number;
  readonly maxResourceReferencesPerDocument: number;
  readonly maxSearchDocuments: number;
  readonly maxSearchDocumentChars: number;
  readonly maxSearchResults: number;
  readonly maxSearchQueryLength: number;
  readonly maxSnippetChars: number;
  readonly maxDiagnostics: number;
  readonly maxIgnoredFiles: number;
}

export interface ReaderFrontMatterOptions {
  readonly limits?: Partial<ReaderDataLimits>;
}

export interface ReaderHeadingOptions {
  readonly maxHeadings?: number;
  readonly maxHeadingTextLength?: number;
}

export interface ReaderDocumentOptions {
  readonly resources?: readonly ReaderInputFile[];
  readonly bookId?: string;
  readonly order?: number;
  readonly limits?: Partial<ReaderDataLimits>;
}

export interface ReaderLibraryOptions {
  readonly mode?: ReaderImportMode;
  readonly rootName?: string;
  readonly limits?: Partial<ReaderDataLimits>;
}

export interface ReaderBuildSearchIndexOptions {
  readonly limits?: Partial<ReaderDataLimits>;
}

export interface ReaderSearchOptions {
  readonly limit?: number;
  readonly matchesPerDocument?: number;
  readonly contextChars?: number;
  readonly caseSensitive?: boolean;
  readonly bookIds?: readonly string[];
}

export interface ReaderSearchDocumentHeading {
  readonly anchor: string;
  readonly title: string;
  readonly startOffset: number;
  readonly line: number;
  readonly column: number;
}

export interface ReaderSearchDocument {
  readonly id: string;
  readonly bookId: string;
  readonly bookTitle: string;
  readonly unitId: string;
  readonly unitTitle: string;
  readonly unitPath: string;
  readonly title: string;
  readonly titleAnchor: string | null;
  readonly body: string;
  readonly headings: readonly ReaderSearchDocumentHeading[];
}

export interface ReaderSearchIndex {
  readonly schemaVersion: "aiedu.reader.search-index.v1";
  readonly sourceContentHash: string;
  readonly documents: readonly ReaderSearchDocument[];
  readonly stats: {
    readonly bookCount: number;
    readonly unitCount: number;
    readonly documentCount: number;
    readonly characterCount: number;
  };
  readonly limits: {
    readonly maxResults: number;
    readonly maxQueryLength: number;
    readonly maxSnippetChars: number;
  };
}

export type ReaderSearchHitKind = "title" | "heading" | "body";

export interface ReaderSearchSnippet {
  readonly text: string;
  /** UTF-16 offset of the hit within `text`. */
  readonly matchStart: number;
  /** Exclusive UTF-16 offset of the hit within `text`. */
  readonly matchEnd: number;
  readonly truncatedStart: boolean;
  readonly truncatedEnd: boolean;
}

export interface ReaderSearchHit {
  readonly bookId: string;
  readonly bookTitle: string;
  readonly unitId: string;
  readonly unitTitle: string;
  readonly unitPath: string;
  readonly kind: ReaderSearchHitKind;
  readonly headingAnchor: string | null;
  readonly headingTitle: string | null;
  /** UTF-16 offset in the unit Markdown; null for title-only hits. */
  readonly startOffset: number | null;
  readonly endOffset: number | null;
  readonly line: number | null;
  readonly column: number | null;
  readonly snippet: ReaderSearchSnippet;
  readonly score: number;
}

export interface ReaderSearchResult {
  readonly query: string;
  readonly hits: readonly ReaderSearchHit[];
  readonly totalMatches: number;
  readonly truncated: boolean;
}
export interface ReaderSplitMarkdownOptions extends ReaderHeadingOptions {
  readonly headingLevel?: ReaderHeadingLevel;
  readonly fallbackTitle?: string;
}

export interface ReaderMarkdownSlice {
  readonly id: string;
  readonly title: string;
  readonly anchor: string | null;
  readonly order: number;
  readonly startOffset: number;
  readonly endOffset: number;
  readonly markdown: string;
  readonly headings: readonly ReaderHeading[];
}