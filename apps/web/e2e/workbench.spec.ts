import { expect, test } from "@playwright/test";
import { IDS, mockBackend, quality, runSnapshot } from "./fixtures/build";

// 方法标签：fixture。验证前端行为（AT-11 暂停竞态/响应丢失、AT-03 状态不绿），不是专业通过证据。
const item = (i: number, over: Record<string, unknown> = {}) => ({
  task_id: `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`, title: `任务 ${i}`, run_id: null, state: "completed", needs_action: false,
  state_revision: 3, version_id: IDS.v2, updated_at: "2026-11-13T10:00:00+00:00", quality: { tqi_verdict: "blocked", calibration_status: "not_calibrated", quality_status: "needs_review" }, ...over,
});

test("材料本地读取失败：释放提交状态且不创建任务", async ({ page }) => {
  const calls = await mockBackend(page);
  // S10: 用户端无演示入口，paid 关闭时无法开始；本测试关注本地读取失败，
  // 因此显式开启 paid 能力，其余断言（零 POST、释放提交状态）不变。
  await page.route("**/api/v2/capabilities", (route) => route.fulfill({ json: {
    scenes: ["exercise"], paid_calls_enabled: true, taxonomy: [],
    materials: { resource_policy_status: "ready" },
  } }));
  await page.goto("/new");
  await page.getByLabel("需求").fill("根据附件生成练习");
  await page.locator("summary").click();
  await page.getByLabel("参考资料（可选）").setInputFiles({ name: "材料.md", mimeType: "text/markdown", buffer: Buffer.from("合成材料") });
  await page.evaluate(() => { File.prototype.arrayBuffer = async () => { throw new Error("fixture-file-read-failed"); }; });
  await page.getByRole("button", { name: "开始生成" }).click();
  await expect(page.locator(".banner[role=alert]")).toContainText("fixture-file-read-failed");
  await expect(page.getByRole("button", { name: "开始生成" })).toBeEnabled();
  expect(calls.filter((c) => c.method === "POST" && c.url !== "/session")).toHaveLength(0);
});

test.describe("任务中心", () => {
  test("分页只请求聚合列表（无逐行 snapshot）；加载更多按 task_id 去重；卡片不显示质量轴", async ({ page }) => {
    const calls: string[] = [];
    let n = 0;
    await page.route("**/api/v2/**", async (route) => {
      const u = new URL(route.request().url());
      const p = u.pathname.replace("/api/v2", "");
      calls.push(p);
      if (p === "/session") return route.fulfill({ json: { csrf_token: "x" } });
      if (p === "/tasks") {
        n++;
        const cursor = u.searchParams.get("cursor");
        return route.fulfill({ json: cursor ? { items: [item(2), item(3)], next_cursor: null, read_at: 1 } : { items: [item(1), item(2, { needs_action: true, state: "paused", version_id: null })], next_cursor: "c1", read_at: 1 } });
      }
      return route.fulfill({ status: 404, json: { code: "NOT_MOCKED" } });
    });
    await page.goto("/");
    await expect(page.getByRole("link", { name: "任务 1" })).toBeVisible();
    await page.getByRole("button", { name: "加载更多" }).click();
    await expect(page.getByRole("link", { name: "任务 3" })).toBeVisible();
    await expect(page.getByRole("article", { name: "任务 2" }).getByRole("link", { name: "任务 2", exact: true })).toHaveCount(1); // 重复项只留一行（行内链接，不含“去处理”按钮）
    expect(calls.filter((c) => c.endsWith("/snapshot"))).toHaveLength(0);
    expect(n).toBe(2);
    await expect(page.getByText("运行已结束", { exact: true })).toHaveCount(0);
    await expect(page.getByText("受阻", { exact: true })).toHaveCount(0);
    await expect(page.getByText("已通过", { exact: true })).toHaveCount(0);
  });

  test("空态：可编辑的多模式示例；后端不可达时给出重试且不显示空表", async ({ page }) => {
    await page.route("**/api/v2/**", (r) => (r.request().url().includes("/session") ? r.fulfill({ json: { csrf_token: "x" } }) : r.fulfill({ json: { items: [], next_cursor: null, read_at: 0 } })));
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "还没有任务" })).toBeVisible();
    await expect(page.getByRole("button", { name: /试卷/ })).toBeVisible();
  });

  test("列表读取失败：显示原因与重试", async ({ page }) => {
    await page.route("**/api/v2/**", (r) => r.abort());
    await page.goto("/");
    await expect(page.locator(".banner[role=alert]")).toContainText("无法读取任务列表");
    await expect(page.getByRole("button", { name: "重试" })).toBeVisible();
  });
});

test.describe("工作台 AT-11", () => {
  const running = () => runSnapshot({ state: "running", state_revision: 2, version_id: null, content_hash: null, units: [], stages: { understanding: "done", planning: "done" }, next_actions: ["pause"], stop_reason: null, demo: false, cost_final: false, calls: [{ call_id: "88888888-8888-4888-8888-888888888888", unit_id: IDS.unit, status: "sent", outcome: "", attempt: 1, usage: null, price: null, model_family: "x", request_hash: "e".repeat(64) }] });

  test("暂停：无前置确认框、即时请求；确认前显示“正在请求暂停”，服务端确认后才显示已暂停", async ({ page }) => {
    let state: "running" | "paused" = "running";
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => (release = r));
    const posts: { url: string; key: string | undefined; csrf: string | undefined }[] = [];
    await mockBackend(page, {
      snapshot: () => (state === "running" ? running() : runSnapshot({ ...running(), state: "paused", state_revision: 3, next_actions: ["resume"], stop_reason: "user_pause" })),
      onWrite: async (route, p) => {
        if (p.endsWith("/pause")) {
          const h = route.request().headers();
          posts.push({ url: p, key: h["idempotency-key"], csrf: h["x-csrf-token"] });
          await gate;
          state = "paused";
          await route.fulfill({ json: { run_id: IDS.run, state: "paused", state_revision: 3, version_id: null, checkpoint_hash: "d".repeat(64), inflight_count: 1, bundle_status: "not_started", available_draft: false } });
          return true;
        }
        return false;
      },
    });
    await page.goto(`/tasks/${IDS.task}`);
    const btn = page.getByRole("button", { name: "暂停并保留已有内容" });
    await expect(btn).toBeVisible();
    await btn.click();
    await expect(page.getByRole("dialog")).toHaveCount(0);                       // 没有前置确认框
    await expect(page.getByText("正在请求暂停", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("已暂停（用户）")).toHaveCount(0);                  // 服务端未确认前不假显示
    release();
    await expect(page.getByRole("group", { name: "任务状态（运行、交付两个独立维度）" }).getByText("已暂停（用户）")).toBeVisible();
    await expect(page.getByRole("button", { name: "继续生成" })).toBeVisible();
    expect(posts).toHaveLength(1);
    expect(posts[0].key).toMatch(/^[0-9a-f-]{36}$/);
    expect(posts[0].csrf).toBe("test-csrf");
  });

  test("响应丢失：显示“暂停未确认”，只读查回执；刷新不会重复 POST", async ({ page }) => {
    let pausePosts = 0;
    let receiptKey = "";
    await mockBackend(page, {
      snapshot: () => running(),
      onWrite: async (route, p) => {
        if (p.endsWith("/pause")) {
          pausePosts++;
          receiptKey = route.request().headers()["idempotency-key"];
          await route.abort("failed"); // 请求发出但没有响应
          return true;
        }
        return false;
      },
    });
    await page.route("**/api/v2/actions/receipt", (route) => route.fulfill({ json: { status: route.request().headers()["idempotency-key"] === receiptKey ? "not_found" : "completed" } }));
    await page.goto(`/tasks/${IDS.task}`);
    await page.getByRole("button", { name: "暂停并保留已有内容" }).click();
    await expect(page.locator(".banner[role=alert]")).toContainText("暂停未确认");
    await page.getByRole("button", { name: "查询回执" }).click();
    await expect(page.locator(".banner[role=alert]")).toContainText("仍不能断定未执行");
    await expect(page.getByRole("button", { name: "暂停并保留已有内容" })).toBeDisabled();
    await page.reload();
    await page.waitForSelector("h1");
    await expect(page.getByRole("button", { name: "查询回执" })).toBeVisible();
    await expect(page.getByRole("button", { name: "暂停并保留已有内容" })).toBeDisabled();
    expect(pausePosts).toBe(1);                       // 刷新与查回执都没有再发 POST
  });

  test("409 REVISION_STALE：读取最新状态并提示重试，不假暂停", async ({ page }) => {
    await mockBackend(page, {
      snapshot: () => running(),
      onWrite: async (route, p) => {
        if (p.endsWith("/pause")) {
          await route.fulfill({ status: 409, json: { code: "REVISION_STALE", message: "REVISION_STALE", retryable: true, current_revision: 9, details: {} } });
          return true;
        }
        return false;
      },
    });
    await page.goto(`/tasks/${IDS.task}`);
    await page.getByRole("button", { name: "暂停并保留已有内容" }).click();
    await expect(page.locator(".banner[role=alert]")).toContainText("暂停没有生效");
    await expect(page.getByText("已暂停（用户）")).toHaveCount(0);
  });

  test("用量：usage 未知显示“待核实”而非 0；费用上限显示“未设置”；质量报告不展示", async ({ page }) => {
    const unevaluated = { ...quality([]), checks: [], check_items: [], check_coverage: { completed: 0, total: 0 }, blocking_reasons: [], quality_status: "not_evaluated" };
    await mockBackend(page, { snapshot: () => ({ ...running(), quality: unevaluated }) });
    await page.goto(`/tasks/${IDS.task}`);
    const usage = page.getByRole("complementary", { name: "生成状态与用量" });
    await expect(usage).toContainText("待核实");
    await expect(usage).toContainText("未设置");
    await expect(usage.getByText("调用次数上限").locator("xpath=following-sibling::dd[1]")).toHaveText("不限");
    await expect(usage.getByText("Token").locator("xpath=following-sibling::dd[1]")).not.toHaveText("0");
    await expect(usage).not.toContainText("未评价（这不是通过）");
    await expect(usage).not.toContainText("检查进度：");
  });

  test("阶段分布只显示顶层类别，不铺开内部微阶段", async ({ page }) => {
    const snap = runSnapshot({ run_metrics: {
      stage_distribution: {
        "research_scope_review_proposition_2_batch_0_part_1": { calls: 4, elapsed_seconds: 120, tokens_known: 10, token_unknown_calls: 0 },
        "research_rubric_knowledge": { calls: 2, elapsed_seconds: 60, tokens_known: 10, token_unknown_calls: 0 },
        "checking_perturbation": { calls: 3, elapsed_seconds: 30, tokens_known: 10, token_unknown_calls: 0 },
        "criterion_contract_correcting": { calls: 1, elapsed_seconds: 20, tokens_known: 10, token_unknown_calls: 0 },
      },
      workflow_distribution: {
        understanding_planning: { calls: 2, elapsed_seconds: 21, wall_seconds: 22, tokens_known: 10, token_unknown_calls: 0 },
        quality: { calls: 4, elapsed_seconds: 50, wall_seconds: 18, tokens_known: 10, token_unknown_calls: 0 },
      },
      retry_source_counts: { ancestor_resume: 9, initial: 1 },
    } });
    await mockBackend(page, { snapshot: () => snap });
    await page.goto(`/tasks/${IDS.task}`);
    const usage = page.getByRole("complementary", { name: "生成状态与用量" });
    await expect(usage).toContainText("研究与证据 6 次");
    await expect(usage).toContainText("质量检查 3 次");
    await expect(usage).toContainText("质检与整改 1 次");
    await expect(usage).toContainText("理解与规划 2 次 / 墙钟 22.0 秒 / 模型累计 21.0 秒");
    await expect(usage).toContainText("质检 4 次 / 墙钟 18.0 秒 / 模型累计 50.0 秒");
    await expect(usage).not.toContainText("research_scope_review_proposition_2");
    await expect(usage).not.toContainText("checking_perturbation");
  });

  test("交付轴分别显示草稿、质检中、受阻与 final 就绪", async ({ page }) => {
    let delivery = "draft_ready";
    await mockBackend(page, {
      snapshot: () => runSnapshot({
        state: delivery === "quality_checking" ? "running" : "completed",
        delivery_state: delivery,
        next_actions: delivery === "quality_checking" ? ["pause"] : [],
      }),
    });
    await page.goto(`/tasks/${IDS.task}`);
    const axis = page.getByRole("group", { name: "任务状态（运行、交付两个独立维度）" });
    await expect(axis).toContainText("草稿已就绪");
    for (const [state, label] of [["quality_checking", "质检进行中"], ["quality_blocked", "质检受阻"], ["final_ready", "final 就绪"]]) {
      delivery = state;
      await page.reload();
      await expect(axis).toContainText(label);
    }
  });

  test("外部导入显示为内容，不硬加草稿或质量报告", async ({ page }) => {
    await mockBackend(page, {
      snapshot: () => runSnapshot({
        state: "completed",
        stop_reason: "external_import_no_model_calls",
        demo: true,
        version_id: IDS.v2,
        next_actions: [],
      }),
    });
    await page.goto(`/tasks/${IDS.task}`);
    await expect(page.getByRole("link", { name: "阅读", exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "阅读草稿" })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "内容", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "草稿", exact: true })).toHaveCount(0);
    await expect(page.getByText("检查器未校准", { exact: false })).toHaveCount(0);
    await expect(page.getByText("演示（不调用模型）", { exact: true })).toHaveCount(0);
    await expect(page.getByText("质检受阻", { exact: true })).toHaveCount(0);
  });

  test("暂停后：已有稿可读可下载，列出缺项，继续会创建新运行", async ({ page }) => {
    const paused = runSnapshot({ state: "paused", next_actions: ["resume"], stop_reason: "user_pause", resolved_task: { title: "定积分入门", requested_artifacts: ["tutorial", "answer"] }, demo: false });
    await mockBackend(page, { snapshot: () => paused });
    await page.goto(`/tasks/${IDS.task}`);
    await expect(page.getByText("已暂停。", { exact: false })).toBeVisible();
    await expect(page.getByText("还缺：参考答案", { exact: false })).toBeVisible();
    await expect(page.getByRole("link", { name: "阅读草稿" })).toBeVisible();
    await expect(page.getByRole("button", { name: "下载" })).toBeVisible();
  });

  test("unknown：先真实隔离，再单独续跑；超过6小时只告警不自动处理", async ({ page }) => {
    const callId = "99999999-9999-4999-8999-999999999999";
    const requestHash = "f".repeat(64);
    let quarantined = false;
    const quarantineBodies: Record<string, unknown>[] = [];
    let resumePosts = 0;
    await mockBackend(page, {
      snapshot: () => runSnapshot({
        state: "paused",
        state_revision: quarantined ? 4 : 3,
        version_id: IDS.v2,
        next_actions: ["resume"],
        stop_reason: "user_pause",
        demo: false,
        cost_final: false,
        calls: [{
          call_id: callId,
          unit_id: IDS.unit,
          status: quarantined ? "quarantined" : "unknown",
          outcome: "unknown",
          attempt: 1,
          usage: null,
          price: null,
          model_family: "x",
          request_hash: requestHash,
          started_at: Date.now() / 1000 - 7 * 3600,
          unknown_age_warning: true,
        }],
      }),
      onWrite: async (route, p) => {
        if (p.endsWith("/unknown-quarantines")) {
          quarantineBodies.push(route.request().postDataJSON() as Record<string, unknown>);
          quarantined = true;
          await route.fulfill({ json: {
            run_id: IDS.run,
            state: "paused",
            state_revision: 4,
            checkpoint_hash: "d".repeat(64),
            call_ids: [callId],
            scheduled: false,
            provider_settlement: "unresolved",
          } });
          return true;
        }
        if (p.endsWith("/resume")) {
          resumePosts++;
          await route.fulfill({ json: { run_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", parent_run_id: IDS.run } });
          return true;
        }
        return false;
      },
    });
    await page.goto(`/tasks/${IDS.task}`);
    await expect(page.getByRole("heading", { name: "有 1 个已发出调用需要先处理" })).toBeVisible();
    await expect(page.getByText("结果不明已超过 6 小时", { exact: false })).toBeVisible();
    await expect(page.getByRole("button", { name: "向供应商核实" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "保留，不重做" })).toBeDisabled();
    await page.getByLabel("我了解结果不明的调用可能已经产生费用；“重做”可能再次计费").check();
    await page.getByRole("button", { name: "保留，不重做" }).click();
    await expect.poll(() => quarantineBodies.length).toBe(1);
    expect(quarantineBodies[0]["calls"]).toEqual([{ call_id: callId, request_hash: requestHash }]);
    expect(resumePosts).toBe(0);
    await expect(page.getByRole("heading", { name: /调用结果不明/ })).toHaveCount(0);
    await page.getByRole("button", { name: "继续生成" }).click();
    await expect.poll(() => resumePosts).toBe(1);
  });

  test("暂停遗留的无回执 sent 调用：显示风险处理入口，隔离后可续跑", async ({ page }) => {
    const callId = "77777777-7777-4777-8777-777777777777";
    const requestHash = "a".repeat(64);
    let quarantined = false;
    let resumePosts = 0;
    const quarantineBodies: Record<string, unknown>[] = [];
    await mockBackend(page, {
      snapshot: () => runSnapshot({
        state: "paused",
        state_revision: quarantined ? 4 : 3,
        version_id: IDS.v2,
        next_actions: ["resume"],
        stop_reason: "user_pause",
        demo: false,
        cost_final: false,
        calls: [{
          call_id: callId,
          unit_id: IDS.unit,
          status: quarantined ? "quarantined" : "sent",
          outcome: quarantined ? "unknown" : "",
          attempt: 1,
          usage: null,
          price: null,
          model_family: "x",
          request_hash: requestHash,
          started_at: Date.now() / 1000 - 7 * 3600,
          finished_at: null,
          unknown_age_warning: true,
        }],
      }),
      onWrite: async (route, p) => {
        if (p.endsWith("/resume") && !quarantined) {
          await route.fulfill({
            status: 409,
            json: {
              code: "UNKNOWN_QUARANTINE_REQUIRED",
              message: "UNKNOWN_QUARANTINE_REQUIRED",
              retryable: false,
              details: {},
            },
          });
          return true;
        }
        if (p.endsWith("/unknown-quarantines")) {
          quarantineBodies.push(route.request().postDataJSON() as Record<string, unknown>);
          quarantined = true;
          await route.fulfill({ json: {
            run_id: IDS.run,
            state: "paused",
            state_revision: 4,
            checkpoint_hash: "d".repeat(64),
            call_ids: [callId],
            scheduled: false,
            provider_settlement: "unresolved",
          } });
          return true;
        }
        if (p.endsWith("/resume")) {
          resumePosts++;
          if (resumePosts === 1) {
            await route.fulfill({
              status: 409,
              json: {
                code: "REVISION_STALE",
                message: "REVISION_STALE",
                retryable: true,
                current_revision: 4,
                details: { current_revision: 4 },
              },
            });
            return true;
          }
          await route.fulfill({ json: { run_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", parent_run_id: IDS.run } });
          return true;
        }
        return false;
      },
    });
    await page.goto(`/tasks/${IDS.task}`);
    await expect(page.getByRole("heading", { name: "有 1 个已发出调用需要先处理" })).toBeVisible();
    await expect(page.getByText("暂停时已发出、尚无回执的请求", { exact: false })).toBeVisible();
    await expect(page.getByRole("button", { name: "继续生成" })).toBeDisabled();

    await page.getByLabel("我了解结果不明的调用可能已经产生费用；“重做”可能再次计费").check();
    await page.getByRole("button", { name: "隔离并准备重做" }).click();
    await expect.poll(() => quarantineBodies.length).toBe(1);
    expect(quarantineBodies[0]["calls"]).toEqual([{ call_id: callId, request_hash: requestHash }]);
    await page.getByRole("button", { name: /继续生成/ }).click();
    await expect.poll(() => resumePosts).toBe(2);
  });
});


test.describe("质量报告兼容", () => {
  test("旧质量路由重定向到工作台，不打开质量报告", async ({ page }) => {
    await mockBackend(page);
    await page.goto(`/tasks/${IDS.task}/quality`);
    await expect(page).toHaveURL(new RegExp(`/tasks/${IDS.task}$`));
    await expect(page.getByRole("heading", { name: "定积分入门" })).toBeVisible();
  });
});

test.describe("兼容与降级", () => {
  test("旧 URL 重定向到只读兼容页，页面明确“不会被当作已通过”", async ({ page }) => {
    await page.route("**/api/v2/**", (r) => (r.request().url().includes("/session") ? r.fulfill({ json: { csrf_token: "x" } }) : r.fulfill({ json: { items: [], total: 0, limit: 50, offset: 0 } })));
    await page.goto("/goals/abc");
    await expect(page).toHaveURL(/\/legacy\/goals$/);
    await expect(page.getByText("不会被当作“已通过”")).toBeVisible();
    await page.goto("/tutorials/42");
    await expect(page).toHaveURL(/\/legacy\/tutorials$/);
  });

  test("390/768/1440 整页无横向溢出（任务中心、新建、资源库、设置、旧数据）", async ({ page }) => {
    await page.route("**/api/v2/**", async (r) => {
      const p = new URL(r.request().url()).pathname;
      if (p.endsWith("/session")) return r.fulfill({ json: { csrf_token: "x" } });
      if (p.endsWith("/tasks")) return r.fulfill({ json: { items: [item(1, { title: "一个非常非常长的任务标题".repeat(8) })], next_cursor: null, read_at: 0 } });
      if (p.endsWith("/capabilities")) return r.fulfill({ json: { scenes: ["exercise"], paid_calls_enabled: false, taxonomy: [], calibration_status: "not_calibrated", ps51_sandbox: "not_run", obsidian_delivery: false } });
      return r.fulfill({ json: { items: [], total: 0, config: { profiles: [], active_id: null, user_profile: "" }, config_hash: "x", roles: {} } });
    });
    for (const path of ["/", "/new", "/library", "/library?tab=profiles", "/settings", "/legacy/goals"]) {
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      const ok = await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1);
      expect(ok, `${path} 横向溢出`).toBe(true);
    }
  });
});


test.describe("运行中与失败原因的可读性", () => {
  test("运行中的 sent 调用只是进行中，不显示“结果不明”或隔离按钮", async ({ page }) => {
    await mockBackend(page, {
      snapshot: () => runSnapshot({
        state: "running",
        demo: false,
        version_id: null,
        cost_final: false,
        next_actions: ["pause"],
        stop_reason: null,
        calls: [{
          call_id: "99999999-9999-4999-8999-999999999998",
          unit_id: IDS.unit,
          status: "sent",
          outcome: "",
          attempt: 1,
          usage: null,
          price: null,
          model_family: "glm",
          request_hash: "f".repeat(64),
          stage: "research_scope_review_knowledge_0_part_0",
        }],
      }),
    });
    await page.goto(`/tasks/${IDS.task}`);
    await expect(page.getByRole("heading", { name: /调用结果不明/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "隔离并准备重做" })).toHaveCount(0);
    await expect(page.getByText("研究量规中", { exact: false }).first()).toBeVisible();
  });

  test("中断且结果不明时显示本次读超时原因，不引用祖先旧失败", async ({ page }) => {
    await mockBackend(page, {
      snapshot: () => runSnapshot({
        state: "interrupted",
        demo: false,
        version_id: null,
        cost_final: false,
        stop_reason: "UNKNOWN_CALL",
        next_actions: ["resume"],
        calls: [
          {
            call_id: "88888888-8888-4888-8888-888888888881",
            unit_id: IDS.unit,
            status: "settled",
            outcome: "failed",
            attempt: 1,
            usage: null,
            price: null,
            model_family: "glm",
            model: "glm-5.3-flash",
            request_hash: "1".repeat(64),
            current_run: false,
            retry_source: "ancestor_resume",
            failure_code: "PROVIDER_OUTPUT_INVALID_OR_TRUNCATED",
            failure_diagnostics: { finish_reason: "length", validation_reason: "OUTPUT_LENGTH_LIMIT", content_characters: 0 },
          },
          {
            call_id: "99999999-9999-4999-8999-999999999996",
            unit_id: IDS.unit,
            status: "unknown",
            outcome: "unknown",
            attempt: 1,
            usage: null,
            price: null,
            model_family: "glm",
            model: "glm-5.3-flash",
            request_hash: "2".repeat(64),
            current_run: true,
            failure_code: "PROVIDER_TRANSPORT_UNKNOWN",
            failure_diagnostics: { timeout_phase: "read", configured_timeout_seconds: 120,
              read_timeout_seconds: 600, elapsed_seconds: 601.031, transport_exception: "ReadTimeout" },
          },
        ],
      }),
    });
    await page.goto(`/tasks/${IDS.task}`);
    const banner = page.getByRole("status").filter({ hasText: "本次运行已停止" });
    await expect(banner).toContainText("连接中断");
    await expect(banner).toContainText("结果不明");
    await expect(banner).not.toContainText("输出达到长度上限");
    await expect(page.getByRole("button", { name: "隔离并准备重做" })).toBeVisible();
  });

  test("输出被截断的失败运行显示普通中文原因，不暴露原始错误码", async ({ page }) => {
    await mockBackend(page, {
      snapshot: () => runSnapshot({
        state: "failed",
        demo: false,
        version_id: null,
        cost_final: false,
        stop_reason: "PROVIDER_CALL_FAILED",
        next_actions: ["resume"],
        calls: [{
          call_id: "99999999-9999-4999-8999-999999999997",
          unit_id: IDS.unit,
          status: "settled",
          outcome: "failed",
          attempt: 1,
          usage: { prompt_tokens: 2942, completion_tokens: 8192, total_tokens: 11134, usage_source: "provider" },
          price: null,
          model_family: "glm",
          model: "glm-5.3-flash",
          request_hash: "e".repeat(64),
          failure_code: "PROVIDER_OUTPUT_INVALID_OR_TRUNCATED",
          failure_diagnostics: { finish_reason: "length", validation_reason: "OUTPUT_LENGTH_LIMIT", content_characters: 0 },
        }],
      }),
    });
    await page.goto(`/tasks/${IDS.task}`);
    const banner = page.getByRole("status").filter({ hasText: "本次运行已停止" });
    await expect(banner).toContainText("输出达到长度上限");
    await expect(banner).toContainText("继续生成");
    await expect(banner).not.toContainText("PROVIDER_OUTPUT_INVALID_OR_TRUNCATED");
  });

  test("停止横幅显示最后一次失败而非已被纠正的中间失败", async ({ page }) => {
    await mockBackend(page, {
      snapshot: () => runSnapshot({
        state: "failed",
        demo: false,
        version_id: null,
        cost_final: false,
        stop_reason: "PROVIDER_CALL_FAILED",
        next_actions: ["resume"],
        calls: [
          {
            call_id: "99999999-9999-4999-8999-999999999990",
            unit_id: "task-intent",
            status: "settled",
            outcome: "failed",
            attempt: 1,
            usage: null,
            price: null,
            model_family: "deepseek",
            model: "deepseek-flash",
            request_hash: "a".repeat(64),
            current_run: true,
            failure_code: "PROVIDER_OUTPUT_INVALID_OR_TRUNCATED",
            failure_diagnostics: { finish_reason: "stop", validation_reason: "JSON_PARSE_FAILED" },
          },
          {
            call_id: "99999999-9999-4999-8999-999999999991",
            unit_id: "rubric-contract",
            status: "settled",
            outcome: "failed",
            attempt: 1,
            usage: null,
            price: null,
            model_family: "deepseek",
            model: "deepseek-flash",
            request_hash: "b".repeat(64),
            current_run: true,
            failure_code: "PROVIDER_HTTP_400",
            failure_diagnostics: { http_status: 400, provider_error_excerpt: "invalid request" },
          },
        ],
      }),
    });
    await page.goto(`/tasks/${IDS.task}`);
    const banner = page.getByRole("status").filter({ hasText: "本次运行已停止" });
    await expect(banner).toContainText("拒绝了这次请求");
    await expect(banner).not.toContainText("不是有效 JSON");
  });
});
