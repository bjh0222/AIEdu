import { expect, test } from "@playwright/test";
import { fileURLToPath } from "node:url";
import path from "node:path";

const fixtureRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../fixtures/sample");

test("imports and reads a local Markdown library", async ({ page }) => {
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await expect(page.getByLabel("导入文件夹", { exact: true }).first()).toBeVisible();

  const chooserPromise = page.waitForEvent("filechooser");
  await page.getByLabel("导入文件夹", { exact: true }).first().click();
  const chooser = await chooserPromise;
  await chooser.setFiles(fixtureRoot);

  await expect(page.getByRole("button", { name: "阅读", exact: true })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "阅读", exact: true }).click();
  await expect(page.locator(".reader-prose h1")).toContainText("定积分阅读样例");

  const image = page.locator(".reader-prose img");
  await expect(image).toHaveCount(1);
  await image.scrollIntoViewIfNeeded();
  await expect.poll(() => image.evaluate((element) => (element as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
  await expect(page.getByText("图片缺失")).toHaveCount(0);

  const mermaid = page.locator(".reader-mermaid");
  await expect(mermaid).toHaveCount(1);
  await mermaid.scrollIntoViewIfNeeded();
  await expect(mermaid.locator(".reader-mermaid-diagram svg")).toBeVisible({ timeout: 15_000 });

  const settingsButton = page.getByRole("button", { name: "阅读设置", exact: true });
  await settingsButton.click();
  const keepAwake = page.getByRole("switch", { name: /屏幕常亮/ });
  await expect(keepAwake).toBeVisible();
  await keepAwake.click();
  await expect(keepAwake).toHaveAttribute("aria-checked", "true");

  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
  expect(overflow).toBe(false);
});


test("opens an opaque full-height settings sheet with device pairing", async ({ page }) => {
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "设置", exact: true }).click();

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
