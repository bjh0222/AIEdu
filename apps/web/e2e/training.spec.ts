import { expect, test, type Page } from "@playwright/test";

async function openCode(page: Page) {
  const tab = page.getByRole("button", { name: "代码", exact: true });
  const editor = page.getByRole("textbox", { name: "代码", exact: true });
  await expect(tab.or(editor).first()).toBeVisible();
  if (await tab.isVisible()) await tab.click();
  return editor;
}

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v2/session", route => route.fulfill({ json: { csrf_token: "fixture" } }));
  await page.route("**/api/v2/capabilities", route => route.fulfill({ json: {
    paid_calls_enabled: true, scenes: ["exercise"], taxonomy: [], materials: { resource_policy_status: "ready" },
  } }));
});

test("训练需要文件，选择模式与文本触发等价", async ({ page }) => {
  await page.goto("/new");
  await page.getByText("自动匹配与高级选项").click();
  const start = page.getByRole("button", { name: "开始生成" });
  await page.locator("#scene").selectOption("training");
  await expect(start).toBeDisabled();
  await page.locator("#files").setInputFiles({ name: "p.jpg", mimeType: "image/jpeg", buffer: Buffer.from("fixture") });
  await expect(start).toBeEnabled();
  await page.locator("#scene").selectOption("exercise");
  await page.getByText("自动匹配与高级选项").click();
  await page.locator("#raw").fill("编程仿真训练");
  await expect(page.locator("#files")).toBeVisible();
  await expect(page.locator("#scene")).toHaveValue("training");
  await expect(start).toBeEnabled();
});

test("训练入口、样例和提交", async ({ page }) => {
  await page.route("**/api/v2/tasks**", route => route.fulfill({ json: { items: [
    {task_id:"fixture",title:"整数运算",run_id:"run",state:"completed",trainable:true,quality:{}},
  ], next_cursor:null } }));
  await page.route("**/api/v2/tasks/fixture/training/run", route => {
    const req = route.request();
    const row = { status:"ok", steps:3, us:5, output:["1"] };
    return route.fulfill({ json: req.method() === "GET" ? {
      title:"整数运算",statement:"仿真界面测试",fields:[{name:"x",min:-5,max:10}],
      samples:[{input:"1",output:"1"}],budget:10,
    } : req.postDataJSON().action === "run" ? [row] : [row,{...row,output:undefined}] });
  });
  await page.goto("/");
  await expect(page.getByText("可训练")).toBeVisible();
  await page.getByRole("link",{name:"训练", exact:true}).click();
  await (await openCode(page)).fill("print(x)");
  await page.getByRole("button",{name:"运行样例",exact:true}).click();
  await expect(page.getByText("1 / 1 通过")).toBeVisible();
  await page.getByRole("button",{name:"提交",exact:true}).click();
  await expect(page.getByText("2 / 2 通过")).toBeVisible();
  for (const width of [1440,390]) {
    await page.setViewportSize({width,height:900});
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if (process.env.TRAINING_SHOTS) await page.screenshot({path:process.env.TRAINING_SHOTS+"/"+width+".png",fullPage:true});
  }
});

test("专注布局与独立题目草稿", async ({page}) => {
  await page.route("**/api/v2/tasks/sample/training/run", route=>route.fulfill({json:{
    language:"C++17",problems:["第一题","第二题"].map(title=>({
      title,statement:"fixture",starter:"int main() {}",budget:100000,samples:[{input:"1",output:"1"}]
    }))
  }}));
  await page.goto("/tasks/sample/train?run=run");
  await expect(page.locator(".sidebar")).toHaveCount(0);
  await expect(page.getByRole("button",{name:"提交",exact:true})).toBeEnabled();
  await expect(page.getByText("C++17",{exact:true}).first()).toBeVisible();
  await (await openCode(page)).fill("int main(){return 0;}");
  await page.getByRole("button",{name:"下一题"}).click();
  await expect(page.getByRole("heading",{name:"2. 第二题"})).toBeVisible();
  await expect(await openCode(page)).not.toContainText("return");
  await page.getByRole("button",{name:"题目目录"}).click();
  await page.getByRole("button",{name:/第一题/}).click();
  await expect(await openCode(page)).toContainText("return");
  const questionTab = page.getByRole("button", { name: "题目", exact: true });
  if (await questionTab.isVisible()) await questionTab.click();
  await page.getByRole("button",{name:"笔记"}).click();
  await page.getByLabel("本题笔记").fill("note");
  await page.reload();
  await page.getByRole("button",{name:"笔记"}).click();
  await expect(page.getByLabel("本题笔记")).toHaveValue("note");
});
