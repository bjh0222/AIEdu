import type { ReaderBookmark, ReaderPreferences, ReadingProgress } from "./reader-state";
import { normalizePreferences, DEFAULT_PREFERENCES } from "./reader-state";
import type { ReaderRepository } from "./storage";

const PREFERENCES_KEY = "reader";

export async function loadPreferences(repository: ReaderRepository): Promise<ReaderPreferences> {
  return normalizePreferences(await repository.get<Partial<ReaderPreferences>>("preferences", PREFERENCES_KEY));
}

export async function savePreferences(repository: ReaderRepository, preferences: ReaderPreferences): Promise<void> {
  await repository.set("preferences", PREFERENCES_KEY, normalizePreferences(preferences));
}

export async function loadProgress(repository: ReaderRepository, bookId: string): Promise<ReadingProgress | undefined> {
  return repository.get<ReadingProgress>("progress", bookId);
}

export async function saveProgress(repository: ReaderRepository, progress: ReadingProgress): Promise<void> {
  await repository.set("progress", bookIdOf(progress), {
    ...progress,
    scrollRatio: Math.min(1, Math.max(0, progress.scrollRatio)),
    updatedAt: new Date().toISOString(),
  });
}

export async function loadBookmarks(repository: ReaderRepository, bookId: string): Promise<ReaderBookmark[]> {
  return (await repository.get<ReaderBookmark[]>("bookmarks", bookId)) ?? [];
}

export async function addBookmark(repository: ReaderRepository, bookmark: ReaderBookmark): Promise<ReaderBookmark[]> {
  const current = await loadBookmarks(repository, bookmark.bookId);
  const next = [bookmark, ...current.filter((item) => item.id !== bookmark.id)];
  await repository.set("bookmarks", bookmark.bookId, next);
  return next;
}

export async function removeBookmark(repository: ReaderRepository, bookId: string, bookmarkId: string): Promise<ReaderBookmark[]> {
  const next = (await loadBookmarks(repository, bookId)).filter((item) => item.id !== bookmarkId);
  await repository.set("bookmarks", bookId, next);
  return next;
}

export function defaultState() {
  return { preferences: DEFAULT_PREFERENCES };
}

function bookIdOf(progress: ReadingProgress): string {
  return progress.bookId;
}
