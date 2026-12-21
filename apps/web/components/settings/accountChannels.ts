export const channels = {
  codex: {
    label: "ChatGPT（Codex）", base_url: "cli://codex", model: "", family: "unknown",
    hint: "请在运行 AI Edu 的电脑上用 ChatGPT 账号登录 Codex CLI。当前未登记 Codex 模型容量，可保存，暂不能派发教程任务。",
  },
  workbuddy: {
    label: "WorkBuddy", base_url: "http://127.0.0.1:8787/v1", model: "wb-bridge", family: "workbuddy-bridge",
    hint: "请登录 WorkBuddy。使用时需启动本机 wb-bridge（8787）并由 WorkBuddy 处理队列。",
  },
  zcode: {
    label: "ZCode", base_url: "cli://zcode", model: "GLM-5.3-Flash", family: "glm-5.3-flash",
    hint: "请先在本机执行 zcode login bigmodel 授权，并核对账号提供方 ID。",
  },
} as const;

export type Channel = keyof typeof channels;

export function accountProfile(channel: Channel, name: string, model: string, provider: string) {
  const preset = channels[channel];
  return {
    name: name.trim() || preset.label,
    base_url: preset.base_url,
    model: preset.model || model.trim(),
    model_family: preset.family,
    transport: channel === "workbuddy" ? "http" : "local_cli",
    cli_provider_id: channel === "zcode" ? provider.trim() : null,
  };
}

export function profileAccess(profile: { base_url: string; transport?: string; model: string; has_key: boolean }) {
  const channel = Object.values(channels).find((item) =>
    item.base_url === profile.base_url && (profile.transport === "local_cli"
      ? item.base_url.startsWith("cli://")
      : item.base_url.startsWith("http:") && item.model === profile.model));
  return channel?.label ?? (profile.has_key ? "已保存密钥" : "无密钥");
}
