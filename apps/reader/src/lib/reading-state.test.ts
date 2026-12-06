import { describe, expect, it } from "vitest";
import { addBookmark, loadBookmarks, loadPreferences, removeBookmark, savePreferences } from "./reading-state";
import { ReaderRepository } from "./storage";
import { DEFAULT_PREFERENCES } from "./reader-state";

describe("reading state", () => {
  it("normalizes preferences and persists bookmarks", async () => {
    const repository = await ReaderRepository.open(`reader-test-${crypto.randomUUID()}`);
    await savePreferences(repository, { ...DEFAULT_PREFERENCES, fontSize: 99, theme: "ink" });
    expect((await loadPreferences(repository)).fontSize).toBe(36);
    const bookmark = {
      id: "bm1", bookId: "book", unitId: "unit", label: "第一章", scrollRatio: 0.2,
      createdAt: "2026-12-05T00:00:00.000Z",
    };
    await addBookmark(repository, bookmark);
    expect(await loadBookmarks(repository, "book")).toEqual([bookmark]);
    await removeBookmark(repository, "book", "bm1");
    expect(await loadBookmarks(repository, "book")).toEqual([]);
    repository.close();
  });
});
