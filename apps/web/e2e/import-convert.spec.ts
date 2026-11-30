import { expect, test } from "@playwright/test";
import { mockBackend } from "./fixtures/build";

test("DOCX 主文档走确定性转换导入，且不请求答疑模型复核", async ({ page }) => {
  let uploadBody = "";
  await mockBackend(page, { onWrite: async (route, path) => {
    if (path !== "/external-imports") return false;
    uploadBody = (route.request().postDataBuffer() ?? Buffer.alloc(0)).toString("utf-8");
    await route.fulfill({ json: {
      task_id: "11111111-1111-4111-8111-111111111111",
      run_id: null,
      artifact_id: null,
      version_id: null,
      title: "转换后的 DOCX",
      source_hash: "a".repeat(64),
      raw_hash: "b".repeat(64),
      converted_markdown_hash: "c".repeat(64),
      source_format: "docx",
      converter_version: "aiedu-format-converter.v1",
      conversion_policy: { policy_version: "test-convert.v1" },
      unit_count: 1,
      parser: {
        parser_mode: "atx_headings", split_level: 1, confidence: 1,
        ai_assist_candidate: false, ai_used: false, ai_outcome: "not_applicable_converted_document",
      },
      warnings: ["DOCX_NESTED_TABLE_FLATTENED"],
      assets: [],
    } });
    return true;
  } });

  await page.goto("/import");
  await page.locator("#external-document").setInputFiles({
    name: "lesson.docx",
    mimeType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    buffer: Buffer.from("fixture"),
  });
  await expect(page.getByText("主文件：lesson.docx（Word DOCX）")).toBeVisible();
  await expect(page.getByText("转换文档的结构由确定性规则生成，不调用答疑模型复核标题。")).toBeVisible();
  await page.getByRole("button", { name: "导入并阅读" }).click();

  await expect(page.getByRole("heading", { name: "导入结果" })).toBeVisible();
  await expect(page.getByText("Word DOCX", { exact: true })).toBeVisible();
  await expect(page.getByText("aiedu-format-converter.v1")).toBeVisible();
  await expect(page.getByText("转换审计：未调用答疑模型。")).toBeVisible();
  await expect(page.getByText("DOCX_NESTED_TABLE_FLATTENED")).toBeVisible();
  expect(uploadBody).toContain("lesson.docx");
  expect(uploadBody).toContain("name=\"ai_assist\"");
  expect(uploadBody).toContain("false");
  expect(uploadBody).not.toContain("true");
});
