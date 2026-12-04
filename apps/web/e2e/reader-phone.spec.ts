import { expect, test, type Page } from "@playwright/test";
import { IDS, SAMPLE, mockBackend, runSnapshot, versionRead } from "./fixtures/build";

// 2026-11-27 移动端阅读优先（A+B 混排）：手机竖屏（390×844）阅读页行为。
// 方法标签：fixture（经 page.route 注入后端同形状响应）。只证明前端行为，不是专业校准或质量通过证据。

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

async function openReader(page: Page) {
  const v = versionRead(IDS.v2, 2, SAMPLE, []);
  await mockBackend(page, { snapshot: () => runSnapshot({ quality: v.quality }), versions: { [IDS.v2]: v } });
  await page.goto(`/tasks/${IDS.task}/read`);
  await page.waitForSelector(".prose h1");
}

test("R-P1 手机阅读页：全局底栏隐藏、返回可达、无整页横向溢出", async ({ page }) => {
  await openReader(page);
  await expect(page.locator(".tabbar")).toHaveCount(0);
  await expect(page.locator(".app")).toHaveClass(/reader-route/);
  await expect(page.getByRole("link", { name: "返回任务页" })).toBeVisible();
  const overflow = await page.evaluate(() =>
    (document.scrollingElement?.scrollWidth ?? 0) - (document.scrollingElement?.clientWidth ?? 0));
  expect(overflow).toBeLessThanOrEqual(0);
  await page.getByRole("link", { name: "返回任务页" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}$`));
});

test("R-P2 手机目录 sheet：打开、当前章节信息可见、跳转后关闭", async ({ page }) => {
  await openReader(page);
  await page.getByRole("button", { name: "目录", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "目录" });
  await expect(dialog).toBeVisible();
  await expect(dialog.locator(".drawer-grab")).toBeVisible();
  const firstTick = dialog.locator(".tick").first();
  await firstTick.click();
  await expect(dialog).toBeHidden();
});

test("R-P2b 手机问答 sheet：把手阻尼跟随、阈值回弹/关闭，并保留点击与键盘兜底", async ({ page }) => {
  await openReader(page);
  const opener = page.getByRole("button", { name: "问答", exact: true });
  const dialog = page.getByRole("dialog", { name: "AI 聊天" });
  const panel = page.locator(".chat-sheet-panel");
  const handle = page.getByRole("button", { name: /收起问答面板/ });
  const translateY = () => panel.evaluate((node) => new DOMMatrixReadOnly(getComputedStyle(node).transform).m42);

  await opener.click();
  await expect(dialog).toBeVisible();
  await page.waitForTimeout(300);
  const box = await handle.boundingBox();
  if (!box) throw new Error("问答面板把手不可见");
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;

  // 未超过阈值的拖动应阻尼跟随；松手后回弹，且拖拽结束产生的 click 不应误关。
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x, y + 42, { steps: 6 });
  await expect.poll(translateY).toBeGreaterThan(25);
  await expect.poll(translateY).toBeLessThan(43);
  await page.mouse.up();
  await expect.poll(translateY).toBeLessThan(1);
  await expect(dialog).toBeVisible();

  // 超过阈值的下滑应继续滑出并关闭。
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x, y + 132, { steps: 8 });
  await expect.poll(translateY).toBeGreaterThan(70);
  await page.mouse.up();
  await expect(dialog).toBeHidden({ timeout: 2_000 });
  await expect(opener).toBeFocused();

  // 点击和 Enter/Space 仍可作为键盘与精确操作兜底。
  await opener.click();
  await expect(dialog).toBeVisible();
  await handle.click();
  await expect(dialog).toBeHidden();
  await opener.click();
  await expect(dialog).toBeVisible();
  await handle.focus();
  await page.keyboard.press("Enter");
  await expect(dialog).toBeHidden();
});

test("R-P2c 手机边缘返回：先关闭问答 sheet，不离开阅读页", async ({ page }) => {
  await openReader(page);
  const opener = page.getByRole("button", { name: "问答", exact: true });
  const dialog = page.getByRole("dialog", { name: "AI 聊天" });
  const readerUrl = page.url();
  await opener.click();
  await expect(dialog).toBeVisible();

  await page.evaluate(() => history.back());
  await expect(dialog).toBeHidden();
  expect(page.url()).toBe(readerUrl);
  await expect(page.locator(".reader-shell")).toBeVisible();
  await expect(opener).toBeFocused();
});

test("R-P3 手机问答 sheet：键盘视口、输入与回答可见、聊天选字隔离、引用捕获与删除", async ({ page }) => {
  await openReader(page);
  const longAnswer = [
    "## 已知事实与缺口",
    "",
    "基于当前章节的助手回答。",
    "",
    ...Array.from({ length: 24 }, (_, index) => `第 ${index + 1} 段：这是用于验证长回答可以独立滚动并保持在输入区上方的材料。`),
    "",
    "## 最小下一步",
    "",
    "先复述核心概念，再检查一个反例。",
  ].join("\n\n");
  let chatRequests = 0;
  await page.route("**/api/v2/chat", async (route) => {
    chatRequests += 1;
    return route.fulfill({ json: {
      user: { id: "u", role: "user", content: "x" },
      assistant: { id: "a", role: "assistant", content: longAnswer },
      demo: false,
      model_call: { provider: "openai-compatible", model: "fixture-model", usage: { total_tokens: 1, usage_source: "provider" } },
    } });
  });

  // 模拟 iOS 布局视口不随键盘收缩：visualViewport 只剩 500px 高且发生 64px 位移。
  await page.evaluate(() => {
    const viewport = new EventTarget() as unknown as VisualViewport;
    Object.defineProperties(viewport, {
      width: { configurable: true, writable: true, value: 390 },
      height: { configurable: true, writable: true, value: 844 },
      offsetTop: { configurable: true, writable: true, value: 0 },
      offsetLeft: { configurable: true, writable: true, value: 0 },
      scale: { configurable: true, writable: true, value: 1 },
    });
    Object.defineProperty(window, "visualViewport", { configurable: true, value: viewport });
  });

  await page.getByRole("button", { name: "问答", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "AI 聊天" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toBeFocused(); // 焦点进入 dialog，但不自动聚焦 textarea 拉起键盘
  await expect(page.locator(".reader-top")).toHaveAttribute("inert", "");
  await expect(page.locator(".reader-knowledge")).toHaveAttribute("inert", "");
  await expect(page.locator(".reader-grid")).toHaveAttribute("inert", "");
  await page.keyboard.press("Tab");
  await expect(dialog.locator(".drawer-grab")).toBeFocused();
  await expect(dialog.locator('[aria-label="聊天会话"]')).toBeVisible(); // 手机档折叠 details

  await page.evaluate(() => {
    const viewport = window.visualViewport;
    if (!viewport) throw new Error("visualViewport unavailable");
    Object.defineProperties(viewport, {
      height: { configurable: true, value: 500 },
      offsetTop: { configurable: true, value: 64 },
    });
    viewport.dispatchEvent(new Event("resize"));
  });
  await expect.poll(async () => page.locator(".chat-sheet").evaluate((el) => el.getBoundingClientRect().height)).toBe(500);
  await expect.poll(async () => page.locator(".chat-sheet-panel").evaluate((panel) => panel.getBoundingClientRect().bottom)).toBeLessThanOrEqual(564);
  await page.evaluate(() => {
    const viewport = window.visualViewport;
    if (!viewport) throw new Error("visualViewport unavailable");
    Object.defineProperties(viewport, { offsetTop: { configurable: true, value: 96 } });
    viewport.dispatchEvent(new Event("scroll"));
  });
  await expect.poll(async () => page.locator(".chat-sheet").evaluate((node) => node.getBoundingClientRect().top)).toBe(96);
  await page.evaluate(() => {
    const viewport = window.visualViewport;
    if (!viewport) throw new Error("visualViewport unavailable");
    Object.defineProperties(viewport, { offsetTop: { configurable: true, value: 64 } });
    viewport.dispatchEvent(new Event("resize"));
  });
  const visibleLayout = await page.locator(".chat-sheet-panel").evaluate((panel) => {
    const input = panel.querySelector<HTMLElement>(".chat-input");
    const messages = panel.querySelector<HTMLElement>(".chat-messages");
    const panelRect = panel.getBoundingClientRect();
    const inputRect = input?.getBoundingClientRect();
    const messagesRect = messages?.getBoundingClientRect();
    return {
      panelTop: panelRect.top,
      panelBottom: panelRect.bottom,
      inputTop: inputRect?.top ?? -1,
      inputBottom: inputRect?.bottom ?? -1,
      messagesHeight: messagesRect?.height ?? 0,
    };
  });
  expect(visibleLayout.panelTop).toBeGreaterThanOrEqual(63);
  expect(visibleLayout.panelBottom).toBeLessThanOrEqual(564);
  expect(visibleLayout.inputTop).toBeGreaterThanOrEqual(64);
  expect(visibleLayout.inputBottom).toBeLessThanOrEqual(564);
  expect(visibleLayout.messagesHeight).toBeGreaterThan(80);

  const input = page.getByLabel("聊天输入");

  // IME：取消键不得关闭 sheet；合成期间和 compositionend 后紧接的 Enter 都不得误发送或丢失输入。
  await input.focus();
  await input.evaluate((node) => {
    node.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Escape", code: "Escape", bubbles: true, cancelable: true, isComposing: true,
    }));
  });
  await expect(dialog).toBeVisible();
  await input.fill("拼音输入");
  await input.evaluate((node) => {
    node.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true, data: "pin yin" }));
    node.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Enter", code: "Enter", bubbles: true, cancelable: true, isComposing: true,
    }));
  });
  await expect(input).toHaveValue("拼音输入");
  expect(chatRequests).toBe(0);
  await input.evaluate((node) => {
    node.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true, data: "拼音输入" }));
    node.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Enter", code: "Enter", bubbles: true, cancelable: true,
    }));
  });
  await page.waitForTimeout(80);
  await expect(input).toHaveValue("拼音输入");
  expect(chatRequests).toBe(0);

  const longPrompt = Array.from({ length: 7 }, (_, index) => `第 ${index + 1} 行输入内容需要保持可见。`).join("\n");
  await input.fill(longPrompt);
  await expect(input).toHaveValue(longPrompt);
  await expect.poll(async () => input.evaluate((node) => node.getBoundingClientRect().height)).toBeGreaterThan(58);
  const inputMetrics = await input.evaluate((node) => ({
    height: node.getBoundingClientRect().height,
    clientHeight: node.clientHeight,
    scrollHeight: node.scrollHeight,
  }));
  expect(inputMetrics.height).toBeLessThanOrEqual(121);
  expect(inputMetrics.scrollHeight).toBeGreaterThan(inputMetrics.clientHeight);
  await expect.poll(async () => input.evaluate((node) => {
    const textarea = node as HTMLTextAreaElement;
    textarea.setSelectionRange(textarea.value.length, textarea.value.length);
    return textarea.scrollTop;
  })).toBeGreaterThan(0);

  // 焦点从最后一个控件继续 Tab 时回到 dialog 首项，不逃到正文。
  await page.getByRole("button", { name: "发送" }).focus();
  await page.keyboard.press("Tab");
  await expect(dialog.locator(".drawer-grab")).toBeFocused();

  await input.focus();
  await expect(input).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(input).not.toBeFocused(); // Enter 发送后主动收起软键盘
  await expect(dialog.locator(".chat-prose h2").first()).toHaveText(/已知事实与缺口#?/);
  const messages = page.locator(".chat-messages");
  await expect.poll(async () => messages.evaluate((node) => Math.abs(node.scrollHeight - node.scrollTop - node.clientHeight))).toBeLessThan(4);
  const answerLayout = await messages.evaluate((node) => {
    const answers = node.querySelectorAll<HTMLElement>('[aria-label="模型回答"]');
    const last = answers[answers.length - 1]?.getBoundingClientRect();
    const box = node.getBoundingClientRect();
    return { answerBottom: last?.bottom ?? Number.POSITIVE_INFINITY, messagesBottom: box.bottom, scrollHeight: node.scrollHeight, clientHeight: node.clientHeight };
  });
  expect(answerLayout.scrollHeight).toBeGreaterThan(answerLayout.clientHeight);
  expect(answerLayout.answerBottom).toBeLessThanOrEqual(answerLayout.messagesBottom + 1);

  // 范围切到当前章、展开会话列表后，消息区仍保有可读高度，不被头部或 compose 挤没。
  await page.getByRole("button", { name: "当前章" }).click();
  await dialog.locator("details.chat-sessions > summary").click();
  const messagesHeightAfterSwitches = await messages.evaluate((node) => node.getBoundingClientRect().height);
  expect(messagesHeightAfterSwitches).toBeGreaterThan(56);
  await expect.poll(async () => messages.evaluate((node) => Math.abs(node.scrollHeight - node.scrollTop - node.clientHeight))).toBeLessThan(4);

  // 360px 级键盘可视区：次要会话退让，输入、消息区和最新回答仍同时可见。
  await page.setViewportSize({ width: 360, height: 844 });
  await page.evaluate(() => {
    const viewport = window.visualViewport;
    if (!viewport) throw new Error("visualViewport unavailable");
    Object.defineProperties(viewport, {
      width: { configurable: true, value: 360 },
      height: { configurable: true, value: 360 },
      offsetTop: { configurable: true, value: 64 },
    });
    viewport.dispatchEvent(new Event("resize"));
  });
  await expect.poll(async () => page.locator(".chat-sheet").evaluate((el) => el.getBoundingClientRect().height)).toBe(360);
  const panel = page.locator(".chat-sheet-panel");
  await expect(panel).toHaveClass(/chat-sheet-compact/);
  await expect(page.locator('[aria-label="聊天会话"]')).toBeHidden();
  await expect.poll(async () => messages.evaluate((node) => Math.abs(node.scrollHeight - node.scrollTop - node.clientHeight))).toBeLessThan(4);
  const compactLayout = await panel.evaluate((node) => {
    const inputNode = node.querySelector<HTMLElement>(".chat-input");
    const messagesNode = node.querySelector<HTMLElement>(".chat-messages");
    const scopeNode = node.querySelector<HTMLElement>(".chat-scope");
    const answers = messagesNode?.querySelectorAll<HTMLElement>('[aria-label="模型回答"]');
    const inputRect = inputNode?.getBoundingClientRect();
    const messagesRect = messagesNode?.getBoundingClientRect();
    const lastAnswerRect = answers?.[answers.length - 1]?.getBoundingClientRect();
    const scopeStyle = scopeNode ? getComputedStyle(scopeNode) : null;
    return {
      inputTop: inputRect?.top ?? -1,
      inputBottom: inputRect?.bottom ?? -1,
      messagesHeight: messagesRect?.height ?? 0,
      messagesBottom: messagesRect?.bottom ?? -1,
      lastAnswerBottom: lastAnswerRect?.bottom ?? Number.POSITIVE_INFINITY,
      scopeOverflowY: scopeStyle?.overflowY ?? "",
      scopeMaxHeight: Number.parseFloat(scopeStyle?.maxHeight ?? "0"),
    };
  });
  expect(compactLayout.inputTop).toBeGreaterThanOrEqual(64);
  expect(compactLayout.inputBottom).toBeLessThanOrEqual(424);
  expect(compactLayout.messagesHeight).toBeGreaterThan(80);
  expect(compactLayout.lastAnswerBottom).toBeLessThanOrEqual(compactLayout.messagesBottom + 1);
  expect(compactLayout.scopeOverflowY).toBe("auto");
  expect(compactLayout.scopeMaxHeight).toBeGreaterThan(0);
  expect(compactLayout.scopeMaxHeight).toBeLessThanOrEqual(96);
  const compactOverflow = await panel.evaluate((node) => {
    const rect = node.getBoundingClientRect();
    return { left: rect.left, right: rect.right, scrollWidth: node.scrollWidth, clientWidth: node.clientWidth };
  });
  expect(compactOverflow.left).toBeGreaterThanOrEqual(0);
  expect(compactOverflow.right).toBeLessThanOrEqual(360);
  expect(compactOverflow.scrollWidth).toBeLessThanOrEqual(compactOverflow.clientWidth + 1);

  // 360px 紧凑态下继续真实输入；焦点留在末尾时 textarea 必须自动滚动，Enter 发送后收起键盘。
  const compactPrompt = Array.from({ length: 8 }, (_, index) => `紧凑态第 ${index + 1} 行仍需可见`).join("\n");
  await input.focus();
  await input.fill(compactPrompt + "\n");
  await page.keyboard.type("最后一行正在输入");
  await expect(input).toBeFocused();
  const caretMetrics = await input.evaluate((node) => {
    const textarea = node as HTMLTextAreaElement;
    return { selectionEnd: textarea.selectionEnd, valueLength: textarea.value.length, scrollTop: textarea.scrollTop };
  });
  expect(caretMetrics.selectionEnd).toBe(caretMetrics.valueLength);
  expect(caretMetrics.scrollTop).toBeGreaterThan(0);
  const requestsBeforeCompactSend = chatRequests;
  await page.keyboard.press("Enter");
  await expect(input).not.toBeFocused();
  await expect.poll(() => chatRequests).toBe(requestsBeforeCompactSend + 1);
  await expect(messages.locator('[aria-label="模型回答"]')).toHaveCount(2);
  await expect(messages.locator('[aria-label="模型回答"]').last()).toBeVisible();

  // 聊天回答也使用 Prose；选中回答文字不能污染教程引用状态。
  await page.evaluate(() => {
    const node = document.querySelector(".chat-prose .prose p");
    if (!node) throw new Error("chat prose paragraph not found");
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    document.dispatchEvent(new Event("selectionchange"));
  });
  await page.waitForTimeout(100);
  await expect(page.locator(".chat-quote-flag")).toHaveCount(0);

  // 关闭 sheet 后选中正文；稳定选字应捕获引用并自动重新拉起问答。
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await page.evaluate(() => {
    const node = document.querySelector(".sheet-wrap > .sheet .prose p");
    if (!node) throw new Error("prose paragraph not found");
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    document.dispatchEvent(new Event("selectionchange"));
  });
  await expect(dialog).toBeVisible({ timeout: 3_000 });
  await expect(dialog.getByText("当前引用", { exact: false }).first()).toBeVisible();
  await page.getByRole("button", { name: "删除引用" }).click();
  await expect(page.locator(".chat-quote-flag")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(page.locator(".reader-top")).not.toHaveAttribute("inert", "");
  await expect(page.locator(".reader-knowledge")).not.toHaveAttribute("inert", "");
  await expect(page.locator(".reader-grid")).not.toHaveAttribute("inert", "");
  await expect(page.getByRole("button", { name: "问答", exact: true })).toBeFocused();
});
