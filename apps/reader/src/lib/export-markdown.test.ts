import { describe, expect, it } from "vitest";
import { sha256Text } from "@aiedu/reader-data";
import { buildBookExport, buildBookMarkdown, rewriteAssetLinks } from "./export-markdown";
import type { ReaderBook } from "./model";

const book: ReaderBook = {
  id: "book", title: "定积分 / 练习", rootName: "import", importedAt: "2026-12-05T00:00:00.000Z",
  contentHash: "hash", units: [{ id: "u1", title: "第一章", order: 1, sourceName: "01.md", contentHash: "u1", headings: [], markdown: "# 第一章\n\n![图](images/a.png)" }],
  assets: [{ path: "images/a.png", mime: "image/png", bytes: new Uint8Array([1]) }], warnings: [], sourceFiles: ["01.md"],
  version: { schema: "aiedu.reader.markdown.v1", taskId: "t1", version: 3, qualityScope: "correctness_only.v1", deliveryStatus: "draft" },
};

describe("Markdown export", () => {
  it("writes front matter, rewrites local assets and refuses remote links", () => {
    const text = buildBookMarkdown(book);
    expect(text).toContain("schema: \"aiedu.reader.markdown.v1\"");
    expect(decodeURI(text)).toContain("定积分 - 练习.assets/images/a.png");
    const delimiter = text.indexOf("\n---\n");
    expect(delimiter).toBeGreaterThan(0);
    const body = text.slice(delimiter + 5);
    const declared = /content_hash: "([0-9a-f]{64})"/u.exec(text.slice(0, delimiter));
    expect(declared?.[1]).toBe(sha256Text(body));
    expect(rewriteAssetLinks("![x](https://example.com/a.png)", new Set(["images/a.png"]), "assets")).toBe("![x](https://example.com/a.png)");
    expect(buildBookExport(book).map((file) => file.path)).toEqual(["定积分 - 练习.md", "定积分 - 练习.assets/images/a.png"]);
  });
});
