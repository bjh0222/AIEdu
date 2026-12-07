export type ReaderStoreName = "library" | "preferences" | "progress" | "bookmarks" | "materials" | "sync";

const DB_NAME = "aiedu-reader";
const DB_VERSION = 2;
const STORE_NAMES: ReaderStoreName[] = ["library", "preferences", "progress", "bookmarks", "materials", "sync"];

export type LibrarySnapshot<T> = {
  revision: number;
  savedAt: string;
  books: T[];
  source: "import" | "restore" | "delete" | "sync";
};

export type ReaderSyncTombstone = {
  artifactId: string;
  removedAt: string;
  bookId?: string;
};

export type ReaderSyncMetadata = {
  schema: "aiedu.reader.sync.local.v1";
  etag: string;
  ownerId: string;
  syncedAt: string;
  issues: unknown[];
  tombstones: ReaderSyncTombstone[];
  lastError?: { code: string; message: string; stage: string; retryable: boolean; nativeCode?: string } | null;
};

export type SyncCommitInput<TBook, TMaterial> = {
  books: readonly TBook[];
  materials: readonly TMaterial[];
  metadata: ReaderSyncMetadata;
};

function requestResult<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("本地存储失败"));
  });
}

function transactionDone(transaction: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve();
    transaction.onerror = () => reject(transaction.error ?? new Error("本地存储失败"));
    transaction.onabort = () => reject(transaction.error ?? new Error("本地存储失败"));
  });
}

function normalizeTombstones(value: unknown): ReaderSyncTombstone[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  const result: ReaderSyncTombstone[] = [];
  for (const item of value) {
    let artifactId = "";
    let removedAt = "";
    let bookId: string | undefined;
    if (typeof item === "string") {
      artifactId = item.trim();
    } else if (item && typeof item === "object") {
      const record = item as Record<string, unknown>;
      const rawArtifact = record.artifactId ?? record.artifact_id;
      const rawRemovedAt = record.removedAt ?? record.removed_at;
      const rawBookId = record.bookId ?? record.book_id;
      artifactId = typeof rawArtifact === "string" ? rawArtifact.trim() : "";
      removedAt = typeof rawRemovedAt === "string" ? rawRemovedAt : "";
      bookId = typeof rawBookId === "string" && rawBookId ? rawBookId : undefined;
    }
    if (!artifactId || seen.has(artifactId)) continue;
    seen.add(artifactId);
    result.push({ artifactId, removedAt, ...(bookId ? { bookId } : {}) });
  }
  return result;
}

export function normalizeSyncMetadata(value: ReaderSyncMetadata | undefined): ReaderSyncMetadata {
  const source = value as unknown as Record<string, unknown> | undefined;
  return {
    schema: "aiedu.reader.sync.local.v1",
    etag: typeof source?.etag === "string" ? source.etag : "",
    ownerId: typeof source?.ownerId === "string" ? source.ownerId : "",
    syncedAt: typeof source?.syncedAt === "string" ? source.syncedAt : "",
    issues: Array.isArray(source?.issues) ? [...source.issues] : [],
    tombstones: normalizeTombstones(source?.tombstones),
    lastError: source?.lastError && typeof source.lastError === "object"
      ? {
          code: typeof (source.lastError as Record<string, unknown>).code === "string" ? String((source.lastError as Record<string, unknown>).code) : "READER_SYNC_UNKNOWN",
          message: typeof (source.lastError as Record<string, unknown>).message === "string" ? String((source.lastError as Record<string, unknown>).message) : "同步失败",
          stage: typeof (source.lastError as Record<string, unknown>).stage === "string" ? String((source.lastError as Record<string, unknown>).stage) : "unavailable",
          retryable: (source.lastError as Record<string, unknown>).retryable !== false,
          ...(typeof (source.lastError as Record<string, unknown>).nativeCode === "string" ? { nativeCode: String((source.lastError as Record<string, unknown>).nativeCode) } : {}),
        }
      : null,
  };
}

export class ReaderRepository {
  private constructor(private readonly db: IDBDatabase) {}

  static async open(name = DB_NAME): Promise<ReaderRepository> {
    if (typeof indexedDB === "undefined") throw new Error("当前环境不支持本地存储");
    const request = indexedDB.open(name, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      for (const name of STORE_NAMES) {
        if (!db.objectStoreNames.contains(name)) db.createObjectStore(name);
      }
    };
    const db = await requestResult(request);
    return new ReaderRepository(db);
  }

  close(): void {
    this.db.close();
  }

  async get<T>(store: ReaderStoreName, key: string): Promise<T | undefined> {
    const tx = this.db.transaction(store, "readonly");
    return requestResult(tx.objectStore(store).get(key)) as Promise<T | undefined>;
  }

  async getAll<T>(store: ReaderStoreName): Promise<T[]> {
    const tx = this.db.transaction(store, "readonly");
    return requestResult(tx.objectStore(store).getAll()) as Promise<T[]>;
  }

  async set<T>(store: ReaderStoreName, key: string, value: T): Promise<void> {
    const tx = this.db.transaction(store, "readwrite");
    tx.objectStore(store).put(value, key);
    await transactionDone(tx);
  }

  async delete(store: ReaderStoreName, key: string): Promise<void> {
    const tx = this.db.transaction(store, "readwrite");
    tx.objectStore(store).delete(key);
    await transactionDone(tx);
  }

  async getLibrary<T>(): Promise<LibrarySnapshot<T> | undefined> {
    return this.get<LibrarySnapshot<T>>("library", "current");
  }

  async getPreviousLibrary<T>(): Promise<LibrarySnapshot<T> | undefined> {
    return this.get<LibrarySnapshot<T>>("library", "previous");
  }

  async getSyncMetadata(): Promise<ReaderSyncMetadata | undefined> {
    return this.get<ReaderSyncMetadata>("sync", "snapshot");
  }

  /**
   * Commits a complete sync result as one IndexedDB transaction.
   * Progress and bookmarks are deliberately not touched: they belong to the
   * stable local book id and must survive a remote version update.
   */
  async commitSync<TBook extends { id: string }, TMaterial extends { id: string }>(input: SyncCommitInput<TBook, TMaterial>): Promise<void> {
    const tx = this.db.transaction(["library", "materials", "sync"], "readwrite");
    const done = transactionDone(tx);
    try {
      const libraryStore = tx.objectStore("library");
      const current = await requestResult(
        libraryStore.get("current") as IDBRequest<LibrarySnapshot<TBook> | undefined>,
      );
      if (current) libraryStore.put(current, "previous");
      const next: LibrarySnapshot<TBook> = {
        revision: (current?.revision ?? 0) + 1,
        savedAt: new Date().toISOString(),
        books: [...input.books],
        source: "sync",
      };
      libraryStore.put(next, "current");

      const materialStore = tx.objectStore("materials");
      materialStore.clear();
      for (const material of input.materials) materialStore.put(material, material.id);

      tx.objectStore("sync").put(input.metadata, "snapshot");
      await done;
    } catch (error) {
      try { tx.abort(); } catch { /* transaction already completed */ }
      try { await done; } catch { /* preserve the original failure */ }
      throw error;
    }
  }

  async replaceLibrary<T>(books: T[], source: LibrarySnapshot<T>["source"] = "import"): Promise<void> {
    const tx = this.db.transaction("library", "readwrite");
    const store = tx.objectStore("library");
    const currentRequest = store.get("current") as IDBRequest<LibrarySnapshot<T> | undefined>;
    const current = await requestResult(currentRequest);
    if (current) store.put(current, "previous");
    const next: LibrarySnapshot<T> = {
      revision: (current?.revision ?? 0) + 1,
      savedAt: new Date().toISOString(),
      books,
      source,
    };
    store.put(next, "current");
    await transactionDone(tx);
  }

  /**
   * Removes a synced book from this device and records a permanent local
   * tombstone. Progress and bookmarks are intentionally retained so a later
   * sync (or a user-requested restore) cannot silently destroy reading state.
   */
  async removeSyncedBook<T extends { id: string }>(bookId: string, artifactId: string, ownerId = ""): Promise<T[]> {
    const tx = this.db.transaction(["library", "sync"], "readwrite");
    const done = transactionDone(tx);
    try {
      const libraryStore = tx.objectStore("library");
      const syncStore = tx.objectStore("sync");
      const current = await requestResult(
        libraryStore.get("current") as IDBRequest<LibrarySnapshot<T> | undefined>,
      );
      let books: T[] = current?.books ?? [];
      if (current) {
        books = current.books.filter((book) => book.id !== bookId);
        libraryStore.put(current, "previous");
        libraryStore.put({
          ...current,
          revision: current.revision + 1,
          savedAt: new Date().toISOString(),
          books,
          source: "delete",
        }, "current");
      }

      const stored = await requestResult(
        syncStore.get("snapshot") as IDBRequest<ReaderSyncMetadata | undefined>,
      );
      const metadata = normalizeSyncMetadata(stored);
      const tombstones = normalizeTombstones(metadata.tombstones);
      if (artifactId && !tombstones.some((item) => item.artifactId === artifactId)) {
        tombstones.push({ artifactId, bookId, removedAt: new Date().toISOString() });
      }
      syncStore.put({ ...metadata, ownerId: metadata.ownerId || ownerId, tombstones }, "snapshot");
      await done;
      return books;
    } catch (error) {
      try { tx.abort(); } catch { /* transaction already completed */ }
      try { await done; } catch { /* preserve the original failure */ }
      throw error;
    }
  }

  async restorePreviousLibrary<T>(): Promise<LibrarySnapshot<T> | undefined> {
    const tx = this.db.transaction("library", "readwrite");
    const store = tx.objectStore("library");
    const current = await requestResult(store.get("current") as IDBRequest<LibrarySnapshot<T> | undefined>);
    const previous = await requestResult(store.get("previous") as IDBRequest<LibrarySnapshot<T> | undefined>);
    if (!previous) {
      tx.abort();
      return undefined;
    }
    if (current) store.put(current, "previous");
    const restored: LibrarySnapshot<T> = {
      ...previous,
      revision: (current?.revision ?? previous.revision) + 1,
      savedAt: new Date().toISOString(),
      source: "restore",
    };
    store.put(restored, "current");
    await transactionDone(tx);
    return restored;
  }

  async deleteBook<T extends { id: string }>(bookId: string): Promise<void> {
    const current = await this.getLibrary<T>();
    if (!current) return;
    await this.replaceLibrary(current.books.filter((book) => book.id !== bookId), "delete");
    await this.delete("progress", bookId);
    await this.delete("bookmarks", bookId);
  }
}
