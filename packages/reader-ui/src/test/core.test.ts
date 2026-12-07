import { describe, expect, it } from "vitest";
import {
  extractHeadings,
  isSafeRelativeAssetPath,
  isSafeResolvedAssetUrl,
  normalizeReaderDisplayText,
  normalizeReaderSettings,
  searchMarkdown,
} from "../core";
import { DEFAULT_READER_SETTINGS } from "../types";

describe("reader core", () => {
  it("extracts headings outside fenced code and de-duplicates ids", () => {
    const markdown = [
      "# 浮力",
      "```md",
      "# 不是标题",
      "```",
      "## 公式",
      "## 公式",
    ].join("\n");
    expect(extractHeadings(markdown)).toEqual([
      { id: "浮力", text: "浮力", level: 1, line: 0 },
      { id: "公式", text: "公式", level: 2, line: 4 },
      { id: "公式-2", text: "公式", level: 2, line: 5 },
    ]);
  });

  it("searches headings and body with the nearest section anchor", () => {
    const markdown = "# 浮力\n\n阿基米德原理说明浮力。\n\n## 练习\n\n计算浮力大小。";
    const results = searchMarkdown(markdown, "浮力");
    expect(results.length).toBe(3);
    expect(results[0]).toMatchObject({ headingId: "浮力", headingText: "浮力" });
    expect(results[2]).toMatchObject({ headingId: "练习", headingText: "练习" });
  });

  it("rejects remote and traversal image paths", () => {
    expect(isSafeRelativeAssetPath("images/a.png")).toBe(true);
    expect(isSafeRelativeAssetPath("../secret.png")).toBe(false);
    expect(isSafeRelativeAssetPath("https://example.com/a.png")).toBe(false);
    expect(isSafeRelativeAssetPath("/root.png")).toBe(false);
    expect(isSafeResolvedAssetUrl("asset://localhost/a.png")).toBe(true);
    expect(isSafeResolvedAssetUrl(`${window.location.origin}/a.png`)).toBe(true);
    expect(isSafeResolvedAssetUrl("\\\\server\\share\\a.png")).toBe(false);
    expect(isSafeResolvedAssetUrl("https://example.com/a.png")).toBe(false);
  });

  it("normalizes settings and supports a 200 percent font size", () => {
    const settings = normalizeReaderSettings({ ...DEFAULT_READER_SETTINGS, fontSize: 36, lineHeight: 9, theme: "night" });
    expect(settings.fontSize).toBe(36);
    expect(settings.lineHeight).toBe(2.2);
    expect(settings.theme).toBe("night");
  });
  it("normalizes display entities once for headings and search", () => {
    const markdown = "## 条件 &gt; 0\n\n当 x &gt; 0 时成立。";
    const headings = extractHeadings(markdown);
    expect(headings[0]).toMatchObject({ text: "条件 > 0" });
    expect(searchMarkdown(markdown, ">")).toHaveLength(2);
    expect(normalizeReaderDisplayText("&amp;gt;")).toBe("&gt;");
    expect(extractHeadings("## &lt;script&gt;")[0]?.text).toBe("<script>");
  });});
