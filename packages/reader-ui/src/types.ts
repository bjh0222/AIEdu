import type { ReactNode } from "react";

export type ReaderTheme = "paper" | "sepia" | "night" | "system";
export type ReaderFontFamily = "serif" | "sans";

export interface ReaderSettings {
  /** Body font size in CSS pixels. 18 is 100%; 36 is 200%. */
  fontSize: number;
  /** Multiplier applied to the body font size. */
  lineHeight: number;
  /** Paragraph gap in em units. */
  paragraphSpacing: number;
  /** Horizontal page inset in CSS pixels. */
  pageMargin: number;
  fontFamily: ReaderFontFamily;
  theme: ReaderTheme;
}

export const DEFAULT_READER_SETTINGS: Readonly<ReaderSettings> = Object.freeze({
  fontSize: 18,
  lineHeight: 1.72,
  paragraphSpacing: 0.9,
  pageMargin: 24,
  fontFamily: "serif",
  theme: "paper",
});

export interface ReaderHeading {
  id: string;
  text: string;
  level: number;
  line: number;
}

/** A chapter/unit entry used by the whole-tutorial table of contents. */
export interface ReaderDocumentChapter {
  id: string;
  title: string;
  markdown: string;
  headings?: ReaderHeading[];
}

export interface ReaderDocument {
  id: string;
  title: string;
  markdown: string;
  subtitle?: string;
  collection?: string;
  versionLabel?: string;
  statusLabel?: string;
  qualityLabel?: string;
  /** When present, the TOC spans every chapter in the tutorial. */
  chapters?: ReaderDocumentChapter[];
  /** Stable id of the chapter currently rendered in the reader. */
  activeChapterId?: string;
}

export interface ReaderPosition {
  /** A value from 0 to 1. */
  progress: number;
  headingId: string | null;
  scrollTop: number;
}

export interface ReaderBookmark {
  id: string;
  headingId: string;
  label: string;
  excerpt?: string;
  /** A value from 0 to 1. */
  progress: number;
  createdAt?: string;
}

export interface ReaderBookmarkDraft {
  headingId: string;
  label: string;
  excerpt: string;
  /** A value from 0 to 1. */
  progress: number;
}

export interface ReaderSearchResult {
  id: string;
  headingId: string;
  headingText: string;
  snippet: string;
  line: number;
}

export interface LibraryItem {
  id: string;
  title: string;
  subtitle?: string;
  excerpt?: string;
  /** A value from 0 to 1. */
  progress?: number;
  lastOpenedAt?: string | number;
  updatedAt?: string | number;
  status?: "ready" | "draft" | "missing" | "error" | "cached";
  versionLabel?: string;
}

export interface ReaderMaterialItem {
  id: string;
  title: string;
  subtitle?: string;
  status?: string;
  integrity?: string;
  updatedAt?: string;
}

export interface ReaderMermaidRenderer {
  (source: string): ReactNode | Promise<ReactNode>;
}
