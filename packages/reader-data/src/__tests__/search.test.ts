import { describe, expect, it } from "vitest";

import { buildSearchIndex, parseMarkdownLibrary, searchIndex } from "../index";

function makeIndex() {
  const library = parseMarkdownLibrary(
    [
      {
        path: "calculus.md",
        content: "# Calculus\n\n## Derivatives\n\nThe derivative measures change.\n\nA derivative has a limit.\n",
      },
      {
        path: "algebra.md",
        content: "# 代数\n\n## 方程\n\n求解方程中的 x。\n",
      },
    ],
    { mode: "tutorial-folder", rootName: "Mathematics" },
  );
  return buildSearchIndex(library);
}

describe("searchIndex", () => {
  it("finds titles and body matches with snippets and locations", () => {
    const index = makeIndex();
    const result = searchIndex(index, "derivative", { limit: 20 });
    expect(result.totalMatches).toBeGreaterThan(1);
    expect(result.hits.some((hit) => hit.kind === "heading")).toBe(true);
    const bodyHit = result.hits.find((hit) => hit.kind === "body");
    expect(bodyHit).toBeDefined();
    expect(bodyHit?.line).toBeGreaterThan(0);
    expect(
      bodyHit?.snippet.text.slice(bodyHit?.snippet.matchStart, bodyHit?.snippet.matchEnd).toLowerCase(),
    ).toBe("derivative");
    expect(bodyHit?.headingAnchor).toBe("derivatives");
  });

  it("searches Chinese text and reports truncation", () => {
    const index = makeIndex();
    const result = searchIndex(index, "方程", { limit: 1 });
    expect(result.hits).toHaveLength(1);
    expect(result.hits[0].snippet.text).toContain("方程");
    expect(result.truncated).toBe(true);
  });

  it("returns an empty result for a blank query", () => {
    const result = searchIndex(makeIndex(), "   ");
    expect(result.hits).toEqual([]);
    expect(result.totalMatches).toBe(0);
  });

  it("rebuilds deterministically from the same library graph", () => {
    const first = makeIndex();
    const second = makeIndex();
    expect(second.sourceContentHash).toBe(first.sourceContentHash);
    expect(second.documents).toEqual(first.documents);
  });
});