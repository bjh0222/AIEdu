import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

// 方法标签：live-demo。打真实的隔离后端（演示模式，不调用模型、不付费），
// 验证 前端快照/工作台/导出/下载 与 会话/CSRF/幂等键 的真实链路。
// S10：新建任务页已移除演示入口（demo 只保留给 AI 测试/基准/内部验证），
// 因此内部验证改为通过同源 API 直接启动演示任务，再回到前端验证工作台。
// 前提：后端以 AIEDU_ALLOW_PAID=0 在 127.0.0.1:8010 运行，使用 scratch 库。
const PORT = process.env.AIEDU_E2E_PORT ?? "3001";
// 隔离端口可显式使用后端已允许的来源；请求仍发给 PORT，只有 Origin 头使用该来源。
const ORIGIN = `http://127.0.0.1:${PORT}`;
const REQUEST_ORIGIN = process.env.AIEDU_E2E_REQUEST_ORIGIN ?? ORIGIN;

async function pair(page: import("@playwright/test").Page) {
  const res = await page.request.post(`${ORIGIN}/api/v2/session`, { data: {}, headers: { Origin: REQUEST_ORIGIN } });
  expect(res.status()).toBe(200);
  const body = (await res.json()) as { csrf_token: string };
  return body.csrf_token;
}

function writeHeaders(csrf: string) {
  return { Origin: REQUEST_ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": crypto.randomUUID(),
    "Content-Type": "application/json" };
}

type StartedDemoTask = { task_id: string; run_id: string; material_source_id?: string };
/** 内部验证专用：不经 UI 入口，直接以 demo 模式启动任务。 */
async function startDemoTask(page: import("@playwright/test").Page, raw: string, material?: { name: string; content: string }): Promise<StartedDemoTask> {
  const csrf = await pair(page);
  const headers = writeHeaders(csrf);
  let revision = 1;
  let taskId: string;
  let confirmedRevision = 0;
  let confirmedContextHash = "";
  let materialSourceId: string | undefined;
  if (material) {
    const created = await page.request.post(`${ORIGIN}/api/v2/tasks`, { data: { raw_input: raw, title: "材料任务" }, headers });
    expect(created.status()).toBe(201);
    const createdBody = (await created.json()) as { task_id: string; input_revision: number };
    taskId = createdBody.task_id;
    revision = createdBody.input_revision ?? 1;
    const uploaded = await page.request.post(`${ORIGIN}/api/v2/tasks/${taskId}/materials`, {
      headers: { ...headers, "Idempotency-Key": crypto.randomUUID(), "Content-Type": "application/octet-stream", "X-Filename-UTF8": encodeURIComponent(material.name),
        "X-Expected-Revision": String(revision) },
      data: Buffer.from(material.content, "utf8"),
    });
    expect(uploaded.status()).toBe(201);
    const uploadedBody = (await uploaded.json()) as { source_id: string };
    materialSourceId = uploadedBody.source_id;
    const patched = await page.request.patch(`${ORIGIN}/api/v2/tasks/${taskId}/input`, {
      data: { expected_revision: revision, input: { raw_input: raw, title: "材料任务", material_ids: [uploadedBody.source_id] } }, headers: { ...headers, "Idempotency-Key": crypto.randomUUID() } });
    expect(patched.status()).toBe(200);
    const patchedBody = (await patched.json()) as { input_revision: number; context_hash: string; task_state: string };
    revision = patchedBody.input_revision ?? revision + 1;
    expect(patchedBody.task_state).not.toBe("awaiting_input");
    const confirmed = await page.request.post(`${ORIGIN}/api/v2/tasks/${taskId}/confirm`, {
      data: { expected_revision: revision, context_hash: patchedBody.context_hash }, headers: { ...headers, "Idempotency-Key": crypto.randomUUID() } });
    const confirmedBody = (await confirmed.json()) as { input_revision: number; context_hash: string };
    confirmedRevision = confirmedBody.input_revision;
    confirmedContextHash = confirmedBody.context_hash;
  } else {
    const res = await page.request.post(`${ORIGIN}/api/v2/task-starts`, { data: { raw_input: raw, mode: "demo" }, headers });
    expect(res.status()).toBe(202);
    const body = (await res.json()) as { task_id: string; run_id: string };
    return { ...body, material_source_id: undefined };
  }
  const run = await page.request.post(`${ORIGIN}/api/v2/tasks/${taskId}/runs`, {
    data: { expected_revision: confirmedRevision, confirmed_context_hash: confirmedContextHash, mode: "demo" },
    headers: { ...headers, "Idempotency-Key": crypto.randomUUID() },
  });
  expect(run.status()).toBe(202);
  const runBody = (await run.json()) as { run_id: string };
  return { task_id: taskId, run_id: runBody.run_id, material_source_id: materialSourceId };
}

test.describe("真实后端（演示模式，内部验证）", () => {
  test.skip(({ isMobile, viewport }) => isMobile || (viewport?.width ?? 1440) < 1200, "链路与视口无关，仅在桌面宽度跑一次");

  test("新建任务页没有演示入口，付费未开启时无法开始", async ({ page }) => {
    await page.goto("/new");
    await page.getByLabel("需求").fill("给我一份定积分入门教程，包含几道练习题 " + Date.now());
    await expect(page.getByRole("button", { name: /演示/ })).toHaveCount(0);   // S10：用户端无演示入口
    await expect(page.getByText(/无法开始：后端未开启真实模型调用/)).toBeVisible();
    await expect(page.getByRole("button", { name: "开始生成" })).toBeDisabled();
  });

  test("内部验证：demo 任务 → 工作台 → 阅读 → 固定版本下载（字节与 hash 一致）", async ({ page }) => {
    const posts: string[] = [];
    page.on("request", (r) => r.method() === "POST" && posts.push(new URL(r.url()).pathname));

    const created = await startDemoTask(page, "给我一份定积分入门教程，包含几道练习题 " + Date.now());
    await page.goto(`/tasks/${created.task_id}`);
    await expect(page.getByText("演示", { exact: true }).first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "运行已结束" })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("质检受阻").first()).toBeVisible();                   // 运行结束 ≠ 质量通过
    if ((page.viewportSize()?.width ?? 1440) < 1024) await page.getByRole("tab", { name: "用量" }).click(); // 窄屏用分段标签切换分区
    await expect(page.getByText("演示（不调用模型）").first()).toBeVisible();

    const taskStarts = posts.filter((p) => p.endsWith("/task-starts"));
    expect(taskStarts).toHaveLength(0);   // UI 不再提供演示入口；本次启动走内部 API 验证

    await page.reload();                                                                  // 刷新只读
    await expect(page.getByRole("heading", { name: "运行已结束" })).toBeVisible();

    await page.getByRole("link", { name: "阅读草稿" }).click();
    await expect(page.locator(".prose h1").first()).toBeVisible();
    await expect(page.locator(".answer-toggle")).toHaveAttribute("aria-expanded", "false");

    await page.getByRole("button", { name: /^下载 v/ }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("button", { name: "导出为 Markdown" })).toBeVisible();
    await expect(dialog).toContainText("文件只包含当前固定版本的原文");
    await expect(dialog.getByRole("button", { name: "确认并下载" })).toHaveCount(0);
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      dialog.getByRole("button", { name: "导出为 Markdown" }).click(),
    ]);
    expect(download.suggestedFilename()).toMatch(/\.md$/);
    const path = await download.path();
    const bytes = (await import("node:fs")).readFileSync(path!);
    expect(bytes.length).toBeGreaterThan(0);
    expect(bytes.toString("utf8")).not.toContain("交付状态：");
    // 同一固定版本再次导出，字节必须完全一致（零模型调用、零新版本）。
    await page.getByRole("button", { name: /^下载 v/ }).click();
    const againDialog = page.getByRole("dialog");
    const [again] = await Promise.all([
      page.waitForEvent("download"),
      againDialog.getByRole("button", { name: "导出为 Markdown" }).click(),
    ]);
    const bytes2 = (await import("node:fs")).readFileSync((await again.path())!);
    expect(createHash("sha256").update(bytes2).digest("hex")).toBe(createHash("sha256").update(bytes).digest("hex"));
  });

  test("内部验证：反向代理 HTTPS 下 PDF 导出仍是可检索的文字型 PDF", async ({ page }, testInfo) => {
    const created = await startDemoTask(page, "给我一份定积分入门教程，用于验证 PDF 导出 " + Date.now());
    await page.goto(`/tasks/${created.task_id}`);
    await expect(page.getByRole("heading", { name: "运行已结束" })).toBeVisible({ timeout: 30_000 });
    await page.getByRole("link", { name: "阅读草稿" }).click();
    // Tailscale Serve 会把外部 HTTPS 请求转发到本机 HTTP 监听器，并保留
    // X-Forwarded-Proto=https。只在导出请求上模拟代理头，防止 PDF 打印页再次误走 TLS。
    await page.setExtraHTTPHeaders({ "X-Forwarded-Proto": "https" });
    await page.getByRole("button", { name: /^下载 v/ }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("A4 文字型 PDF");
    await expect(dialog.getByRole("button", { name: "确认并下载" })).toHaveCount(0);
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      dialog.getByRole("button", { name: "导出为 PDF" }).click(),
    ]);
    expect(download.suggestedFilename()).toMatch(/\.pdf$/);
    const path = (await download.path())!;
    await download.saveAs(testInfo.outputPath("aiedu-reader-export.pdf"));
    const bytes = (await import("node:fs")).readFileSync(path);
    expect(bytes.subarray(0, 5).toString()).toBe("%PDF-");
    const raw = bytes.toString("latin1");
    expect(raw).toContain("/Font");
    expect(raw).toContain("/ToUnicode");
  });

  test("内部验证：复杂 Markdown PDF 使用 Reader 版式且可检索", async ({ page }, testInfo) => {
    const csrf = await pair(page);
    const source = readFileSync(path.join(__dirname, "fixtures/pdf-layout.md"), "utf8");
    const imported = await page.request.post(`${ORIGIN}/api/v2/external-imports`, {
      headers: { Origin: REQUEST_ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": crypto.randomUUID() },
      multipart: {
        ai_assist: "false",
        files: { name: "PDF排版验证.md", mimeType: "text/markdown", buffer: Buffer.from(source, "utf8") },
      },
    });
    expect(imported.status()).toBe(201);
    const { task_id } = (await imported.json()) as { task_id: string };
    await page.goto(`/tasks/${task_id}/read`);
    await expect(page.locator(".prose h1").first()).toBeVisible();
    await page.getByRole("button", { name: /^下载 v/ }).click();
    const dialog = page.getByRole("dialog");
    const pdfRequest = page.waitForRequest((request) => new URL(request.url()).pathname === "/api/export/pdf");
    const [download, , request] = await Promise.all([
      page.waitForEvent("download"),
      dialog.getByRole("button", { name: "导出为 PDF" }).click(),
      pdfRequest,
    ]);
    expect(download.suggestedFilename()).toMatch(/\.pdf$/);
    await download.saveAs(testInfo.outputPath("aiedu-rich-layout-export.pdf"));

    const binding = request.postDataJSON() as {
      bundle_id: string; file_id: string; artifact_id: string; version_id: string;
    };
    const printUrl = new URL(`/print/export`, ORIGIN);
    printUrl.searchParams.set("bundle", binding.bundle_id);
    printUrl.searchParams.set("file", binding.file_id);
    printUrl.searchParams.set("artifact", binding.artifact_id);
    printUrl.searchParams.set("version", binding.version_id);
    await page.goto(printUrl.toString());
    await page.waitForFunction(() => document.documentElement.dataset.pdfReady === "true");
    await page.emulateMedia({ media: "print" });
    await expect(page.locator(".pdf-export-document .prose blockquote")).toHaveCount(1);
    await expect(page.locator(".pdf-export-document .prose table")).toHaveCount(1);
    await expect(page.locator(".pdf-export-document .prose .katex-display").first()).toBeVisible();
    const widths = await page.locator(".pdf-export-document").evaluate((node) => ({ scroll: node.scrollWidth, client: node.clientWidth }));
    expect(widths.scroll).toBeLessThanOrEqual(widths.client + 1);
    await page.screenshot({ path: testInfo.outputPath("aiedu-rich-layout-print-page.png"), fullPage: true });
  });

  test("任务出现在列表中；列表请求不逐行读取 snapshot", async ({ page }) => {
    const snapshots: string[] = [];
    page.on("request", (r) => r.url().includes("/snapshot") && snapshots.push(r.url()));
    await page.goto("/");
    await expect(page.locator('[aria-label="任务卡片"] article').first()).toBeVisible();
    expect(snapshots).toHaveLength(0);
  });

  test("内部验证：PDF 在首个答案之后的新章节仍保留题间距", async ({ page }, testInfo) => {
    const csrf = await pair(page);
    const source = readFileSync(path.join(__dirname, "fixtures/pdf-question-spacing.md"), "utf8");
    const imported = await page.request.post(`${ORIGIN}/api/v2/external-imports`, {
      headers: { Origin: REQUEST_ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": crypto.randomUUID() },
      multipart: {
        ai_assist: "false",
        files: { name: "PDF题间距回归.md", mimeType: "text/markdown", buffer: Buffer.from(source, "utf8") },
      },
    });
    expect(imported.status()).toBe(201);
    const { task_id } = (await imported.json()) as { task_id: string };
    await page.goto(`/tasks/${task_id}/read`);
    await expect(page.locator(".prose h2").first()).toBeVisible();
    await page.getByRole("button", { name: /^下载 v/ }).click();
    const dialog = page.getByRole("dialog");
    const pdfRequest = page.waitForRequest((request) => new URL(request.url()).pathname === "/api/export/pdf");
    const [download, , request] = await Promise.all([
      page.waitForEvent("download"),
      dialog.getByRole("button", { name: "导出为 PDF" }).click(),
      pdfRequest,
    ]);
    expect(download.suggestedFilename()).toMatch(/\.pdf$/);
    await download.saveAs(testInfo.outputPath("aiedu-question-spacing.pdf"));

    const binding = request.postDataJSON() as {
      bundle_id: string; file_id: string; artifact_id: string; version_id: string;
    };
    const printUrl = new URL(`/print/export`, ORIGIN);
    printUrl.searchParams.set("bundle", binding.bundle_id);
    printUrl.searchParams.set("file", binding.file_id);
    printUrl.searchParams.set("artifact", binding.artifact_id);
    printUrl.searchParams.set("version", binding.version_id);
    await page.goto(printUrl.toString());
    await page.waitForFunction(() => document.documentElement.dataset.pdfReady === "true");
    await page.emulateMedia({ media: "print" });
    const metrics = await page.locator(".pdf-export-document .prose").evaluate((root) => {
      const secondChapter = Array.from(root.querySelectorAll("h2"))
        .find((heading) => heading.textContent?.includes("第二章"));
      if (!secondChapter) return null;
      const questions = Array.from(secondChapter.parentElement?.querySelectorAll(":scope > p") ?? [])
        .filter((paragraph) => paragraph.textContent?.trim().match(/^[12]\./));
      const secondQuestion = questions[1];
      if (!secondQuestion) return null;
      return {
        className: secondQuestion.className,
        marginTop: Number.parseFloat(getComputedStyle(secondQuestion).marginTop),
      };
    });
    expect(metrics).not.toBeNull();
    expect(metrics!.className).toContain("question-start");
    expect(metrics!.marginTop).toBeGreaterThan(80);
    await page.screenshot({ path: testInfo.outputPath("aiedu-question-spacing-print-page.png"), fullPage: true });
  });

  test("内部验证：中文材料上传、选择、生成与服务端版本目录", async ({ page }) => {
    const created = await startDemoTask(page, "只根据所附合成资料生成练习及答案，不计分",
      { name: "基础代数_合成资料.md", content: "# 合成资料\n一元方程 x+1=2。" });
    await page.goto(`/tasks/${created.task_id}`);
    await expect(page.getByRole("heading", { name: "运行已结束" })).toBeVisible({ timeout: 30_000 });
    expect(created.material_source_id).toBeTruthy();
    await page.getByRole("link", { name: "阅读草稿" }).click();
    const snapshotResponse = await page.request.get(`${ORIGIN}/api/v2/tasks/${created.task_id}/snapshot`);
    expect(snapshotResponse.status()).toBe(200);
    const snapshot = (await snapshotResponse.json()) as { artifact_id: string; version_id: string };
    const versionsResponse = await page.request.get(`${ORIGIN}/api/v2/tasks/${created.task_id}/versions?artifact_id=${encodeURIComponent(snapshot.artifact_id)}`);
    expect(versionsResponse.status()).toBe(200);
    const versions = (await versionsResponse.json()) as { items: { version_id: string }[] };
    expect(versions.items.some((item) => item.version_id === snapshot.version_id)).toBe(true);
    await expect(page.getByRole("button", { name: /^下载 v/ })).toBeVisible();
    await expect(page.locator(".prose")).toBeVisible();
  });
});
