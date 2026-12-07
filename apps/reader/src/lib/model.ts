export type ReaderHeading = {
  id: string;
  text: string;
  level: number;
  line: number;
};

export type ReaderUnit = {
  id: string;
  title: string;
  order: number;
  sourceName: string;
  markdown: string;
  headings: ReaderHeading[];
  contentHash: string;
};

export type ReaderVersionMeta = {
  schema: "aiedu.reader.markdown.v1";
  taskId?: string;
  artifactId?: string;
  versionId?: string;
  version?: number;
  contentHash?: string;
  sourceContentHash?: string;
  qualityHash?: string;
  qualityScope?: string;
  qualityStatus?: string;
  calibrationStatus?: string;
  professionalCertification?: boolean;
  deliveryStatus?: string;
  history?: boolean;
};

export type ReaderWarning = {
  code: string;
  message: string;
  path?: string;
};

export type ReaderBook = {
  id: string;
  title: string;
  subtitle?: string;
  rootName: string;
  importedAt: string;
  contentHash: string;
  units: ReaderUnit[];
  assets: Array<{ path: string; mime: string; bytes: Uint8Array; hash?: string }>;
  version?: ReaderVersionMeta;
  source?: "local" | "sync";
  remoteArtifactId?: string;
  remoteUpdatedAt?: string;
  remoteMissing?: boolean;
  warnings: ReaderWarning[];
  sourceFiles: string[];
};

export type ImportedTextFile = {
  path: string;
  bytes: Uint8Array;
  lastModified?: number;
};

export type LibraryParser = (files: readonly ImportedTextFile[]) => Promise<ReaderBook[]>;

export type ReaderBookmark = {
  id: string;
  bookId: string;
  unitId: string;
  headingId?: string;
  label: string;
  scrollRatio: number;
  createdAt: string;
};

export type ReaderMaterial = {
  id: string;
  goalId: string;
  taskTitle: string;
  kind: string;
  filename: string;
  ext: string;
  contentType: string;
  size: number;
  status: string;
  extractStatus: string;
  errorMessage: string;
  charCount: number;
  sourceCharCount: number;
  sha256: string;
  extractedSha256: string;
  note: string;
  createdAt: string;
  updatedAt: string;
  text?: string;
  integrity?: string;
  rawBytes?: Uint8Array;
  rawMime?: string;
  contentIntegrity?: string;
  remoteMissing?: boolean;
};
