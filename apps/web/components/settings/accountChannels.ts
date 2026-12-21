export const channels = {
  codex: {
    label: "ChatGPT（Codex）", base_url: "cli://codex", model: "", family: "unknown",
  },
  workbuddy: {
    label: "WorkBuddy", base_url: "cli://workbuddy", model: "", family: "unknown",
  },
  zcode: {
    label: "ZCode", base_url: "cli://zcode", model: "GLM-5.3-Flash", family: "glm-5.3-flash",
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
    transport: "local_cli",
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
