// 三轴状态与检查结果的展示映射。只做“翻译”，不做归约：质量总态只来自后端 reducer。
import type { RunSnapshot } from "./contracts.generated";

export type Shape = "hollow-circle" | "solid-circle" | "pause" | "solid-square" | "hollow-square" | "diamond" | "hollow-diamond" | "dashed-circle" | "hatched-square" | "half-square";
export type Tone = "neutral" | "primary" | "warn" | "ok" | "danger";
export type Badge = { label: string; shape: Shape; tone: Tone; pulse?: boolean; hint?: string };

export const STAGE_LABEL: Record<string, string> = {
  researching: "研究量规",
  understanding: "理解需求",
  planning: "规划结构",
  generating: "撰写",
  checking: "检查",
  repairing: "修复",
  verifying: "复验",
  exporting: "整理与导出",
  postprocess: "整理与导出",
  benchmark: "基准构建",
  knowledge: "知识分析",
  training_a: "训练规划",
  training_b: "准备题包",
  training_c: "训练复核",
};
export const STAGE_ORDER = ["researching", "understanding", "planning", "generating", "checking", "repairing", "verifying", "exporting", "training_a", "training_b", "training_c"];

export function activeRunStage(run: Pick<RunSnapshot, "state" | "stages" | "calls">): string | undefined {
  if (run.state !== "running" && run.state !== "queued") return undefined;
  const aliases: Record<string, string> = { arrangement_alignment: "planning", generating_source_continuation: "generating", blind_solving: "checking", item_reviewing: "checking", checking_perturbation: "checking", selective_review: "checking", rubric_reviewing: "checking", import_understanding: "understanding", optimizing: "repairing", optimization_prompt: "repairing", optimization: "repairing", optimization_acceptance: "verifying", knowledge_cards: "knowledge" };
  const active = run.calls.find((c) => c.status === "sent" || c.status === "authorized");
  if (typeof active?.stage === "string") return active.stage.startsWith("research_") ? "researching" : aliases[active.stage] ?? active.stage;
  return [...STAGE_ORDER].reverse().find((s) => run.stages[s] === "running");
}

/** stage 取值的用户语言；`done` 只表示“这一步跑完”，不带质量含义。 */
export function stageText(value: string | undefined): string {
  switch (value) {
    case undefined:
    case "":
      return "尚未开始";
    case "done":
      return "这一步已跑完（不代表质量通过）";
    case "running":
      return "进行中";
    case "deterministic_only":
      return "只做了确定性检查（没有独立语义检查）";
    case "not_run":
      return "尚未执行";
    case "not_applicable":
      return "这次不需要";
    case "stopped":
      return "已停止，保留最佳草稿";
    default:
      return value;
  }
}

export function runBadge(state: string | undefined, stage?: string): Badge {
  switch (state) {
    case "queued":
      return { label: "排队中", shape: "hollow-circle", tone: "neutral" };
    case "running":
      return { label: stage ? `${STAGE_LABEL[stage] ?? "运行"}中` : "运行中", shape: "solid-circle", tone: "primary", pulse: true };
    case "paused":
      return { label: "已暂停（用户）", shape: "pause", tone: "warn" };
    case "completed":
      return { label: "运行已结束", shape: "solid-square", tone: "ok", hint: "只表示运行结束，不表示质量通过" };
    case "failed":
      return { label: "运行失败", shape: "diamond", tone: "danger" };
    case "interrupted":
      return { label: "已中断（可恢复）", shape: "hollow-diamond", tone: "danger" };
    case "awaiting_input":
      return { label: "需要你确认", shape: "hollow-square", tone: "warn" };
    case "draft":
      return { label: "草稿（未启动）", shape: "hollow-square", tone: "neutral" };
    case "confirmed":
      return { label: "已确认（未启动）", shape: "hollow-circle", tone: "neutral" };
    default:
      return { label: state ? `状态：${state}` : "未知", shape: "dashed-circle", tone: "neutral" };
  }
}

type Q = { tqi_verdict?: string | null; calibration_status?: string | null; quality_status?: string | null } | null | undefined;

/** 质量轴：以 TQI-E 五态为主；旧 quality_status 仅在没有五态时兜底（不反推校准）。 */
export function qualityBadge(q: Q): Badge {
  const v = q?.tqi_verdict;
  switch (v) {
    case "pass":
      return { label: "已通过", shape: "solid-square", tone: "ok" };
    case "conditional_pass":
      return { label: "有条件通过", shape: "half-square", tone: "warn" };
    case "needs_repair":
      return { label: "需要修复", shape: "diamond", tone: "danger" };
    case "blocked":
      return { label: "受阻：必需检查未完成", shape: "hatched-square", tone: "warn", hint: "必需项未执行或无法自动验证，不是通过" };
    case "not_calibrated":
      return { label: "未校准参考", shape: "hollow-square", tone: "warn", hint: "检查已完成，但检查器尚未校准，不能签优秀" };
  }
  switch (q?.quality_status) {
    case "not_evaluated":
      return { label: "未评价（不是通过）", shape: "dashed-circle", tone: "neutral" };
    case "needs_review":
      return { label: "待复核", shape: "hollow-square", tone: "warn" };
    case "failed":
      return { label: "未通过", shape: "diamond", tone: "danger" };
    case "passed":
      return { label: "已通过（旧口径）", shape: "solid-square", tone: "ok" };
  }
  return { label: "未评价（不是通过）", shape: "dashed-circle", tone: "neutral" };
}

export function calibrationText(status: string | null | undefined): string {
  if (!status || status === "not_calibrated") return "检查器未校准：结论只作工程参考，不能据此认定优秀";
  if (status === "calibrated") return "已校准（仅限证书声明的学科/模式范围）";
  return `校准状态：${status}`;
}

/** 关键出口的统一证据语义。只翻译状态，不把完成、确认或下载提升为质量通过。 */
export type EvidenceNoticeKind = "draft" | "candidate" | "uncalibrated" | "user_confirmed" | "professional_certified" | "completed" | "final_delivery";
export type EvidenceNoticeCopy = { label: string; detail: string; tone: "neutral" | "warn" | "ok" };

export function evidenceNoticeText(kind: EvidenceNoticeKind): EvidenceNoticeCopy {
  switch (kind) {
    case "draft":
      return { label: "草稿", detail: "草稿可阅读和下载；不是最终交付，也不代表质量通过。", tone: "neutral" };
    case "candidate":
      return { label: "候选内容", detail: "仍是候选；不等于已确认，也不等于教程质量提升。", tone: "warn" };
    case "uncalibrated":
      return { label: "未校准", detail: "检查器或结论尚未校准；只能作工程参考，不等于专业认证。", tone: "warn" };
    case "user_confirmed":
      return { label: "用户已确认", detail: "这里只记录你的确认或整理动作，不等于专业认证。", tone: "neutral" };
    case "professional_certified":
      return { label: "专业认证", detail: "仅覆盖专业认证回执明确声明的范围；不等于学习收益或未声明范围也通过。", tone: "ok" };
    case "completed":
      return { label: "运行已结束", detail: "完成与质量通过是两件事；请分别查看质量与交付状态。", tone: "neutral" };
    case "final_delivery":
      return { label: "最终交付门已满足", detail: "这不等于专业认证，也不等于已证明学习收益。", tone: "ok" };
  }
}

type DeliverySnapshot = Pick<RunSnapshot, "version_id" | "state"> & { delivery_state?: RunSnapshot["delivery_state"] };
export function deliveryBadge(snapshot: DeliverySnapshot | null | undefined, exportReady?: boolean, partial?: boolean): Badge {
  switch (snapshot?.delivery_state) {
    case "final_ready":
      return { label: "final 就绪", shape: "solid-square", tone: "ok", hint: "固定版本满足最终交付门" };
    case "quality_checking":
      return { label: "质检进行中", shape: "solid-circle", tone: "primary", pulse: true, hint: "草稿已可读；耗时来自复核或整改" };
    case "quality_blocked":
      return { label: "质检受阻", shape: "hatched-square", tone: "warn", hint: "草稿可读，但最终交付门尚未满足" };
    case "draft_ready":
      return { label: "草稿已就绪", shape: "hollow-square", tone: "neutral", hint: "可阅读和下载草稿，不等于质量通过" };
    case "not_started":
      return { label: "尚无草稿", shape: "dashed-circle", tone: "neutral" };
  }
  if (exportReady) return { label: "固定下载包可用", shape: "solid-square", tone: "ok", hint: "绑定固定版本，不等于质量通过" };
  if (partial) return { label: "部分可用", shape: "half-square", tone: "warn" };
  if (snapshot?.version_id) return { label: "已保存（可读）", shape: "hollow-square", tone: "neutral" };
  return { label: "尚无已保存内容", shape: "dashed-circle", tone: "neutral" };
}

// ---- 分项检查 ----
export type CheckView = { label: string; shape: Shape; tone: Tone };
export function checkView(result: string | undefined, reason?: string): CheckView {
  switch (result) {
    case "satisfied":
      return { label: "通过", shape: "solid-square", tone: "ok" };
    case "violated":
      return { label: "未通过", shape: "diamond", tone: "danger" };
    case "undecidable":
      return reason === "no_method" || reason === "needs_learner" || reason === "TARGET_RUNTIME_ISOLATION_UNVERIFIED"
        ? { label: "无法自动验证", shape: "hatched-square", tone: "neutral" }
        : { label: "待复核", shape: "hollow-square", tone: "warn" };
    case "not_run":
      return { label: "尚未执行", shape: "dashed-circle", tone: "neutral" };
    case "error":
      return { label: "检查出错", shape: "hollow-diamond", tone: "danger" };
    case "not_applicable":
      return { label: "不适用", shape: "hollow-circle", tone: "neutral" };
    default:
      return { label: result ? `未知结果：${result}` : "尚未执行", shape: "dashed-circle", tone: "neutral" };
  }
}

export const REASON_TEXT: Record<string, string> = {
  correctness_only_completed: "题目与答案完成规定范围的复检，未发现剩余错误，允许按 correctness-only 范围签 final。",
  correctness_only_repair_failed: "修复次数或调用预算耗尽后仍存在题目或答案错误，任务不能签 final。",
  optimization_completed_uncalibrated: "有界优化及原条件复验已结束，专业质量仍未认证",
  diagnostic_regression: "候选出现逐维退化，已保留此前最佳草稿",
  regression_or_unresolved: "候选存在回归或未解决问题，已保留此前版本",
  optimization_acceptance_unresolved: "候选未满足原验收条件，已保留此前版本",
  optimization_round_limit: "优化达到轮次上限，保留最佳草稿",
  optimization_attempt_limit: "同一问题达到尝试上限，保留最佳草稿",
  no_progress: "当前策略没有可验证进展，保留最佳草稿",
  CALL_BUDGET_EXHAUSTED: "模型调用预算已用尽，保留已保存内容",
  independent_verification_required: "生成检查已结束，仍需独立质量证据",
  "independent verifier unavailable": "没有可用的独立验证器",
  PENDING_AUTOMATED_ASSESSMENT: "条款复核待执行",
  CRITERION_ASSESSMENT_NOT_STARTED: "条款复核尚未开始",
  ASSESSMENT_BINDING_INCOMPLETE: "条款复核结果未通过绑定校验",
  ASSESSMENT_ROWS_MISSING: "条款复核结果缺少绑定行",
  INPUT_HASH_MISMATCH: "检查依据的正文与当前版本不一致",
  no_method: "目前没有对应的自动验证方法",
  needs_learner: "需要真实学习者验证",
  TARGET_RUNTIME_ISOLATION_UNVERIFIED: "目标运行环境没有经验证的隔离执行器，不会执行宿主脚本",
  PERTURBATION_DISAGREEMENT: "多次独立判断不一致",
  LOCATION_OR_SCHEMA_INVALID: "检查器给出的位置或格式无效",
  model_candidate_is_not_professional_certification: "模型意见不等于专业认证",
  external_defect_verified: "已由外部证据核实",
  external_import_no_model_calls: "外部 Markdown 导入完成；本次仅做规则解析，未调用模型",
  BLUEPRINT_REQUIRES_HUMAN_DECISION: "蓝图无法按当前条件执行，需要人工决定",
  BLUEPRINT_EXECUTION_CORRECTION_REQUIRED: "蓝图执行需要当前单元内的自动契约修正",
  BLUEPRINT_EVIDENCE_UNBOUND: "蓝图设计未绑定有效证据",
  REPAIR_DIRECTIVE_BINDING_REQUIRED: "整改候选未绑定修复指令，已拒绝",
  REPAIR_DIRECTIVE_TARGET_STALE: "修复指令指向的版本或位置已变化",
  REPAIR_LEDGER_INVALID: "修复记录不完整，候选未发布",
  ACTIONABLE_FINDING_REQUIRED: "已启用检查发现失败，但没有形成可定位、可执行的修复项，任务已停止",
  QUALITY_CHECK_INCOMPLETE: "已启用检查尚未全部完成，任务不能进入修复或最终交付",
  OPTIMIZATION_CONFIRMATION_COVERAGE_INCOMPLETE: "修复规划没有覆盖全部已确认问题，已拒绝继续整改",
  TRAINING_PLAN_INVALID: "无法制定可执行的训练计划，请核对题量、语言和题目要求",
  TRAINING_PLAN_MISMATCH: "生成的题包与训练计划不一致",
  TRAINING_PACKAGE_INVALID: "无法构建有效测试点，请核对题面、样例和输入范围",
  TRAINING_CHECK_FAILED: "训练复核未通过，题包尚未开放",
  TRAINING_TEST_COUNT: "无法按要求生成指定数量的有效测试点",
};
export function reasonText(code?: string | null): string {
  if (!code) return "";
  if (code === "CHECKLIST_TRANSPORT_SINGLETON_UNRESOLVED") return "单项质检请求仍未收到完整响应，已停止继续拆分或自动重试；需要检查模型配置或执行策略，旧调用结果与费用仍待核实";
  if (code === "IMPORT_PROFILE_NO_IMPORTED_REPRESENTATIVE") return "导入资料中没有可绑定的题目代表样本，公开研究样本也不能代替导入题目样本；已停止继续生成";
  if (code === "JSON_CONTRACT_CORRECTION_FAILED") return "模型返回的 JSON 无法解析，系统自动修复一次后仍未成功；已停止继续生成";
  if (code === "ITEM_CORRECTNESS_CORRECTION_INVALID") return "题答质检结果格式不合格，系统自动修复一次后仍不合格，已停止继续生成";
  if (code === "GENERATION_CONTRACT_CORRECTION_INVALID") return "模型给出的正文或题目格式不合格，系统自动修复一次后仍不合格，已停止继续生成";
  if (code === "RESEARCH_STRATEGY_CORRECTION_INVALID") return "模型给出的研究策略格式不合格，系统自动修复一次后仍不合格，已停止继续生成";
  if (code === "MATERIAL_ANALYSIS_INVALID") return "模型给出的资料作用分析格式不合格，系统已停止继续生成";
  if (code === "MATERIAL_ANALYSIS_CORRECTION_INVALID") return "模型给出的资料作用分析格式不合格，系统自动修复一次后仍不合格，已停止继续生成";
  if (code === "UNKNOWN_CALL") return "模型调用已发出但结果不明，系统不会自动重发，需要先核实或显式隔离";
  if (code === "PROVIDER_CALL_FAILED") return "模型提供方明确拒绝或返回无效结果；具体原因可以在调用记录中查看";
  if (code === "PROVIDER_OUTPUT_INVALID_OR_TRUNCATED") return "模型输出没有形成完整内容，可能是长度上限、格式错误或被内容过滤；具体原因可以在调用记录中查看";
  if (code === "OUTPUT_CAPACITY_EXHAUSTED") return "这次允许的输出长度已经用完，仍没有生成完整内容；继续重试很可能得到同样结果，请改用输出上限更高的模型或把这一步拆小";
  return REASON_TEXT[code] ?? `运行已停止，具体原因保留在调用记录中（原因代码：${code}）`;
}

/** 把一次失败调用翻译成普通用户能理解的一句话；没有失败信息时返回空串。 */
export function callFailureText(call: { failure_code?: string | null; failure_diagnostics?: Record<string, unknown> | null; model?: string | null }): string {
  const code = call.failure_code;
  if (!code) return "";
  const diagnostics = call.failure_diagnostics ?? {};
  const model = call.model ? `模型（${call.model}）` : "模型";
  const finish = diagnostics.finish_reason;
  const validation = diagnostics.validation_reason;
  if (code === "PROVIDER_OUTPUT_INVALID_OR_TRUNCATED") {
    if (validation === "OUTPUT_LENGTH_LIMIT" || finish === "length") {
      return `${model}的输出达到长度上限，内容被截断，因此这一步没有完成。`;
    }
    if (validation === "EMPTY_OR_NON_STRING_CONTENT") return `${model}返回了空内容，这一步没有完成。`;
    if (validation === "JSON_PARSE_FAILED") return `${model}返回的内容不是有效 JSON，这一步没有完成。`;
    return `${model}的输出不完整或格式无效，这一步没有完成。`;
  }
  if (code === "PROVIDER_TRANSPORT_UNKNOWN") return "和服务商的连接中断，无法确认对方是否已经处理这次请求。";
  if (/^PROVIDER_HTTP_429$/.test(code)) return "模型服务限流或额度不足，这一步没有完成。";
  if (/^PROVIDER_HTTP_5\d\d$/.test(code)) return "模型服务暂时不可用，这一步没有完成。";
  if (/^PROVIDER_HTTP_4\d\d$/.test(code)) return "模型服务拒绝了这次请求，这一步没有完成。";
  return "模型调用失败，这一步没有完成。";
}

export const FINDING_STATUS: Record<string, string> = {
  confirmed: "已确认",
  suspected: "疑似（待复核）",
  unsupported: "证据不足",
  escalated: "已升级复核",
  resolved: "已解决",
  rejected: "已驳回",
  unresolved: "仍存在",
};
export const SEVERITY_TEXT: Record<string, string> = { blocker: "必须解决", major: "重要", minor: "次要" };

// ---- 用量/费用：unknown 不是 0 ----
export function tokenText(usage: Record<string, unknown> | null | undefined): string {
  if (!usage) return "待核实";
  if (usage.usage_source === "not_applicable_demo") return "演示（不调用模型）";
  const total = usage.total_tokens;
  return typeof total === "number" ? total.toLocaleString("zh-CN") : "待核实";
}
export function amountText(price: Record<string, unknown> | null | undefined, demo: boolean): string {
  if (demo) return "不适用（演示）";
  if (!price) return "待核实（缺少价格）";
  const amount = price.amount ?? price.total;
  return typeof amount === "number" ? `${amount}` : "待核实";
}
export function callCostsText(calls: Array<{ status: string; price?: Record<string, unknown> | null }>, demo: boolean): string {
  if (demo) return "不适用（演示）";
  const totals = new Map<string, number>();
  let missing = 0;
  for (const call of calls) {
    if (call.status === "not_sent") continue;
    const amount = call.price?.amount ?? call.price?.total;
    const currency = call.price?.currency;
    if (typeof amount !== "number" || !Number.isFinite(amount) || amount < 0 || typeof currency !== "string" || !currency.trim()) {
      missing++;
      continue;
    }
    const key = currency.trim().toUpperCase();
    totals.set(key, (totals.get(key) ?? 0) + amount);
  }
  if (!totals.size) return "暂时无法计算（未配置模型价格）";
  const known = [...totals].map(([currency, amount]) => `${currency} ${Number(amount.toPrecision(12))}`).join("；");
  return missing ? `已知 ${known}；另有 ${missing} 次暂未计价` : known;
}
export function limitText(v: unknown): string {
  return v === null || v === undefined ? "未设置" : String(v);
}
export function seconds(v: number | null | undefined): string {
  if (v === null || v === undefined) return "待核实";
  return v < 1 ? `${Math.round(v * 1000)} 毫秒` : v < 120 ? `${v.toFixed(1)} 秒` : `${Math.round(v / 60)} 分钟`;
}
export function formatTime(iso: string | undefined | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString("zh-CN", { hour12: false });
}

export const NEXT_ACTION = { pause: "pause", resume: "resume" } as const;
