import type { CSSProperties, ReactNode } from "react";
import { evidenceNoticeText, type EvidenceNoticeKind } from "@/lib/v2/status";

export default function EvidenceNotice({
  kind,
  detail,
  compact = false,
  className = "",
  role = "status",
  style,
  children,
}: {
  kind: EvidenceNoticeKind;
  detail?: ReactNode;
  compact?: boolean;
  className?: string;
  role?: "status" | "alert";
  style?: CSSProperties;
  children?: ReactNode;
}) {
  const copy = evidenceNoticeText(kind);
  const tone = copy.tone === "warn" ? " banner-warn" : copy.tone === "ok" ? " banner-ok" : "";
  return (
    <div
      className={`banner${tone}${className ? ` ${className}` : ""}`}
      role={role}
      data-evidence-kind={kind}
      style={{ ...(compact ? { padding: "7px 10px", fontSize: 12 } : {}), ...style }}
    >
      <div><b>{copy.label}。</b> {detail ?? copy.detail}{children}</div>
    </div>
  );
}
