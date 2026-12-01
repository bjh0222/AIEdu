import { expect, test } from "@playwright/test";

test("cold start plays one splash, auto-closes, refresh does not replay", async ({ page }) => {

  await page.goto("/");

  const splash = page.locator('section[aria-label="AI Edu 开屏"]');
  await expect(splash).toBeVisible();
  await expect(splash.locator("p")).toHaveCount(1);
  await expect(splash.locator("p")).toContainText(/愿你有天蓝可往|愿你踏遍山川|愿你始终自由/);
  const splashImage = splash.locator('img[src*="/splash/"]');
  await expect(splashImage).toHaveCount(1);
  await expect(splashImage).toHaveAttribute("src", /\/splash\/(sky|green|distance)\.webp$/);
  await expect(splash.locator('img[src*="ai-edu-mark"]')).toHaveCount(1);

  const splashFonts = await Promise.all([
    splash.locator("p"),
    splash.locator('span[aria-label="AI Edu"]'),
    splash.locator("button[type=button]"),
  ].map((node) => node.evaluate((element) => getComputedStyle(element).fontFamily)));
  expect(new Set(splashFonts).size).toBe(1);
  expect(splashFonts[0]).toContain("STXingkai");
  expect(splashFonts[0]).toContain("华文行楷");

  const copyChars = splash.locator('p [data-writing="vertical"]');
  const brandChars = splash.locator('[data-writing="horizontal"]');
  await expect(copyChars.first()).toBeVisible();
  await expect(copyChars.first()).toHaveCSS("animation-name", /inkWriteVertical/);
  await expect(brandChars).toHaveCount(6);
  await expect(brandChars.first()).toHaveCSS("animation-name", /inkWriteHorizontal/);

  await page.waitForTimeout(3600);
  await expect(splash).toBeHidden();

  await page.reload();
  await expect(page.locator('section[aria-label="AI Edu 开屏"]')).toBeHidden();
});

test("mobile third splash uses its own image and whitespace copy position", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("aiedu.splash.index.v1", "1"));
  await page.goto("/");

  const splash = page.locator('section[aria-label="AI Edu 开屏"]');
  await expect(splash).toHaveAttribute("data-variant", "distance");
  await expect(splash.locator("p")).toContainText("愿你始终自由");

  const splashImage = splash.locator('img[src*="/splash/"]');
  const isMobilePortrait = await page.evaluate(() => matchMedia("(orientation: portrait) and (max-width: 767px)").matches);
  await expect.poll(() => splashImage.evaluate((image) => (image as HTMLImageElement).currentSrc))
    .toMatch(isMobilePortrait ? /\/splash\/distance-mobile\.webp$/ : /\/splash\/distance\.webp$/);

  if (isMobilePortrait) {
    const copyPosition = await splash.locator("p").evaluate((copy) => {
      const rect = copy.getBoundingClientRect();
      return {
        centerX: (rect.left + rect.width / 2) / window.innerWidth,
        centerY: (rect.top + rect.height / 2) / window.innerHeight,
      };
    });
    expect(copyPosition.centerX).toBeLessThan(0.4);
    expect(copyPosition.centerY).toBeLessThan(0.4);
  }
});

test("reduced motion shows calligraphy copy without writing animation", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");

  const splash = page.locator('section[aria-label="AI Edu 开屏"]');
  const firstChar = splash.locator('[data-writing="vertical"]').first();
  await expect(splash).toBeVisible();
  await expect(firstChar).toHaveCSS("animation-name", "none");
  await expect(firstChar).toHaveCSS("clip-path", "none");
  await expect(firstChar).toBeVisible();
});
