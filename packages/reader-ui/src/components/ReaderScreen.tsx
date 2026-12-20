import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent as ReactMouseEvent,
} from "react";
import {
  extractHeadings,
  headingIndexAtLine,
  normalizeReaderSettings,
  progressPercent,
  readerCssVariables,
  searchMarkdown,
} from "../core";
import type {
  ReaderBookmark,
  ReaderBookmarkDraft,
  ReaderDocument,
  ReaderMermaidRenderer,
  ReaderPosition,
  ReaderSearchResult,
  ReaderSettings,
} from "../types";
import { DEFAULT_READER_SETTINGS } from "../types";
import { BookmarksSheet } from "./BookmarksSheet";
import { DiagnosticPanel } from "./DiagnosticPanel";
import { MarkdownContent } from "./MarkdownContent";
import { SearchSheet } from "./SearchSheet";
import { SettingsSheet } from "./SettingsSheet";
import { TocPanel } from "./TocPanel";
import { ReaderIcon, type ReaderIconName } from "./icons";

type LayoutMode = "mobile" | "tablet" | "expanded";
type PanelName = "toc" | "bookmarks" | "settings";
type OverlayPanelName = PanelName | "search";

export interface ReaderScreenProps {
  document: ReaderDocument;
  settings?: ReaderSettings;
  defaultSettings?: Partial<ReaderSettings>;
  onSettingsChange?: (settings: ReaderSettings) => void;
  keepAwake?: boolean;
  onKeepAwakeChange?: (enabled: boolean) => void;
  initialPosition?: Partial<ReaderPosition>;
  onPositionChange?: (position: ReaderPosition) => void;
  onBack?: () => void;
  bookmarks?: ReaderBookmark[];
  onAddBookmark?: (draft: ReaderBookmarkDraft) => void;
  onRemoveBookmark?: (bookmark: ReaderBookmark) => void;
  onBookmarkOpen?: (bookmark: ReaderBookmark) => void;
  onChapterSelect?: (chapterId: string, headingId?: string) => void;
  onPreviousChapter?: () => void;
  onNextChapter?: () => void;
  previousChapterLabel?: string;
  nextChapterLabel?: string;
  resolveAssetUrl?: (source: string) => string | undefined | null;
  onExternalLink?: (href: string) => void;
  onBackHandlerReady?: (handler: (() => boolean) | null) => void;
  onBackLayerChange?: (open: boolean) => void;
  mermaidRenderer?: ReaderMermaidRenderer;
  initialChromeVisible?: boolean;
  className?: string;
  ariaLabel?: string;
}

function readLayout(): LayoutMode {
  if (typeof window === "undefined") return "mobile";
  const width = window.innerWidth;
  const height = window.innerHeight;
  if (height < 480) return "mobile";
  if (width >= 840 && height >= 560 && width >= height * 1.12) return "expanded";
  if (width >= 600) return "tablet";
  return "mobile";
}

function useLayoutMode(): LayoutMode {
  const [layout, setLayout] = useState<LayoutMode>(() => readLayout());
  useEffect(() => {
    const update = () => setLayout(readLayout());
    window.addEventListener("resize", update);
    window.addEventListener("orientationchange", update);
    const visualViewport = window.visualViewport;
    visualViewport?.addEventListener("resize", update);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("orientationchange", update);
      visualViewport?.removeEventListener("resize", update);
    };
  }, []);
  return layout;
}

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
}

function headingElement(root: HTMLElement | null, id: string | null | undefined): HTMLElement | null {
  if (!root || !id) return null;
  return Array.from(root.querySelectorAll<HTMLElement>("[data-reader-heading-id]"))
    .find((element) => element.dataset.readerHeadingId === id) ?? null;
}

function currentExcerpt(root: HTMLElement | null, heading: { id: string; text: string } | null): string {
  if (!root) return heading?.text ?? "";
  const headingNode = headingElement(root, heading?.id);
  const pieces: string[] = [];
  let node = headingNode?.nextElementSibling ?? root.querySelector<HTMLElement>(".reader-prose p");
  while (node && pieces.join(" ").length < 180) {
    if (node.matches?.("[data-reader-heading]")) break;
    const text = node.textContent?.replace(/\s+/g, " ").trim();
    if (text) pieces.push(text);
    node = node.nextElementSibling;
  }
  return (pieces.join(" ").trim() || heading?.text || "").slice(0, 180);
}

function RailButton({ icon, label, active, onClick }: {
  icon: ReaderIconName;
  label: string;
  active?: boolean;
  onClick: () => void;
}) {
  return (
    <button type="button" className="reader-rail-button" data-active={active ? "true" : "false"} aria-pressed={active} onClick={onClick}>
      <ReaderIcon name={icon} size={21} />
      <span>{label}</span>
    </button>
  );
}

export function ReaderScreen({
  document,
  settings,
  defaultSettings,
  onSettingsChange,
  keepAwake,
  onKeepAwakeChange,
  initialPosition,
  onPositionChange,
  onBack,
  bookmarks = [],
  onAddBookmark,
  onRemoveBookmark,
  onBookmarkOpen,
  onChapterSelect,
  onPreviousChapter,
  onNextChapter,
  previousChapterLabel,
  nextChapterLabel,
  resolveAssetUrl,
  onExternalLink,
  onBackHandlerReady,
  onBackLayerChange,
  mermaidRenderer,
  initialChromeVisible = true,
  className = "",
  ariaLabel,
}: ReaderScreenProps) {
  const layout = useLayoutMode();
  const headings = useMemo(() => extractHeadings(document.markdown), [document.markdown]);
  const bookChapters = useMemo(() => {
    if (!document.chapters || document.chapters.length <= 1) return undefined;
    return document.chapters.map((chapter) => ({
      ...chapter,
      headings: chapter.headings?.length ? chapter.headings : extractHeadings(chapter.markdown),
    }));
  }, [document.chapters]);
  const [internalSettings, setInternalSettings] = useState<ReaderSettings>(() =>
    normalizeReaderSettings({ ...DEFAULT_READER_SETTINGS, ...defaultSettings, ...settings }),
  );
  const effectiveSettings = useMemo(
    () => settings ? normalizeReaderSettings({ ...DEFAULT_READER_SETTINGS, ...settings }) : internalSettings,
    [internalSettings, settings],
  );
  const [chromeVisible, setChromeVisible] = useState(initialChromeVisible);
  const [overlayPanel, setOverlayPanel] = useState<OverlayPanelName | null>(null);
  const [auxPanel, setAuxPanel] = useState<PanelName | null>("toc");
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [highlightQuery, setHighlightQuery] = useState("");
  const [activeHeadingId, setActiveHeadingId] = useState<string | null>(initialPosition?.headingId ?? headings[0]?.id ?? null);
  const [scrollProgress, setScrollProgress] = useState(initialPosition?.progress ?? 0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const scrollFrameRef = useRef<number | null>(null);
  const highlightTimerRef = useRef<number | null>(null);
  const pointerSelectionRef = useRef(false);
  const lastLayoutRef = useRef<LayoutMode | null>(null);

  const searchResults = useMemo(() => searchMarkdown(document.markdown, searchQuery), [document.markdown, searchQuery]);
  const chapterHeadings = useMemo(() => {
    const firstLevel = headings.filter((heading) => heading.level === 1);
    if (firstLevel.length > 1) return firstLevel;
    const secondLevel = headings.filter((heading) => heading.level === 2);
    return secondLevel.length > 1 ? secondLevel : [];
  }, [headings]);
  const activeHeadingIndex = useMemo(() => {
    const line = headings.find((heading) => heading.id === activeHeadingId)?.line ?? 0;
    return headingIndexAtLine(chapterHeadings, line);
  }, [activeHeadingId, chapterHeadings, headings]);
  const currentHeading = useMemo(
    () => headings.find((heading) => heading.id === activeHeadingId) ?? null,
    [activeHeadingId, headings],
  );
  const currentDraft = useMemo<ReaderBookmarkDraft>(() => {
    const headingId = activeHeadingId ?? headings[0]?.id ?? "top";
    return {
      headingId,
      label: currentHeading?.text ?? document.title,
      excerpt: currentExcerpt(scrollRef.current, currentHeading),
      progress: scrollProgress,
    };
  }, [activeHeadingId, currentHeading, document.title, headings, scrollProgress]);
  const currentBookmark = bookmarks.find((bookmark) => bookmark.headingId === currentDraft.headingId);

  const reportPosition = useCallback(() => {
    const root = scrollRef.current;
    if (!root) return;
    const maxScroll = Math.max(0, root.scrollHeight - root.clientHeight);
    const progress = maxScroll > 0 ? Math.min(1, Math.max(0, root.scrollTop / maxScroll)) : 0;
    const rootTop = root.getBoundingClientRect().top;
    const threshold = rootTop + Math.min(180, Math.max(72, root.clientHeight * 0.28));
    let nextHeadingId = headings[0]?.id ?? null;
    let geometryObserved = false;
    for (const heading of headings) {
      const element = headingElement(root, heading.id);
      if (!element) continue;
      const bounds = element.getBoundingClientRect();
      if (bounds.height > 0) geometryObserved = true;
      if (bounds.top <= threshold) nextHeadingId = heading.id;
    }
    if (!geometryObserved) nextHeadingId = headings[0]?.id ?? null;
    setScrollProgress(progress);
    setActiveHeadingId((current) => current === nextHeadingId ? current : nextHeadingId);
    onPositionChange?.({ progress, headingId: nextHeadingId, scrollTop: root.scrollTop });
  }, [headings, onPositionChange]);

  const schedulePositionReport = useCallback(() => {
    if (scrollFrameRef.current !== null) return;
    scrollFrameRef.current = window.requestAnimationFrame(() => {
      scrollFrameRef.current = null;
      reportPosition();
    });
  }, [reportPosition]);

  const scrollToHeading = useCallback((headingId: string, behavior?: ScrollBehavior) => {
    const root = scrollRef.current;
    const target = headingElement(root, headingId);
    if (!root || !target) return;
    const top = root.scrollTop + target.getBoundingClientRect().top - root.getBoundingClientRect().top - 20;
    const resolvedBehavior = behavior ?? (prefersReducedMotion() ? "auto" : "smooth");
    if (typeof root.scrollTo === "function") {
      try {
        root.scrollTo({ top: Math.max(0, top), behavior: resolvedBehavior });
      } catch {
        root.scrollTop = Math.max(0, top);
      }
    } else {
      root.scrollTop = Math.max(0, top);
    }
    setActiveHeadingId(headingId);
  }, []);

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      const root = scrollRef.current;
      if (!root) return;
      if (typeof initialPosition?.scrollTop === "number" && initialPosition.scrollTop > 0) {
        root.scrollTop = initialPosition.scrollTop;
      } else if (initialPosition?.headingId) {
        scrollToHeading(initialPosition.headingId, "auto");
      } else if (typeof initialPosition?.progress === "number" && initialPosition.progress > 0) {
        root.scrollTop = Math.max(0, (root.scrollHeight - root.clientHeight) * initialPosition.progress);
      }
      reportPosition();
    });
    return () => window.cancelAnimationFrame(frame);
    // Restore only when the document changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [document.id]);

  useEffect(() => {
    return () => {
      if (scrollFrameRef.current !== null) window.cancelAnimationFrame(scrollFrameRef.current);
      if (highlightTimerRef.current !== null) window.clearTimeout(highlightTimerRef.current);
    };
  }, []);

  useEffect(() => {
    const previous = lastLayoutRef.current;
    if (previous && previous !== layout) {
      if (layout === "expanded" && overlayPanel && overlayPanel !== "search") {
        setAuxPanel(overlayPanel);
        setOverlayPanel(null);
      } else if (previous === "expanded" && layout !== "expanded" && auxPanel) {
        setOverlayPanel(auxPanel);
        setAuxPanel(null);
      }
    }
    lastLayoutRef.current = layout;
  }, [auxPanel, layout, overlayPanel]);

  useEffect(() => {
    if (overlayPanel || diagnosticsOpen || layout === "expanded") return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setAuxPanel(null);
    };
    window.document.addEventListener("keydown", handleKeyDown);
    return () => window.document.removeEventListener("keydown", handleKeyDown);
  }, [diagnosticsOpen, layout, overlayPanel]);

  const updateSettings = (next: ReaderSettings) => {
    const normalized = normalizeReaderSettings(next);
    if (!settings) setInternalSettings(normalized);
    onSettingsChange?.(normalized);
  };

  const closePanel = () => setOverlayPanel(null);
  const openPanel = (panel: PanelName) => {
    if (layout === "expanded") {
      setAuxPanel((current) => current === panel ? null : panel);
      setOverlayPanel(null);
    } else {
      setOverlayPanel((current) => current === panel ? null : panel);
    }
  };
  const openSearch = () => {
    setOverlayPanel((current) => current === "search" ? null : "search");
  };

  const handleBack = useCallback(() => {
    if (diagnosticsOpen) {
      setDiagnosticsOpen(false);
      return true;
    }
    if (overlayPanel) {
      const focused = globalThis.document?.activeElement;
      if (focused instanceof HTMLElement && focused.matches("input, textarea")) {
        focused.blur();
        return true;
      }
      setOverlayPanel(null);
      return true;
    }
    if (auxPanel) {
      setAuxPanel(null);
      return true;
    }
    return false;
  }, [auxPanel, diagnosticsOpen, overlayPanel]);

  useEffect(() => {
    onBackHandlerReady?.(handleBack);
    return () => onBackHandlerReady?.(null);
  }, [handleBack, onBackHandlerReady]);

  useEffect(() => {
    onBackLayerChange?.(Boolean(diagnosticsOpen || overlayPanel || auxPanel));
  }, [auxPanel, diagnosticsOpen, onBackLayerChange, overlayPanel]);

  const selectHeading = (headingId: string) => {
    setOverlayPanel(null);
    window.requestAnimationFrame(() => scrollToHeading(headingId));
  };

  const selectChapterHeading = (chapterId: string, headingId?: string) => {
    setOverlayPanel(null);
    if (chapterId === document.activeChapterId) {
      if (headingId) {
        window.requestAnimationFrame(() => scrollToHeading(headingId));
      } else {
        scrollRef.current?.scrollTo?.({ top: 0, behavior: prefersReducedMotion() ? "auto" : "smooth" });
      }
      return;
    }
    onChapterSelect?.(chapterId, headingId);
  };

  const selectSearchResult = (result: ReaderSearchResult) => {
    setOverlayPanel(null);
    setHighlightQuery(searchQuery);
    if (highlightTimerRef.current !== null) window.clearTimeout(highlightTimerRef.current);
    highlightTimerRef.current = window.setTimeout(() => setHighlightQuery(""), 2600);
    window.requestAnimationFrame(() => scrollToHeading(result.headingId || headings[0]?.id));
  };

  const selectBookmark = (bookmark: ReaderBookmark) => {
    setOverlayPanel(null);
    onBookmarkOpen?.(bookmark);
    window.requestAnimationFrame(() => scrollToHeading(bookmark.headingId));
  };

  const addBookmark = (draft?: ReaderBookmarkDraft) => {
    onAddBookmark?.(draft ?? currentDraft);
  };

  const toggleBookmark = () => {
    if (currentBookmark && onRemoveBookmark) {
      onRemoveBookmark(currentBookmark);
      return;
    }
    addBookmark();
  };

  const openDiagnostics = () => {
    setOverlayPanel(null);
    setAuxPanel(null);
    setDiagnosticsOpen(true);
  };

  const handleArticlePointerDown = () => {
    const selection = window.getSelection?.();
    pointerSelectionRef.current = Boolean(selection && !selection.isCollapsed && selection.toString().trim());
  };

  const handleArticleClick = (event: ReactMouseEvent<HTMLElement>) => {
    const target = event.target as HTMLElement;
    if (target.closest("a, button, input, select, textarea, label, summary")) return;
    const selection = window.getSelection?.();
    if (pointerSelectionRef.current || (selection && !selection.isCollapsed && selection.toString().trim())) {
      pointerSelectionRef.current = false;
      return;
    }
    setChromeVisible((visible) => !visible);
  };

  const goPrevious = () => {
    if (onPreviousChapter) {
      onPreviousChapter();
      return;
    }
    const previous = activeHeadingIndex > 0 ? chapterHeadings[activeHeadingIndex - 1] : null;
    if (previous) scrollToHeading(previous.id);
  };

  const goNext = () => {
    if (onNextChapter) {
      onNextChapter();
      return;
    }
    const next = activeHeadingIndex >= 0 && activeHeadingIndex < chapterHeadings.length - 1
      ? chapterHeadings[activeHeadingIndex + 1]
      : null;
    if (next) scrollToHeading(next.id);
  };

  const canPrevious = Boolean(onPreviousChapter) || activeHeadingIndex > 0;
  const canNext = Boolean(onNextChapter) ||
    (activeHeadingIndex >= 0 && activeHeadingIndex < chapterHeadings.length - 1);
  const previousLabel = previousChapterLabel ??
    (activeHeadingIndex > 0 ? chapterHeadings[activeHeadingIndex - 1]?.text : undefined);
  const nextLabel = nextChapterLabel ??
    (activeHeadingIndex >= 0 && activeHeadingIndex < chapterHeadings.length - 1
      ? chapterHeadings[activeHeadingIndex + 1]?.text
      : undefined);

  const renderPanel = (panel: PanelName, variant: "sheet" | "panel") => {
    const close = variant === "panel" ? () => setAuxPanel(null) : closePanel;
    if (panel === "toc") {
      return (
        <TocPanel
          headings={headings}
          activeHeadingId={activeHeadingId}
          onSelect={(heading) => selectHeading(heading.id)}
          chapters={bookChapters}
          activeChapterId={document.activeChapterId ?? null}
          onSelectChapter={onChapterSelect ? selectChapterHeading : undefined}
          onClose={close}
          variant={variant}
          open
        />
      );
    }
    if (panel === "bookmarks") {
      return (
        <BookmarksSheet
          bookmarks={bookmarks}
          onSelect={selectBookmark}
          onRemove={onRemoveBookmark}
          onAddCurrent={onAddBookmark ? addBookmark : undefined}
          currentDraft={currentDraft}
          onClose={close}
          variant={variant}
          open
        />
      );
    }
    return (
      <SettingsSheet
        settings={effectiveSettings}
        onChange={updateSettings}
        onClose={close}
        onOpenDiagnostics={openDiagnostics}
        keepAwake={keepAwake}
        onKeepAwakeChange={onKeepAwakeChange}
        variant={variant}
        open
      />
    );
  };

  const style = {
    ...readerCssVariables(effectiveSettings),
    "--reader-progress": `${progressPercent(scrollProgress)}%`,
  } as CSSProperties;
  const showRail = layout !== "mobile";
  const showAuxPanel = layout === "expanded" && Boolean(auxPanel);
  const bookmarksAvailable = Boolean(onAddBookmark || onRemoveBookmark || bookmarks.length);
  const panelState = layout === "expanded" ? auxPanel : overlayPanel;
  return (
    <div
      role="main"
      className={`aiedu-reader reader-screen ${className}`.trim()}
      data-theme={effectiveSettings.theme}
      data-layout={layout}
      data-chrome={chromeVisible ? "visible" : "hidden"}
      data-aux-open={showAuxPanel ? "true" : "false"}
      style={style}
      aria-label={ariaLabel ?? document.title}
    >
      {showRail ? (
        <aside className="reader-rail" aria-label="阅读导航" aria-hidden={!chromeVisible} inert={!chromeVisible}>
          {onBack ? (
            <button type="button" className="reader-rail-brand" onClick={onBack} aria-label="返回书架">
              <ReaderIcon name="book" size={23} />
            </button>
          ) : (
            <span className="reader-rail-brand" aria-hidden="true"><ReaderIcon name="book" size={23} /></span>
          )}
          <div className="reader-rail-actions">
            <RailButton icon="list" label="目录" active={panelState === "toc"} onClick={() => openPanel("toc")} />
            <RailButton icon="search" label="搜索" active={overlayPanel === "search"} onClick={openSearch} />
            {bookmarksAvailable ? (
              <RailButton icon="bookmark" label="书签" active={panelState === "bookmarks"} onClick={() => openPanel("bookmarks")} />
            ) : null}
          </div>
          <div className="reader-rail-footer">
            <RailButton icon="settings" label="设置" active={panelState === "settings"} onClick={() => openPanel("settings")} />
          </div>
        </aside>
      ) : null}

      <div className="reader-reading-column">
        <header className="reader-topbar" aria-hidden={!chromeVisible} inert={!chromeVisible}>
          <div className="reader-topbar-leading">
            {onBack ? (
              <button type="button" className="reader-icon-button" onClick={onBack} aria-label="返回书架">
                <ReaderIcon name="back" />
              </button>
            ) : null}
            <div className="reader-title-stack">
              {document.collection ? <span className="reader-collection">{document.collection}</span> : null}
              <h1 className="reader-topbar-title">{document.title}</h1>
            </div>
          </div>
          <div className="reader-topbar-actions">
            <button type="button" className="reader-icon-button" onClick={openSearch} aria-label="搜索">
              <ReaderIcon name="search" />
            </button>
            {bookmarksAvailable ? (
              <button
                type="button"
                className="reader-icon-button reader-bookmark-toggle"
                data-active={currentBookmark ? "true" : "false"}
                aria-label={currentBookmark ? "删除当前书签" : "添加当前书签"}
                aria-pressed={Boolean(currentBookmark)}
                onClick={toggleBookmark}
                disabled={currentBookmark ? !onRemoveBookmark : !onAddBookmark}
              >
                <ReaderIcon name="bookmark" />
              </button>
            ) : null}
            <button type="button" className="reader-icon-button" onClick={() => openPanel("toc")} aria-label="目录">
              <ReaderIcon name="list" />
            </button>
            <button type="button" className="reader-icon-button" onClick={() => openPanel("settings")} aria-label="阅读设置">
              <ReaderIcon name="settings" />
            </button>
          </div>
        </header>
        <div
          className="reader-progress-track"
          role="progressbar"
          aria-label="阅读进度"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={progressPercent(scrollProgress)}
        >
          <span />
        </div>

        <div ref={scrollRef} className="reader-viewport" onScroll={schedulePositionReport}>
          <article className="reader-paper" onClick={handleArticleClick} onPointerDownCapture={handleArticlePointerDown}>
            <div className="reader-paper-meta">
              <span>{document.collection ?? document.subtitle ?? "Reader"}</span>
              <span className="reader-paper-meta-right">
                {document.versionLabel ? <span>{document.versionLabel}</span> : null}
                <span>{progressPercent(scrollProgress)}%</span>
              </span>
            </div>

            <MarkdownContent
              markdown={document.markdown}
              resolveAssetUrl={resolveAssetUrl}
              onExternalLink={onExternalLink}
              mermaidRenderer={mermaidRenderer}
              highlightQuery={highlightQuery}
            />

            {canPrevious || canNext ? (
              <nav className="reader-chapter-nav" aria-label="章节切换">
                {canPrevious ? (
                  <button type="button" className="reader-chapter-link" onClick={goPrevious}>
                    <ReaderIcon name="chevron-left" size={19} />
                    <span><small>上一章</small><strong>{previousLabel ?? "上一章"}</strong></span>
                  </button>
                ) : <span />}
                {canNext ? (
                  <button type="button" className="reader-chapter-link reader-chapter-link-next" onClick={goNext}>
                    <span><small>下一章</small><strong>{nextLabel ?? "下一章"}</strong></span>
                    <ReaderIcon name="chevron-right" size={19} />
                  </button>
                ) : null}
              </nav>
            ) : null}
          </article>
        </div>
      </div>

      {showAuxPanel && auxPanel ? (
        <aside className="reader-aux-panel" aria-label="辅助面板">
          {renderPanel(auxPanel, "panel")}
        </aside>
      ) : null}

      {layout !== "expanded" && overlayPanel && overlayPanel !== "search" ? renderPanel(overlayPanel, "sheet") : null}
      <SearchSheet
        open={overlayPanel === "search"}
        query={searchQuery}
        results={searchResults}
        onQueryChange={setSearchQuery}
        onSelect={selectSearchResult}
        onClose={closePanel}
      />
      <DiagnosticPanel open={diagnosticsOpen} onClose={() => setDiagnosticsOpen(false)} theme={effectiveSettings.theme} />
    </div>
  );
}
