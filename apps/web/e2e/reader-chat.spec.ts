import { expect, test, type Page } from "@playwright/test";
import { createHash } from "node:crypto";
import { IDS, mockBackend, unit, versionRead } from "./fixtures/build";

const sha = (value: string) => createHash("sha256").update(value, "utf8").digest("hex");

const BODIES = [
  "# 定积分入门\n\n这是第一章导语。\n\n## 1.1 当前节甲\n\n这是第一章第一节的完整内容，包含核心概念与例子。\n\n### 小节细节\n\n只属于当前节的补充说明。\n\n## 1.2 后续节\n\n这是第一章第二节，不应进入当前节注入。",
  "# 第二章\n\n这是第二章的完整内容。\n\n## 2.1 第二章节\n\n第二章第一节正文。",
  "# 第三章\n\n这是第三章的完整内容。\n\n## 3.1 第三章节\n\n第三章第一节正文。",
];

async function selectReaderText(page: Page, text: string) {
  await page.evaluate((needle) => {
    const root = document.querySelector(".sheet-wrap > .sheet > .prose");
    if (!root) throw new Error("reader prose not found");
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node = walker.nextNode();
    while (node) {
      const value = node.nodeValue ?? "";
      const start = value.indexOf(needle);
      if (start >= 0) {
        const range = document.createRange();
        range.setStart(node, start);
        range.setEnd(node, start + needle.length);
        const selection = window.getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
        document.dispatchEvent(new Event("selectionchange"));
        return;
      }
      node = walker.nextNode();
    }
    throw new Error(`reader text not found: ${needle}`);
  }, text);
}

function threeUnitRead() {
  const base = versionRead(IDS.v2, 2, BODIES[0], []);
  return {
    ...base,
    artifact_id: IDS.artifact,
    export_binding: {
      task_id: IDS.task,
      artifact_id: IDS.artifact,
      version_id: IDS.v2,
      run_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      state_revision: 5,
      checkpoint_hash: "d".repeat(64),
      content_hash: base.content_hash,
      quality_hash: base.quality_hash,
      current_version_id: IDS.v2,
      is_current: true,
    },
    content: {
      ...base.content,
      units: BODIES.map((body, index) => ({
        ...unit(body),
        unit_id: `unit-${index + 1}`,
        title: `章节 ${index + 1}`,
      })),
    },
  };
}

test("reader sidebars collapse and chat context scope is assembled", async ({ page }: { page: Page }) => {
  const chatRequests: Record<string, unknown>[] = [];
  await mockBackend(page, { versions: { [IDS.v2]: threeUnitRead() } });
  await page.route("**/api/v2/chat", async (route) => {
    chatRequests.push(route.request().postDataJSON() as Record<string, unknown>);
    return route.fulfill({ json: {
      user: { id: "u", role: "user", content: "x" },
      assistant: { id: "a", role: "assistant", content: "## 已知事实与缺口\n\n基于当前章节的助手回答。" },
      demo: false,
      model_call: { provider: "openai-compatible", model: "fixture-model", usage: { total_tokens: 1, usage_source: "provider" } },
    } });
  });

  // 2026-11-27 既有缺陷修复：轮3 起导航默认折叠，测试显式持久化为展开，保证 F7 切换断言确定性。
  await page.addInitScript(() => {
    localStorage.setItem("aiedu.nav.open.v1", "1");
    // 开屏覆盖层不影响内容断言，但必须在拖拽面板前确定性地跳过，否则指针会落在开屏上。
    sessionStorage.setItem("aiedu.splash.played.v1", "1");
  });
  await page.goto(`/tasks/${IDS.task}/read`);
  // 2026-11-27 手机档：问答入口为顶栏 sheet；桌面/平板仍为右侧 rail。
  const isPhone = (page.viewportSize()?.width ?? 1440) < 768;
  if (isPhone) await page.getByRole("button", { name: "问答", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeVisible();
  await expect(page.getByText(/问答仅当前页面有效/)).toBeVisible();
  // 手机 sheet 有入场动画；布局顺序必须在动画稳定后读取，避免把过渡帧误判为内容重排。
  if (isPhone) {
    await page.locator(".chat-sheet-panel").evaluate(async (el) => {
      await Promise.all(el.getAnimations({ subtree: true }).map((animation) => animation.finished.catch(() => undefined)));
    });
  }
  // 2026-11-22 用户标注：指引/免责文案删除；范围选项卡置顶（在会话卡之上）。
  await expect(page.getByText("当前章节已注入")).toHaveCount(0);
  await expect(page.getByText("基于当前阅读上下文提问")).toHaveCount(0);
  const scopeTop = await page.getByRole("group", { name: "上下文范围" }).boundingBox();
  const sessionsTop = await page.locator('[aria-label="聊天会话"]').boundingBox().then((b) => b?.y);
  if (sessionsTop !== undefined && scopeTop) expect(scopeTop.y).toBeLessThan(sessionsTop);
  await expect(page.getByText("查看完整质量报告")).toHaveCount(0);

  // 2026-11-22 轮3：工具栏删除 4 项；树面板保留为可拖拽面板；Shift+F7 折叠最左侧应用导航。
  await expect(page.getByRole("button", { name: "衬线" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /与上一版对比/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /折叠目录|展开目录/ })).toHaveCount(0);
  await expect(page.locator("#ver")).toHaveCount(0);
  // 2026-11-27 档位区分：停靠目录仅桌面（>=1024）；手机 sheet、平板竖屏 Drawer（R-P2 覆盖）。
  const isDockedRuler = !isPhone && (page.viewportSize()?.width ?? 1440) >= 1024;
  if (isDockedRuler) {
  await expect(page.locator("aside.ruler")).toBeVisible();
  }

  // 2026-11-27 F7 导航切换：桌面/平板档执行（手机档无侧栏）。
  if (!isPhone) {
  await page.keyboard.press("Shift+F7");
  await expect(page.locator("aside.sidebar")).toHaveAttribute("data-collapsed", "true");
  await expect(page.locator("aside.sidebar .nav")).toBeHidden();
  await page.keyboard.press("Shift+F7");
  await expect(page.locator("aside.sidebar")).not.toHaveAttribute("data-collapsed", "true");
  }

  if (isDockedRuler) {
  // resizable sidebar：拖拽树面板右缘加宽
  const rulerBefore = await page.locator("aside.ruler").evaluate((el) => el.getBoundingClientRect().width);
  const handle = page.locator("aside.ruler .panel-resize");
  const box = await handle.boundingBox();
  await page.mouse.move(box!.x + 3, box!.y + 200);
  await page.mouse.down();
  await page.mouse.move(box!.x + 63, box!.y + 200, { steps: 4 });
  await page.mouse.up();
  const rulerAfter = await page.locator("aside.ruler").evaluate((el) => el.getBoundingClientRect().width);
  expect(rulerAfter).toBeGreaterThan(rulerBefore);
  }

  // 2026-11-27 F6 折叠切换仅桌面/平板（手机为问答 sheet）。
  if (!isPhone) {
  await page.keyboard.press("Shift+F6");
  await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeHidden();
  await expect(page.getByRole("button", { name: "展开聊天" })).toBeVisible();
  await page.keyboard.press("Shift+F6");
  await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeVisible();
  }

  await expect(page.getByRole("button", { name: "当前引用", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "当前节", exact: true })).toBeEnabled();
  await expect(page.getByRole("button", { name: "当前章", exact: true })).toBeEnabled();
  await page.getByLabel("聊天输入").fill("当前节的重点是什么？");
  await page.getByRole("button", { name: "发送" }).click();
  const answers = page.locator('[aria-label="模型回答"]');
  await expect(answers).toHaveCount(1);
  await expect(answers.last().locator("h2")).toHaveText(/已知事实与缺口#?/);
  await expect(answers.last().getByText("基于当前章节的助手回答。")).toBeVisible();
  expect(chatRequests[0]).toMatchObject({
    task_id: IDS.task,
    artifact_id: IDS.artifact,
    version_id: IDS.v2,
    content_hash: sha(BODIES[0]),
    context_scope: "current_section",
  });
  expect(chatRequests[0].artifact_id).not.toBe(chatRequests[0].version_id);
  const sectionUnits = chatRequests[0].context_units as { unit_id: string; title: string; body: string; unit_hash: string; body_hash: string }[];
  expect(sectionUnits.map((u) => u.unit_id)).toEqual(["unit-1"]);
  expect(sectionUnits[0].title).toContain("1.1 当前节甲");
  expect(sectionUnits[0].body).toBe("## 1.1 当前节甲\n\n这是第一章第一节的完整内容，包含核心概念与例子。\n\n### 小节细节\n\n只属于当前节的补充说明。\n\n");
  expect(sectionUnits[0].unit_hash).toBe(sha(BODIES[0]));
  expect(sectionUnits[0].body_hash).toBe(sha(sectionUnits[0].body));
  expect(chatRequests[0].quote_binding).toBeNull();

  await page.getByRole("button", { name: "当前章", exact: true }).click();
  await page.getByLabel("聊天输入").fill("当前章的核心主线是什么？");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(answers).toHaveCount(2);
  await expect(answers.last().locator("h2")).toHaveText(/已知事实与缺口#?/);
  await expect(answers.last().getByText("基于当前章节的助手回答。")).toBeVisible();
  expect(chatRequests[1]).toMatchObject({
    artifact_id: IDS.artifact,
    version_id: IDS.v2,
    content_hash: sha(BODIES[0]),
    context_scope: "current_chapter",
  });
  const chapterUnits = chatRequests[1].context_units as { body: string; unit_hash: string; body_hash: string }[];
  expect(chapterUnits).toHaveLength(1);
  expect(chapterUnits[0].body).toBe(BODIES[0]);
  expect(chapterUnits[0].unit_hash).toBe(sha(BODIES[0]));
  expect(chapterUnits[0].body_hash).toBe(sha(BODIES[0]));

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

  if (isPhone) {
    await page.keyboard.press("Escape");
    await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeHidden();
  }

  const selectedText = "这是第一章第一节的完整内容，包含核心概念与例子。";
  await selectReaderText(page, selectedText);
  if (isPhone) {
    await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeVisible({ timeout: 3_000 });
  }
  await expect(page.locator(".chat-quote-flag")).toBeVisible();
  await expect(page.getByRole("button", { name: "当前章", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("引用文本 + 当前章背景")).toBeVisible();

  await page.getByLabel("聊天输入").fill("结合引用和当前章说明");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(answers).toHaveCount(3);
  expect(chatRequests[2]).toMatchObject({
    context_scope: "current_chapter",
    selected_quote: selectedText,
  });
  const combinedChapterUnits = chatRequests[2].context_units as { body: string }[];
  expect(combinedChapterUnits[0].body).toBe(BODIES[0]);

  if (isPhone) {
    await page.keyboard.press("Escape");
    await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeHidden();
  }
  await selectReaderText(page, selectedText);
  await expect(page.locator(".chat-quote-flag")).toBeVisible();
  await page.getByRole("button", { name: "当前节", exact: true }).click();
  await expect(page.locator(".chat-quote-flag")).toBeVisible();
  await expect(page.getByRole("button", { name: "当前节", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("引用文本 + 当前节背景")).toBeVisible();
  await page.getByLabel("聊天输入").fill("结合引用和当前节说明");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(answers).toHaveCount(4);
  expect(chatRequests[3]).toMatchObject({
    context_scope: "current_section",
    selected_quote: selectedText,
  });
  const combinedSectionUnits = chatRequests[3].context_units as { body: string }[];
  expect(combinedSectionUnits[0].body).toBe("## 1.1 当前节甲\n\n这是第一章第一节的完整内容，包含核心概念与例子。\n\n### 小节细节\n\n只属于当前节的补充说明。\n\n");

  if (isPhone) {
    await page.keyboard.press("Escape");
    await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeHidden();
  }
  await selectReaderText(page, selectedText);
  await expect(page.locator(".chat-quote-flag")).toBeVisible();
  await page.getByRole("button", { name: "当前引用", exact: true }).click();
  await expect(page.locator(".chat-quote-flag")).toBeVisible();
  await expect(page.getByRole("button", { name: "当前引用", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("仅引用文本，不附带节/章背景")).toBeVisible();
  await page.getByLabel("聊天输入").fill("只解释引用文字");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(answers).toHaveCount(5);
  expect(chatRequests[4]).toMatchObject({
    context_scope: "current_quote",
    selected_quote: selectedText,
  });
  expect(chatRequests[4].context_units).toEqual([]);
  const selectedQuote = chatRequests[4].selected_quote as string;
  expect(chatRequests[4].quote_binding).toEqual({
    unit_id: "unit-1",
    unit_hash: sha(BODIES[0]),
    quote_hash: sha(selectedQuote),
  });
  await expect(page.getByRole("button", { name: "当前节", exact: true })).toHaveAttribute("aria-pressed", "true");
});

test("reader chat preserves an unknown action key and recovers the completed receipt in the same session", async ({ page }: { page: Page }) => {
  let posts = 0;
  let receiptCalls = 0;
  let sentKey = "";
  await mockBackend(page, { versions: { [IDS.v2]: threeUnitRead() } });
  await page.route("**/api/v2/chat", async (route) => {
    posts += 1;
    sentKey = route.request().headers()["idempotency-key"] ?? "";
    await route.fulfill({ status: 503, json: { code: "TEMPORARY_FAILURE" } });
  });
  await page.route("**/api/v2/actions/receipt", async (route) => {
    receiptCalls += 1;
    expect(route.request().headers()["idempotency-key"]).toBe(sentKey);
    if (receiptCalls === 1) return route.fulfill({ json: { status: "not_found" } });
    return route.fulfill({ json: { status: "completed", response: {
      assistant: { id: "recovered", content: "## 回执恢复\n\n已恢复原聊天结果。" },
      model_call: null,
    } } });
  });
  await page.addInitScript(() => {
    sessionStorage.setItem("aiedu.splash.played.v1", "1");
  });
  await page.goto(`/tasks/${IDS.task}/read`);
  if ((page.viewportSize()?.width ?? 1440) < 768) {
    await page.getByRole("button", { name: "问答", exact: true }).click();
  }
  await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeVisible();
  await page.getByLabel("聊天输入").fill("这条问题可能已经成功");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByRole("button", { name: "查询回执" })).toBeVisible();
  expect(posts).toBe(1);
  expect(sentKey).not.toBe("");

  await page.reload();
  if ((page.viewportSize()?.width ?? 1440) < 768) {
    await page.getByRole("button", { name: "问答", exact: true }).click();
  }
  await expect(page.getByRole("button", { name: "查询回执" })).toBeVisible();
  await expect(page.getByRole("button", { name: "发送" })).toBeDisabled();

  await page.getByLabel("聊天输入").fill("下一条问题");
  await expect(page.getByRole("button", { name: "发送" })).toBeDisabled();
  await page.getByRole("button", { name: "查询回执" }).click();
  await expect(page.getByRole("button", { name: "查询回执" })).toBeVisible();
  await expect(page.getByRole("button", { name: "发送" })).toBeDisabled();
  expect(receiptCalls).toBe(1);
  expect(posts).toBe(1);

  await page.getByRole("button", { name: "查询回执" }).click();
  await expect(page.getByRole("heading", { name: "回执恢复" })).toBeVisible();
  await expect(page.getByText("已恢复原聊天结果。")).toBeVisible();
  await expect(page.getByRole("button", { name: "查询回执" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "发送" })).toBeEnabled();
  expect(receiptCalls).toBe(2);
  expect(posts).toBe(1);
});

test("reader chat treats a known provider failure as retryable and preserves the question", async ({ page }: { page: Page }) => {
  let posts = 0;
  await mockBackend(page, { versions: { [IDS.v2]: threeUnitRead() } });
  await page.route("**/api/v2/chat", async (route) => {
    posts += 1;
    if (posts === 1) {
      return route.fulfill({ status: 502, json: {
        code: "llm_error",
        message: "模型返回空内容（finish_reason=stop）",
        retryable: true,
        details: {
          message: "模型返回空内容（finish_reason=stop）",
          outcome_unknown: false,
          retryable: true,
          executed: false,
        },
      } });
    }
    return route.fulfill({ json: {
      user: { id: "u-retry", role: "user", content: "重试后的问题" },
      assistant: { id: "a-retry", role: "assistant", content: "## 重试成功\n\n这次已经恢复回答。" },
      demo: false,
      model_call: null,
    } });
  });
  await page.addInitScript(() => {
    sessionStorage.setItem("aiedu.splash.played.v1", "1");
  });
  await page.goto(`/tasks/${IDS.task}/read`);
  if ((page.viewportSize()?.width ?? 1440) < 768) {
    await page.getByRole("button", { name: "问答", exact: true }).click();
  }
  await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeVisible();
  await page.getByLabel("聊天输入").fill("这次模型可能临时失败");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.locator('.err[role="alert"]')).toContainText("模型没有返回可用回答");
  await expect(page.getByRole("button", { name: "查询回执" })).toHaveCount(0);
  await expect(page.getByLabel("聊天输入")).toHaveValue("这次模型可能临时失败");
  await expect(page.locator('[aria-label="用户消息"]')).toHaveCount(0);

  await page.getByLabel("聊天输入").fill("重试后的问题");
  await expect(page.getByRole("button", { name: "发送" })).toBeEnabled();
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByRole("heading", { name: "重试成功" })).toBeVisible();
  expect(posts).toBe(2);
});

test("reader chat can retire a not-found receipt without leaving the composer locked", async ({ page }: { page: Page }) => {
  let posts = 0;
  let firstKey = "";
  await mockBackend(page, { versions: { [IDS.v2]: threeUnitRead() } });
  await page.route("**/api/v2/chat", async (route) => {
    posts += 1;
    if (posts === 1) {
      firstKey = route.request().headers()["idempotency-key"] ?? "";
      return route.fulfill({ status: 503, json: { code: "TEMPORARY_FAILURE" } });
    }
    return route.fulfill({ json: {
      user: { id: "u2", role: "user", content: "继续提问" },
      assistant: { id: "a2", role: "assistant", content: "## 已继续\n\n新的问题已经正常发送。" },
      demo: false,
      model_call: null,
    } });
  });
  await page.route("**/api/v2/actions/receipt", async (route) => {
    expect(route.request().headers()["idempotency-key"]).toBe(firstKey);
    return route.fulfill({ json: { status: "not_found" } });
  });
  await page.addInitScript(() => {
    sessionStorage.setItem("aiedu.splash.played.v1", "1");
  });
  await page.goto(`/tasks/${IDS.task}/read`);
  if ((page.viewportSize()?.width ?? 1440) < 768) {
    await page.getByRole("button", { name: "问答", exact: true }).click();
  }
  await expect(page.getByRole("complementary", { name: "AI 聊天" })).toBeVisible();
  await page.getByLabel("聊天输入").fill("可能已执行的问题");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByRole("button", { name: "查询回执" })).toBeVisible();
  await page.getByRole("button", { name: "查询回执" }).click();
  await expect(page.getByRole("button", { name: "停止等待并继续" })).toBeVisible();
  await expect(page.getByRole("button", { name: "发送" })).toBeDisabled();

  await page.getByRole("button", { name: "停止等待并继续" }).click();
  await expect(page.getByRole("button", { name: "查询回执" })).toHaveCount(0);
  await expect(page.getByText(/回执 .* 已保留/)).toBeVisible();
  await page.getByLabel("聊天输入").fill("继续提问");
  await expect(page.getByRole("button", { name: "发送" })).toBeEnabled();
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByRole("heading", { name: "已继续" })).toBeVisible();
  expect(posts).toBe(2);
  const storage = await page.evaluate((key) => ({
    pending: JSON.parse(sessionStorage.getItem("aiedu.pending.v1") || "[]") as unknown[],
    unresolved: sessionStorage.getItem(`aiedu.readerChat.unresolved.${key}`),
  }), firstKey);
  expect(storage.pending).toEqual([]);
  expect(storage.unresolved).toContain(firstKey);
});


