import {
  DEFAULT_READER_SETTINGS,
  type ReaderHeading,
  type ReaderSearchResult,
  type ReaderSettings,
} from "./types";

export const READER_FONT_SIZE_MIN = 18;
export const READER_FONT_SIZE_MAX = 36;
export const READER_LINE_HEIGHT_MIN = 1.4;
export const READER_LINE_HEIGHT_MAX = 2.2;
export const READER_PARAGRAPH_SPACING_MIN = 0.35;
export const READER_PARAGRAPH_SPACING_MAX = 2;
export const READER_PAGE_MARGIN_MIN = 12;
export const READER_PAGE_MARGIN_MAX = 64;

function finiteNumber(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function normalizeReaderSettings(input: Partial<ReaderSettings> | null | undefined): ReaderSettings {
  const theme = input?.theme;
  const fontFamily = input?.fontFamily;
  return {
    fontSize: clamp(
      finiteNumber(input?.fontSize, DEFAULT_READER_SETTINGS.fontSize),
      READER_FONT_SIZE_MIN,
      READER_FONT_SIZE_MAX,
    ),
    lineHeight: clamp(
      finiteNumber(input?.lineHeight, DEFAULT_READER_SETTINGS.lineHeight),
      READER_LINE_HEIGHT_MIN,
      READER_LINE_HEIGHT_MAX,
    ),
    paragraphSpacing: clamp(
      finiteNumber(input?.paragraphSpacing, DEFAULT_READER_SETTINGS.paragraphSpacing),
      READER_PARAGRAPH_SPACING_MIN,
      READER_PARAGRAPH_SPACING_MAX,
    ),
    pageMargin: clamp(
      finiteNumber(input?.pageMargin, DEFAULT_READER_SETTINGS.pageMargin),
      READER_PAGE_MARGIN_MIN,
      READER_PAGE_MARGIN_MAX,
    ),
    fontFamily: fontFamily === "sans" ? "sans" : "serif",
    theme:
      theme === "sepia" || theme === "night" || theme === "system" || theme === "paper"
        ? theme
        : DEFAULT_READER_SETTINGS.theme,
  };
}

export function readerFontPercent(settings: Pick<ReaderSettings, "fontSize">): number {
  return Math.round((settings.fontSize / DEFAULT_READER_SETTINGS.fontSize) * 100);
}

export function progressPercent(progress: number | undefined): number {
  return Math.round(clamp(finiteNumber(progress, 0), 0, 1) * 100);
}


const NAMED_ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: "\u00a0",
  hellip: "…",
  mdash: "—",
  ndash: "–",
  times: "×",
  divide: "÷",
  plusmn: "±",
  le: "≤",
  ge: "≥",
  ne: "≠",
  rarr: "→",
  larr: "←",
};

/** Decode standard HTML entities exactly once for display text and math AST nodes. */
export function normalizeReaderDisplayText(value: string): string {
  return value.replace(/&(?:#(\d+)|#x([0-9a-f]+)|([a-z][a-z0-9]+));/giu, (whole, decimal, hexadecimal, named) => {
    if (decimal || hexadecimal) {
      const codePoint = Number.parseInt(decimal ?? hexadecimal, decimal ? 10 : 16);
      if (!Number.isInteger(codePoint) || codePoint <= 0 || codePoint > 0x10ffff || (codePoint >= 0xd800 && codePoint <= 0xdfff)) {
        return whole;
      }
      try { return String.fromCodePoint(codePoint); } catch { return whole; }
    }
    return NAMED_ENTITIES[String(named).toLowerCase()] ?? whole;
  });
}

export function slugifyHeading(text: string): string {
  const slug = text
    .trim()
    .toLocaleLowerCase("zh-CN")
    .replace(/\s+/gu, "-")
    .replace(/[^\p{L}\p{N}\-_]/gu, "")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "");
  return slug || "section";
}

export function stripInlineMarkdown(text: string): string {
  const withoutRawHtml = text.replace(/<[^>]*>/g, "");
  return normalizeReaderDisplayText(withoutRawHtml
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[*_~`]/g, "")
    .replace(/\\([\\`*_[\]{}()#+\-.!>])/g, "$1")
    .trim());
}

/** Extract ATX headings without treating fenced-code lines as headings. */
export function extractHeadings(markdown: string): ReaderHeading[] {
  const headings: ReaderHeading[] = [];
  const seen = new Map<string, number>();
  let fence: { marker: string; size: number } | null = null;

  markdown.split(/\r?\n/).forEach((raw, line) => {
    const fenceMatch = /^\s*(`{3,}|~{3,})/.exec(raw);
    if (fenceMatch) {
      const marker = fenceMatch[1][0];
      const size = fenceMatch[1].length;
      if (!fence) fence = { marker, size };
      else if (fence.marker === marker && size >= fence.size) fence = null;
      return;
    }
    if (fence) return;

    const match = /^(#{1,6})\s+(.+?)\s*#*\s*$/.exec(raw);
    if (!match) return;
    const text = stripInlineMarkdown(match[2]);
    if (!text) return;
    const base = slugifyHeading(text);
    const ordinal = (seen.get(base) ?? 0) + 1;
    seen.set(base, ordinal);
    headings.push({
      id: ordinal === 1 ? base : `${base}-${ordinal}`,
      text,
      level: match[1].length,
      line,
    });
  });

  return headings;
}

function searchableLine(raw: string): string {
  return stripInlineMarkdown(raw.replace(/^\s*(?:>\s*)+/, "").replace(/^#{1,6}\s+/, "").replace(/^[-+*]\s+/, ""));
}

function nearestHeading(headings: ReaderHeading[], line: number): ReaderHeading | null {
  let current: ReaderHeading | null = null;
  for (const heading of headings) {
    if (heading.line > line) break;
    current = heading;
  }
  return current;
}

function snippetAround(text: string, matchIndex: number, queryLength: number): string {
  const max = 112;
  if (text.length <= max) return text;
  const before = Math.floor((max - queryLength) * 0.42);
  const start = Math.max(0, Math.min(text.length - max, matchIndex - before));
  const end = Math.min(text.length, start + max);
  return `${start > 0 ? "…" : ""}${text.slice(start, end)}${end < text.length ? "…" : ""}`;
}

export function searchMarkdown(markdown: string, rawQuery: string, limit = 60): ReaderSearchResult[] {
  const query = normalizeReaderDisplayText(rawQuery.trim());
  if (!query) return [];
  const needle = query.toLocaleLowerCase("zh-CN");
  const headings = extractHeadings(markdown);
  const results: ReaderSearchResult[] = [];
  const lines = markdown.split(/\r?\n/);

  for (let line = 0; line < lines.length && results.length < limit; line += 1) {
    const text = searchableLine(lines[line]);
    if (!text || text.length < query.length) continue;
    const matchAt = text.toLocaleLowerCase("zh-CN").indexOf(needle);
    if (matchAt < 0) continue;
    const heading = nearestHeading(headings, line);
    results.push({
      id: `${heading?.id ?? "start"}:${line}`,
      headingId: heading?.id ?? headings[0]?.id ?? "",
      headingText: heading?.text ?? "正文",
      snippet: snippetAround(text, matchAt, query.length),
      line,
    });
  }

  return results;
}

export function headingIndexAtLine(headings: ReaderHeading[], line: number): number {
  let active = -1;
  headings.forEach((heading, index) => {
    if (heading.line <= line) active = index;
  });
  return active;
}

export function relativeDateLabel(value: string | number | undefined, now = Date.now()): string {
  if (value === undefined) return "";
  const time = typeof value === "number" ? value : Date.parse(value);
  if (!Number.isFinite(time)) return "";
  const elapsed = Math.max(0, now - time);
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;
  if (elapsed < hour) return "刚刚";
  if (elapsed < day) return `${Math.floor(elapsed / hour)} 小时前`;
  if (elapsed < 2 * day) return "昨天";
  if (elapsed < 7 * day) return `${Math.floor(elapsed / day)} 天前`;
  return new Date(time).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
}

export function isSafeRelativeAssetPath(source: string): boolean {
  const value = source.trim();
  if (!value || value.startsWith("/") || value.startsWith("\\")) return false;
  if (/^[a-z][a-z0-9+.-]*:/i.test(value) || value.startsWith("//")) return false;
  let decoded = value;
  try {
    decoded = decodeURIComponent(value);
  } catch {
    return false;
  }
  const normalized = decoded.replace(/\\/g, "/");
  return !normalized.split("/").some((part) => part === "..");
}

export function isSafeResolvedAssetUrl(url: string): boolean {
  const value = url.trim();
  if (!value || value.startsWith("\\")) return false;
  if (/^(?:asset|blob|file):/i.test(value)) return true;
  if (/^https?:\/\/asset\.localhost(?::\d+)?(?:\/|$)/i.test(value)) return true;
  if (value.startsWith("//")) return false;
  if (/^https?:\/\//i.test(value)) {
    if (typeof window === "undefined") return false;
    try {
      return new URL(value).origin === window.location.origin;
    } catch {
      return false;
    }
  }
  if (/^[a-z][a-z0-9+.-]*:/i.test(value)) return false;
  return true;
}

export function readerCssVariables(settings: ReaderSettings): Record<string, string> {
  return {
    "--reader-font-size": `${settings.fontSize}px`,
    "--reader-line-height": String(settings.lineHeight),
    "--reader-paragraph-gap": `${settings.paragraphSpacing}em`,
    "--reader-page-margin": `${settings.pageMargin}px`,
    "--reader-font-family": settings.fontFamily === "sans"
      ? "var(--reader-font-sans)"
      : "var(--reader-font-serif)",
  };
}
