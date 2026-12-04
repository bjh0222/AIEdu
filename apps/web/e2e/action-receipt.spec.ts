import { expect, test } from "@playwright/test";
import { IDS, SAMPLE, mockBackend, runSnapshot, versionRead } from "./fixtures/build";

const PENDING_KEY = "aiedu.pending.v1";

async function pending(page: import("@playwright/test").Page) {
  return page.evaluate((storageKey) => JSON.parse(sessionStorage.getItem(storageKey) || "[]") as { key: string; action_kind: string }[], PENDING_KEY);
}

test("5xx 与刷新都不换 key，not_found 仍保持未知且不自动重放", async ({ page }) => {
  let posts = 0;
  let receiptCalls = 0;
  let sentKey = "";
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path !== "/task-starts") return false;
    posts += 1;
    sentKey = route.request().headers()["idempotency-key"] ?? "";
    await route.fulfill({ status: 503, json: { code: "TEMPORARY_FAILURE" } });
    return true;
  } });
  await page.route("**/api/v2/capabilities", (route) => route.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: true,
    materials: { resource_policy_status: "ready" },
  } }));
  await page.route("**/api/v2/actions/receipt", (route) => {
    receiptCalls += 1;
    return route.fulfill({ json: { status: "not_found" } });
  });

  await page.goto("/new");
  await page.getByLabel("需求").fill("服务端失败后的恢复测试");
  await page.getByRole("button", { name: "开始生成" }).click();
  const notice = page.getByTestId("action-receipt-notice");
  await expect(notice).toHaveAttribute("data-phase", "unknown");
  expect(posts).toBe(1);
  expect(await pending(page)).toEqual([expect.objectContaining({ key: sentKey })]);

  await page.getByRole("button", { name: "查询回执" }).click();
  await expect(notice).toContainText("仍不能断定未执行");
  expect(receiptCalls).toBe(1);
  expect((await pending(page))[0].key).toBe(sentKey);

  await page.reload();
  await page.getByLabel("需求").fill("服务端失败后的恢复测试");
  await expect(page.getByTestId("action-receipt-notice")).toHaveAttribute("data-phase", "unknown");
  await expect(page.getByRole("button", { name: "开始生成" })).toBeDisabled();
  expect(receiptCalls).toBe(1);
  expect(posts).toBe(1);
  expect((await pending(page))[0].key).toBe(sentKey);
});

test("知识卡摘取 unknown 后查询同一回执，完成后清理 pending", async ({ page }) => {
  let posts = 0;
  let receiptCalls = 0;
  let sentKey = "";
  const version = { ...versionRead(IDS.v2, 2, SAMPLE, []), artifact_id: IDS.artifact };
  await mockBackend(page, {
    snapshot: () => runSnapshot({ quality: version.quality }),
    versions: { [IDS.v2]: version },
    onWrite: async (route, path) => {
      if (!path.endsWith("/card-extractions")) return false;
      posts += 1;
      sentKey = route.request().headers()["idempotency-key"] ?? "";
      await route.abort("failed");
      return true;
    },
  });
  await page.route("**/api/v2/actions/receipt", (route) => {
    receiptCalls += 1;
    expect(route.request().headers()["idempotency-key"]).toBe(sentKey);
    return route.fulfill({ json: { status: "completed", response: { cards: [], revision: 1, coverage: "done" } } });
  });

  await page.goto(`/tasks/${IDS.task}/read`);
  const knowledge = page.locator("summary").filter({ hasText: "探索知识体系与方法卡" });
  await knowledge.waitFor();
  await knowledge.click();
  const extract = page.getByRole("button", { name: "摘取明确方法/结论（不调用模型）" });
  await extract.click();
  await expect(page.getByTestId("action-receipt-notice")).toHaveAttribute("data-phase", "unknown");
  await expect(extract).toBeDisabled();
  expect(posts).toBe(1);
  expect((await pending(page))[0].key).toBe(sentKey);

  await page.getByRole("button", { name: "查询回执" }).click();
  await expect(page.getByTestId("action-receipt-notice")).toHaveAttribute("data-phase", "completed");
  expect(receiptCalls).toBe(1);
  expect(await pending(page)).toEqual([]);
  expect(posts).toBe(1);
});

test("外部导入使用回执后缀查询并恢复原结果", async ({ page }) => {
  const receiptKeys: string[] = [];
  let sentKey = "";
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path !== "/external-imports") return false;
    sentKey = route.request().headers()["idempotency-key"] ?? "";
    await route.abort("failed");
    return true;
  } });
  await page.route("**/api/v2/actions/receipt", (route) => {
    const key = route.request().headers()["idempotency-key"] ?? "";
    receiptKeys.push(key);
    if (key === sentKey) return route.fulfill({ json: { status: "not_found" } });
    return route.fulfill({ json: { status: "completed", response: {
      task_id: IDS.task, run_id: null, artifact_id: null, version_id: null,
      title: "恢复的导入", source_hash: "a".repeat(64), raw_hash: "b".repeat(64),
      converted_markdown_hash: "c".repeat(64), source_format: "md", unit_count: 1,
      parser: { parser_mode: "atx_headings", split_level: 1, confidence: 1,
        ai_assist_candidate: false, ai_used: false, ai_outcome: "not_needed" },
      warnings: [], assets: [],
    } } });
  });

  await page.goto("/import");
  await page.locator("#external-document").setInputFiles({
    name: "restore.md", mimeType: "text/markdown", buffer: Buffer.from("# 恢复\n\n原始内容"),
  });
  await page.getByRole("button", { name: "导入并阅读" }).click();
  await expect(page.getByTestId("action-receipt-notice")).toHaveAttribute("data-phase", "unknown");
  await page.getByRole("button", { name: "查询回执" }).click();

  await expect(page.getByRole("heading", { name: "导入结果" })).toBeVisible();
  await expect(page.getByText("恢复的导入", { exact: true })).toBeVisible();
  expect(receiptKeys).toEqual([sentKey, `${sentKey}:import_request`]);
  expect(await pending(page)).toEqual([]);
});

test("有资料的新建任务逐步使用稳定派生 key，不伪造顶层完成", async ({ page }) => {
  const steps: { path: string; key: string }[] = [];
  await mockBackend(page, { onWrite: async (route, path) => {
    const key = route.request().headers()["idempotency-key"] ?? "";
    if (path === "/tasks") {
      steps.push({ path, key });
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 1, context_hash: "h1", conflicts: [] } });
      return true;
    }
    if (path.endsWith("/materials")) {
      steps.push({ path, key });
      await route.fulfill({ json: { source_id: "source-1" } });
      return true;
    }
    if (path.endsWith("/input")) {
      steps.push({ path, key });
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 2, context_hash: "h2", task_state: "draft" } });
      return true;
    }
    if (path.endsWith("/confirm")) {
      steps.push({ path, key });
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 2, context_hash: "h2", task_state: "confirmed" } });
      return true;
    }
    if (path.endsWith("/runs")) {
      steps.push({ path, key });
      await route.abort("failed");
      return true;
    }
    return false;
  } });
  await page.route("**/api/v2/capabilities", (route) => route.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: true,
    materials: { resource_policy_status: "ready" },
  } }));

  await page.goto("/new");
  await page.getByLabel("需求").fill("按步骤恢复的新建任务");
  await page.getByText("自动匹配与高级选项", { exact: true }).click();
  await page.getByLabel("参考资料（可选）").setInputFiles({
    name: "source.md", mimeType: "text/markdown", buffer: Buffer.from("# 来源\n\n材料"),
  });
  await page.getByRole("button", { name: "开始生成" }).click();

  await expect(page.locator('[data-testid="action-receipt-notice"][data-action-kind="start_run"]')).toHaveAttribute("data-phase", "unknown");
  expect(steps.map((step) => step.path)).toEqual(["/tasks", `/tasks/${IDS.task}/materials`, `/tasks/${IDS.task}/input`, `/tasks/${IDS.task}/confirm`, `/tasks/${IDS.task}/runs`]);
  expect(steps.every((step) => step.key.startsWith("nt:"))).toBe(true);
  expect(steps[0].key).toContain(":create");
  expect(steps[1].key).toContain(":material:");
  expect(steps[2].key).toContain(":patch");
  expect(steps[3].key).toContain(":confirm");
  expect(steps[4].key).toContain(":run");
  expect(steps.some((step) => step.path === "/task-starts")).toBe(false);
  expect((await pending(page))[0]).toMatchObject({ key: steps[4].key, action_kind: "start_run", task_id: IDS.task });
});

test("明确拒绝的 4xx 清理 pending，稳定派生 key 仍可重试", async ({ page }) => {
  const keys: string[] = [];
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path !== "/task-starts") return false;
    keys.push(route.request().headers()["idempotency-key"] ?? "");
    await route.fulfill({ status: 422, json: { code: "TASK_INPUT_REJECTED" } });
    return true;
  } });
  await page.route("**/api/v2/capabilities", (route) => route.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: true,
    materials: { resource_policy_status: "ready" },
  } }));

  await page.goto("/new");
  await page.getByLabel("需求").fill("明确拒绝测试");
  await page.getByRole("button", { name: "开始生成" }).click();
  await expect(page.getByTestId("action-receipt-notice")).toHaveAttribute("data-phase", "failed");
  expect(await pending(page)).toEqual([]);
  await expect(page.getByRole("button", { name: "开始生成" })).toBeEnabled();
  await page.getByRole("button", { name: "开始生成" }).click();
  await expect.poll(() => keys.length).toBe(2);
  expect(keys[1]).toBe(keys[0]);
});
