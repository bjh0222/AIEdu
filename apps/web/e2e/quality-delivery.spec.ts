import { expect, test, type Route } from "@playwright/test";
import { IDS, SAMPLE, mockBackend, runSnapshot, versionRead } from "./fixtures/build";

const BUNDLE = "99999999-9999-4999-8999-999999999999";
const draftManifest = {
  bundle_id: BUNDLE,
  version_id: IDS.v2,
  kind: "available_draft",
  delivery_status: "draft",
  renderer_version: "markdown.safe.merged.v11",
  bundle_hash: "1".repeat(64),
  demo: true,
  profile_binding: { status: "current", stale_refs: [] },
  quality_gate: {
    method: "delivery-decision.v1", tqi_verdict_required: "pass",
    calibration_required: "calibrated", profile_binding_required: "current", passed: false,
  },
  legacy_role_projections: [],
  files: [
    { file_id: "main", name: "draft-main.md", download_name: "正文.md", sha256: "2".repeat(64), size: 1024, artifact_role: "document" },
    { file_id: "bundle", name: "draft-bundle.zip", sha256: "3".repeat(64), size: 4096 },
  ],
  missing_required: [],
  original_required: ["tutorial"],
  quality: { tqi_verdict: "blocked", quality_status: "needs_review", calibration_status: "not_calibrated" },
};

function boundVersion() {
  const base = versionRead(IDS.v2, 2, SAMPLE, []);
  return {
    ...base,
    artifact_id: IDS.artifact,
    export_binding: {
      task_id: IDS.task,
      artifact_id: IDS.artifact,
      version_id: IDS.v2,
      run_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      state_revision: 7,
      checkpoint_hash: "d".repeat(64),
      content_hash: base.content_hash,
      quality_hash: base.quality_hash,
      current_version_id: IDS.v2,
      is_current: true,
    },
  };
}

test("未通过质量门时直接导出草稿 Markdown，不再二次确认", async ({ page }) => {
  const calls = await mockBackend(page, {
    versions: { [IDS.v2]: boundVersion() },
    exportFiles: { main: "# 原文\n\n只有正文。" },
    onWrite: async (route: Route, path: string, method: string) => {
      if (method === "POST" && path.startsWith("/artifacts/") && path.endsWith("/export-sets")) {
        await route.fulfill({ json: draftManifest });
        return true;
      }
      return false;
    },
  });
  await page.goto(`/tasks/${IDS.task}`);
  await page.getByRole("button", { name: "下载" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "导出为 Markdown" })).toBeVisible();
  await dialog.getByRole("button", { name: "导出为 Markdown" }).click();
  await expect(dialog).toContainText("当前按草稿导出");
  await expect(dialog.getByRole("button", { name: "放行并生成最终交付" })).toHaveCount(0);
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    dialog.getByRole("button", { name: "确认并下载" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("正文.md");
  const writes = calls.filter((call) => call.method === "POST" && call.url.endsWith("/export-sets"));
  expect(writes).toHaveLength(1);
  expect(calls.some((call) => call.method === "POST" && call.url.endsWith("/delivery-waivers"))).toBe(false);
});

test("未校准软阻塞不追加授权步骤，直接生成文字型 PDF", async ({ page }) => {
  const snapshot = runSnapshot({
    delivery_decision: {
      state: "waiver_required",
      final_allowed: false,
      hard_blockers: [],
      soft_blockers: [{ item_id: "C3.correctness", result: "undecidable" }],
      soft_item_ids: ["C3.correctness"],
      waiver_auto_enabled: true,
      waiver_status: "not_present",
      certificate_status: "calibrated",
      delivery_calibration_status: "not_calibrated",
    },
  });
  const posted: unknown[] = [];
  await mockBackend(page, {
    snapshot: () => snapshot,
    versions: { [IDS.v2]: boundVersion() },
    onWrite: async (route: Route, path: string, method: string) => {
      if (method === "POST" && path.endsWith("/export-sets")) {
        posted.push(route.request().postDataJSON());
        await route.fulfill({ json: draftManifest });
        return true;
      }
      return false;
    },
  });
  const pdfRequests: unknown[] = [];
  await page.route("**/api/export/pdf", async (route) => {
    pdfRequests.push(route.request().postDataJSON());
    await route.fulfill({ status: 200, contentType: "application/pdf", body: Buffer.from("%PDF-1.4\n%%EOF\n") });
  });
  await page.goto(`/tasks/${IDS.task}`);
  await page.getByRole("button", { name: "下载" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "导出为 PDF" }).click();
  await expect(dialog.getByText("确认 PDF 导出")).toBeVisible();
  await expect(dialog.getByText("文字型 PDF", { exact: true })).toBeVisible();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    dialog.getByRole("button", { name: "确认并下载" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("正文.pdf");
  expect(posted).toEqual([{ expected_revision: 7, version_id: IDS.v2, kind: "available_draft", options: { wikilinks: "relative" } }]);
  expect(pdfRequests).toEqual([{ bundle_id: BUNDLE, file_id: "main", artifact_id: IDS.artifact, version_id: IDS.v2, title: "定积分入门" }]);
});
test("答案角色作为固定投影随主文档导出，不变成章节文件", async ({ page }) => {
  const manifest = {
    ...draftManifest,
    files: [
      { file_id: "main", name: "draft-main.md", download_name: "练习.md", sha256: "4".repeat(64), size: 2048, artifact_role: "document" },
      { file_id: "answers", name: "draft-answers.md", download_name: "练习-参考答案.md", sha256: "5".repeat(64), size: 1024, artifact_role: "answer" },
      { file_id: "bundle", name: "draft-bundle.zip", sha256: "6".repeat(64), size: 8192 },
    ],
    legacy_role_projections: [
      { file_id: `${IDS.unit}-exercise`, unit_id: IDS.unit, name: `${IDS.unit}-exercise.md`, artifact_role: "exercise", sha256: "7".repeat(64), size: 1024, downloadable: false },
      { file_id: `${IDS.unit}-answer`, unit_id: IDS.unit, name: `${IDS.unit}-answer.md`, artifact_role: "answer", sha256: "8".repeat(64), size: 512, downloadable: false },
    ],
    original_required: ["exercise", "answer"],
  };
  const calls = await mockBackend(page, {
    snapshot: () => runSnapshot({ resolved_task: { requested_artifacts: ["exercise", "answer"] } }),
    versions: { [IDS.v2]: boundVersion() },
    exportFiles: { main: "# 题目\n\n答案投影已并入。", answers: "# 参考答案\n" },
    onWrite: async (route: Route, path: string, method: string) => {
      if (method === "POST" && path.startsWith("/artifacts/") && path.endsWith("/export-sets")) {
        await route.fulfill({ json: manifest });
        return true;
      }
      return false;
    },
  });
  await page.goto(`/tasks/${IDS.task}`);
  await page.getByRole("button", { name: "下载" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "导出为 Markdown" }).click();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    dialog.getByRole("button", { name: "确认并下载" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("练习.md");
  expect(calls.some((call) => call.url === `/export-sets/${BUNDLE}/files/main`)).toBe(true);
  expect(calls.some((call) => call.url.includes(`${IDS.unit}-exercise`))).toBe(false);
  expect(calls.some((call) => call.url.includes(`${IDS.unit}-answer`))).toBe(false);
});

test("统一答案消费根级固定版本投影，不从章节正文或错误 content 字段重建", async ({ page }) => {
  const body = "## 方法章节\n\n这里只包含题面。";
  const read = {
    ...versionRead(IDS.v2, 2, body, []),
    artifact_id: IDS.artifact,
    export_binding: boundVersion().export_binding,
    document_end_answers: "## 统一参考答案\n\n合成固定投影答案",
    answer_projection: { method_version: "task-adaptive.v1", source_version_id: IDS.v2, sha256: "f".repeat(64) },
  };
  await mockBackend(page, { versions: { [IDS.v2]: read } });
  await page.goto(`/tasks/${IDS.task}/read`);
  const button = page.getByRole("button", { name: "显示统一参考答案", exact: true });
  await expect(button).toBeVisible();
  await expect(page.getByText("合成固定投影答案", { exact: true })).toHaveCount(0);
  await button.click();
  await expect(page.getByText("合成固定投影答案", { exact: true })).toBeVisible();
});
