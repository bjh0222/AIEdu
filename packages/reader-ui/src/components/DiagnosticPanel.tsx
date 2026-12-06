import { useEffect, useState } from "react";
import type { ReaderTheme } from "../types";
import { ReaderSheet } from "./ReaderSheet";

export interface DiagnosticPanelProps {
  open: boolean;
  onClose: () => void;
  theme?: ReaderTheme;
  className?: string;
}

interface Diagnostics {
  innerWidth: number;
  innerHeight: number;
  screenWidth: number;
  screenHeight: number;
  devicePixelRatio: number;
  visualWidth: number | null;
  visualHeight: number | null;
  visualOffsetLeft: number | null;
  visualOffsetTop: number | null;
  orientation: string;
  orientationAngle: number | null;
  safeTop: string;
  safeRight: string;
  safeBottom: string;
  safeLeft: string;
  userAgent: string;
  testLineHeight: string;
  proseLineHeight: string;
}

function readCssPixels(element: HTMLElement, property: "paddingTop" | "paddingRight" | "paddingBottom" | "paddingLeft"): string {
  return getComputedStyle(element)[property] || "0px";
}

function measureDiagnostics(theme: ReaderTheme): Diagnostics {
  const probe = document.createElement("div");
  probe.setAttribute("aria-hidden", "true");
  Object.assign(probe.style, {
    position: "fixed",
    inset: "auto",
    visibility: "hidden",
    pointerEvents: "none",
    paddingTop: "env(safe-area-inset-top)",
    paddingRight: "env(safe-area-inset-right)",
    paddingBottom: "env(safe-area-inset-bottom)",
    paddingLeft: "env(safe-area-inset-left)",
    fontSize: "16px",
    lineHeight: "normal",
  });
  document.body.appendChild(probe);
  const testLineHeight = `${Number.parseFloat(getComputedStyle(probe).lineHeight) || 0}px`;
  const proseLineHeight = getComputedStyle(document.querySelector<HTMLElement>(".reader-prose") ?? probe).lineHeight || "normal";
  const safe = {
    safeTop: readCssPixels(probe, "paddingTop"),
    safeRight: readCssPixels(probe, "paddingRight"),
    safeBottom: readCssPixels(probe, "paddingBottom"),
    safeLeft: readCssPixels(probe, "paddingLeft"),
  };
  probe.remove();
  const visual = window.visualViewport;
  const orientation = window.screen?.orientation;
  return {
    innerWidth: window.innerWidth,
    innerHeight: window.innerHeight,
    screenWidth: window.screen?.width ?? 0,
    screenHeight: window.screen?.height ?? 0,
    devicePixelRatio: window.devicePixelRatio || 1,
    visualWidth: visual?.width ?? null,
    visualHeight: visual?.height ?? null,
    visualOffsetLeft: visual?.offsetLeft ?? null,
    visualOffsetTop: visual?.offsetTop ?? null,
    orientation: orientation?.type ?? "unknown",
    orientationAngle: typeof orientation?.angle === "number" ? orientation.angle : null,
    ...safe,
    userAgent: navigator.userAgent,
    testLineHeight,
    proseLineHeight,
  };
}

function Metric({ label, value }: { label: string; value: string | number | null }) {
  return (
    <div className="reader-diagnostic-row">
      <dt>{label}</dt>
      <dd>{value === null ? "—" : String(value)}</dd>
    </div>
  );
}

export function DiagnosticPanel({ open, onClose, theme = "paper", className = "" }: DiagnosticPanelProps) {
  const [metrics, setMetrics] = useState<Diagnostics | null>(null);

  useEffect(() => {
    if (!open) return;
    const update = () => setMetrics(measureDiagnostics(theme));
    update();
    window.addEventListener("resize", update);
    window.addEventListener("orientationchange", update);
    window.visualViewport?.addEventListener("resize", update);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("orientationchange", update);
      window.visualViewport?.removeEventListener("resize", update);
    };
  }, [open, theme]);

  return (
    <ReaderSheet open={open} title="设备信息" onClose={onClose} className={className}>
      {metrics ? (
        <dl className="reader-diagnostics">
          <Metric label="视口" value={`${metrics.innerWidth} × ${metrics.innerHeight}`} />
          <Metric label="屏幕" value={`${metrics.screenWidth} × ${metrics.screenHeight}`} />
          <Metric label="像素比" value={metrics.devicePixelRatio} />
          <Metric label="视觉视口" value={metrics.visualWidth === null ? null : `${metrics.visualWidth} × ${metrics.visualHeight}`} />
          <Metric label="视觉偏移" value={metrics.visualOffsetLeft === null ? null : `${metrics.visualOffsetLeft}, ${metrics.visualOffsetTop}`} />
          <Metric label="方向" value={`${metrics.orientation}${metrics.orientationAngle === null ? "" : ` ${metrics.orientationAngle}°`}`} />
          <Metric label="安全区" value={`${metrics.safeTop} / ${metrics.safeRight} / ${metrics.safeBottom} / ${metrics.safeLeft}`} />
          <Metric label="16px 行高" value={metrics.testLineHeight} />
          <Metric label="正文行高" value={metrics.proseLineHeight} />
          <Metric label="主题" value={theme} />
          <Metric label="User-Agent" value={metrics.userAgent} />
        </dl>
      ) : null}
    </ReaderSheet>
  );
}
