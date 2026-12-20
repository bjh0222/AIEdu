import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ReaderScreen } from "../components/ReaderScreen";
import { SettingsSheet } from "../components/SettingsSheet";
import { DEFAULT_READER_SETTINGS, type ReaderDocument } from "../types";

const documentFixture: ReaderDocument = {
  id: "buoyancy",
  title: "浮力：从生活现象到物理模型",
  collection: "物理",
  versionLabel: "版本 v3",
  statusLabel: "草稿",
  qualityLabel: "题答检查 · 未校准 · 未专业认证",
  markdown: "# 浮力\n\n浮力来自排开的液体。\n\n## 公式\n\n阿基米德原理为 $F=ρgV$。\n\n## 练习\n\n计算物体受到的浮力。",
};

function setViewport(width: number, height: number) {
  Object.defineProperty(window, "innerWidth", { configurable: true, value: width });
  Object.defineProperty(window, "innerHeight", { configurable: true, value: height });
}

describe("ReaderScreen", () => {
  it("renders top controls without a bottom toolbar, opens the toc and toggles chrome", async () => {
    setViewport(390, 844);
    const { container } = render(<ReaderScreen document={documentFixture} />);
    expect(screen.queryByText("草稿")).not.toBeInTheDocument();
    expect(screen.queryByText(/题答检查/)).not.toBeInTheDocument();
    const root = container.querySelector<HTMLElement>(".reader-screen");
    expect(root).toHaveAttribute("data-layout", "mobile");
    expect(container.querySelector(".reader-mobile-toolbar")).toBeNull();
    expect(screen.queryByRole("navigation", { name: "阅读工具" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "目录" }));
    expect(screen.getByRole("dialog", { name: "目录" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "关闭" }));

    const bodyText = screen.getByText("浮力来自排开的液体。");
    await userEvent.click(bodyText);
    expect(root).toHaveAttribute("data-chrome", "hidden");
    await userEvent.click(bodyText);
    expect(root).toHaveAttribute("data-chrome", "visible");
  });

  it("does not toggle chrome while text is selected", async () => {
    setViewport(390, 844);
    const selection = { isCollapsed: false, toString: () => "浮力来自排开的液体。" } as Selection;
    vi.spyOn(window, "getSelection").mockReturnValue(selection);
    const { container } = render(<ReaderScreen document={documentFixture} />);
    await userEvent.click(screen.getByText("浮力来自排开的液体。"));
    expect(container.querySelector(".reader-screen")).toHaveAttribute("data-chrome", "visible");
  });

  it("applies settings immediately and preserves 200 percent font size", async () => {
    setViewport(390, 844);
    const { container } = render(
      <ReaderScreen document={documentFixture} settings={{ ...DEFAULT_READER_SETTINGS, fontSize: 36 }} />,
    );
    const root = container.querySelector<HTMLElement>(".reader-screen");
    expect(root?.style.getPropertyValue("--reader-font-size")).toBe("36px");
    await userEvent.click(screen.getByRole("button", { name: "阅读设置" }));
    expect(screen.getByRole("dialog", { name: "阅读设置" })).toBeInTheDocument();
    expect(screen.getByText("200%")).toBeInTheDocument();
  });

  it("keeps reading settings and exposes the device sync entry", async () => {
    const onChange = vi.fn();
    const onOpenSync = vi.fn();
    render(
      <SettingsSheet
        open
        settings={{ ...DEFAULT_READER_SETTINGS }}
        onChange={onChange}
        onOpenSync={onOpenSync}
        syncSummary="配对电脑，获取已有教程和资料"
      />,
    );

    expect(screen.getByText("主题")).toBeInTheDocument();
    expect(screen.getByText("配对电脑，获取已有教程和资料")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "设备与同步" }));
    expect(onOpenSync).toHaveBeenCalledOnce();
  });

  it("applies theme changes immediately", async () => {
    setViewport(390, 844);
    const { container } = render(<ReaderScreen document={documentFixture} defaultSettings={{ ...DEFAULT_READER_SETTINGS }} />);
    await userEvent.click(screen.getByRole("button", { name: "阅读设置" }));
    await userEvent.click(screen.getByRole("button", { name: "夜墨" }));
    expect(container.querySelector(".reader-screen")).toHaveAttribute("data-theme", "night");
  });

  it.each([
    { width: 1280, height: 800, layout: "expanded", rail: true },
    { width: 768, height: 1024, layout: "tablet", rail: true },
    { width: 844, height: 390, layout: "mobile", rail: false },
    { width: 390, height: 844, layout: "mobile", rail: false },
  ])("selects $layout layout at $width x $height without a bottom toolbar", ({ width, height, layout, rail }) => {
    setViewport(width, height);
    const { container } = render(<ReaderScreen document={documentFixture} />);
    expect(container.querySelector(".reader-screen")).toHaveAttribute("data-layout", layout);
    expect(Boolean(container.querySelector(".reader-rail"))).toBe(rail);
    expect(container.querySelector(".reader-mobile-toolbar")).toBeNull();
    expect(screen.queryByRole("navigation", { name: "阅读工具" })).not.toBeInTheDocument();
  });

  it("adds a bookmark at the current heading", async () => {
    setViewport(390, 844);
    const onAddBookmark = vi.fn();
    render(<ReaderScreen document={documentFixture} onAddBookmark={onAddBookmark} />);
    await userEvent.click(screen.getByRole("button", { name: "添加当前书签" }));
    expect(onAddBookmark).toHaveBeenCalledWith(expect.objectContaining({
      headingId: "浮力",
      label: "浮力",
    }));
  });

  it("searches within the document and navigates to the result", async () => {
    setViewport(390, 844);
    const { container } = render(<ReaderScreen document={documentFixture} />);
    const searchButton = container.querySelector<HTMLButtonElement>('[aria-label="搜索"]');
    expect(searchButton).not.toBeNull();
    await userEvent.click(searchButton!);
    const input = container.querySelector<HTMLInputElement>('input[placeholder="搜索本书"]');
    expect(input).not.toBeNull();
    await userEvent.type(input!, "浮力");
    const results = Array.from(container.querySelectorAll<HTMLButtonElement>(".reader-search-result"));
    expect(results.length).toBeGreaterThan(0);
    await userEvent.click(results[0]);
    await waitFor(() => {
      expect(container.querySelector("mark.reader-search-hit")).not.toBeNull();
    });
    await waitFor(() => expect(HTMLElement.prototype.scrollTo).toHaveBeenCalled());
  });

  it("moves to the next chapter inside a multi-chapter document", async () => {
    setViewport(390, 844);
    vi.mocked(HTMLElement.prototype.scrollTo).mockClear();
    render(
      <ReaderScreen
        document={{
          id: "chapters",
          title: "章节测试",
          markdown: "# 第一章\n\n开始。\n\n# 第二章\n\n继续。",
        }}
      />,
    );
    const next = screen.getByRole("button", { name: /下一章/ });
    fireEvent.click(next);
    await waitFor(() => expect(HTMLElement.prototype.scrollTo).toHaveBeenCalled());
  });
});

  it("shows every chapter and section in the whole-tutorial table of contents", async () => {
    setViewport(390, 844);
    const onChapterSelect = vi.fn();
    render(
      <ReaderScreen
        document={{
          id: "unit-1",
          title: "第一章",
          markdown: "# 第一章\n\n## 第一节\n\n内容",
          activeChapterId: "unit-1",
          chapters: [
            { id: "unit-1", title: "第一章", markdown: "# 第一章\n\n## 第一节\n\n内容" },
            { id: "unit-2", title: "第二章", markdown: "# 第二章\n\n## 第二节\n\n内容" },
          ],
        }}
        onChapterSelect={onChapterSelect}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "目录" }));
    const dialog = screen.getByRole("dialog", { name: "目录" });
    expect(within(dialog).getByText("第一章")).toBeInTheDocument();
    expect(within(dialog).getByText("第二章")).toBeInTheDocument();
    expect(within(dialog).getByText("第一节")).toBeInTheDocument();
    expect(within(dialog).getByText("第二节")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByText("第二节"));
    expect(onChapterSelect).toHaveBeenCalledWith("unit-2", "第二节");
  });
