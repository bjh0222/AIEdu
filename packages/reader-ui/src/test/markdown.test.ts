import { describe, expect, it } from "vitest";
import { normalizeReaderMarkdown } from "../markdown";

describe("normalizeReaderMarkdown", () => {
  it("projects LaTeX inline and display delimiters into remark-math syntax", () => {
    const source = [
      "设 \\(n\\ge1\\)，求 \\[\\lim_{n\\to\\infty} S_n\\]。",
      "",
      "\\[",
      "\\frac{1}{2}",
      "\\]",
    ].join("\n");
    const result = normalizeReaderMarkdown(source);
    expect(result).toContain("$n\\ge1$");
    expect(result).toContain("$$\n\\lim_{n\\to\\infty} S_n\n$$");
    expect(result).toContain("$$\n\\frac{1}{2}\n$$");
    expect(result).not.toContain("\\(");
    expect(result).not.toContain("\\[");
  });

  it("normalizes compact Chinese emphasis and bare matrix environments", () => {
    const source = [
      "**一、**设 $n$ 阶矩阵，求行列式。",
      "",
      "\\begin{pmatrix}",
      "1 & 2 \\\\",
      "3 & 4",
      "\\end{pmatrix}",
      "",
      "已知线性空间 $W=\\left\\{ X \\in \\mathbb{R}^{2\\times2} \\mid X=\\begin{pmatrix}a&c\\\\c&b\\end{pmatrix} \\right\\}$。",
    ].join("\n");
    const result = normalizeReaderMarkdown(source);
    expect(result).toContain("**一、** 设");
    expect(result).toContain("$$\n\\begin{pmatrix}");
    expect(result).toContain("\\end{pmatrix}\n$$");
    expect(result).toContain("$W=\\left\\{");
  });

  it("adds flow-math line boundaries without touching code", () => {
    const source = [
      "$$",
      "\\begin{matrix}a&b\\\\c&d\\end{matrix}$$后文",
      "",
      "`\\(n\\ge1\\)`",
      "",
      "```text",
      "\\[x+y\\]",
      "```",
    ].join("\n");
    const result = normalizeReaderMarkdown(source);
    expect(result).toContain("\\end{matrix}\n$$");
    expect(result).toContain("后文");
    expect(result).toContain("`\\(n\\ge1\\)`");
    expect(result).toContain("\\[x+y\\]");
  });
});
