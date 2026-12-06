import { describe, expect, it } from "vitest";

import { extractMarkdownHeadings, splitMarkdownUnits } from "../index";

describe("extractMarkdownHeadings", () => {
  it("ignores headings inside backtick and tilde fences", () => {
    const markdown = [
      "# Book",
      "",
      "```markdown",
      "# Not a heading",
      "```",
      "",
      "~~~ts",
      "## Also not a heading",
      "~~~",
      "",
      "## Chapter",
      "### Detail ###",
    ].join("\n");
    expect(extractMarkdownHeadings(markdown).map((heading) => heading.text)).toEqual([
      "Book",
      "Chapter",
      "Detail",
    ]);
  });

  it("supports setext headings and stable duplicate anchors", () => {
    const headings = extractMarkdownHeadings("Title\n=====\n\nPart\n----\n\n# Part\n");
    expect(headings.map((heading) => [heading.level, heading.text, heading.anchor])).toEqual([
      [1, "Title", "title"],
      [2, "Part", "part"],
      [1, "Part", "part-2"],
    ]);
  });

  it("splits navigation units only at the requested heading level", () => {
    const slices = splitMarkdownUnits("# One\nBody\n## Child\n# Two\nMore", {
      headingLevel: 1,
    });
    expect(slices.map((slice) => slice.title)).toEqual(["One", "Two"]);
    expect(slices[0].headings.map((heading) => heading.text)).toEqual(["One", "Child"]);
  });
});