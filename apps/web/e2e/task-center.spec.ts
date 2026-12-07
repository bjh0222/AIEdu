import { expect, test } from "@playwright/test";

const task = (id: string, title: string, over: Record<string, unknown> = {}) => ({
  task_id: id, title, run_id: null, state: "completed", needs_action: false,
  state_revision: 1, version_id: null, updated_at: "2026-11-20T00:00:00Z",
  quality: { tqi_verdict: "blocked", calibration_status: "not_calibrated", quality_status: "needs_review" }, ...over,
});

const ids = [
  "11111111-1111-4111-8111-111111111111",
  "22222222-2222-4222-8222-222222222222",
  "33333333-3333-4333-8333-333333333333",
];

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v2/session", (route) => route.fulfill({
    json: { csrf_token: "fixture-csrf" },
    headers: { "set-cookie": "aiedu_session=fixture; Path=/; HttpOnly; SameSite=Lax" },
  }));
});

async function mockTasks(page: import("@playwright/test").Page, items: unknown[]) {
  await page.route("**/api/v2/tasks**", (route) => route.fulfill({ json: { items, next_cursor: null, read_at: 0 } }));
}

test.describe("任务中心卡片", () => {
  test.use({ viewport: { width: 1280, height: 900 } });

  test("卡片保留最少状态与全部操作，隐藏筛选/状态/更新列", async ({ page }) => {
    const items = [
      task(ids[0], "需要处理的任务", { needs_action: true, state: "paused" }),
      task(ids[1], "可以阅读的任务", { version_id: "v1" }),
      task(ids[2], "演示任务", { demo: true }),
    ];
    await mockTasks(page, items);
    await page.goto("/");
    await expect(page.getByRole("article", { name: "需要处理的任务" })).toContainText("需处理");
    await expect(page.getByRole("article", { name: "可以阅读的任务" })).toContainText("可阅读");
    await expect(page.getByRole("article", { name: "演示任务" }).locator(".badge")).toHaveCount(0);
    await expect(page.getByRole("article", { name: "需要处理的任务" }).getByRole("link", { name: "处理", exact: true })).toBeVisible();
    await expect(page.getByRole("article", { name: "可以阅读的任务" }).getByRole("link", { name: "阅读", exact: true })).toBeVisible();
    await expect(page.getByRole("article", { name: "演示任务" }).getByRole("button", { name: "将演示任务移入回收站" })).toBeVisible();

    await expect(page.getByRole("group", { name: "筛选" })).toHaveCount(0);
    for (const label of ["全部", "待处理", "进行中", "已结束"]) {
      await expect(page.getByRole("button", { name: label, exact: true })).toHaveCount(0);
    }
    await expect(page.locator("table.data")).toHaveCount(0);
    await expect(page.getByText("运行已结束", { exact: true })).toHaveCount(0);
    await expect(page.getByText("受阻", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("group", { name: /运行.*质量.*交付/ })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "回收站", exact: true })).toHaveAttribute("href", "/library?tab=trash");
  });

  test("三张卡片先填满左列再进右列，默认按更新时间倒序", async ({ page }) => {
    const items = [
      task(ids[0], "较旧", { updated_at: "2026-11-20T00:00:00Z" }),
      task(ids[1], "最新", { updated_at: "2026-11-21T00:00:00Z", version_id: "v1" }),
      task(ids[2], "中间", { updated_at: "2026-11-20T12:00:00Z" }),
    ];
    await mockTasks(page, items);
    await page.goto("/");
    const grid = page.getByLabel("任务卡片");
    await expect(grid).toBeVisible();
    const style = await grid.evaluate((el) => {
      const css = getComputedStyle(el);
      return { columns: css.gridTemplateColumns.split(" "), flow: css.gridAutoFlow, rows: css.gridTemplateRows.split(" ") };
    });
    expect(style.columns).toHaveLength(2);
    expect(style.flow).toBe("column");
    expect(style.rows).toHaveLength(2);
    const boxes = [];
    for (const title of ["最新", "中间", "较旧"]) {
      boxes.push(await page.getByRole("article", { name: title }).boundingBox());
    }
    expect(boxes.every(Boolean)).toBe(true);
    expect(Math.abs(boxes[0]!.x - boxes[1]!.x)).toBeLessThan(4);
    expect(Math.abs(boxes[2]!.x - boxes[0]!.x)).toBeGreaterThan(100);
  });

  test("通知和标题搜索保留", async ({ page }) => {
    const allItems = [
      task(ids[0], " Alpha", { needs_action: true }),
      task(ids[1], "Beta", { version_id: "v1" }),
    ];
    await page.route("**/api/v2/tasks**", (route) => {
      const search = new URL(route.request().url()).searchParams.get("search") ?? "";
      const filtered = search ? allItems.filter((item) => item.title.includes(search)) : allItems;
      return route.fulfill({ json: { items: filtered, next_cursor: null, read_at: 0 } });
    });
    await page.goto("/");
    await expect(page.getByText("当前已加载 1 个待处理：")).toBeVisible();
    await page.getByLabel("按标题搜索").fill("Beta");
    await expect(page.getByRole("article", { name: "Beta" })).toBeVisible();
    await expect(page.getByRole("article", { name: " Alpha" })).toHaveCount(0);
  });
});

test.describe("任务中心待处理数量范围", () => {
  test("0/1/3/4 项只陈述当前已加载范围", async ({ page }) => {
    let items: unknown[] = [];
    let nextCursor: string | null = null;
    await page.route("**/api/v2/tasks**", (route) => {
      const url = new URL(route.request().url());
      if (url.pathname !== "/api/v2/tasks") return route.continue();
      return route.fulfill({ json: { items, next_cursor: nextCursor, read_at: 0 } });
    });

    for (const count of [0, 1, 3, 4]) {
      items = Array.from({ length: count }, (_, index) => task(
        `99999999-9999-4999-8999-${String(index + 1).padStart(12, "0")}`,
        `待处理 ${count}-${index + 1}`,
        { needs_action: true },
      ));
      nextCursor = null;
      await page.goto("/");
      await expect(page.getByLabel("按标题搜索")).toBeVisible();
      const banner = page.getByLabel("当前加载范围内的待处理任务");
      if (count === 0) {
        await expect(page.getByText("还没有任务")).toBeVisible();
        await expect(banner).toHaveCount(0);
        await expect(page.getByText(/个待处理/)).toHaveCount(0);
      } else {
        await expect(page.getByRole("article", { name: `待处理 ${count}-1` })).toBeVisible();
        await expect(banner).toContainText(`当前已加载 ${count} 个待处理：`);
        await expect(banner.getByRole("link")).toHaveCount(Math.min(count, 3));
        if (count > 3) await expect(banner).toContainText("还有 1 项");
        else await expect(banner).not.toContainText("还有");
      }
    }
  });

  test("有下一页时提示加载更多，加载后数量按已加载范围更新", async ({ page }) => {
    const firstPage = [
      task(ids[0], "分页待处理一", { needs_action: true }),
      task(ids[1], "分页待处理二", { needs_action: true }),
      task(ids[2], "分页待处理三", { needs_action: true }),
    ];
    const fourth = task("99999999-9999-4999-8999-999999999999", "分页待处理四", { needs_action: true });
    await page.route("**/api/v2/tasks**", (route) => {
      const url = new URL(route.request().url());
      if (url.pathname !== "/api/v2/tasks") return route.continue();
      return route.fulfill({
        json: url.searchParams.get("cursor")
          ? { items: [fourth], next_cursor: null, read_at: 0 }
          : { items: firstPage, next_cursor: "page-2", read_at: 0 },
      });
    });

    await page.goto("/");
    const banner = page.getByLabel("当前加载范围内的待处理任务");
    await expect(banner).toContainText("当前已加载 3 个待处理：");
    await expect(banner).toContainText("加载更多以查看其余任务");
    await page.getByRole("button", { name: "加载更多" }).click();
    await expect(page.getByRole("article", { name: "分页待处理四" })).toBeVisible();
    await expect(banner).toContainText("当前已加载 4 个待处理：");
    await expect(banner).toContainText("还有 1 项");
    await expect(banner).not.toContainText("加载更多以查看其余任务");
  });

  test("待处理链接可键盘聚焦并回车进入任务", async ({ page }) => {
    await mockTasks(page, [task(ids[0], "键盘处理", { needs_action: true })]);
    await page.goto("/");
    const link = page.getByLabel("当前加载范围内的待处理任务").getByRole("link", { name: "键盘处理" });
    await link.focus();
    await expect(link).toBeFocused();
    await link.press("Enter");
    await expect(page).toHaveURL(new RegExp(`/tasks/${ids[0]}$`));
  });
});

test.describe("窄屏任务卡片", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("窄屏退化为单列", async ({ page }) => {
    await mockTasks(page, [task(ids[0], "第一"), task(ids[1], "第二"), task(ids[2], "第三")]);
    await page.goto("/");
    const grid = page.getByLabel("任务卡片");
    const style = await grid.evaluate((el) => {
      const css = getComputedStyle(el);
      return { columns: css.gridTemplateColumns.split(" "), flow: css.gridAutoFlow, rows: css.gridTemplateRows.split(" ") };
    });
    expect(style.columns).toHaveLength(1);
    expect(style.flow).toBe("row");
    const first = await page.getByRole("article", { name: "第一" }).boundingBox();
    const third = await page.getByRole("article", { name: "第三" }).boundingBox();
    expect(Math.abs(first!.x - third!.x)).toBeLessThan(4);
    expect(third!.y).toBeGreaterThan(first!.y);
  });
});

test.describe("新建任务", () => {
  test("选择格式规范后需求文本框保持空白", async ({ page }) => {
    await page.route("**/api/v2/capabilities", (route) => route.fulfill({ json: {
      scenes: ["default_tutorial", "exercise", "exam_paper", "knowledge_tutorial", "practical_tutorial", "reading_guide"],
      paid_calls_enabled: false, obsidian_delivery: false, calibration_status: "not_calibrated", ps51_sandbox: "not_run",
      verifiers: {}, taxonomy: [], repair_policy: {}, role_configuration: {}, generation: { available: true, requires_paid_permit: true },
      materials: { supported: [], unsupported: [], resource_policy_required: true },
    } }));
    await page.goto("/new");
    await page.getByText("自动匹配与高级选项").click();
    const raw = page.getByLabel("需求");
    await expect(raw).toHaveValue("");
    await page.getByLabel("模式").selectOption("exercise");
    await expect(raw).toHaveValue("");
    await page.getByLabel("模式").selectOption("");
    await expect(raw).toHaveValue("");
  });

  test("?example= 深链不再填充需求框（轮3：任何触发都不自动填充）", async ({ page }) => {
    await page.goto("/new?example=" + encodeURIComponent("示例需求原话"));
    const raw = page.getByLabel("需求");
    await expect(raw).toHaveValue("");
    await expect(raw).toHaveAttribute("placeholder", /可按需说明学习目标/);
    // 轮3 删除的文案与示例填充入口
    await expect(page.getByText("原话会逐字保存")).toHaveCount(0);
    await expect(page.getByText("先写下你的需求")).toHaveCount(0);
    await expect(page.locator(".chips")).toHaveCount(0);
  });
});

  test("润色成功只覆盖需求框，不自动开始生成", async ({ page }) => {
    let startCalls = 0;
    const polished = "面向零基础学习者讲解导数。先说明变化率，再给出定义和两个例子。";
    const pending = ["【待裁决｜目标冲突】“十分钟速成”与“系统掌握”不能同时完整满足，请确定优先目标。"];
    await page.route("**/api/v2/capabilities", (route) => route.fulfill({ json: {
      scenes: ["default_tutorial", "exercise", "exam_paper", "knowledge_tutorial", "practical_tutorial", "reading_guide"],
      paid_calls_enabled: true, obsidian_delivery: false, calibration_status: "not_calibrated", ps51_sandbox: "not_run",
      verifiers: {}, taxonomy: [], repair_policy: {}, role_configuration: {}, generation: { available: true, requires_paid_permit: false },
      materials: { supported: [], unsupported: [], resource_policy_required: true, resource_policy_status: "ready" },
    } }));
    await page.route("**/api/v2/prompt-polish", async (route) => {
      expect(route.request().method()).toBe("POST");
      expect(route.request().postDataJSON()).toEqual({ raw_input: "讲讲导数，零基础" });
      await route.fulfill({ json: {
        polished_prompt: polished,
        pending_decisions: pending,
        assumptions: [], warnings: [],
        skill_id: "prompt-polish", skill_version: 4, skill_hash: "a".repeat(64),
      } });
    });
    await page.route("**/api/v2/task-starts", (route) => {
      startCalls += 1;
      return route.fulfill({ status: 500, json: { code: "SHOULD_NOT_START" } });
    });

    await page.goto("/new");
    const raw = page.getByLabel("需求");
    await raw.fill("讲讲导数，零基础");
    await page.getByRole("button", { name: "润色需求" }).click();

    await expect(raw).toHaveValue(polished);
    const pendingBlock = page.getByRole("note", { name: "待裁决项" });
    await expect(pendingBlock).toBeVisible();
    await expect(pendingBlock).toContainText("【待裁决｜目标冲突】");
    await expect(page.getByText("会随需求一并提交")).toHaveCount(0);
    await expect(page.getByText("使用阅读页答疑所用模型")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "开始生成" })).toBeEnabled();
    expect(startCalls).toBe(0);
    expect(new URL(page.url()).pathname).toBe("/new");
  });

  test("润色结果未知时只能查询同一回执，不能重复提交", async ({ page }) => {
    let polishCalls = 0;
    let receiptCalls = 0;
    const keyHolder: { value: string | null } = { value: null };
    const polished = "讲解导数概念，并使用两个例子说明变化率。";
    await page.route("**/api/v2/capabilities", (route) => route.fulfill({ json: {
      scenes: ["default_tutorial"], paid_calls_enabled: true, obsidian_delivery: false, calibration_status: "not_calibrated", ps51_sandbox: "not_run",
      verifiers: {}, taxonomy: [], repair_policy: {}, role_configuration: {}, generation: { available: true, requires_paid_permit: false },
      materials: { supported: [], unsupported: [], resource_policy_required: true, resource_policy_status: "ready" },
    } }));
    await page.route("**/api/v2/prompt-polish", (route) => {
      polishCalls += 1;
      keyHolder.value = route.request().headers()["idempotency-key"] ?? null;
      return route.abort("failed");
    });
    await page.route("**/api/v2/actions/receipt", (route) => {
      receiptCalls += 1;
      expect(route.request().headers()["idempotency-key"]).toBe(keyHolder.value);
      return route.fulfill({ json: { status: "completed", response: {
        polished_prompt: polished,
        pending_decisions: ["【待裁决｜目标冲突】“十分钟速成”与“系统掌握”不能同时完整满足，请确定优先目标。"],
        assumptions: [], warnings: [],
        skill_id: "prompt-polish", skill_version: 4, skill_hash: "b".repeat(64),
      } } });
    });

    await page.goto("/new");
    const raw = page.getByLabel("需求");
    await raw.fill("讲讲导数");
    await page.getByRole("button", { name: "润色需求" }).click();
    await expect(page.getByText("润色结果未知，可能已经产生一次模型调用。")).toBeVisible();
    await expect(page.getByRole("button", { name: "润色需求" })).toBeDisabled();
    await page.getByRole("button", { name: "查询回执" }).click();

    await expect(raw).toHaveValue(polished);
    await expect(page.getByRole("note", { name: "待裁决项" })).toContainText("【待裁决｜目标冲突】");
    await expect(page.getByRole("button", { name: "润色需求" })).toBeEnabled();
    expect(polishCalls).toBe(1);
    expect(receiptCalls).toBe(1);
  });

test.describe("质量报告移除", () => {
  test("旧质量路由重定向到工作台", async ({ page }) => {
    await page.route("**/api/v2/tasks/*/snapshot**", (route) => route.fulfill({ json: {
      schema_version: "aiedu.task-run.v2", task_id: ids[0], run_id: ids[1], root_job_id: ids[2], state_revision: 1,
      state: "draft", demo: true, artifact_id: ids[2], version_id: null, content_hash: null, units: [], stages: {},
      quality: { tqi_verdict: "blocked", calibration_status: "not_calibrated", quality_status: "not_evaluated" },
      budget: {}, calls: [], accounting_revision: "0", cost_final: true, next_actions: [],
    } }));
    await page.goto(`/tasks/${ids[0]}/quality`);
    await expect(page).toHaveURL(new RegExp(`/tasks/${ids[0]}$`));
    await expect(page.getByRole("link", { name: "质量报告" })).toHaveCount(0);
    await expect(page.getByText("检查进度：")).toHaveCount(0);
    await expect(page.getByRole("group", { name: /运行、质量/ })).toHaveCount(0);
  });
});
