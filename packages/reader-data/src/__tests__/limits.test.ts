import { describe, expect, it } from "vitest";

import { buildSearchIndex, parseMarkdownLibrary, searchIndex } from "../index";

describe("deterministic limits", () => {
  it("rejects an oversized Markdown file", () => {
    expect(() =>
      parseMarkdownLibrary([{ path: "book.md", content: "# Book" }], {
        mode: "single",
        limits: { maxMarkdownFileBytes: 3 },
      }),
    ).toThrowError(expect.objectContaining({ code: "limit_exceeded" }));
  });

  it("rejects too many input files", () => {
    expect(() =>
      parseMarkdownLibrary(
        [
          { path: "a.md", content: "# A" },
          { path: "b.md", content: "# B" },
        ],
        { limits: { maxFiles: 1 } },
      ),
    ).toThrowError(expect.objectContaining({ code: "limit_exceeded" }));
  });

  it("rejects invalid UTF-8 bytes at document decode time", () => {
    expect(() =>
      parseMarkdownLibrary([{ path: "book.md", content: Uint8Array.from([0xff]) }], {
        mode: "single",
      }),
    ).toThrowError(expect.objectContaining({ code: "invalid_utf8" }));
  });

  it("applies search query and result limits", () => {
    const library = parseMarkdownLibrary([{ path: "book.md", content: "# Book\n\ncontent" }], {
      mode: "single",
      limits: { maxSearchQueryLength: 3 },
    });
    const index = buildSearchIndex(library, { limits: { maxSearchQueryLength: 3 } });
    expect(() => searchIndex(index, "long query")).toThrowError(
      expect.objectContaining({ code: "limit_exceeded" }),
    );
  });
});