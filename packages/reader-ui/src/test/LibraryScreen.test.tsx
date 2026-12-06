import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { LibraryScreen } from "../components/LibraryScreen";
import type { LibraryItem } from "../types";

const items: LibraryItem[] = [
  {
    id: "a",
    title: "浮力",
    subtitle: "物理",
    excerpt: "从曹冲称象理解浮力。",
    progress: 0.42,
    lastOpenedAt: Date.now(),
    versionLabel: "版本 v3",
    status: "ready",
  },
  {
    id: "b",
    title: "线性代数直觉",
    subtitle: "数学",
    progress: 0.12,
    lastOpenedAt: Date.now() - 86_400_000,
    status: "draft",
  },
];

describe("LibraryScreen", () => {
  it("filters the shelf and opens a result", async () => {
    const onOpen = vi.fn();
    const { container } = render(<LibraryScreen items={items} onOpen={onOpen} />);
    expect(container.querySelector(".reader-library-brand-mark")?.getAttribute("src")).toContain("reader-brand");
    await userEvent.type(screen.getByRole("searchbox", { name: "搜索教程" }), "线性");
    expect(screen.queryByText("浮力")).not.toBeInTheDocument();
    expect(screen.getByText("线性代数直觉")).toBeInTheDocument();
    const row = screen.getByText("线性代数直觉").closest("article");
    expect(row).not.toBeNull();
    await userEvent.click(within(row!).getByRole("button", { name: "阅读" }));
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: "b" }));
  });

  it("exposes import, export and remove operations", async () => {
    const onImport = vi.fn();
    const onImportFolder = vi.fn();
    const onExport = vi.fn();
    const onRemove = vi.fn();
    render(
      <LibraryScreen
        items={items}
        onOpen={vi.fn()}
        onImport={onImport}
        onImportFolder={onImportFolder}
        onExport={onExport}
        onRemove={onRemove}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "导入 Markdown" }));
    await userEvent.click(screen.getByRole("button", { name: "导入文件夹" }));
    expect(onImport).toHaveBeenCalledOnce();
    expect(onImportFolder).toHaveBeenCalledOnce();
    await userEvent.click(screen.getByRole("button", { name: "导出 Markdown：浮力" }));
    await userEvent.click(screen.getByRole("button", { name: "移除：浮力" }));
    expect(onExport).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }));
    expect(onRemove).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }));
  });

  it("shows a busy state and disables both top-bar import actions", () => {
    render(
      <LibraryScreen
        items={items}
        onOpen={vi.fn()}
        onImport={vi.fn()}
        onImportFolder={vi.fn()}
        busy
      />,
    );

    expect(screen.getByRole("button", { name: "正在导入，Markdown 导入暂不可用" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "正在导入，文件夹导入暂不可用" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("正在导入，请稍候");
  });

  it("shows the empty shelf and a searchable no-result state", async () => {
    const { rerender } = render(<LibraryScreen items={[]} onOpen={vi.fn()} onImport={vi.fn()} />);
    expect(screen.getByText("书架为空")).toBeInTheDocument();
    rerender(<LibraryScreen items={items} onOpen={vi.fn()} />);
    await userEvent.type(screen.getByRole("searchbox", { name: "搜索教程" }), "不存在的教程");
    expect(screen.getByText("没有找到教程")).toBeInTheDocument();
  });
});
