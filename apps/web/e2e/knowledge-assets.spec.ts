import { expect, test } from "@playwright/test";
import { mockBackend } from "./fixtures/build";

test("新建任务只保留一个允许联网研究开关", async ({ page }) => {
await mockBackend(page);
await page.goto("/new");
await page.getByText("自动匹配与高级选项", { exact: true }).click();

const research = page.getByLabel("允许联网研究");
await expect(research).toHaveCount(1);
await expect(research).toBeChecked();
await expect(page.getByText("优先使用当前任务材料和本地知识库；仅当本地证据不足时，才用公开主题检索外部来源。不会上传材料正文。", { exact: true })).toBeVisible();
await expect(page.getByText("研究类型", { exact: false })).toHaveCount(0);

await research.uncheck();
await expect(page.getByText("只使用当前任务材料和本地知识库，不发起外部研究请求；不会上传材料正文。", { exact: true })).toBeVisible();
});

test("知识库资产只读展示、筛选、检索并打开研究报告来源", async ({ page }) => {
const calls: string[] = [];
await mockBackend(page);
await page.route("**/api/v2/knowledge/**", async (route) => {
const url = new URL(route.request().url());
const path = url.pathname.replace("/api/v2", "");
calls.push(`${path}${url.search}`);
const json = (body: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });

if (path === "/knowledge/summary") return json({
      assets: 4,
      sources: 7,
      evidence: 9,
      reports: 2,
      conflicts: 1,
      by_version_status: { active: 1, candidate: 1, contested: 1, legacy_unverified: 1 },
});

if (path === "/knowledge/assets") {
const type = url.searchParams.get("asset_types");
const items = type === "concept" ? [{
asset_id: "asset-concept", asset_type: "concept", title: "链式法则", statement: "复合函数求导依赖内外层导数相乘。",
status: "active", version: 2, domain_keys: ["math_logic"], scene: "knowledge_tutorial", source_count: 3, evidence_count: 4,
reports: [{ report_id: "report-1", title: "链式法则研究记录", status: "complete" }],
}] : [
{
asset_id: "asset-concept", asset_type: "concept", title: "链式法则", statement: "复合函数求导依赖内外层导数相乘。",
status: "active", version: 2, domain_keys: ["math_logic"], scene: "knowledge_tutorial", source_count: 3, evidence_count: 4,
reports: [{ report_id: "report-1", title: "链式法则研究记录", status: "complete" }],
},
{
asset_id: "asset-method", asset_type: "method", title: "分层验算法", statement: "逐层检查中间量。", status: "candidate",
version: 1, domain_keys: ["math_logic"], source_count: 1, evidence_count: 1,
},
{
asset_id: "asset-conflict", asset_type: "fact_standard", title: "定义范围存在争议", statement: "两种来源对适用区间给出版本。",
status: "contested", version: 1, conflict_count: 1, domain_keys: ["math_logic"],
},
{
asset_id: "asset-legacy", asset_type: "relation", title: "旧版关系投影", statement: "来自旧知识图谱的只读投影。",
status: "legacy_unverified", version: 1, domain_keys: ["math_logic"],
},
];
return json({ items, total: items.length, offset: 0, limit: 20, next_offset: null });
}

if (path === "/knowledge/search") {
return json({ items: [{
asset_id: "asset-search", asset_type: "theorem_rule", title: "链式法则检索结果", statement: "按检索文本返回的只读资产。",
status: "candidate", version: 1, domain_keys: ["math_logic"], source_count: 1, evidence_count: 2,
}], total: 1, offset: 0, limit: 20, next_offset: null });
}

const report = /^\/knowledge\/reports\/([^/]+)$/.exec(path);
    if (report) return json({
      report_id: report[1], question: "链式法则为什么成立？", need_id: "need.chain-rule", field_path: "blueprint.rule",
      answer: "研究报告汇总了两个公开来源，并保留证据缺口。", answer_status: "partial",
      report: {
        claims: [{ claim_id: "claim-1", statement: "外层与内层导数相乘", source_refs: [{ source_id: "s1", title: "公开课程资料", url: "https://example.com/source" }], evidence_refs: [{ evidence_id: "e1", source_id: "s1", quote: "外层与内层导数相乘" }] }],
        gaps: [{ code: "NOT_CALIBRATED", message: "未做专业校准" }],
        registration: { status: "registered" },
      },
    });

if (path === "/knowledge/cards") return json({ items: [], total: 0, limit: 20, offset: 0 });
if (path === "/knowledge/assets/questions" || path === "/knowledge/assets/principles" || path === "/knowledge/assets/batches") {
return json({ items: [], total: 0, limit: 20, offset: 0 });
}
return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "NOT_MOCKED", message: path }) });
});

await page.goto("/library?tab=knowledge");
const assets = page.getByTestId("knowledge-assets");
await expect(assets).toBeVisible();
await expect(assets).toContainText("本地知识资产");
await expect(assets).toContainText("来源 / 证据");
await expect(assets).toContainText("候选，尚未确认");
await expect(assets).toContainText("存在冲突，双方均保留");
await expect(assets).toContainText("旧数据投影，未核验");
await expect(assets).not.toContainText("专业通过");
await expect.poll(() => calls.some((call) => call.startsWith("/knowledge/assets?") && call.includes("include_legacy=false"))).toBe(true);

await assets.getByLabel("类型筛选").selectOption("concept");
await assets.getByRole("button", { name: "应用筛选" }).click();
await expect.poll(() => calls.some((call) => call.startsWith("/knowledge/assets?") && call.includes("asset_types=concept"))).toBe(true);

await assets.getByLabel("检索知识库").fill("链式法则");
await assets.getByRole("button", { name: "搜索资产" }).click();
await expect(assets).toContainText("链式法则检索结果");
expect(calls.some((call) => call.startsWith("/knowledge/search?") && call.includes("q=%E9%93%BE%E5%BC%8F%E6%B3%95%E5%88%99"))).toBe(true);

await assets.getByLabel("检索知识库").fill("");
await assets.getByRole("button", { name: "搜索资产" }).click();
await assets.getByRole("button", { name: "查看报告：链式法则研究记录" }).click();
await expect(page.getByTestId("knowledge-report")).toContainText("研究报告汇总了两个公开来源");
await expect(page.getByTestId("knowledge-report")).toContainText("未做专业校准");
expect(calls).toContain("/knowledge/reports/report-1");
});
