import { expect, test } from "@playwright/test";
import { createHash } from "node:crypto";
import { IDS, SAMPLE, finding, location, mockBackend, runSnapshot, versionRead as fixtureVersionRead } from "./fixtures/build";

// 方法标签：fixture（经 page.route 注入后端同形状响应）。只证明前端行为，不是 AT/DEV-G 专业通过证据。
// 对应 AT-03-R01—R13（阅读器能力）与 AT-10 定位/过期。
const versionRead = (...args: Parameters<typeof fixtureVersionRead>) => {
  const value = fixtureVersionRead(...args);
  return {
    ...value,
    export_binding: {
      task_id: IDS.task,
      artifact_id: IDS.artifact,
      version_id: value.version_id,
      run_id: IDS.run,
      state_revision: 5,
      checkpoint_hash: "d".repeat(64),
      content_hash: value.content_hash,
      quality_hash: value.quality_hash,
      current_version_id: IDS.v2,
      is_current: value.version_id === IDS.v2,
    },
  };
};

// Windows 剪贴板读回时把换行变成 CRLF；比较前只归一换行符，其余逐字相等。
const clip = async (page: import("@playwright/test").Page) => {
  const raw = await page.evaluate(() => navigator.clipboard.readText());
  return raw.replace(/\r\n/g, "\n");
};

const digest = (value: string) => createHash("sha256").update(value).digest("hex");
const chapter = (unitId: string, title: string, body: string, over: Record<string, unknown> = {}) => ({
  unit_id: unitId,
  artifact_role: "chapter",
  artifact_roles: ["chapter"],
  depends_on: [],
  body,
  content_hash: digest(body),
  blob_hash: digest(body),
  generation_state: "draft_ready",
  title,
  ...over,
});
const versionWithUnits = (units: ReturnType<typeof chapter>[]) => {
  const base = versionRead(IDS.v2, 2, units[0]?.body ?? "", []);
  return { ...base, content_hash: digest(units.map((unit) => unit.body).join("\n")), content: { ...base.content, units } };
};

async function open(page: import("@playwright/test").Page, opts: { findings?: unknown[] } = {}) {
  const v = versionRead(IDS.v2, 2, SAMPLE, opts.findings ?? []);
  const calls = await mockBackend(page, { snapshot: () => runSnapshot({ quality: v.quality }), versions: { [IDS.v2]: v } });
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await page.goto(`/tasks/${IDS.task}/read`);
  await page.waitForSelector(".prose h1");
  return { calls, errors };
}

test.describe("阅读器 AT-03", () => {
  test("多行矩阵紧贴双美元定界符：不吞后文且标题锚点保真", async ({ page }) => {
    const body = String.raw`# Matrix projection

**1.** Calculate
$$D=\begin{vmatrix}
a&b\\
c&d
\end{vmatrix}.$$
The next question remains readable.

## Reference answers

The answer is $ad-bc$.`;
    const v = versionRead(IDS.v2, 2, body, []);
    const calls = await mockBackend(page, { snapshot: () => runSnapshot({ quality: v.quality }), versions: { [IDS.v2]: v } });
    await page.goto(`/tasks/${IDS.task}/read`);
    await expect(page.locator('.prose .math-block .katex')).toHaveCount(1);
    await expect(page.locator('.prose .math-fail')).toHaveCount(0);
    await expect(page.locator('.prose')).toContainText('The next question remains readable.');
    await expect(page.locator('.prose h2#reference-answers')).toHaveText('Reference answers#');
    // 2026-11-22 起首载会先 POST /session 配对（Agent2 修复首载 401 报错），
    // 故只断言除配对外无任何写请求。
    expect(calls.filter((c) => c.url !== "/session").every((c) => c.method === "GET")).toBe(true);
  });

  test("兼容 \\(...\\) 与 \\[...\\] 公式定界符并保留下标渲染", async ({ page }) => {
    const body = String.raw`# LaTeX 定界符

设 \(x_0\) 与 \(\frac{1}{2}\)，计算：

\[
\int_0^1 x^2\,dx.
\]`;
    const v = versionRead(IDS.v2, 2, body, []);
    await mockBackend(page, { snapshot: () => runSnapshot({ quality: v.quality }), versions: { [IDS.v2]: v } });
    await page.goto(`/tasks/${IDS.task}/read`);
    await expect(page.locator(".prose .math-inline .katex")).toHaveCount(2);
    await expect(page.locator(".prose .math-block .katex")).toHaveCount(1);
    await expect(page.locator(".prose .math-fail")).toHaveCount(0);
    await expect(page.getByLabel("公式：x_0")).toBeVisible();
  });

  test("连续解答题之间保留三行视觉间距", async ({ page }) => {
    const body = String.raw`# 专题

**1.** 第一道解答题，先计算：

$$
\int_0^1 x^2\,dx.
$$

并说明所用方法。

**2.** 第二道解答题。

### 参考答案

**1.** 第一题答案。

**2.** 第二题答案。`;
    const v = versionRead(IDS.v2, 2, body, []);
    await mockBackend(page, { snapshot: () => runSnapshot({ quality: v.quality }), versions: { [IDS.v2]: v } });
    await page.goto(`/tasks/${IDS.task}/read`);
    const first = page.locator(".prose p.question-block", { hasText: "第一道解答题" });
    const second = page.locator(".prose p.question-block", { hasText: "第二道解答题" });
    const continuation = page.locator(".prose p.question-block", { hasText: "并说明所用方法" });
    await expect(first).toHaveClass(/question-start/);
    await expect(continuation).not.toHaveClass(/question-start/);
    await expect(second).toContainText("第二道");
    const spacing = await second.evaluate((node) => {
      const style = getComputedStyle(node);
      return { gap: Number.parseFloat(style.marginTop), line: Number.parseFloat(style.lineHeight) };
    });
    expect(spacing.gap).toBeGreaterThanOrEqual(spacing.line * 3 - 1);
    const continuationSpacing = await continuation.evaluate((node) => {
      const style = getComputedStyle(node);
      return { gap: Number.parseFloat(style.marginTop), line: Number.parseFloat(style.lineHeight) };
    });
    expect(continuationSpacing.gap).toBeLessThan(continuationSpacing.line * 2);
    await expect(page.locator(".prose p.question-block")).toHaveCount(3);
    await expect(page.locator(".prose p", { hasText: "第一题答案" })).not.toHaveClass(/question-block/);
  });

  test("选择题题干与选项零额外间距，并按宽度使用 4/2/1 列", async ({ page }) => {
    const body = String.raw`# 专题


**4.** 题干

A. 选项一
B. 选项二
C. 选项三
D. 选项四

**5.** 下一道题

**6.** 长选项题

A. 这是用于验证内容明显超过可用宽度的第一个长选项，必须独占一行显示
B. 这是用于验证内容明显超过可用宽度的第二个长选项，必须独占一行显示
C. 这是用于验证内容明显超过可用宽度的第三个长选项，必须独占一行显示
D. 这是用于验证内容明显超过可用宽度的第四个长选项，必须独占一行显示

### 参考答案

**4.** 答案四。`;
    const v = versionRead(IDS.v2, 2, body, []);
    await mockBackend(page, { snapshot: () => runSnapshot({ quality: v.quality }), versions: { [IDS.v2]: v } });
    await page.goto(`/tasks/${IDS.task}/read`);
    const question = page.locator(".prose p.question-block", { hasText: "题干" });
    const options = page.locator(".prose > .question-options").first();
    const nextQuestion = page.locator(".prose p.question-block", { hasText: "下一道题" });
    const longOptions = page.locator(".prose > .question-options").nth(1);
    await expect(question).toHaveClass(/question-start/);
    await expect(options).toBeVisible();
    await expect(options.locator(":scope > .question-option")).toHaveCount(4);
    await expect(nextQuestion).toHaveClass(/question-start/);
    await expect(options).toHaveAttribute("data-columns", /^(4|2|1)$/);
    await expect(longOptions).toHaveAttribute("data-columns", "1");
    const optionSpacing = await options.evaluate((node) => {
      const style = getComputedStyle(node);
      return { gap: Number.parseFloat(style.marginTop), line: Number.parseFloat(style.lineHeight) };
    });
    const questionSpacing = await nextQuestion.evaluate((node) => {
      const style = getComputedStyle(node);
      return { gap: Number.parseFloat(style.marginTop), line: Number.parseFloat(style.lineHeight) };
    });
    expect(optionSpacing.gap).toBe(0);
    expect(questionSpacing.gap).toBeGreaterThanOrEqual(questionSpacing.line * 3 - 1);
    await expect(page.locator(".prose p", { hasText: "答案四" })).not.toHaveClass(/question-block/);
  });

  test("R01 表格：真实 DOM，宽表局部滚动，整页不溢出", async ({ page }) => {
    await open(page);
    const tables = page.locator(".prose table");
    await expect(tables).toHaveCount(2);
    await expect(tables.first().locator("thead tr")).toHaveCount(1);
    await expect(tables.first().locator("tbody tr")).toHaveCount(2);
    await expect(tables.first().locator("tbody tr").first().locator("td")).toHaveCount(3);
    const wide = page.locator(".table-scroll").nth(1);
    expect(await wide.evaluate((e) => e.scrollWidth > e.clientWidth)).toBe(true); // 宽表在自身容器内滚动
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)).toBe(true);
  });

  test("R01b 判断题作答位：只把精确 wrapper 槽位渲染成右对齐复选框", async ({ page }) => {
    const body = String.raw`# 判断练习

**1.** 判断题题干。

<p align="right"><input type="checkbox"> </p>

<p align="left"><input type="checkbox"> </p>`;
    const v = versionRead(IDS.v2, 2, body, []);
    await mockBackend(page, { snapshot: () => runSnapshot({ quality: v.quality }), versions: { [IDS.v2]: v } });
    await page.goto(`/tasks/${IDS.task}/read`);
    const slot = page.locator(".prose > p.answer-slot");
    await expect(slot).toHaveCount(1);
    await expect(slot).toHaveCSS("text-align", "right");
    await expect(slot.locator('input[type="checkbox"]')).toHaveCount(1);
    await expect(page.locator(".prose input[type=checkbox]")).toHaveCount(1);
  });

  test("R02 代码块：pre/code=2，复制等于原 source", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await open(page);
    await expect(page.locator(".prose pre code")).toHaveCount(2 + 1 /* 含失败的 mermaid 降级块 */);
    const buttons = page.locator(".code-block [data-copy-source]");
    const src1 = 'def riemann(f, a, b, n):\n    dx = (b - a) / n\n    return sum(f(a + i * dx) for i in range(1, n + 1)) * dx   # 右端点';
    await buttons.nth(0).click();
    expect(await clip(page)).toBe(src1);
    await buttons.nth(1).click();
    expect(await clip(page)).toBe("中文  空格   与\n换行");
  });

  test("R03 公式：行内/块级成功，错误公式降级显示原文，可复制原 TeX", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await open(page);
    await expect(page.locator(".math-block .katex-display, .math-block .katex").first()).toBeVisible();
    expect(await page.locator(".math-inline .katex").count()).toBeGreaterThanOrEqual(3);
    await expect(page.locator(".math-fail")).toHaveCount(1);
    await expect(page.locator(".math-fail code")).toContainText("\\frac{1}{");
    await page.locator(".math-block").first().focus();
    await page.locator(".math-copy").first().click();
    expect(await clip(page)).toContain("S_n = \\sum_{i=1}^{n} f(x_i)\\,\\Delta x");
  });

  test("R04 callout / R06 块引用 / R05 任务列表 / R08 高亮", async ({ page }) => {
    await open(page);
    await expect(page.locator("aside.callout")).toHaveCount(1);
    await expect(page.locator("aside.callout .callout-title")).toHaveText("注释");
    await expect(page.locator("aside.callout")).toContainText("为什么取右端点");
    await expect(page.locator(".prose blockquote")).toHaveCount(1);
    await expect(page.locator(".prose blockquote")).toContainText("普通块引用");
    const boxes = page.locator('.prose input[type="checkbox"]');
    await expect(boxes).toHaveCount(2);
    expect(await boxes.nth(0).isChecked()).toBe(true);
    expect(await boxes.nth(1).isChecked()).toBe(false);
    await boxes.nth(1).check();
    await expect(boxes.nth(1)).toBeChecked();
    await boxes.nth(1).uncheck();
    await expect(boxes.nth(1)).not.toBeChecked();
    await expect(page.locator(".prose mark")).toHaveCount(2);
    await expect(page.locator(".prose mark").nth(0)).toHaveText("重点内容");
    await expect(page.locator(".prose pre mark")).toHaveCount(0);
  });

  test("R07 脚注：引用与返回链接各 1，正文出现 1 次", async ({ page }) => {
    await open(page);
    await expect(page.locator("a[data-footnote-ref]")).toHaveCount(1);
    await expect(page.locator("a[data-footnote-backref]")).toHaveCount(1);
    await expect(page.locator("section[data-footnotes]")).toContainText("脚注正文只出现一次");
    expect(await page.locator(".prose").innerText().then((t) => t.split("脚注正文只出现一次").length - 1)).toBe(1);
  });

  test("R09 Mermaid：合法图渲染，错误图降级为可复制源代码", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await open(page);
    await expect(page.locator(".mermaid-figure svg")).toHaveCount(1);
    await expect(page.locator(".mermaid-fallback")).toHaveCount(1);
    await page.locator(".mermaid-fallback [data-copy-source]").click();
    expect(await clip(page)).toBe("graph TD\n  A[这是一个语法错误的图 -->");
  });

  test("R10 标题与目录：4 个唯一锚点，目录项落到对应标题（窄屏经“目录”抽屉）", async ({ page }) => {
    await open(page);
    const ids = await page.locator(".prose h2[id], .prose h3[id]").evaluateAll((els) => els.map((e) => e.id));
    expect(new Set(ids).size).toBe(ids.length);
    const narrow = (page.viewportSize()?.width ?? 1440) < 1024;
    if (narrow) await page.getByRole("button", { name: "目录", exact: true }).click();
    const scope = narrow ? page.getByRole("dialog", { name: "目录" }) : page.locator(".ruler");
    await scope.locator(".tick", { hasText: "用代码验证" }).click();
    await expect(page).toHaveURL(/#.+/);
    const hash = new URL(page.url()).hash.slice(1);
    await expect(page.locator(`#${decodeURIComponent(hash)}`)).toContainText("用代码验证");
    if (narrow) await expect(page.getByRole("dialog", { name: "目录" })).toBeHidden(); // 跳转后抽屉关闭
  });

  test("R11 WikiLink：有效定位同版本标题，缺失目标明确显示，无悬空链接", async ({ page }) => {
    await open(page);
    await expect(page.locator("a.wiki-link")).toHaveCount(1);
    await expect(page.locator(".wiki-missing")).toContainText("目标不存在");
    expect(await page.locator('a[href^="#wiki"]').count()).toBe(0); // 没有残留的占位链接
    await expect(page.locator(".prose")).not.toContainText("[[");   // 悬空双链 = 0
  });

  test("ReaderTarget：跨 unit wiki 切换、等待渲染、定位标题并同步 URL/历史", async ({ page }) => {
    const firstFiller = Array.from({ length: 28 }, (_, index) => `第一章填充段落 ${index + 1}：用于验证目标标题可滚动到顶部。`).join("\n\n");
    const first = `# 第一章\n\n继续阅读[[第二章#方法|方法]]。\n\n${firstFiller}\n\n## 本章小结\n\n${firstFiller}\n\n第一章结束。`;
    const filler = Array.from({ length: 28 }, (_, index) => `第二章填充段落 ${index + 1}：用于验证滚动定位。`).join("\n\n");
    const second = `# 第二章\n\n${filler}\n\n## 方法\n\n目标正文。\n\n${filler}`;
    const units = [chapter("unit-one", "第一章", first), chapter("unit-two", "第二章", second)];
    const version = versionWithUnits(units);
    await mockBackend(page, { snapshot: () => runSnapshot({ units }), versions: { [IDS.v2]: version } });
    await page.goto(`/tasks/${IDS.task}/read?unit=unit-one#${encodeURIComponent("本章小结")}`);
    await expect.poll(() => page.locator(".prose h2", { hasText: "本章小结" }).evaluate((node) => node.getBoundingClientRect().top)).toBeLessThan(220);
    await expect(page.locator(".prose h1")).toContainText("第一章");
    const historyBefore = await page.evaluate(() => history.length);

    await page.locator("a.wiki-link", { hasText: "方法" }).click();
    await expect(page.locator(".prose h1")).toContainText("第二章");
    await expect.poll(() => new URL(page.url()).searchParams.get("unit")).toBe("unit-two");
    const historyAfter = await page.evaluate(() => ({ length: window.history.length, unit: (window.history.state as Record<string, unknown> | null)?.__aieduReaderUnit }));
    expect(historyAfter.length).toBeGreaterThan(historyBefore);
    expect(historyAfter.unit).toBe("unit-two");
    const heading = page.locator(".prose h2", { hasText: "方法" });
    await expect.poll(() => heading.evaluate((node) => node.getBoundingClientRect().top)).toBeLessThan(220);

    await page.goBack();
    await expect(page.locator(".prose h1")).toContainText("第一章");
    await expect.poll(() => new URL(page.url()).searchParams.get("unit")).toBe("unit-one");
    expect(new URL(page.url()).hash).toBe(`#${encodeURIComponent("本章小结")}`);
    await expect.poll(() => page.locator(".prose h2", { hasText: "本章小结" }).evaluate((node) => node.getBoundingClientRect().top)).toBeLessThan(220);
  });

  test("ReaderTarget：同 unit 标题链只滚动，不增加历史", async ({ page }) => {
    const filler = Array.from({ length: 24 }, (_, index) => `同章填充段落 ${index + 1}。`).join("\n\n");
    const body = `# 第一章\n\n[[目标节|跳到目标]]\n\n${filler}\n\n## 目标节\n\n目标正文。\n\n${filler}`;
    const units = [chapter("unit-one", "第一章", body)];
    const version = versionWithUnits(units);
    await mockBackend(page, { snapshot: () => runSnapshot({ units }), versions: { [IDS.v2]: version } });
    await page.goto(`/tasks/${IDS.task}/read?unit=unit-one`);
    const before = await page.evaluate(() => ({ length: window.history.length, unit: (window.history.state as Record<string, unknown> | null)?.__aieduReaderUnit }));
    await page.locator("a.wiki-link", { hasText: "跳到目标" }).click();
    await expect.poll(() => page.locator(".prose h2", { hasText: "目标节" }).evaluate((node) => node.getBoundingClientRect().top)).toBeLessThan(220);
    const after = await page.evaluate(() => ({ length: window.history.length, unit: (window.history.state as Record<string, unknown> | null)?.__aieduReaderUnit }));
    expect(page.url()).toContain("unit=unit-one");
    expect(after).toEqual({ length: before.length, unit: "unit-one" });
  });

  test("ReaderTarget：无效 unit 明确提示并回退第一章", async ({ page }) => {
    const units = [chapter("unit-one", "第一章", "# 第一章\n\n正文。")];
    const version = versionWithUnits(units);
    await mockBackend(page, { snapshot: () => runSnapshot({ units }), versions: { [IDS.v2]: version } });
    await page.goto(`/tasks/${IDS.task}/read?unit=missing-unit`);
    await expect(page.locator(".reader-target-notice")).toContainText("未找到目标章节");
    await expect(page.locator(".prose h1")).toContainText("第一章");
    await expect.poll(() => new URL(page.url()).searchParams.get("unit")).toBe("unit-one");
  });

  test("URI 安全：非法图片/wiki 降级，编码中文映射成功，外部图片不请求", async ({ page }) => {
    const body = `# URI 安全\n\n![坏图](bad%ZZ.png)\n\n[[坏%ZZ]]\n\n[[%E6%96%B9%E6%B3%95|编码目标]]\n\n![中文图](%E5%9B%BE%E7%89%87.png)\n\n![外链](https://example.com/never.png)\n\n## 方法\n\n目标正文。`;
    const units = [chapter("unit-one", "第一章", body, {
      assets: [{ original_ref: "图片.png", blob_hash: "a".repeat(64) }],
    })];
    const version = versionWithUnits(units);
    await mockBackend(page, { snapshot: () => runSnapshot({ units }), versions: { [IDS.v2]: version } });
    await page.route("**/api/v2/external-assets/**", (route) => route.fulfill({
      status: 200,
      contentType: "image/png",
      body: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=", "base64"),
    }));
    let externalRequests = 0;
    page.on("request", (request) => {
      if (new URL(request.url()).hostname === "example.com") externalRequests += 1;
    });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(String(error)));

    await page.goto(`/tasks/${IDS.task}/read?unit=unit-one`);
    await expect(page.locator(".prose .img-blocked", { hasText: "图片引用无效" })).toBeVisible();
    await expect(page.locator(".prose .wiki-missing", { hasText: "引用无效" })).toBeVisible();
    await expect(page.locator(".prose a.wiki-link", { hasText: "编码目标" })).toHaveCount(1);
    await expect(page.locator(".prose img")).toHaveCount(1);
    await page.waitForTimeout(300);
    expect(externalRequests).toBe(0);
    expect(errors).toEqual([]);
  });

  test("R12 安全：脚本/事件属性/危险协议不执行，#标签不生效", async ({ page }) => {
    const { errors } = await open(page);
    await page.waitForTimeout(500);
    expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
    await expect(page.locator(".prose script")).toHaveCount(0);
    await expect(page.locator('.prose [onerror], .prose img')).toHaveCount(0);
    await expect(page.locator('.prose a[href^="javascript:"]')).toHaveCount(0);
    await expect(page.locator(".prose")).toContainText("#不是标签 的文字");
    expect(errors.filter((e) => !/Parse error|语法|Failed to load resource/.test(e))).toEqual([]);
  });

  test("答案默认盖住，展开后 aria-expanded 同步；刷新后恢复盖住", async ({ page }) => {
    await open(page);
    const btn = page.locator(".answer-toggle");
    await expect(btn).toHaveAttribute("aria-expanded", "false");
    await expect(page.locator("#answers")).toBeHidden();
    await btn.click();
    await expect(btn).toHaveAttribute("aria-expanded", "true");
    await expect(page.locator("#answers")).toContainText("用黎曼和取极限");
    await page.reload();
    await page.waitForSelector(".prose h1");
    await expect(page.locator(".answer-toggle")).toHaveAttribute("aria-expanded", "false");
  });

  test("R13 整页无横向溢出，键盘可达阅读/下载", async ({ page }) => {
    await open(page);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)).toBe(true);
    // 2026-11-27 移动端阅读优先：手机档下载按钮移入目录 sheet；桌面/平板仍在顶栏。
    const isPhone = (page.viewportSize()?.width ?? 1440) < 768;
    if (isPhone) await page.getByRole("button", { name: "目录", exact: true }).click();
    const download = page.getByRole("button", { name: /下载 v2/ });
    await download.focus();
    await expect(download).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();
  });
});

test.describe("问题定位 AT-03-R12 / AT-10", () => {
  for (const quote of ["答案：答案：合成结论", "答案：合成结论"]) {
    test(`旧答案标签跨来源高亮仍只显示一次：${quote}`, async ({ page }) => {
      const body = "# 合成练习\n\n### 参考答案\n\n**1.** 答案：答案：合成结论\n\n### 代码示例\n\n`答案：答案：保留原代码`";
      const issue = finding(IDS.f1, "合成位置标记", location(body, quote, IDS.v2));
      const version = versionRead(IDS.v2, 2, body, [issue]);
      await mockBackend(page, { snapshot: () => runSnapshot({ quality: version.quality }), versions: { [IDS.v2]: version } });
      await page.goto(`/tasks/${IDS.task}/read`);
      const answer = page.locator('.prose p').filter({ hasText: "合成结论" });
      await expect(answer).toContainText("答案：合成结论");
      await expect(answer).not.toContainText("答案：答案：");
      await expect(page.locator('.prose .pin')).toHaveCount(1);
      await expect(page.locator('.prose .pin')).toContainText("合成结论");
      await expect(page.locator('.prose code')).toContainText("答案：答案：保留原代码");
      await page.locator('.prose .pin').click();
      // 2026-11-22 用户决定舍弃问题栏入口：不再断言右栏问题条目高亮。
      await expect(page.locator('#issue-1')).toHaveCount(0);
    });
  }

  test("多字节区间命中原 quote；hash 不符的问题不渲染", async ({ page }) => {
    const ok = finding(IDS.f1, "这里的结论缺少依据", location(SAMPLE, "这里有==重点内容==", IDS.v2));
    const stale = { ...finding(IDS.f3, "过期的问题", location(SAMPLE, "近似面积", IDS.v2)), location: { ...location(SAMPLE, "近似面积", IDS.v2), span_hash: "0".repeat(64) } };
    await open(page, { findings: [ok, stale] });
    const pins = page.locator(".prose .pin");
    await expect(pins).toHaveCount(1);
    await expect(pins.first()).toContainText("这里有");
    await expect(page.locator(".prose .pin", { hasText: "近似面积" })).toHaveCount(0);
    // 2026-11-22 用户决定舍弃问题栏入口：仅断言坏 hash 不渲染、好 pin 可交互。
    await pins.first().click();
  });
});
