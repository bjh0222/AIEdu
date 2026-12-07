import { expect, test } from "@playwright/test";
import { fileURLToPath } from "node:url";
import path from "node:path";

const fixtureRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../fixtures/sample");

test("imports and reads a local Markdown library", async ({ page }) => {
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("button", { name: "导入", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "导入", exact: true })).toHaveCount(1);

  await page.getByRole("button", { name: "导入", exact: true }).click();
  await expect(page.getByRole("menuitem", { name: "导入 Markdown 文件" })).toBeVisible();
  const chooserPromise = page.waitForEvent("filechooser");
  await page.getByRole("menuitem", { name: "导入文件夹" }).click();
  const chooser = await chooserPromise;
  await chooser.setFiles(fixtureRoot);

  const firstBook = page.locator(".reader-library-row-main").first();
  await expect(firstBook).toBeVisible({ timeout: 15_000 });
  await expect(firstBook).not.toContainText("草稿");

  await page.getByRole("button", { name: /^导出：/ }).first().click();
  const exportDialog = page.getByRole("dialog", { name: "导出" });
  await expect(exportDialog).toBeVisible();
  const exportSurface = await exportDialog.evaluate((element) => {
    const style = getComputedStyle(element);
    const bounds = element.getBoundingClientRect();
    return {
      backgroundColor: style.backgroundColor,
      opacity: style.opacity,
      backdropFilter: style.backdropFilter,
      width: bounds.width,
      viewportWidth: innerWidth,
    };
  });
  expect(exportSurface.backgroundColor).not.toBe("transparent");
  expect(exportSurface.backgroundColor).not.toBe("rgba(0, 0, 0, 0)");
  expect(exportSurface.opacity).toBe("1");
  expect(exportSurface.backdropFilter).toBe("none");
  expect(exportSurface.width).toBeLessThan(exportSurface.viewportWidth);
  await expect(exportDialog).not.toContainText("质量与校准");
  await page.getByRole("button", { name: "关闭导出" }).click();

  await firstBook.click();
  await expect(page.locator(".reader-prose h1")).toContainText("定积分阅读样例");
  await expect(page.locator(".reader-paper-meta")).not.toContainText("草稿");
  await expect(page.locator(".reader-paper-meta")).not.toContainText("题答检查");
  await expect(page.locator(".reader-paper-meta")).not.toContainText("未校准");
  await expect(page.locator(".reader-quality-label")).toHaveCount(0);
  await expect(page.locator(".reader-prose .katex-display").first()).toBeVisible();
  expect(await page.locator(".reader-prose .katex").count()).toBeGreaterThanOrEqual(3);
  await expect(page.locator(".reader-prose")).not.toContainText("\\(");
  await expect(page.locator(".reader-prose")).not.toContainText("\\[");
  const questionGap = await page.locator(".reader-prose > ol li", { hasText: "第二道兼容公式题" }).first().evaluate((element) => {
    const style = getComputedStyle(element);
    return { marginTop: Number.parseFloat(style.marginTop), text: element.textContent ?? "" };
  });
  expect(questionGap.text).toContain("第二道兼容公式题");
  expect(questionGap.marginTop).toBeGreaterThan(10);

  const image = page.locator(".reader-prose img");
  await expect(image).toHaveCount(1);
  await image.scrollIntoViewIfNeeded();
  await expect.poll(() => image.evaluate((element) => (element as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
  await expect(page.getByText("图片缺失")).toHaveCount(0);

  const mermaid = page.locator(".reader-mermaid");
  await expect(mermaid).toHaveCount(1);
  await mermaid.scrollIntoViewIfNeeded();
  await expect(mermaid.locator(".reader-mermaid-diagram svg")).toBeVisible({ timeout: 15_000 });

  await expect(page.locator(".reader-mobile-toolbar")).toHaveCount(0);
  await expect(page.locator('.reader-topbar-actions [aria-label="搜索"]')).toBeVisible();
  const settingsButton = page.getByRole("button", { name: "阅读设置", exact: true });
  await settingsButton.click();
  const keepAwake = page.getByRole("switch", { name: /屏幕常亮/ });
  await expect(keepAwake).toBeVisible();
  await keepAwake.click();
  await expect(keepAwake).toHaveAttribute("aria-checked", "true");

  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
  expect(overflow).toBe(false);
});


test("keeps the mobile header search flexible and long input readable", async ({ page }, testInfo) => {
  test.skip(!testInfo.project.name.startsWith("phone"), "mobile header regression");
  await page.goto("/", { waitUntil: "domcontentloaded" });
  const search = page.getByRole("searchbox", { name: "搜索教程" });
  await expect(search).toBeVisible();
  const query = "很长很长的教程搜索文本用于验证输入不会被截断";
  await search.fill(query);
  const metrics = await page.locator(".reader-library-search").evaluate((element) => {
    const rect = element.getBoundingClientRect();
    const input = element.querySelector("input");
    return {
      width: rect.width,
      viewport: innerWidth,
      value: input?.value ?? "",
      overflow: document.documentElement.scrollWidth > innerWidth,
    };
  });
  expect(metrics.value).toBe(query);
  expect(metrics.width).toBeGreaterThan(140);
  expect(metrics.width).toBeLessThan(metrics.viewport);
  expect(metrics.overflow).toBe(false);
  await expect(page.getByRole("button", { name: "清空搜索" })).toBeVisible();
});
test("opens an opaque full-height settings sheet with device pairing", async ({ page }) => {
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "打开设置", exact: true }).click();

  const panel = page.locator(".reader-sheet.reader-app-settings");
  await expect(panel).toBeVisible();
  const surface = await panel.evaluate((element) => {
    const style = getComputedStyle(element);
    const bounds = element.getBoundingClientRect();
    return {
      backgroundColor: style.backgroundColor,
      height: bounds.height,
      viewportHeight: window.innerHeight,
      viewportWidth: window.innerWidth,
    };
  });
  expect(surface.backgroundColor).not.toBe("transparent");
  expect(surface.backgroundColor).not.toBe("rgba(0, 0, 0, 0)");
  const minimumCoverage = surface.viewportWidth <= 839 ? 0.94 : 0.85;
  expect(surface.height).toBeGreaterThanOrEqual(surface.viewportHeight * minimumCoverage);

  await expect(page.getByRole("button", { name: "设备与同步", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "设备与同步", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "设备与同步" })).toBeVisible();
  await expect(page.getByLabel("电脑地址")).toBeVisible();
  await expect(page.getByLabel("配对码")).toBeVisible();
});
