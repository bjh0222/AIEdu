import { createElement, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  DiagnosticPanel,
  LibraryScreen,
  ReaderScreen,
  SettingsSheet,
  SplashScreen,
  type LibraryItem,
  type ReaderBookmark,
  type ReaderBookmarkDraft,
  type ReaderDocument,
  type ReaderPosition,
  type ReaderSettings,
  type ReaderTheme,
} from "@aiedu/reader-ui";
import { useReader } from "./app/useReader";
import { ReaderAssetUrls, type ReaderAsset } from "./lib/assets";
import { parseImportedLibrary, searchImportedLibrary } from "./lib/data-adapter";
import type { ReaderBook, ReaderBookmark as StoredBookmark, ReaderMaterial } from "./lib/model";
import { onSystemBack } from "./lib/platform";
import type { ReaderPreferences } from "./lib/reader-state";
import { decideBackAction, type BackDecisionState } from "./lib/back-stack";
import { ReaderSyncSheet } from "./ReaderSyncSheet";

const dataAdapter = { parse: parseImportedLibrary, search: searchImportedLibrary };
let mermaidQueue: Promise<typeof import("mermaid")> | null = null;

function themeFor(preferences: ReaderPreferences): ReaderTheme {
  if (preferences.theme === "ink") return "night";
  return preferences.theme as ReaderTheme;
}

function uiSettings(preferences: ReaderPreferences): ReaderSettings {
  return {
    fontSize: preferences.fontSize,
    lineHeight: preferences.lineHeight,
    paragraphSpacing: preferences.paragraphSpacing,
    pageMargin: preferences.horizontalMargin,
    fontFamily: preferences.font,
    theme: themeFor(preferences),
  };
}

async function renderMermaid(source: string, theme: ReaderTheme) {
  const [{ default: mermaid }, { default: DOMPurify }] = await Promise.all([
    mermaidQueue ??= import("mermaid"),
    import("dompurify"),
  ]);
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    htmlLabels: false,
    theme: theme === "night" ? "dark" : "neutral",
    fontFamily: "Noto Serif SC, Source Han Serif SC, serif",
  });
  const id = `reader-mermaid-${crypto.randomUUID()}`;
  const { svg } = await mermaid.render(id, source);
  const clean = DOMPurify.sanitize(svg, {
    USE_PROFILES: { svg: true, svgFilters: true },
    ADD_TAGS: ["style"],
  });
  return createElement("div", {
    className: "reader-mermaid-diagram",
    dangerouslySetInnerHTML: { __html: clean },
  });
}

function toReaderDocument(book: ReaderBook, unitId: string | undefined): ReaderDocument {
  const unit = book.units.find((item) => item.id === unitId) ?? book.units[0];
  const status = book.version?.deliveryStatus;
  const version = book.version?.version;
  return {
    id: unit?.id ?? book.id,
    title: unit?.title ?? book.title,
    subtitle: unit?.title,
    markdown: unit?.markdown ?? "",
    collection: book.version?.artifactId ? undefined : book.rootName,
    versionLabel: version ? `v${version}` : undefined,
    statusLabel: book.version?.history ? "历史版本" : status === "final" ? "当前版本" : undefined,
    chapters: book.units.map((item) => ({
      id: item.id,
      title: item.title,
      markdown: item.markdown,
      headings: item.headings,
    })),
    activeChapterId: unit?.id,
  };
}

function unitBookmarkToUi(bookmark: StoredBookmark): ReaderBookmark {
  return {
    id: bookmark.id,
    headingId: bookmark.headingId ?? "",
    label: bookmark.label,
    progress: bookmark.scrollRatio,
    createdAt: bookmark.createdAt,
  };
}

function App() {
  const reader = useReader(dataAdapter);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [diagnosticOpen, setDiagnosticOpen] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const assetRegistry = useRef(new ReaderAssetUrls());
  const activeAssetKey = useRef("");
  const [readerPosition, setReaderPosition] = useState<ReaderPosition>({ progress: 0, headingId: null, scrollTop: 0 });
  const [externalLink, setExternalLink] = useState("");
  const [pendingRemove, setPendingRemove] = useState<LibraryItem | null>(null);
  const [syncOpen, setSyncOpen] = useState(false);
  const [exportTarget, setExportTarget] = useState<LibraryItem | null>(null);
  const [activeMaterial, setActiveMaterial] = useState<ReaderMaterial | null>(null);
  const [librarySearchFocused, setLibrarySearchFocused] = useState(false);
  const [libraryImportMenuOpen, setLibraryImportMenuOpen] = useState(false);
  const [readerLayerOpen, setReaderLayerOpen] = useState(false);
  const readerBackHandler = useRef<(() => boolean) | null>(null);
  const readerRef = useRef(reader);
  const backStateRef = useRef<BackDecisionState | null>(null);
  readerRef.current = reader;
  backStateRef.current = {
    externalLink: Boolean(externalLink),
    pendingRemove: Boolean(pendingRemove),
    importMenuOpen: libraryImportMenuOpen,
    activeMaterial: Boolean(activeMaterial),
    exportOpen: Boolean(exportTarget),
    syncOpen,
    settingsOpen,
    diagnosticOpen,
    readerLayerOpen,
    readerScreen: reader.screen === "reader",
    librarySearchFocused,
    librarySearch: searchInput,
  };

  const readerSettings = useMemo(() => uiSettings(reader.preferences), [reader.preferences]);
  const mermaidRenderer = useMemo(
    () => (source: string) => renderMermaid(source, readerSettings.theme),
    [readerSettings.theme],
  );

  useEffect(() => () => assetRegistry.current.clear(), []);

  useEffect(() => {
    const assets = reader.activeBook?.assets ?? [];
    if (!reader.activeBook || !assets.length) {
      assetRegistry.current.clear();
      activeAssetKey.current = "";
      return;
    }
    const key = `${reader.activeBook.id}:${reader.activeUnit?.id ?? ""}`;
    if (key === activeAssetKey.current) return;
    activeAssetKey.current = key;
    assetRegistry.current.register(assets as ReaderAsset[]);
  }, [reader.activeBook, reader.activeUnit?.id]);

  useEffect(() => {
    if (!reader.activeBook) return;
    const saved = reader.progress;
    const savedRatio = saved && saved.unitId === reader.activeUnit?.id ? saved.scrollRatio : 0;
    setReaderPosition({ progress: savedRatio, headingId: null, scrollTop: savedRatio });
  }, [reader.activeBook?.id, reader.activeUnit?.id]);

  useEffect(() => {
    let disposed = false;
    let dispose = () => {};
    void onSystemBack(() => {
      const state = backStateRef.current;
      if (!state) return false;
      const action = decideBackAction(state);
      switch (action) {
        case "close-external-link": setExternalLink(""); return true;
        case "close-remove": setPendingRemove(null); return true;
        case "close-import-menu": setLibraryImportMenuOpen(false); return true;
        case "close-material": setActiveMaterial(null); return true;
        case "close-export": setExportTarget(null); return true;
        case "close-sync": setSyncOpen(false); return true;
        case "close-settings": setSettingsOpen(false); return true;
        case "close-diagnostic": setDiagnosticOpen(false); return true;
        case "close-reader-layer":
          if (readerBackHandler.current?.()) return true;
          readerRef.current.closeReader();
          return true;
        case "navigate-library": readerRef.current.closeReader(); return true;
        case "dismiss-search-focus":
          if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
          setLibrarySearchFocused(false);
          return true;
        case "clear-search": setSearchInput(""); return true;
        case "exit": return false;
      }
    }).then((cleanup) => {
      if (disposed) cleanup();
      else dispose = cleanup;
    });
    return () => {
      disposed = true;
      dispose();
    };
  }, []);

  useEffect(() => {
    if (!reader.message) return;
    const timer = window.setTimeout(reader.clearMessage, 2600);
    return () => window.clearTimeout(timer);
  }, [reader.message, reader.clearMessage]);

  const handleReaderBackHandlerReady = useCallback((handler: (() => boolean) | null) => {
    readerBackHandler.current = handler;
  }, []);

  const handleReaderBackLayerChange = useCallback((open: boolean) => {
    setReaderLayerOpen(open);
  }, []);

  const libraryItems = useMemo<LibraryItem[]>(() => reader.books.map((book) => ({
    id: book.id,
    title: book.title,
    subtitle: `${book.units.length} 章`,
    excerpt: book.units[0]?.title,
    progress: reader.progressByBook[book.id]?.scrollRatio,
    lastOpenedAt: reader.progressByBook[book.id]?.updatedAt,
    updatedAt: book.importedAt,
    versionLabel: book.version?.version ? `v${book.version.version}` : undefined,
    status: book.remoteMissing ? "cached" : "ready",
  })), [reader.books, reader.progressByBook]);

  const handleOpen = useCallback((item: LibraryItem) => {
    setLibraryImportMenuOpen(false);
    const book = reader.books.find((candidate) => candidate.id === item.id);
    if (book) setReaderPosition({ progress: 0, headingId: null, scrollTop: 0 });
    void reader.openBook(item.id);
  }, [reader]);

  const handleSettingsChange = useCallback((next: ReaderSettings) => {
    reader.updatePreferences({
      ...reader.preferences,
      fontSize: next.fontSize,
      lineHeight: next.lineHeight,
      paragraphSpacing: next.paragraphSpacing,
      horizontalMargin: next.pageMargin,
      font: next.fontFamily,
      theme: next.theme === "night" ? "ink" : next.theme,
    });
  }, [reader]);

  const handlePositionChange = useCallback((position: ReaderPosition) => {
    setReaderPosition(position);
    if (reader.activeUnit) reader.persistProgress(reader.activeUnit.id, position.progress);
  }, [reader]);

  const handleAddBookmark = useCallback((draft: ReaderBookmarkDraft) => {
    void reader.addCurrentBookmark(draft.label, draft.progress, draft.headingId || undefined);
  }, [reader]);

  const handleBookmarkOpen = useCallback((bookmark: ReaderBookmark) => {
    const stored = reader.bookmarks.find((item) => item.id === bookmark.id);
    if (stored && stored.unitId !== reader.activeUnit?.id) reader.selectUnit(stored.unitId);
    setReaderPosition({
      progress: stored?.scrollRatio ?? bookmark.progress,
      headingId: stored?.headingId ?? bookmark.headingId ?? null,
      scrollTop: stored?.scrollRatio ?? bookmark.progress,
    });
  }, [reader.activeUnit?.id, reader.bookmarks, reader.selectUnit]);

  const handleChapterSelect = useCallback((chapterId: string, headingId?: string) => {
    if (chapterId !== reader.activeUnit?.id) {
      reader.selectUnit(chapterId);
    }
    const unit = reader.activeBook?.units.find((item) => item.id === chapterId);
    const heading = headingId
      ? unit?.headings.find((item) => item.id === headingId)
      : undefined;
    setReaderPosition({
      progress: 0,
      headingId: heading?.id ?? null,
      scrollTop: 0,
    });
  }, [reader.activeBook, reader.activeUnit?.id, reader.selectUnit]);

  const handleBookmarkRemove = useCallback((bookmark: ReaderBookmark) => {
    void reader.deleteBookmark(bookmark.id);
  }, [reader]);

  if (reader.fatalError) {
    return <main className="reader-fatal" role="alert"><h1>Reader</h1><p>{reader.fatalError}</p><button type="button" onClick={() => location.reload()}>重新打开</button></main>;
  }

  return (
    <>
      <SplashScreen enabled={reader.ready} />
      {!reader.ready ? <div className="reader-boot" /> : reader.screen === "library" ? (
        <LibraryScreen
          items={libraryItems}
          search={searchInput}
          onSearchChange={setSearchInput}
          onSearchFocusChange={setLibrarySearchFocused}
          importMenuOpen={libraryImportMenuOpen}
          onImportMenuOpenChange={setLibraryImportMenuOpen}
          onOpen={handleOpen}
          onImport={() => void reader.importMarkdown()}
          onImportFolder={() => void reader.importFolder()}
          onExport={(item) => { setLibraryImportMenuOpen(false); setExportTarget(item); }}
          onRemove={(item) => { setLibraryImportMenuOpen(false); setPendingRemove(item); }}
          onSettings={() => setSettingsOpen(true)}
          busy={reader.importing}
          message={reader.message}
          theme={themeFor(reader.preferences)}
        />
      ) : reader.activeBook ? (
        <ReaderScreen
          document={toReaderDocument(reader.activeBook, reader.activeUnit?.id)}
          settings={readerSettings}
          onSettingsChange={handleSettingsChange}
          keepAwake={reader.preferences.keepAwake}
          onKeepAwakeChange={(keepAwake) => reader.updatePreferences({ ...reader.preferences, keepAwake })}
          initialPosition={readerPosition}
          onPositionChange={handlePositionChange}
          onBack={reader.closeReader}
          bookmarks={reader.bookmarks.map(unitBookmarkToUi)}
          onAddBookmark={handleAddBookmark}
          onRemoveBookmark={handleBookmarkRemove}
          onBookmarkOpen={handleBookmarkOpen}
          onChapterSelect={handleChapterSelect}
          onPreviousChapter={reader.previousUnit}
          onNextChapter={reader.nextUnit}
          previousChapterLabel={reader.activeUnitIndex > 0 ? reader.activeBook.units[reader.activeUnitIndex - 1]?.title : undefined}
          nextChapterLabel={reader.activeUnitIndex >= 0 && reader.activeUnitIndex < reader.activeBook.units.length - 1 ? reader.activeBook.units[reader.activeUnitIndex + 1]?.title : undefined}
          resolveAssetUrl={(source) => assetRegistry.current.resolve(source)}
          onExternalLink={setExternalLink}
          onBackHandlerReady={handleReaderBackHandlerReady}
          onBackLayerChange={handleReaderBackLayerChange}
          mermaidRenderer={mermaidRenderer}
        />
      ) : null}
      {exportTarget ? (
        <div className="aiedu-reader reader-dialog-backdrop" data-theme={readerSettings.theme} role="presentation" onMouseDown={() => setExportTarget(null)}>
          <section className="reader-export-sheet" role="dialog" aria-modal="true" aria-labelledby="reader-export-title" onMouseDown={(event) => event.stopPropagation()}>
            <header>
              <div><small>{exportTarget.title}</small><h2 id="reader-export-title">导出</h2></div>
              <button type="button" className="reader-icon-button" onClick={() => setExportTarget(null)} aria-label="关闭导出">×</button>
            </header>
            <div className="reader-export-formats">
              <button type="button" className="reader-export-format" onClick={() => { const id = exportTarget.id; setExportTarget(null); void reader.exportBook(id, "markdown"); }}>
                <strong>导出为 Markdown</strong>
                <span>仅保留文字；标题、表格、公式和代码按 Markdown 保存。</span>
              </button>
              <button type="button" className="reader-export-format" onClick={() => { const id = exportTarget.id; setExportTarget(null); void reader.exportBook(id, "pdf"); }}>
                <strong>导出为 PDF</strong>
                <span>A4 文字型 PDF，可搜索、可复制。</span>
              </button>
            </div>
          </section>
        </div>
      ) : null}      <div className="aiedu-reader reader-app-overlays" data-theme={readerSettings.theme}>
        <SettingsSheet
          open={settingsOpen}
          settings={readerSettings}
          onChange={handleSettingsChange}
          onClose={() => setSettingsOpen(false)}
          onOpenDiagnostics={() => { setSettingsOpen(false); setDiagnosticOpen(true); }}
          onOpenSync={() => { setSettingsOpen(false); setSyncOpen(true); }}
          syncSummary={reader.syncState?.status.configured
            ? `${reader.syncState.status.deviceName || "已配对设备"}${reader.syncState.online ? "" : " · 离线可用"}`
            : "配对电脑，获取已有教程和资料"}
          keepAwake={reader.preferences.keepAwake}
          onKeepAwakeChange={(keepAwake) => reader.updatePreferences({ ...reader.preferences, keepAwake })}
          className="reader-app-settings"
        />
        <ReaderSyncSheet
          open={syncOpen}
          state={reader.syncState}
          materials={reader.materials}
          syncing={reader.syncing}
          onClose={() => setSyncOpen(false)}
          onPair={reader.pairDevice}
          onSync={reader.syncNow}
          onLogout={reader.logoutDevice}
          onMaterialOpen={(material) => { setSyncOpen(false); setActiveMaterial(material); }}
        />
      </div>
      <DiagnosticPanel open={diagnosticOpen} onClose={() => setDiagnosticOpen(false)} theme={themeFor(reader.preferences)} />
      {activeMaterial ? (
        <div className="aiedu-reader reader-dialog-backdrop" data-theme={readerSettings.theme} role="presentation" onMouseDown={() => setActiveMaterial(null)}>
          <section className="reader-material-view" role="dialog" aria-modal="true" aria-labelledby="reader-material-title" onMouseDown={(event) => event.stopPropagation()}>
            <header><div><small>{activeMaterial.taskTitle}</small><h2 id="reader-material-title">{activeMaterial.filename}</h2></div><button type="button" className="reader-icon-button" onClick={() => setActiveMaterial(null)} aria-label="关闭资料">×</button></header>
            <p>{activeMaterial.integrity === "verified" ? "内容已校验" : activeMaterial.integrity === "unverified" ? "内容未验证" : "当前显示本地缓存"}</p>
            <pre>{activeMaterial.text || "暂无可离线读取的文本"}</pre>
          </section>
        </div>
      ) : null}
      {pendingRemove ? (
        <div className="aiedu-reader reader-dialog-backdrop" data-theme={readerSettings.theme} role="presentation" onMouseDown={() => setPendingRemove(null)}>
          <div className="reader-link-dialog" role="alertdialog" aria-modal="true" aria-labelledby="reader-remove-title" onMouseDown={(event) => event.stopPropagation()}>
            <p id="reader-remove-title">删除《{pendingRemove.title}》？</p>
            <p>书签和阅读进度也会删除。</p>
            <div>
              <button type="button" onClick={() => setPendingRemove(null)}>取消</button>
              <button type="button" onClick={() => { const id = pendingRemove.id; setPendingRemove(null); void reader.removeBook(id); }}>删除</button>
            </div>
          </div>
        </div>
      ) : null}
      {externalLink ? (
        <div className="aiedu-reader reader-dialog-backdrop" data-theme={readerSettings.theme} role="presentation" onMouseDown={() => setExternalLink("")}>
          <div className="reader-link-dialog" role="dialog" aria-modal="true" aria-label="打开外部链接" onMouseDown={(event) => event.stopPropagation()}>
            <p>是否打开此链接？</p>
            <code>{externalLink}</code>
            <div><button type="button" onClick={() => setExternalLink("")}>取消</button><a href={externalLink} target="_blank" rel="noreferrer" onClick={() => setExternalLink("")}>打开</a></div>
          </div>
        </div>
      ) : null}
    </>
  );
}

export default App;
