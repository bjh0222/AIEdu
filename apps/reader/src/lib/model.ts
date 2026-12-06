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
  qualityScope?: string;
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