import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { MarkdownContent } from "../components/MarkdownContent";

describe("MarkdownContent", () => {
  it("renders GFM, code, formulas and expandable answers", async () => {
    const { container } = render(
      <MarkdownContent
        markdown={[
          "# 题目",
          "",
          "| 方法 | 结果 |",
          "| --- | --- |",
          "| 浮力 | F=ρgV |",
          "",
          "公式：$a^2+b^2=c^2$",
          "",
          "```ts",
          "const value = 1;",
          "```",
          "",
          "## 参考答案",
          "答案是 $F=ρgV$。",
        ].join("\n")}
      />,
    );


    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(container.querySelector(".katex")).not.toBeNull();
    expect(screen.getByText("const value = 1;")).toBeInTheDocument();
    const summary = screen.getByText("参考答案");
    const details = summary.closest("details");
    expect(details).not.toBeNull();
    expect(details).toHaveClass("reader-answer-separated");
    expect(details).not.toHaveAttribute("open");
    await userEvent.click(summary);
    expect(details).toHaveAttribute("open");
  });

  it("blocks raw HTML and remote images", () => {
    const { container } = render(
      <MarkdownContent
        markdown={[
          "<script>window.__readerXss = true</script>",
          "<iframe src=\"https://example.com\"></iframe>",
          "![远程](https://example.com/a.png)",
        ].join("\n\n")}
      />,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("iframe")).toBeNull();
    expect(container).not.toHaveTextContent("window.__readerXss");
    expect(screen.getByRole("img", { name: "图片缺失：远程" })).toHaveTextContent("图片缺失");
  });

  it("resolves only safe relative assets through the host callback", () => {
    const resolveAssetUrl = vi.fn((source: string) => `/local/${source.replace("./", "")}`);
    render(
      <MarkdownContent
        markdown={[
          "![图](./images/a.png)",
          "![越界](../secret.png)",
        ].join("\n\n")}
        resolveAssetUrl={resolveAssetUrl}
      />,
    );
    expect(resolveAssetUrl).toHaveBeenCalledTimes(1);
    expect(resolveAssetUrl).toHaveBeenCalledWith("./images/a.png");
    expect(screen.getByAltText("图")).toHaveAttribute("src", "/local/images/a.png");
    expect(screen.getByRole("img", { name: "图片缺失：越界" })).toBeInTheDocument();
  });

  it("navigates internal anchors through reader heading ids", async () => {
    vi.mocked(HTMLElement.prototype.scrollIntoView).mockClear();
    render(<MarkdownContent markdown={"[跳到公式](#公式)\n\n## 公式\n\n内容"} />);
    const link = screen.getByRole("link", { name: "跳到公式" });
    await userEvent.click(link);
    expect(HTMLElement.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it("uses a safe lazy fallback for Mermaid", () => {
    render(<MarkdownContent markdown={"```mermaid\ngraph TD\nA-->B\n```"} />);
    expect(screen.getByText("图表")).toBeInTheDocument();
    expect(screen.getByText(/graph TD/)).toBeInTheDocument();
  });

  it("normalizes entities in text and math without activating raw HTML", () => {
    const { container } = render(
      <MarkdownContent
        markdown={[
          "条件 &gt;0，小于 &lt;，连接 &amp;，数字 &#62;，十六进制 &#x3E;。",
          "",
          "$x &gt; 0$",
          "",
          "`&gt;`",
          "",
          "```text",
          "&gt;",
          "```",
          "",
          "&lt;script&gt;window.__entityXss = true&lt;/script&gt;",
          "",
          "双重编码 &amp;gt;",
        ].join("\n")}
      />,
    );
    expect(container).toHaveTextContent("条件 >0，小于 <，连接 &，数字 >，十六进制 >。");
    expect(container.querySelector(".katex")).not.toBeNull();
    expect(container.querySelector(".katex-error")).toBeNull();
    expect(container.querySelector("p > code")?.textContent).toBe("&gt;");
    expect(container.querySelector("pre code")?.textContent).toContain("&gt;");
    expect(container.querySelector("script")).toBeNull();
    expect(container).toHaveTextContent("<script>window.__entityXss = true</script>");
    expect(container).toHaveTextContent("双重编码 &gt;");
  });
  it("marks search matches without changing the source", () => {
    const { container } = render(<MarkdownContent markdown={"浮力来自排开的液体。浮力大小取决于体积。"} highlightQuery="浮力" />);
    expect(container.querySelectorAll("mark.reader-search-hit")).toHaveLength(2);
  });
  it("renders LaTeX delimiters and attached flow math", () => {
    const { container } = render(
      <MarkdownContent
        markdown={[
          "设 \\(n\\ge1\\)，定义",
          "",
          "\\[",
          "S_n=\\sum_{k=1}^{n}\\left(\\frac{n}{n^2+k^2}+\\frac{1}{n+k}\\right)",
          "\\]",
          "",
          "求 \\(\\lim_{n\\to\\infty}S_n\\)。",
          "",
          "$$",
          "\\begin{matrix}a&b\\\\c&d\\end{matrix}$$后文",
        ].join("\n")}
      />,
    );
    expect(container.querySelectorAll(".katex").length).toBeGreaterThanOrEqual(4);
    expect(container.querySelector(".katex-display")).not.toBeNull();
    expect(container).not.toHaveTextContent("\\(");
    expect(container).not.toHaveTextContent("\\[");
  });

  it("renders the screenshot-like exam Markdown without leaking raw TeX or emphasis markers", () => {
    const { container } = render(
      <MarkdownContent
        markdown={[
          "**一、**设 $n$ 阶矩阵 $A_n=[a_{ij}]$，其中对角线元素 $a_{ii}=2$，非对角线元素 $a_{ij}=(-1)^{i-j}(i\\ne j)$。求行列式 $|A|$。",
          "",
          "**二、**设 $A \\in M_{m\\times n}$，若方程组 $Ax=b$ 有 $x_1,x_2$ 两个不同解。",
          "",
          "1. 若 $n \\le m$，是否存在 $c$，使得 $Ax=c$ 无解？",
          "",
          "**五、**已知线性空间 $V=\\mathbb{R}^{2\\times2}$ 中定义加法和数乘，线性空间",
          "",
          "$W=\\left\\{ X \\in \\mathbb{R}^{2\\times2} \\mid X=\\begin{pmatrix} a & c \\\\ c & b \\end{pmatrix}, a,b,c \\in \\mathbb{R} \\right\\}$。证明：",
          "",
          "1. $W$ 是 $V$ 的子空间；",
          "",
          "2. $\\alpha_{1}=\\begin{pmatrix}1&1\\\\1&1\\end{pmatrix}$，$\\alpha_{2}=\\begin{pmatrix}1&0\\\\0&1\\end{pmatrix}$ 是 $W$ 的一组基；",
        ].join("\n")}
      />,
    );
    const visible = Array.from(container.querySelectorAll(".katex-html"))
      .map((node) => node.textContent ?? "").join(" ");
    expect(visible).not.toContain("\\begin");
    expect(visible).not.toContain("\\mathbb");
    expect(container.textContent ?? "").not.toContain("**");
    expect(container.querySelector("strong")?.textContent).toBe("一、");
    expect(container.querySelectorAll(".katex").length).toBeGreaterThanOrEqual(6);
    expect(container.querySelector(".katex-error")).toBeNull();
  });

  it("supports GFM task lists, footnotes and table overflow wrapping", () => {
    const { container } = render(
      <MarkdownContent
        markdown={[
          "- [x] 已完成",
          "- [ ] 待完成",
          "",
          "脚注引用[^1]。",
          "",
          "[^1]: 脚注正文。",
          "",
          "| 列一 | 列二 |",
          "| --- | --- |",
          "| 很长的内容 | 公式 $x^2$ |",
        ].join("\n")}
      />,
    );
    expect(container.querySelectorAll('input[type="checkbox"]')).toHaveLength(2);
    expect(container.querySelector('input[type="checkbox"]')).toBeChecked();
    expect(container.querySelector(".footnotes")).not.toBeNull();
    expect(container.querySelector(".reader-table-wrap")).not.toBeNull();
    expect(container.querySelector(".katex")).not.toBeNull();
  });

  it("restarts question spacing after a later top-level section follows answers", () => {
    const { container } = render(
      <MarkdownContent
        markdown={[
          "## 第一节",
          "",
          "**1.** 第一题",
          "",
          "**2.** 第二题",
          "",
          "### 参考答案",
          "",
          "第一题答案。",
          "",
          "## 第二节",
          "",
          "**1.** 下一章第一题",
          "",
          "**2.** 下一章第二题",
        ].join("\n")}
      />,
    );
    expect(container.querySelectorAll("p.reader-question-start")).toHaveLength(4);
  });
});
