import assert from "node:assert/strict";
import { chromium } from "playwright-core";

// Run against the local web app. Never forward configuration writes or discovery.
const browser = await chromium.launch({ executablePath: process.env.AIEDU_BROWSER_EXE });
try {
  const page = await browser.newPage({ serviceWorkers: "block" });
  const writes = [];
  await page.route("**/api/v2/model-settings**", async route => {
    const request = route.request();
    if (request.method() === "GET") return route.continue();
    if (request.method() !== "PUT") return route.abort();
    writes.push(request.postDataJSON().value);
    await route.fulfill({ json: { applied: true, applied_revision: 1 } });
  });
  await page.goto("http://127.0.0.1:3001/settings");
  const toggles = page.locator(".connection-toggle");
  await toggles.first().waitFor();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await toggles.first().click();
    assert.equal(await page.locator("#mkey").isVisible(), false);
    for (const [channel, model] of [["workbuddy", "wb-bridge"], ["zcode", "GLM-5.3-Flash"], ["codex", ""]]) {
      await page.selectOption("#mchannel", channel);
      assert.equal(await page.inputValue("#maccountmodel"), model);
    }
    await page.fill("#maccountmodel", "fixture-model");
    await page.locator("#account-fields button[type=submit]").click();
    await page.waitForFunction(() => document.querySelector("#maccountmodel").value === "");
    const account = writes.pop();
    assert.equal(account.transport, "local_cli");
    assert.equal("api_key" in account, false);
    await toggles.last().click();
    assert.equal(await page.locator("#mchannel").isVisible(), false);
    await page.fill("#murl", "https://first.invalid/v1");
    await page.fill("#mkey", "fixture");
    await page.fill("#murl", "https://second.invalid/v1");
    assert.equal(await page.inputValue("#mkey"), "");
    await page.fill("#mkey", "second");
    await page.fill("#mmodel", "fixture");
    await page.locator(".connection-advanced summary").click();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    await page.locator("#api-fields button[type=submit]").click();
    await page.waitForFunction(() => document.querySelector("#mkey").value === "");
    assert.equal(writes.pop().api_key, "second");
    await toggles.last().click();
    console.log(width, "OK");
  }
} finally {
  await browser.close();
}
