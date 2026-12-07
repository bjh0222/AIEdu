export type ReaderTheme = "paper" | "sepia" | "ink" | "system";
export type ReaderFont = "serif" | "sans";

export type ReaderPreferences = {
  fontSize: number;
  lineHeight: number;
  paragraphSpacing: number;
  horizontalMargin: number;
  font: ReaderFont;
  theme: ReaderTheme;
  keepAwake: boolean;
};

export const DEFAULT_PREFERENCES: ReaderPreferences = {
  fontSize: 20,
  lineHeight: 1.88,
  paragraphSpacing: 1.15,
  horizontalMargin: 28,
  font: "serif",
  theme: "system",
  keepAwake: false,
};

export type ReadingProgress = {
  bookId: string;
  unitId: string;
  scrollRatio: number;
  updatedAt: string;
};

export type ReaderBookmark = {
  id: string;
  bookId: string;
  unitId: string;
  headingId?: string;
  label: string;
  scrollRatio: number;
  createdAt: string;
};

export type DiagnosticReading = {
  viewportWidth: number;
  viewportHeight: number;
  devicePixelRatio: number;
  safeInsets: { top: number; right: number; bottom: number; left: number };
  fontScale: number;
};

export function clampPreference(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, Number.isFinite(value) ? value : min));
}

export function normalizePreferences(input?: Partial<ReaderPreferences> | null): ReaderPreferences {
  return {
    fontSize: clampPreference(input?.fontSize ?? DEFAULT_PREFERENCES.fontSize, 14, 36),
    lineHeight: clampPreference(input?.lineHeight ?? DEFAULT_PREFERENCES.lineHeight, 1.3, 2.6),
    paragraphSpacing: clampPreference(input?.paragraphSpacing ?? DEFAULT_PREFERENCES.paragraphSpacing, 0.4, 2.5),
    horizontalMargin: clampPreference(input?.horizontalMargin ?? DEFAULT_PREFERENCES.horizontalMargin, 14, 72),
    font: input?.font === "sans" ? "sans" : "serif",
    theme: ["paper", "sepia", "ink", "system"].includes(input?.theme ?? "") ? input!.theme! : "system",
    keepAwake: Boolean(input?.keepAwake),
  };
}

export function readDiagnosticReading(): DiagnosticReading {
  const style = getComputedStyle(document.documentElement);
  const px = (value: string) => Number.parseFloat(value) || 0;
  const width = window.visualViewport?.width ?? window.innerWidth;
  const height = window.visualViewport?.height ?? window.innerHeight;
  return {
    viewportWidth: Math.round(width),
    viewportHeight: Math.round(height),
    devicePixelRatio: window.devicePixelRatio,
    safeInsets: {
      top: px(style.getPropertyValue("--reader-safe-top")),
      right: px(style.getPropertyValue("--reader-safe-right")),
      bottom: px(style.getPropertyValue("--reader-safe-bottom")),
      left: px(style.getPropertyValue("--reader-safe-left")),
    },
    fontScale: height > 0 ? Math.round((height / window.innerHeight) * 100) / 100 : 1,
  };
}
