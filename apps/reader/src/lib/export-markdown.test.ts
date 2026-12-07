import { describe, expect, it } from "vitest";
import { buildBookExport, buildBookMarkdown } from "./export-markdown";
import type { ReaderBook } from "./model";

const localBook: ReaderBook = {
  id: "book", title: "定积分 / 练习", rootName: "import", importedAt: "2026-12-05T00:00:00.000Z",
  contentHash: "hash", units: [
    { id: "u1", title: "第一章", order: 1, sourceName: "01.md", contentHash: "u1", headings: [], markdown: "# 第一章\n\n![图](images/a.png)" },
    { id: "u2", title: "第二章", order: 2, sourceName: "02.md", contentHash: "u2", headings: [], markdown: "# 第二章\n\n正文" },
  ], assets: [{ path: "images/a.png", mime: "image/png", bytes: new Uint8Array([1]) }], warnings: [], sourceFiles: ["01.md", "02.md"],
  source: "local",
};

const syncedBook: ReaderBook = {
  ...localBook,
  id: "sync-book",
  source: "sync",
  remoteArtifactId: "artifact-1",
  version: { schema: "aiedu.reader.markdown.v1", taskId: "t1", artifactId: "artifact-1", version: 3, qualityScope: "correctness_only.v1", deliveryStatus: "draft" },
};

describe("Markdown export", () => {
  it("writes one text-only Markdown file without front matter or wrapper metadata", () => {
    const text = buildBookMarkdown(localBook);
    expect(text).not.toContain("aiedu_reader:");
    expect(text).not.toContain("quality_scope:");
    expect(text).not.toContain("# 定积分 / 练习");
    expect(text).toContain("![图](images/a.png)");
    expect(text).toContain("# 第一章");
    expect(text).toContain("# 第二章");
    expect(text).not.toContain("\n\n---\n\n");
    expect(buildBookExport(localBook).map((file) => file.path)).toEqual(["定积分 - 练习.md"]);
  });

  it("joins synced units as the fixed-version body without synthetic separators or metadata", () => {
    const text = buildBookMarkdown(syncedBook);
    expect(text).toContain("# 第一章");
    expect(text).toContain("# 第二章");
    expect(text).not.toContain("\n\n---\n\n");
    expect(text).not.toContain("aiedu_reader:");
  });
});
