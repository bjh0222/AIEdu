import { expect, test } from "@playwright/test";
import { IDS, mockBackend } from "./fixtures/build";
import { COMPOSE_DRAFT_ACTIVE_KEY, COMPOSE_DRAFT_PREFIX, type ComposeDraft } from "../lib/v2/compose-draft";

const PENDING_KEY = "aiedu.pending.v1";

async function selectedDraft(page: import("@playwright/test").Page): Promise<ComposeDraft | null> {
  return page.evaluate(({ activeKey, prefix }) => {
    const composeId = sessionStorage.getItem(activeKey);
    if (!composeId) return null;
    const raw = sessionStorage.getItem(prefix + composeId);
    return raw ? JSON.parse(raw) : null;
  }, { activeKey: COMPOSE_DRAFT_ACTIVE_KEY, prefix: COMPOSE_DRAFT_PREFIX });
}

async function installFileReadCounter(page: import("@playwright/test").Page) {
  await page.addInitScript(() => {
    const target = window as Window & { __fileReads?: Record<string, number> };
    target.__fileReads = {};
    const original = Blob.prototype.arrayBuffer;
    Blob.prototype.arrayBuffer = function arrayBuffer() {
      const name = this instanceof File ? this.name : "blob";
      target.__fileReads![name] = (target.__fileReads![name] ?? 0) + 1;
      return original.call(this);
    };
  });
}

async function fileReads(page: import("@playwright/test").Page): Promise<Record<string, number>> {
  return page.evaluate(() => (window as Window & { __fileReads?: Record<string, number> }).__fileReads ?? {});
}

async function fillNewTask(page: import("@playwright/test").Page, prompt: string, names: string[] = []) {
  await page.goto("/new");
  await page.getByLabel("需求").fill(prompt);
  if (names.length) {
    await page.getByText("自动匹配与高级选项", { exact: true }).click();
    await page.getByLabel("参考资料（可选）").setInputFiles(names.map((name) => ({
      name,
      mimeType: "text/markdown",
      buffer: Buffer.from(`# ${name}\n\n${name} content`),
    })));
  }
}

async function mockCapabilities(page: import("@playwright/test").Page) {
  await page.route("**/api/v2/capabilities", (route) => route.fulfill({ json: {
    scenes: ["default_tutorial"],
    taxonomy: [],
    paid_calls_enabled: true,
    materials: { resource_policy_status: "ready" },
  } }));
}

function writeHandler(steps: { path: string; method: string; key: string }[], opts: {
  createCalls: () => number;
  onUpload: (route: import("@playwright/test").Route) => Promise<boolean> | boolean;
}) {
  return async (route: import("@playwright/test").Route, path: string, method: string) => {
    const key = route.request().headers()["idempotency-key"] ?? "";
    steps.push({ path, method, key });
    if (path === "/tasks") {
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 1, context_hash: "h1", task_state: "draft", conflicts: [] } });
      return true;
    }
    if (path.endsWith("/materials")) return opts.onUpload(route);
    if (path.endsWith("/input")) {
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 2, context_hash: "h2", task_state: "draft", conflicts: [] } });
      return true;
    }
    if (path.endsWith("/confirm")) {
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 2, context_hash: "h2", task_state: "confirmed" } });
      return true;
    }
    if (path.endsWith("/runs")) {
      await route.fulfill({ json: { task_id: IDS.task, run_id: IDS.run, snapshot_url: `/tasks/${IDS.task}` } });
      return true;
    }
    return false;
  };
}

test("第二个材料失败后刷新继续，复用 composeId/hash key 且文件只读取一次", async ({ page }) => {
  await installFileReadCounter(page);
  const steps: { path: string; method: string; key: string }[] = [];
  const uploadKeys: string[] = [];
  let uploadAttempts = 0;
  let secondShouldFail = true;
  await mockBackend(page, { onWrite: writeHandler(steps, {
    createCalls: () => steps.filter((step) => step.path === "/tasks").length,
    onUpload: async (route) => {
      uploadAttempts += 1;
      const key = route.request().headers()["idempotency-key"] ?? "";
      uploadKeys.push(key);
      if (uploadAttempts === 2 && secondShouldFail) {
        secondShouldFail = false;
        await route.fulfill({ status: 422, json: { code: "MATERIAL_REJECTED" } });
        return true;
      }
      await route.fulfill({ json: { source_id: `source-${uploadAttempts}` } });
      return true;
    },
  }) });
  await mockCapabilities(page);

  await fillNewTask(page, "第二份材料失败后刷新继续", ["first.md", "second.md"]);
  await page.getByRole("button", { name: "开始生成" }).click();

  const recovery = page.getByTestId("compose-recovery");
  await expect(recovery).toBeVisible();
  await expect(recovery).toContainText("任务：已创建");
  await expect(recovery).toContainText("资料：已上传 1 / 2");
  await expect(recovery).toContainText("下一步：上传资料");
  expect(steps.filter((step) => step.path === "/tasks")).toHaveLength(1);
  expect(uploadKeys).toHaveLength(2);
  expect(uploadKeys[0]).toContain(":material:");
  expect(uploadKeys[1]).toContain(":material:");
  expect(await fileReads(page)).toEqual({ "first.md": 1, "second.md": 1 });

  const before = await selectedDraft(page);
  expect(before).not.toBeNull();
  expect(before?.materials.map((item) => item.hash)).toHaveLength(2);
  expect(before?.materialIds).toHaveLength(1);
  expect(before?.pendingKeys).toEqual([]);

  await page.reload();
  await expect(page.getByLabel("需求")).toHaveValue("第二份材料失败后刷新继续");
  await expect(page.getByTestId("compose-recovery")).toContainText("资料：已上传 1 / 2");
  await page.getByText("自动匹配与高级选项", { exact: true }).click();
  await page.getByLabel("参考资料（可选）").setInputFiles([
    { name: "first.md", mimeType: "text/markdown", buffer: Buffer.from("# first.md\n\nfirst.md content") },
    { name: "second.md", mimeType: "text/markdown", buffer: Buffer.from("# second.md\n\nsecond.md content") },
  ]);
  await page.getByRole("button", { name: "继续此草稿" }).click();

  await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}`));
  expect(steps.filter((step) => step.path === "/tasks")).toHaveLength(1);
  expect(uploadKeys).toHaveLength(3);
  expect(uploadKeys[2]).toBe(uploadKeys[1]);
  expect(uploadKeys.filter((key) => key === uploadKeys[0])).toHaveLength(1);

  const after = await selectedDraft(page);
  expect(after).toBeNull();
  expect(await page.evaluate((key) => sessionStorage.getItem(key), PENDING_KEY)).toBe("[]");
});

test("创建任务结果未知时用原 key 查回执恢复，不重新创建", async ({ page }) => {
  const steps: { path: string; method: string; key: string }[] = [];
  const receiptKeys: string[] = [];
  let createCalls = 0;
  await mockBackend(page, { onWrite: async (route, path, method) => {
    const key = route.request().headers()["idempotency-key"] ?? "";
    if (path === "/tasks") {
      createCalls += 1;
      steps.push({ path, method, key });
      await route.abort("failed");
      return true;
    }
    return writeHandler(steps, {
      createCalls: () => createCalls,
      onUpload: async (upload) => {
        await upload.fulfill({ json: { source_id: "source-recovered" } });
        return true;
      },
    })(route, path, method);
  } });
  await mockCapabilities(page);
  await page.route("**/api/v2/actions/receipt", async (route) => {
    const key = route.request().headers()["idempotency-key"] ?? "";
    receiptKeys.push(key);
    await route.fulfill({ json: {
      status: "completed",
      action_kind: "create_task",
      response: { task_id: IDS.task, input_revision: 1, context_hash: "h1", task_state: "draft" },
    } });
  });

  await fillNewTask(page, "创建结果未知后恢复", ["source.md"]);
  await page.getByRole("button", { name: "开始生成" }).click();
  const recovery = page.getByTestId("compose-recovery");
  await expect(recovery).toBeVisible();
  await expect(recovery).toContainText("任务：尚未创建");
  await expect(recovery).toContainText("下一步：创建任务");
  expect(createCalls).toBe(1);
  const createKey = steps[0].key;
  expect(createKey).toContain(":create");
  expect((await selectedDraft(page))?.pendingKeys).toContain(createKey);

  await page.getByRole("button", { name: "继续此草稿" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}`));
  expect(createCalls).toBe(1);
  expect(receiptKeys).toEqual([createKey]);
  expect(steps.filter((step) => step.path === "/tasks")).toHaveLength(1);
  expect(steps.some((step) => step.path.endsWith("/materials"))).toBe(true);
});

test("弃用草稿只清本地状态，不发送任务或材料删除", async ({ page }) => {
  const requests: { method: string; path: string }[] = [];
  const steps: { path: string; method: string; key: string }[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/v2/")) requests.push({ method: request.method(), path: url.pathname });
  });
  await mockBackend(page, { onWrite: writeHandler(steps, {
    createCalls: () => 1,
    onUpload: async (route) => {
      await route.fulfill({ json: { source_id: "source-keep" } });
      return true;
    },
  }) });
  await page.route("**/api/v2/tasks/*/input", async (route) => {
    if (route.request().method() === "PATCH") {
      await route.fulfill({ status: 422, json: { code: "INPUT_REJECTED" } });
      return;
    }
    await route.fallback();
  });
  await mockCapabilities(page);

  await fillNewTask(page, "弃用草稿不删除任务", ["keep.md"]);
  await page.getByRole("button", { name: "开始生成" }).click();
  const recovery = page.getByTestId("compose-recovery");
  await expect(recovery).toBeVisible();
  await expect(recovery).toContainText("任务：已创建");
  await expect(recovery).toContainText("资料：已上传 1 / 1");
  await expect(page.getByRole("link", { name: "查看任务" })).toBeVisible();

  await page.getByRole("button", { name: "弃用草稿" }).click();
  await expect(page.getByText("草稿已从本页移除；已创建的任务和已上传资料仍保留。")).toBeVisible();
  expect(await selectedDraft(page)).toBeNull();
  expect(requests.filter((request) => request.method === "DELETE")).toEqual([]);
  expect(requests.some((request) => /\/trash|\/purge/.test(request.path))).toBe(false);
});
