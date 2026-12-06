import { describe, expect, it } from "vitest";
import { parseImportedLibrary } from "./data-adapter";

describe("reader data adapter", () => {
  it("preserves imported image bytes beside Markdown", async () => {
    const image = Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]);
    const books = await parseImportedLibrary([
      { path: "course/book.md", bytes: new TextEncoder().encode("# Course\n\n![图](images/a.png)\n") },
      { path: "course/images/a.png", bytes: image },
    ]);
    expect(books).toHaveLength(1);
    expect(books[0].assets).toHaveLength(1);
    expect(Array.from(books[0].assets[0].bytes)).toEqual(Array.from(image));
    expect(books[0].warnings).toEqual([]);
  });
});
