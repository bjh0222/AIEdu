import { expect, test } from "@playwright/test";
import { IDS, mockBackend } from "./fixtures/build";

test("上传入口保留原话、范围、研究和有界优化策略，不另建生成任务", async ({ page }, info) => {
  const writes: { path: string; body: Record<string, unknown> }[] = [];
  let uploaded: Buffer = Buffer.alloc(0);
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path.endsWith("/materials")) {
      uploaded = route.request().postDataBuffer() ?? Buffer.alloc(0);
      await route.fulfill({ json: { source_id: "selected-source" } });
      return true;
    }
    const body = route.request().postDataJSON() as Record<string, unknown>;
    writes.push({ path, body });
    if (path === "/tasks") await route.fulfill({ json: { task_id: IDS.task, input_revision: 1, context_hash: "h1", conflicts: [] } });
    else if (path.endsWith("/input")) await route.fulfill({ json: { task_id: IDS.task, input_revision: 2, context_hash: "h2", task_state: "draft" } });
    else if (path.endsWith("/confirm")) await route.fulfill({ json: { task_id: IDS.task, input_revision: 2, context_hash: "h2", task_state: "confirmed" } });
    else if (path.endsWith("/runs")) await route.fulfill({ json: { run_id: IDS.run } });
    else return false;
    return true;
  } });
  await page.route("**/api/v2/capabilities", (r) => r.fulfill({ json: {
    scenes: ["exercise"], taxonomy: [], paid_calls_enabled: true, materials: { resource_policy_status: "ready" },
  } }));
  await page.goto("/new");
  const raw = "  根据附件，完整生成大模块练习；不要改写原文。\n保留尾部空格  ";
  const material = "# 合成材料\n原文😀保留。";
  await page.getByLabel("需求").fill(raw);
  await page.locator("summary").click();
  await page.getByLabel("学习范围", { exact: true }).selectOption("system");
  await page.getByLabel("参考资料（可选）").setInputFiles({ name: "资料.md", mimeType: "text/markdown", buffer: Buffer.from(material) });
  await page.getByLabel("模型调用上限").fill("24");
  await expect(page.getByLabel("联网查阅教育文献，建立任务适用的逐维量规")).toBeChecked();
  await page.screenshot({ path: info.outputPath("new-task-policy.png"), fullPage: true });
  await page.getByRole("button", { name: "开始生成" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}$`));
  expect(uploaded.toString()).toBe(material);
  expect(writes.filter((w) => w.path === "/tasks")).toHaveLength(1);
  expect(writes.some((w) => w.path === "/task-starts")).toBe(false);
  const input = writes.find((w) => w.path.endsWith("/input"))!.body.input as Record<string, unknown>;
  expect(input).toMatchObject({ raw_input: raw, generation_scope: "system", material_ids: ["selected-source"],
    research_request: { enabled: true }, execution_policy: { structured_arrangement: true, quality_loop: true,
      task_adaptive_format: true, quality_profile: "correctness_only.v1", criterion_assessment: false,
      quality_layers: { correctness: true, completeness: false, quality_specific: false },
      optimization_policy: { root_call_budget: 24, max_repair_rounds_per_run: 2, max_attempts_per_finding: 2 } } });
  expect(input).not.toHaveProperty("mode");
});

test("润色后的待裁决提示不随需求提交", async ({ page }) => {
  let submitted: Record<string, unknown> | undefined;
  const polished = "面向零基础学习者讲解导数。先说明变化率，再给出定义和两个例子。";
  const pending = "【待裁决｜目标冲突】“十分钟速成”与“系统掌握”不能同时完整满足，请确定优先目标。";
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path !== "/task-starts") return false;
    submitted = route.request().postDataJSON() as Record<string, unknown>;
    await route.fulfill({ json: { task_id: IDS.task, run_id: IDS.run } });
    return true;
  } });
  await page.route("**/api/v2/capabilities", (r) => r.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: true,
    materials: { resource_policy_status: "ready" },
  } }));
  await page.route("**/api/v2/prompt-polish", (route) => route.fulfill({ json: {
    polished_prompt: polished,
    pending_decisions: [pending],
    assumptions: [], warnings: [],
    skill_id: "prompt-polish", skill_version: 4, skill_hash: "d".repeat(64),
  } }));
  await page.goto("/new");
  await page.getByLabel("需求").fill("讲讲导数，零基础");
  await page.getByRole("button", { name: "润色需求" }).click();
  await expect(page.getByRole("note", { name: "待裁决项" })).toContainText(pending);
  await expect(page.getByText("会随需求一并提交")).toHaveCount(0);
  await page.getByRole("button", { name: "开始生成" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}$`));
  expect(submitted?.raw_input).toBe(polished);
  expect(String(submitted?.raw_input)).not.toContain(pending);
});

test("已选资料可在提交前移除并重新选择同一文件", async ({ page }) => {
  const uploads: string[] = [];
  let created = 0;
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path.endsWith("/materials")) {
      uploads.push(route.request().headers()["x-filename-utf8"] ?? "");
      await route.fulfill({ json: { source_id: `source-${uploads.length}` } });
      return true;
    }
    if (path === "/tasks") {
      created += 1;
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 1, context_hash: "h1", conflicts: [] } });
      return true;
    }
    if (path.endsWith("/input")) {
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 2, context_hash: "h2", task_state: "draft" } });
      return true;
    }
    if (path.endsWith("/confirm")) {
      await route.fulfill({ json: { task_id: IDS.task, input_revision: 2, context_hash: "h2", task_state: "confirmed" } });
      return true;
    }
    if (path.endsWith("/runs")) {
      await route.fulfill({ json: { run_id: IDS.run } });
      return true;
    }
    return false;
  } });
  await page.route("**/api/v2/capabilities", (r) => r.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: true,
    materials: { resource_policy_status: "ready" },
  } }));
  await page.goto("/new");
  await page.getByLabel("需求").fill("使用已选资料");
  await page.locator("summary").click();
  const input = page.getByLabel("参考资料（可选）");
  await input.setInputFiles([
    { name: "a.md", mimeType: "text/markdown", buffer: Buffer.from("a") },
    { name: "b.md", mimeType: "text/markdown", buffer: Buffer.from("b") },
  ]);
  await expect(page.getByRole("button", { name: "移除 a.md" })).toBeVisible();
  await expect(page.getByRole("button", { name: "移除 b.md" })).toBeVisible();
  await page.getByRole("button", { name: "移除 a.md" }).click();
  await expect(page.getByRole("button", { name: "移除 a.md" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "移除 b.md" })).toBeVisible();
  await input.setInputFiles({ name: "a.md", mimeType: "text/markdown", buffer: Buffer.from("a2") });
  await expect(page.getByRole("button", { name: "移除 a.md" })).toBeVisible();
  expect(created).toBe(0);
  await page.getByRole("button", { name: "开始生成" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}$`));
  expect(created).toBe(1);
  expect(uploads).toHaveLength(2);
});

test("真实生成默认不限调用，质检固定仅正确性，保留安全护栏与软提醒", async ({ page }) => {
  let submitted: Record<string, unknown> | undefined;
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path !== "/task-starts") return false;
    submitted = route.request().postDataJSON();
    await route.fulfill({ json: { task_id: IDS.task, run_id: IDS.run } });
    return true;
  } });
  await page.route("**/api/v2/capabilities", (r) => r.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: true, materials: { resource_policy_status: "ready" },
  } }));
  await page.goto("/new");
  await page.getByLabel("需求").fill("真实生成教程");
  await expect(page.getByText("自动匹配与高级选项", { exact: true })).toBeVisible();
  await page.locator("summary").click();
  await expect(page.getByLabel("模型调用上限")).toBeEmpty();
  await expect(page.getByText("留空表示不限", { exact: false })).toBeVisible();
  await expect(page.getByText(/无进展、取消和未知回执仍受保护/)).toBeVisible();
  await expect(page.getByRole("checkbox", { name: /正确性检查/ })).toHaveCount(0);
  await expect(page.getByRole("checkbox", { name: /完整性检查/ })).toHaveCount(0);
  await expect(page.getByRole("checkbox", { name: /质量专项检查/ })).toHaveCount(0);
  await expect(page.getByText("质检策略", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("checkbox", { name: /定向整改与优化/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /演示/ })).toHaveCount(0);
  await expect(page.getByLabel("启用 Criterion 评估")).toHaveCount(0);
  await page.getByRole("button", { name: "开始生成" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}$`));
  expect(submitted?.mode).toBe("configured");
  expect(submitted?.execution_policy).toMatchObject({
    structured_arrangement: true, quality_loop: true, quality_profile: "correctness_only.v1",
    criterion_assessment: false,
    task_adaptive_format: true,
    quality_layers: { correctness: true, completeness: false, quality_specific: false },
    optimization_policy: { policy_version: "aiedu.repair.v2", enabled: true,
      root_call_budget: null, max_repair_rounds_per_run: 2, max_attempts_per_finding: 2 },
  });
});

test("付费未开启时无法开始，不自动降级演示", async ({ page }) => {
  let submitted: Record<string, unknown> | undefined;
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path !== "/task-starts") return false;
    submitted = route.request().postDataJSON();
    await route.fulfill({ json: { task_id: IDS.task, run_id: IDS.run } });
    return true;
  } });
  await page.route("**/api/v2/capabilities", (r) => r.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: false, materials: { resource_policy_status: "ready" },
  } }));
  await page.goto("/new");
  await page.getByLabel("需求").fill("无法开始的任务");
  await expect(page.getByText(/无法开始：后端未开启真实模型调用/)).toBeVisible();
  await expect(page.getByRole("button", { name: /演示/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "开始生成" })).toBeDisabled();
  await page.getByRole("button", { name: "开始生成" }).evaluate((button) => (button as HTMLButtonElement).click());
  await expect(page).toHaveURL(/\/new$/);
  await expect(page.getByRole("button", { name: "开始生成" })).toBeDisabled();
  expect(submitted).toBeUndefined();
});

test("前端不能变更质检策略，提交固定仅正确性请求", async ({ page }) => {
  let submitted: Record<string, unknown> | undefined;
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path !== "/task-starts") return false;
    submitted = route.request().postDataJSON();
    await route.fulfill({ json: { task_id: IDS.task, run_id: IDS.run } });
    return true;
  } });
  await page.route("**/api/v2/capabilities", (r) => r.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: true, materials: { resource_policy_status: "ready" },
  } }));
  await page.goto("/new");
  await page.getByLabel("需求").fill("固定质检策略");
  await page.locator("summary").click();
  await expect(page.getByText("质检策略", { exact: true })).toHaveCount(0);
  await expect(page.getByText("完整性检查", { exact: true })).toHaveCount(0);
  await expect(page.getByText("质量专项检查", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "开始生成" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}$`));
  expect(submitted?.execution_policy).toMatchObject({
    quality_profile: "correctness_only.v1",
    criterion_assessment: false,
    quality_layers: { correctness: true, completeness: false, quality_specific: false },
  });
});

test("任务页不出现质量报告入口", async ({ page }) => {
  await mockBackend(page);
  await page.goto(`/tasks/${IDS.task}`);
  await expect(page.getByRole("link", { name: /质量报告/ })).toHaveCount(0);
  await expect(page.locator('a[href*="/quality"]').first()).toHaveCount(0);
});

test("回执未找到不被解释为未执行，也不开放重复提交", async ({ page }) => {
  await mockBackend(page);
  await page.route("**/api/v2/capabilities", (r) => r.fulfill({ json: {
    scenes: ["default_tutorial"], taxonomy: [], paid_calls_enabled: true, materials: { resource_policy_status: "ready" },
  } }));
  await page.route("**/api/v2/task-starts", (r) => r.abort());
  await page.route("**/api/v2/actions/receipt", (r) => r.fulfill({ json: { status: "not_found" } }));
  await page.goto("/new");
  await page.getByLabel("需求").fill("演示教程");
  await page.getByRole("button", { name: "开始生成" }).click();
  await page.getByRole("button", { name: "查询回执" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "仍不能断定未执行" })).toBeVisible();
  await expect(page.getByRole("button", { name: "开始生成" })).toBeDisabled();
});
