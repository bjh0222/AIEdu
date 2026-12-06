import type { LibraryParser, ReaderBook } from "./model";
import type { ReaderRepository } from "./storage";

export type ImportSummary = {
  added: number;
  updated: number;
  books: number;
  warnings: number;
};

export async function importMarkdownLibrary(
  repository: ReaderRepository,
  files: readonly { path: string; bytes: Uint8Array; lastModified?: number }[],
  parser: LibraryParser,
  beforePersist?: (files: readonly { path: string; bytes: Uint8Array; lastModified?: number; stagedImportId?: string }[]) => Promise<void>,
): Promise<ImportSummary> {
  if (!files.length) throw new Error("未选择 Markdown 文件");
  const parsed = await parser(files);
  if (!parsed.length) throw new Error("未找到可导入的 Markdown");
  const current = (await repository.getLibrary<ReaderBook>())?.books ?? [];
  const byId = new Map(current.map((book) => [book.id, book]));
  let added = 0;
  let updated = 0;
  for (const book of parsed) {
    if (byId.has(book.id)) updated += 1;
    else added += 1;
    byId.set(book.id, book);
  }
  const next = [...byId.values()].sort((a, b) => a.title.localeCompare(b.title, "zh-CN"));
  await beforePersist?.(files);
  await repository.replaceLibrary(next);
  return {
    added,
    updated,
    books: next.length,
    warnings: parsed.reduce((sum, book) => sum + book.warnings.length, 0),
  };
}

export async function removeReaderBook(repository: ReaderRepository, targetId: string): Promise<ReaderBook[]> {
  const current = (await repository.getLibrary<ReaderBook>())?.books ?? [];
  const next = current.filter((book) => book.id !== targetId);
  await repository.replaceLibrary(next, "delete");
  await repository.delete("progress", targetId);
  await repository.delete("bookmarks", targetId);
  return next;
}

export async function restoreReaderLibrary(repository: ReaderRepository): Promise<ReaderBook[]> {
  const restored = await repository.restorePreviousLibrary<ReaderBook>();
  return restored?.books ?? (await repository.getLibrary<ReaderBook>())?.books ?? [];
}
