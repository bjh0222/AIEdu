import { beforeEach, describe, expect, it } from "vitest";
import { importMarkdownLibrary, removeReaderBook, restoreReaderLibrary } from "./library";
import type { ReaderBook } from "./model";
import { ReaderRepository } from "./storage";

function book(id: string, title = id): ReaderBook {
  return {
    id,
    title,
    rootName: title,
    importedAt: "2026-12-05T00:00:00.000Z",
    contentHash: id,
    units: [],
    assets: [],
    warnings: [],
    sourceFiles: [`${id}.md`],
  };
}

describe("reader library transaction", () => {
  let repository: ReaderRepository;
  beforeEach(async () => {
    repository = await ReaderRepository.open(`reader-test-${crypto.randomUUID()}`);
  });

  it("adds books, replaces same content id, restores and removes", async () => {
    const parser = async (files: readonly { path: string }[]) => [book(files[0].path.replace(".md", ""))];
    await importMarkdownLibrary(repository, [{ path: "a.md", bytes: new Uint8Array() }], parser);
    await importMarkdownLibrary(repository, [{ path: "b.md", bytes: new Uint8Array() }], parser);
    expect((await repository.getLibrary<ReaderBook>())?.books.map((item) => item.id).sort()).toEqual(["a", "b"]);
    await removeReaderBook(repository, "b");
    expect((await repository.getLibrary<ReaderBook>())?.books.map((item) => item.id)).toEqual(["a"]);
    expect((await restoreReaderLibrary(repository)).map((item) => item.id).sort()).toEqual(["a", "b"]);
  });
});
