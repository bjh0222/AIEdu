import { expect, test, type Page } from "@playwright/test";
import { IDS, SAMPLE, mockBackend, runSnapshot, versionRead } from "./fixtures/build";

const OWNER_RUN = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CHECKPOINT = "d".repeat(64);

function boundVersion(versionId: string, version: number, body: string, options: { isCurrent?: boolean; currentVersionId?: string } = {}) {
  const base = versionRead(versionId, version, body, []);
  return {
    ...base,
    artifact_id: IDS.artifact,
    export_binding: {
      task_id: IDS.task,
      artifact_id: IDS.artifact,
      version_id: versionId,
      run_id: OWNER_RUN,
      state_revision: 7,
      checkpoint_hash: CHECKPOINT,
      content_hash: base.content_hash,
      quality_hash: base.quality_hash,
      current_version_id: options.currentVersionId ?? IDS.v2,
      is_current: options.isCurrent ?? true,
    },
  };
}

function manifest(versionId: string, status: "draft" | "final") {
  return {
    bundle_id: "bundle",
    version_id: versionId,
    kind: status,
    renderer_version: "test",
    bundle_hash: "e".repeat(64),
    demo: false,
    delivery_status: status,
    profile_binding: { status: "current", stale_refs: [] },
    quality_gate: { method: "test", tqi_verdict_required: "pass", calibration_required: "calibrated", profile_binding_required: "current", passed: status === "final" },
    legacy_role_projections: [],
    files: [],
    missing_required: [],
    original_required: [],
    quality: { tqi_verdict: "pass", quality_status: "passed", calibration_status: "calibrated" },
  };
}

async function openExport(page: Page, label: string) {
  if ((page.viewportSize()?.width ?? 1440) < 768) {
    await page.getByRole("button", { name: "目录", exact: true }).first().click();
  }
  await page.getByRole("button", { name: `下载 ${label}` }).last().click();
}

for (const tamper of [null, "artifact_id", "quality_hash"] as const) {
  test(`固定版本导出使用来源 run 的新 CAS，并拒绝篡改的稳定绑定：${tamper ?? "valid"}`, async ({ page }) => {
    const entry = boundVersion(IDS.v2, 2, SAMPLE);
    const fixed = boundVersion(IDS.v2, 2, SAMPLE);
    fixed.export_binding.state_revision = 8;
    if (tamper) fixed.export_binding[tamper] = tamper === "artifact_id" ? IDS.v1 : "0".repeat(64);
    const posted: unknown[] = [];
    let versionReads = 0;
    await mockBackend(page, {
      snapshot: () => runSnapshot({ state_revision: 99 }),
      versions: { [IDS.v2]: fixed },
      onWrite: async (route, url, method) => {
        if (method !== "POST" || !url.endsWith("/export-sets")) return false;
        posted.push(route.request().postDataJSON());
        await route.fulfill({ status: 201, json: manifest(IDS.v2, "draft") });
        return true;
      },
    });
    // The entry binding comes from the originally-read version, while the refetch above advances only its CAS.
    await page.route(`**/api/v2/artifacts/${IDS.artifact}/versions/${IDS.v2}`, async (route, request) => {
      if (request.method() !== "GET") return route.fallback();
      versionReads += 1;
      await route.fulfill({ json: versionReads === 1 ? entry : fixed });
    });
    await page.goto(`/tasks/${IDS.task}/read?version=${IDS.v2}`);
    await openExport(page, "v2");
    await page.getByRole("button", { name: "生成下载包" }).click();
    if (tamper) {
      await expect(page.getByRole("dialog").getByRole("alert")).toContainText("固定版本的导出绑定无效");
      expect(posted).toHaveLength(0);
    } else {
      await expect(page.locator('[data-evidence-kind="draft"]').last()).toContainText("不是质量通过的最终版本");
      expect(posted).toEqual([{ expected_revision: 8, version_id: IDS.v2, kind: "complete" }]);
    }
    expect(entry.export_binding.artifact_id).not.toBe(entry.export_binding.version_id);
  });
}

test("任务页先读取服务端固定绑定再打开导出", async ({ page }) => {
  const fixed = boundVersion(IDS.v2, 2, SAMPLE);
  const posted: unknown[] = [];
  await mockBackend(page, {
    versions: { [IDS.v2]: fixed },
    onWrite: async (route, url, method) => {
      if (method !== "POST" || !url.endsWith("/export-sets")) return false;
      posted.push(route.request().postDataJSON());
      await route.fulfill({ status: 201, json: manifest(IDS.v2, "draft") });
      return true;
    },
  });
  await page.goto(`/tasks/${IDS.task}`);
  await page.getByRole("button", { name: "下载", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("固定版本绑定")).toBeVisible();
  await dialog.getByText("固定版本绑定").click();
  await expect(dialog.getByText(fixed.export_binding.checkpoint_hash.slice(0, 12), { exact: false })).toBeVisible();
  await dialog.getByRole("button", { name: "生成下载包" }).click();
  await expect(page.locator('[data-evidence-kind="draft"]').last()).toContainText("不是质量通过的最终版本");
  expect(posted).toEqual([{ expected_revision: 7, version_id: IDS.v2, kind: "complete" }]);
});

test("历史版本只提供草稿下载，不显示放行或最终交付动作", async ({ page }) => {
  const historical = boundVersion(IDS.v1, 1, SAMPLE, { isCurrent: false, currentVersionId: IDS.v2 });
  const posted: unknown[] = [];
  await mockBackend(page, {
    snapshot: () => runSnapshot({ version_id: IDS.v2, state_revision: 99 }),
    versions: { [IDS.v1]: historical },
    onWrite: async (route, url, method) => {
      if (method !== "POST" || !url.endsWith("/export-sets")) return false;
      posted.push(route.request().postDataJSON());
      await route.fulfill({ status: 201, json: manifest(IDS.v1, "draft") });
      return true;
    },
  });
  await page.goto(`/tasks/${IDS.task}/read?version=${IDS.v1}`);
  await openExport(page, "v1");
  const dialog = page.getByRole("dialog");
  await expect(dialog.locator('[data-evidence-kind="draft"]')).toContainText("历史版本只能下载草稿，最终交付请切换到当前版本。");
  await expect(dialog.getByRole("button", { name: "生成下载包" })).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "放行并生成最终交付" })).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "撤销交付放行" })).toHaveCount(0);
  await dialog.getByRole("button", { name: "下载草稿" }).click();
  await expect(page.locator('[data-evidence-kind="draft"]').last()).toContainText("不是质量通过的最终版本");
  expect(posted).toEqual([{ expected_revision: 7, version_id: IDS.v1, kind: "available_draft" }]);
});

test("未知导出结果保留原幂等键，查询回执后消费完成结果且不第二次 POST", async ({ page }) => {
  const fixed = boundVersion(IDS.v2, 2, SAMPLE);
  let posts = 0;
  let sentKey = "";
  let receiptCalls = 0;
  await mockBackend(page, {
    versions: { [IDS.v2]: fixed },
    onWrite: async (route, url, method) => {
      if (method !== "POST" || !url.endsWith("/export-sets")) return false;
      posts += 1;
      sentKey = route.request().headers()["idempotency-key"] ?? "";
      await route.fulfill({ status: 503, json: { code: "TEMPORARY_FAILURE" } });
      return true;
    },
  });
  await page.route("**/api/v2/actions/receipt", async (route) => {
    receiptCalls += 1;
    expect(route.request().headers()["idempotency-key"]).toBe(sentKey);
    if (receiptCalls === 1) return route.fulfill({ json: { status: "not_found" } });
    return route.fulfill({ json: { status: "completed", response: manifest(IDS.v2, "draft") } });
  });
  await page.goto(`/tasks/${IDS.task}/read?version=${IDS.v2}`);
  await openExport(page, "v2");
  await page.getByRole("button", { name: "生成下载包" }).click();
  await expect(page.getByRole("button", { name: "查询回执" })).toBeVisible();
  expect(posts).toBe(1);
  expect(sentKey).not.toBe("");

  await page.getByRole("button", { name: "查询回执" }).click();
  await expect(page.getByRole("button", { name: "查询回执" })).toBeVisible();
  expect(receiptCalls).toBe(1);
  expect(posts).toBe(1);

  await page.getByRole("button", { name: "查询回执" }).click();
  await expect(page.locator('[data-evidence-kind="draft"]').last()).toContainText("不是质量通过的最终版本");
  expect(receiptCalls).toBe(2);
  expect(posts).toBe(1);
});
