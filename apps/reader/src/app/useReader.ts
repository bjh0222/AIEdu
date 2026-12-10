import { buildBookHtml } from "../lib/export-html";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { buildBookExport } from "../lib/export-markdown";
import { importMarkdownLibrary, removeReaderBook, restoreReaderLibrary, type ImportSummary } from "../lib/library";
import type { ImportedTextFile, ReaderBook, ReaderMaterial } from "../lib/model";
import { commitPickedImport, exportMarkdownBundle, pickMarkdownFiles, pickMarkdownFolder, printPdfExport, readerSyncForget, readerSyncLogout, setKeepAwake } from "../lib/platform";
import {
  DEFAULT_PREFERENCES,
  normalizePreferences,
  type ReaderBookmark,
  type ReaderPreferences,
  type ReadingProgress,
} from "../lib/reader-state";
import {
  addBookmark,
  loadBookmarks,
  loadPreferences,
  loadProgress,
  removeBookmark,
  savePreferences,
  saveProgress,
} from "../lib/reading-state";
import { ReaderRepository } from "../lib/storage";
import {
  commitReaderSync,
  loadReaderSyncStatus,
  normalizeReaderError,
  pairReader,
  readSyncEtag,
  syncReaderLibrary,
  syncTombstones,
  type ReaderSyncError,
  type ReaderSyncState,
  type SyncAttemptResult,
} from "../lib/sync";

export type SearchHit = {
  bookId: string;
  bookTitle: string;
  unitId: string;
  unitTitle: string;
  headingId?: string;
  snippet: string;
  score?: number;
};

export type ReaderDataAdapter = {
  parse: (files: readonly ImportedTextFile[]) => Promise<ReaderBook[]>;
  search: (books: readonly ReaderBook[], query: string) => SearchHit[];
};

type Screen = "library" | "reader";

export function useReader(data: ReaderDataAdapter) {
  const repositoryRef = useRef<ReaderRepository | null>(null);
  const [ready, setReady] = useState(false);
  const [fatalError, setFatalError] = useState("");
  const [books, setBooks] = useState<ReaderBook[]>([]);
  const [screen, setScreen] = useState<Screen>("library");
  const [activeBookId, setActiveBookId] = useState<string | null>(null);
  const [activeUnitId, setActiveUnitId] = useState<string | null>(null);
  const [preferences, setPreferencesState] = useState<ReaderPreferences>(DEFAULT_PREFERENCES);
  const [progress, setProgress] = useState<ReadingProgress | null>(null);
  const [progressByBook, setProgressByBook] = useState<Record<string, ReadingProgress>>({});
  const [bookmarks, setBookmarks] = useState<ReaderBookmark[]>([]);
  const [importing, setImporting] = useState(false);
  const [importSummary, setImportSummary] = useState<ImportSummary | null>(null);
  const [message, setMessage] = useState(""); const [materials, setMaterials] = useState<ReaderMaterial[]>([]); const [syncState, setSyncState] = useState<ReaderSyncState | null>(null); const [syncing, setSyncing] = useState(false);
  const progressTimer = useRef<number | null>(null);

  useEffect(() => {
    let alive = true;
    ReaderRepository.open()
      .then(async (repository) => {
        if (!alive) {
          repository.close();
          return;
        }
        repositoryRef.current = repository;
        const [library, prefs, savedProgress, savedMaterials, syncStatus, syncMetadata] = await Promise.all([
          repository.getLibrary<ReaderBook>(),
          loadPreferences(repository),
          repository.getAll<ReadingProgress>("progress"),
          repository.getAll<ReaderMaterial>("materials"),
          loadReaderSyncStatus(),
          repository.getSyncMetadata(),
        ]);
        if (!alive) return;
        setBooks(library?.books ?? []);
        setPreferencesState(prefs);
        setProgressByBook(Object.fromEntries(savedProgress.map((item) => [item.bookId, item])));
        setMaterials(savedMaterials);
        setSyncState({
          ...syncStatus,
          lastSyncAt: syncMetadata?.syncedAt || syncStatus.lastSyncAt,
          lastError: (syncMetadata?.lastError as ReaderSyncError | undefined) ?? syncStatus.lastError,
          issueCount: syncMetadata?.issues.length ?? 0,
        });
        setReady(true);
      })
      .catch((error: unknown) => {
        if (alive) setFatalError(error instanceof Error ? error.message : "本地书架无法打开");
      });
    return () => {
      alive = false;
      if (progressTimer.current !== null) window.clearTimeout(progressTimer.current);
      void setKeepAwake(false);
      repositoryRef.current?.close();
      repositoryRef.current = null;
    };
  }, []);

  const activeBook = useMemo(
    () => books.find((book) => book.id === activeBookId) ?? null,
    [books, activeBookId],
  );
  const activeUnitIndex = useMemo(
    () => activeBook?.units.findIndex((unit) => unit.id === activeUnitId) ?? -1,
    [activeBook, activeUnitId],
  );
  const activeUnit = activeBook && activeUnitIndex >= 0 ? activeBook.units[activeUnitIndex] : activeBook?.units[0] ?? null;

  const openBook = useCallback(async (bookId: string, requestedUnitId?: string) => {
    const repository = repositoryRef.current;
    const book = books.find((candidate) => candidate.id === bookId);
    if (!book || !repository) return;
    const saved = await loadProgress(repository, bookId);
    const unitId = requestedUnitId
      ?? (saved && book.units.some((unit) => unit.id === saved.unitId) ? saved.unitId : book.units[0]?.id ?? null);
    setActiveBookId(bookId);
    setActiveUnitId(unitId);
    setProgress(saved ?? null);
    setBookmarks(await loadBookmarks(repository, bookId));
    setScreen("reader");
    void setKeepAwake(preferences.keepAwake);
  }, [books, preferences.keepAwake]);

  const closeReader = useCallback(() => {
    setScreen("library");
    setActiveBookId(null);
    setActiveUnitId(null);
    setProgress(null);
    setBookmarks([]);
    setMessage("");
    void setKeepAwake(false);
  }, []);

  const selectUnit = useCallback((unitId: string) => {
    if (!activeBook?.units.some((unit) => unit.id === unitId)) return;
    setActiveUnitId(unitId);
    setMessage("");
  }, [activeBook]);

  const updatePreferences = useCallback((next: ReaderPreferences) => {
    const normalized = normalizePreferences(next);
    setPreferencesState(normalized);
    const repository = repositoryRef.current;
    if (repository) void savePreferences(repository, normalized);
    if (screen === "reader" && normalized.keepAwake !== preferences.keepAwake) {
      void setKeepAwake(normalized.keepAwake);
    }
  }, [preferences.keepAwake, screen]);

  const importFiles = useCallback(async (files: readonly ImportedTextFile[]) => {
    const repository = repositoryRef.current;
    if (!repository || !files.length) return;
    setImporting(true);
    setMessage("");
    try {
      const summary = await importMarkdownLibrary(repository, files, data.parse, commitPickedImport);
      const library = await repository.getLibrary<ReaderBook>();
      setBooks(library?.books ?? []);
      setImportSummary(summary);
      setMessage(`导入完成 · ${summary.books} 本`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "导入失败");
    } finally {
      setImporting(false);
    }
  }, [data]);

  const importMarkdown = useCallback(async () => {
    try {
      const files = await pickMarkdownFiles();
      await importFiles(files);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "无法打开 Markdown 文件选择器");
    }
  }, [importFiles]);

  const importFolder = useCallback(async () => {
    try {
      const files = await pickMarkdownFolder();
      await importFiles(files);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "无法打开文件夹选择器");
    }
  }, [importFiles]);

  const pairDevice = useCallback(async (serverUrl: string, code: string, deviceName: string) => {
    try {
      const next = await pairReader(serverUrl, code, deviceName);
      const repository = repositoryRef.current;
      if (repository) {
        const metadata = await repository.getSyncMetadata();
        await repository.set("sync", "snapshot", {
          schema: "aiedu.reader.sync.local.v1" as const,
          etag: "",
          ownerId: next.status.ownerId,
          syncedAt: "",
          issues: metadata?.issues ?? [],
          tombstones: metadata?.tombstones ?? [],
          lastError: null,
        }).catch(() => undefined);
      }
      setSyncState(next);
      setMessage("设备已配对");
      return next;
    } catch (error) {
      const normalized = normalizeReaderError(error, "pairing");
      setSyncState((current) => current ? { ...current, lastError: normalized, online: navigator.onLine } : current);
      throw normalized;
    }
  }, []);

  const persistSyncError = useCallback(async (repository: ReaderRepository, error: ReaderSyncError) => {
    const metadata = await repository.getSyncMetadata();
    const current = metadata ?? {
      schema: "aiedu.reader.sync.local.v1" as const,
      etag: "",
      ownerId: syncState?.status.ownerId ?? "",
      syncedAt: "",
      issues: [],
      tombstones: [],
    };
    await repository.set("sync", "snapshot", { ...current, lastError: error });
  }, [syncState?.status.ownerId]);

  const syncNow = useCallback(async (): Promise<SyncAttemptResult> => {
    const repository = repositoryRef.current;
    if (!repository) {
      const error: ReaderSyncError = { code: "READER_STORAGE_UNAVAILABLE", message: "本地书架不可用", stage: "local-commit", retryable: true };
      setMessage(error.message);
      return { ok: false, error };
    }
    if (!navigator.onLine) {
      const error: ReaderSyncError = { code: "READER_NETWORK_OFFLINE", message: "当前离线，继续使用本地缓存", stage: "snapshot", retryable: true };
      setSyncState((current) => current ? { ...current, lastError: error, online: false } : current);
      await persistSyncError(repository, error).catch(() => undefined);
      setMessage(error.message);
      return { ok: false, error };
    }
    setSyncing(true);
    setMessage("正在同步");
    let stage: ReaderSyncError["stage"] = "snapshot";
    try {
      const metadata = await repository.getSyncMetadata();
      stage = "materialize";
      const result = await syncReaderLibrary(books, materials, syncTombstones(metadata), metadata?.etag || readSyncEtag(), metadata?.ownerId || "");
      stage = "local-commit";
      await commitReaderSync(repository, result);
      setBooks(result.books);
      setMaterials(result.materials);
      setSyncState({
        status: result.status,
        lastSyncAt: new Date().toISOString(),
        lastError: null,
        online: navigator.onLine,
        issueCount: result.issues.length,
      });
      setMessage(result.notModified ? "已是最新" : result.issues.length ? `同步部分完成 · ${result.syncedBooks.length} 本 · ${result.issues.length} 项待处理` : `同步完成 · ${result.syncedBooks.length} 本`);
      return { ok: true, result };
    } catch (error) {
      const normalized = normalizeReaderError(error, stage);
      setSyncState((current) => current ? { ...current, lastError: normalized, online: navigator.onLine } : current);
      await persistSyncError(repository, normalized).catch(() => undefined);
      setMessage(`${normalized.code} · ${normalized.message}`);
      return { ok: false, error: normalized };
    } finally {
      setSyncing(false);
    }
  }, [books, materials, persistSyncError]);

  const logoutDevice = useCallback(async () => {
    let next: Awaited<ReturnType<typeof readerSyncLogout>>;
    let warning: ReaderSyncError | null = null;
    try {
      next = await readerSyncLogout();
    } catch (error) {
      const normalized = normalizeReaderError(error, "device-revoke");
      next = await readerSyncForget();
      warning = {
        code: "READER_DEVICE_REVOKE_PENDING",
        message: "已在本机解除；服务器端设备记录需联网后从网页撤销",
        stage: "device-revoke",
        retryable: true,
        nativeCode: normalized.nativeCode,
      };
    }
    setSyncState({ status: next, lastSyncAt: "", lastError: warning, online: navigator.onLine, issueCount: 0 });
    setMessage(warning?.message || "已解除同步；本地内容仍可阅读");
  }, []);

  useEffect(() => {
    const update = () => setSyncState((current) => current ? { ...current, online: navigator.onLine } : current);
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  const removeBook = useCallback(async (bookId: string) => {
    const repository = repositoryRef.current;
    if (!repository) return;
    const target = books.find((book) => book.id === bookId);
    if (target?.source === "sync" && target.remoteArtifactId) {
      const next = await repository.removeSyncedBook<ReaderBook>(
        bookId,
        target.remoteArtifactId,
        syncState?.status.ownerId ?? "",
      );
      setBooks(next);
      if (activeBookId === bookId) closeReader();
      setMessage("已移出本机；后续同步不会自动拉回");
      return;
    }
    setBooks(await removeReaderBook(repository, bookId));
    setProgressByBook((current) => {
      const next = { ...current };
      delete next[bookId];
      return next;
    });
    if (activeBookId === bookId) closeReader();
    setMessage("已删除");
  }, [activeBookId, books, closeReader, syncState?.status.ownerId]);

  const restoreLastLibrary = useCallback(async () => {
    const repository = repositoryRef.current;
    if (!repository) return;
    setBooks(await restoreReaderLibrary(repository));
    setMessage("已恢复上一次书架");
  }, []);

  const persistProgress = useCallback((unitId: string, scrollRatio: number) => {
    if (!activeBook) return;
    const next: ReadingProgress = {
      bookId: activeBook.id,
      unitId,
      scrollRatio: Math.min(1, Math.max(0, scrollRatio)),
      updatedAt: new Date().toISOString(),
    };
    setProgress(next);
    setProgressByBook((current) => ({ ...current, [next.bookId]: next }));
    if (progressTimer.current !== null) window.clearTimeout(progressTimer.current);
    progressTimer.current = window.setTimeout(() => {
      const repository = repositoryRef.current;
      if (repository) void saveProgress(repository, next);
    }, 250);
  }, [activeBook]);

  const addCurrentBookmark = useCallback(async (label: string, scrollRatio: number, headingId?: string) => {
    const repository = repositoryRef.current;
    if (!repository || !activeBook || !activeUnit) return;
    const bookmark: ReaderBookmark = {
      id: crypto.randomUUID(),
      bookId: activeBook.id,
      unitId: activeUnit.id,
      headingId,
      label: label.trim() || activeUnit.title,
      scrollRatio: Math.min(1, Math.max(0, scrollRatio)),
      createdAt: new Date().toISOString(),
    };
    setBookmarks(await addBookmark(repository, bookmark));
    setMessage("已添加书签");
  }, [activeBook, activeUnit]);

  const deleteBookmark = useCallback(async (bookmarkId: string) => {
    const repository = repositoryRef.current;
    if (!repository || !activeBook) return;
    setBookmarks(await removeBookmark(repository, activeBook.id, bookmarkId));
  }, [activeBook]);

  const exportBook = useCallback(async (bookId: string, format: "markdown" | "pdf" = "markdown") => {
    const book = books.find((candidate) => candidate.id === bookId);
    if (!book) return;
    try {
      if (format === "pdf") {
        const document = buildBookHtml(book);
        await printPdfExport(document.html, document.title);
        setMessage("已打开系统打印，可选择“另存为 PDF”");
      } else {
        const files = buildBookExport(book);
        setMessage(await exportMarkdownBundle(book.title, files));
      }
    } catch (error) {
      const normalized = normalizeReaderError(error, format === "pdf" ? "unavailable" : "local-commit");
      const code = format === "pdf" && normalized.code === "READER_SYNC_UNKNOWN" ? "PDF_RENDER_UNAVAILABLE" : normalized.code;
      setMessage(`${code} · ${error instanceof Error ? error.message : normalized.message}`);
    }
  }, [books]);

  const exportActiveBook = useCallback(async (format: "markdown" | "pdf" = "markdown") => {
    if (activeBook) await exportBook(activeBook.id, format);
  }, [activeBook, exportBook]);

  const search = useCallback((query: string): SearchHit[] => data.search(books, query), [books, data]);

  const nextUnit = useCallback(() => {
    if (!activeBook || activeUnitIndex < 0 || activeUnitIndex >= activeBook.units.length - 1) return;
    selectUnit(activeBook.units[activeUnitIndex + 1].id);
  }, [activeBook, activeUnitIndex, selectUnit]);

  const previousUnit = useCallback(() => {
    if (!activeBook || activeUnitIndex <= 0) return;
    selectUnit(activeBook.units[activeUnitIndex - 1].id);
  }, [activeBook, activeUnitIndex, selectUnit]);

  return {
    ready,
    fatalError,
    books,
    screen,
    activeBook,
    activeUnit,
    activeUnitIndex,
    preferences,
    progress,
    progressByBook,
    bookmarks,
    importing,
    importSummary,
    message,
    openBook,
    closeReader,
    selectUnit,
    updatePreferences,
    importMarkdown,
    importFolder,
    importFiles,
    removeBook,
    restoreLastLibrary,
    persistProgress,
    addCurrentBookmark,
    deleteBookmark,
    exportBook,
    exportActiveBook,
    search,
    nextUnit,
    previousUnit,
    materials,
    syncState,
    syncing,
    pairDevice,
    syncNow,
    logoutDevice,
    clearMessage: () => setMessage(""),
  };
}
