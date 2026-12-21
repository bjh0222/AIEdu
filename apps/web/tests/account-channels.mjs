import assert from "node:assert/strict";
import test from "node:test";
import { accountProfile, profileAccess } from "../components/settings/accountChannels.ts";

for (const [channel, url, model, label] of [
  ["codex", "cli://codex", "fixture", "ChatGPT（Codex）"],
  ["workbuddy", "http://127.0.0.1:8787/v1", "wb-bridge", "WorkBuddy"],
  ["zcode", "cli://zcode", "GLM-5.3-Flash", "ZCode"],
]) {
  test(channel + " saves only account routing fields", () => {
    const profile = accountProfile(channel, "  ", " fixture ", " account:test ");
    assert.equal(profile.base_url, url);
    assert.equal(profile.model, model);
    assert.equal(profile.name, label);
    assert.equal(profile.transport, channel === "workbuddy" ? "http" : "local_cli");
    assert.equal(profile.cli_provider_id, channel === "zcode" ? "account:test" : null);
    assert.equal(profileAccess({ ...profile, has_key: false }), label);
    assert.ok(!("api_key" in profile || "cli_command" in profile || "reuse_id" in profile));
  });
}

test("ordinary API profiles retain key status", () => {
  assert.equal(profileAccess({ base_url: "https://fixture.invalid", model: "wb-bridge", has_key: true }), "已保存密钥");
});
