import { expect, test } from "@playwright/test";
import { IDS, SAMPLE, mockBackend, runSnapshot, versionRead } from "./fixtures/build";
import { evidenceNoticeText } from "../lib/v2/status";

const questions = Array.from({ length: 25 }, (_, index) => ({
  id: `question-${index + 1}`,
  question_number: `Q${index + 1}`,
  raw_stem: `精选题目 ${index + 1}`,
  parse_status: "ready",
  status: "ready",
  domain_key: "math_logic",
  branch: "algebra",
}));

const batches = [
  { id: "batch-1", filename: "第一批.md", status: "parsed", counts: { single_choice: 12 } },
  { id: "batch-2", filename: "第二批.md", status: "parsed", counts: { proof: 3 } },
];

const principles = [
  { id: "principle-1", status: "proposed", version: 1, statement: "候选原理甲" },
  { id: "principle-2", status: "confirmed", version: 2, statement: "用户确认整理的原理乙" },
  { id: "principle-3", status: "rejected", version: 1, statement: "已驳回原理丙" },
];

test("知识资源独立分页、搜索重置与移入回收站后重算", async ({ page }) => {
  const calls: { path: string; offset: number; limit: number }[] = [];
  let removed = false;

  await page.route("**/api/v2/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/v2", "");
    if (path === "/session") return route.fulfill({ json: { csrf_token: "stage6-csrf", owner: "stage6" } });
    if (path === "/knowledge/cards") return route.fulfill({ json: { items: [], total: 0, limit: 20, offset: 0 } });
    if (path === "/knowledge/assets/questions") {
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 20);
      calls.push({ path: "questions", offset, limit });
      const current = removed ? questions.slice(1) : questions;
      return route.fulfill({ json: { items: current.slice(offset, offset + limit), total: current.length, limit, offset } });
    }
    if (path === "/knowledge/assets/batches") {
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 20);
      calls.push({ path: "batches", offset, limit });
      return route.fulfill({ json: { items: batches.slice(offset, offset + limit), total: batches.length, limit, offset } });
    }
    if (path === "/knowledge/assets/principles") {
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 20);
      calls.push({ path: "principles", offset, limit });
      return route.fulfill({ json: { items: principles.slice(offset, offset + limit), total: principles.length, limit, offset } });
    }
    if (/^\/managed-resources\/questions\/question-1\/impact$/.test(path)) {
      return route.fulfill({ json: {
        resource: { kind: "questions", id: "question-1", label: "精选题目 1", resource_hash: "question-hash", metadata: {}, management: { revision: 0, archived: false, trashed: false } },
        impact_hash: "impact-hash", active: false, references: [], purge_allowed: false, purge_blockers: [], effects: { trash: "移入回收站；历史证据保留。" },
      } });
    }
    if (path === "/managed-resource-actions") {
      const body = request.postDataJSON() as { action?: string; items?: { id?: string }[] };
      expect(body.action).toBe("trash");
      expect(body.items?.map((item) => item.id)).toEqual(["question-1"]);
      removed = true;
      return route.fulfill({ json: { items: [], operation: "trash", receipt_hash: "receipt", cleanup_pending: [] } });
    }
    return route.fulfill({ status: 404, json: { code: "NOT_MOCKED", message: path } });
  });

  await page.goto("/library?tab=knowledge");
  await expect(page.getByRole("heading", { name: "题目（25）" })).toBeVisible();
  await expect(page.getByText("已显示 20 / 共 25 题目", { exact: true })).toBeVisible();
  await expect(page.getByText("已显示 2 / 共 2 批次", { exact: true })).toBeVisible();
  await expect(page.getByText("已显示 3 / 共 3 原理", { exact: true })).toBeVisible();
  await expect(page.locator('[data-evidence-kind="candidate"]').first()).toContainText("不等于已确认");
  await expect(page.locator('[data-evidence-kind="user_confirmed"]')).toContainText("已确认整理，不等于专业认证");

  const initial = calls.filter((call) => call.offset === 0);
  expect(initial.map((call) => call.path).sort()).toEqual(["batches", "principles", "questions"]);
  expect(initial.every((call) => call.limit === 20)).toBe(true);

  await page.getByRole("button", { name: "加载更多题目" }).click();
  await expect(page.getByText("已显示 25 / 共 25 题目", { exact: true })).toBeVisible();
  expect(calls.filter((call) => call.path === "questions" && call.offset === 20)).toHaveLength(1);

  const questionSearch = page.getByRole("searchbox", { name: "筛选已加载题目" });
  await questionSearch.fill("精选题目 1");
  await questionSearch.locator("xpath=ancestor::form").getByRole("button", { name: "搜索", exact: true }).click();
  await expect(page.getByText("已显示 11 / 共 25 题目", { exact: true })).toBeVisible();
  await expect(page.getByText("筛选仅覆盖已加载的 20 条；继续加载会补充结果。", { exact: true })).toBeVisible();
  expect(calls.filter((call) => call.path === "questions" && call.offset === 0)).toHaveLength(2);

  await questionSearch.locator("xpath=ancestor::form").getByRole("button", { name: "清除", exact: true }).click();
  await expect(page.getByText("已显示 20 / 共 25 题目", { exact: true })).toBeVisible();
  expect(calls.filter((call) => call.path === "questions" && call.offset === 0)).toHaveLength(3);

  await page.getByRole("button", { name: "将Q1 精选题目 1移入回收站", exact: true }).first().click();
  await expect(page.getByRole("heading", { name: "题目（24）" })).toBeVisible();
  await expect(page.getByText("已显示 20 / 共 24 题目", { exact: true })).toBeVisible();
  expect(calls.filter((call) => call.path === "questions" && call.offset === 0)).toHaveLength(4);
  expect(calls.filter((call) => call.path === "batches")).toHaveLength(1);
  expect(calls.filter((call) => call.path === "principles")).toHaveLength(1);
});

test("运行结束、草稿和未校准提示不冒充通过", async ({ page }) => {
  await mockBackend(page);
  await page.goto(`/tasks/${IDS.task}`);
  const uncalibrated = page.locator('[data-evidence-kind="uncalibrated"]').first();
  await expect(uncalibrated).toContainText("运行已结束；完成不等于质量通过");
  await expect(uncalibrated).toContainText("不等于专业认证");
  await expect(page.locator('[data-evidence-kind="draft"]').first()).toContainText("不等于最终交付或质量通过");
  await expect(page.getByText("已通过", { exact: true })).toHaveCount(0);
});

test("最终版本导出保持状态诚实但不增加确认步骤", async ({ page }) => {
  const base = versionRead(IDS.v2, 2, SAMPLE, []);
  const bound = {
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
  const manifest = {
    bundle_id: "99999999-9999-4999-8999-999999999999",
    version_id: IDS.v2,
    kind: "complete",
    renderer_version: "markdown.safe.merged.v11",
    bundle_hash: "e".repeat(64),
    demo: false,
    delivery_status: "final",
    profile_binding: { status: "current", stale_refs: [] },
    quality_gate: { method: "test", tqi_verdict_required: "pass", calibration_required: "calibrated", profile_binding_required: "current", passed: true },
    legacy_role_projections: [],
    files: [{ file_id: "main", name: "main.md", download_name: "最终.md", sha256: "a".repeat(64), size: 120 }],
    missing_required: [],
    original_required: ["tutorial"],
    quality: { tqi_verdict: "pass", quality_status: "passed", calibration_status: "calibrated" },
  };
  await mockBackend(page, {
    snapshot: () => runSnapshot({ delivery_decision: { state: "eligible", final_allowed: true, waiver_status: "active", hard_blockers: [], soft_item_ids: [] } }),
    versions: { [IDS.v2]: bound },
    onWrite: async (route, path, method) => {
      if (method === "POST" && path.endsWith("/export-sets")) {
        await route.fulfill({ json: manifest });
        return true;
      }
      return false;
    },
  });
  await page.goto(`/tasks/${IDS.task}`);
  await page.getByRole("button", { name: "下载", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("文件只包含原文；质量与校准记录保留在应用内。");
  await expect(dialog.getByRole("button", { name: "确认并下载" })).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "放行并生成最终交付" })).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "撤销交付放行" })).toHaveCount(0);
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    dialog.getByRole("button", { name: "导出为 Markdown" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("最终.md");
});

test("状态文案明确区分完成、草稿、候选、用户确认和专业认证", () => {
  expect(evidenceNoticeText("completed").detail).toContain("质量通过");
  expect(evidenceNoticeText("draft").detail).toContain("不是最终交付");
  expect(evidenceNoticeText("candidate").detail).toContain("不等于已确认");
  expect(evidenceNoticeText("user_confirmed").detail).toContain("不等于专业认证");
  expect(evidenceNoticeText("professional_certified").detail).toContain("仅覆盖专业认证回执明确声明的范围");
  expect(evidenceNoticeText("final_delivery").detail).toContain("不等于专业认证");
});
