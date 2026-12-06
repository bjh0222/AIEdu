export type ReaderStoreName = "library" | "preferences" | "progress" | "bookmarks";

const DB_NAME = "aiedu-reader";
const DB_VERSION = 1;
const STORE_NAMES: ReaderStoreName[] = ["library", "preferences", "progress", "bookmarks"];

export type LibrarySnapshot<T> = {
  revision: number;
  savedAt: string;
  books: T[];
  source: "import" | "restore" | "delete";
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
