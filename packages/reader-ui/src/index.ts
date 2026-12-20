export { READER_BRAND_FAMILY, READER_BRAND_ICON_URL, READER_BRAND_NAME } from "./brand";
export { ReaderScreen, type ReaderScreenProps } from "./components/ReaderScreen";
export { LibraryScreen, type LibraryScreenProps } from "./components/LibraryScreen";
export { MarkdownContent, type MarkdownContentProps } from "./components/MarkdownContent";
export { normalizeReaderMarkdown } from "./markdown";
export { TocPanel, type TocPanelProps } from "./components/TocPanel";
export { SearchSheet, type SearchSheetProps } from "./components/SearchSheet";
export { BookmarksSheet, type BookmarksSheetProps } from "./components/BookmarksSheet";
export { SettingsSheet, type SettingsSheetProps } from "./components/SettingsSheet";
export { DiagnosticPanel, type DiagnosticPanelProps } from "./components/DiagnosticPanel";
export {
  SplashScreen,
  validateBundledSplashFont,
  type SplashScreenProps,
} from "./components/SplashScreen";

export {
  DEFAULT_READER_SETTINGS,
  type LibraryItem,
  type ReaderBookmark,
  type ReaderBookmarkDraft,
  type ReaderDocument,
  type ReaderDocumentChapter,
  type ReaderFontFamily,
  type ReaderHeading,
  type ReaderMermaidRenderer,
  type ReaderPosition,
  type ReaderSearchResult,
  type ReaderSettings,
  type ReaderTheme,
} from "./types";

export {
  READER_FONT_SIZE_MAX,
  READER_FONT_SIZE_MIN,
  READER_LINE_HEIGHT_MAX,
  READER_LINE_HEIGHT_MIN,
  READER_PAGE_MARGIN_MAX,
  READER_PAGE_MARGIN_MIN,
  READER_PARAGRAPH_SPACING_MAX,
  READER_PARAGRAPH_SPACING_MIN,
  extractHeadings,
  headingIndexAtLine,
  isSafeRelativeAssetPath,
  isSafeResolvedAssetUrl,
  normalizeReaderSettings,
  progressPercent,
  readerCssVariables,
  readerFontPercent,
  relativeDateLabel,
  searchMarkdown,
  slugifyHeading,
  stripInlineMarkdown,
} from "./core";
