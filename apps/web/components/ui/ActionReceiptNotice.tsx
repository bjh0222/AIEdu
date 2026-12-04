"use client";

import type { ActionState } from "@/lib/v2/use-action-receipt";

export default function ActionReceiptNotice({
  kind,
  state,
  receiptSupported = true,
  onCheck,
  onDismiss,
}: {
  kind: string;
  state: ActionState;
  receiptSupported?: boolean;
  onCheck: () => void;
  onDismiss?: () => void;
}) {
  if (state.phase === "idle") return null;
  const text = state.phase === "requesting"
    ? "正在提交…"
    : state.phase === "checking"
      ? "正在查询回执…"
      : state.phase === "completed"
        ? "已确认完成。"
        : state.phase === "failed"
          ? state.error || "操作未完成。"
          : state.error || "结果未知，可能已经生效。";
  const tone = state.phase === "failed" ? "banner-danger" : state.phase === "completed" ? "banner-ok" : "banner-warn";
  return (
    <div
      className={`banner ${tone}`}
      role={state.phase === "unknown" || state.phase === "failed" ? "alert" : "status"}
      data-testid="action-receipt-notice"
      data-action-kind={kind}
      data-phase={state.phase}
    >
      <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
        <span>{text}</span>
        {state.phase === "unknown" && receiptSupported && (
          <button type="button" className="btn btn-sm" onClick={onCheck}>查询回执</button>
        )}
        {onDismiss && (state.phase === "completed" || state.phase === "failed") && (
          <button type="button" className="btn btn-sm" onClick={onDismiss}>关闭</button>
        )}
      </div>
    </div>
  );
}
