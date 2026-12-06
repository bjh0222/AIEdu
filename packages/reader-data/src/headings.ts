import { readerError } from "./errors";
import type { ReaderHeading, ReaderHeadingLevel, ReaderHeadingOptions } from "./types";

interface MarkdownLine {
  readonly text: string;
  readonly start: number;
  readonly end: number;
  readonly nextStart: number;
  readonly number: number;
}

interface FenceState {
  readonly character: "`" | "~";
  readonly length: number;
}

function scanLines(markdown: string): MarkdownLine[] {
  const lines: MarkdownLine[] = [];
  let start = 0;
  let number = 1;
  while (start < markdown.length) {
    const newline = markdown.indexOf("\n", start);
    const end = newline < 0 ? markdown.length : newline;
    const contentEnd = end > start && markdown.charCodeAt(end - 1) === 13 ? end - 1 : end;
    lines.push({
      text: markdown.slice(start, contentEnd),
      start,
      end,
      nextStart: newline < 0 ? markdown.length : newline + 1,
      number,
    });
    if (newline < 0) {
      break;
    }
    start = newline + 1;
    number += 1;
  }
  return lines;
}

function parseFenceOpening(line: string): FenceState | null {
  const match = /^ {0,3}(`{3,}|~{3,})(.*)$/u.exec(line);
  if (!match) {
    return null;
  }
  const marker = match[1];
  if (marker[0] === "`" && match[2].includes("`")) {
    return null;
  }
  return { character: marker[0] as "`" | "~", length: marker.length };
}

function isFenceClosing(line: string, fence: FenceState): boolean {
  const match = /^ {0,3}(`{3,}|~{3,})[ \t]*$/u.exec(line);
  return Boolean(
    match && match[1][0] === fence.character && match[1].length >= fence.length,
  );
}

function stripAtxClosingSequence(value: string): string {
  return value.replace(/[ \t]+#+[ \t]*$/u, "").trim();
}

export function slugifyHeading(value: string): string {
  const slug = value
    .normalize("NFKC")
    .toLowerCase()
    .replace(/!\[([^\]]*)\]\([^)]*\)/gu, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/gu, "$1")
    .replace(/[`*_~]/gu, "")
    .replace(/<[^>]*>/gu, "")
    .replace(/[^\p{Letter}\p{Number}\p{Mark}\s-]/gu, "")
    .trim()
    .replace(/\s+/gu, "-")
    .replace(/-+/gu, "-")
    .replace(/^-|-$/gu, "");
  return slug.length > 0 ? slug : "section";
}

function validatePositiveInteger(value: number, label: string): number {
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw readerError("invalid_input", `${label} must be a positive safe integer.`);
  }
  return value;
}

/** Scans ATX and setext headings while ignoring fenced code blocks. */
export function extractMarkdownHeadings(
  markdown: string,
  options: ReaderHeadingOptions = {},
): ReaderHeading[] {
  if (typeof markdown !== "string") {
    throw readerError("invalid_input", "extractMarkdownHeadings expects a string.");
  }
  const maxHeadings = validatePositiveInteger(options.maxHeadings ?? 10_000, "maxHeadings");
  const maxHeadingTextLength = validatePositiveInteger(
    options.maxHeadingTextLength ?? 2_048,
    "maxHeadingTextLength",
  );
  const lines = scanLines(markdown);
  const headings: ReaderHeading[] = [];
  const anchorCounts = new Map<string, number>();
  let fence: FenceState | null = null;

  const appendHeading = (
    level: ReaderHeadingLevel,
    text: string,
    rawText: string,
    startOffset: number,
    endOffset: number,
    line: number,
    column: number,
  ): void => {
    if (text.length > maxHeadingTextLength) {
      throw readerError(
        "limit_exceeded",
        `Heading text exceeds the ${maxHeadingTextLength}-character limit.`,
        {
          startOffset,
          line,
          details: {
            limit: "maxHeadingTextLength",
            actual: text.length,
            maximum: maxHeadingTextLength,
          },
        },
      );
    }
    if (headings.length >= maxHeadings) {
      throw readerError(
        "limit_exceeded",
        `Document exceeds the ${maxHeadings}-heading limit.`,
        {
          startOffset,
          line,
          details: { limit: "maxHeadings", actual: headings.length + 1, maximum: maxHeadings },
        },
      );
    }

    const baseAnchor = slugifyHeading(text);
    const seen = anchorCounts.get(baseAnchor) ?? 0;
    anchorCounts.set(baseAnchor, seen + 1);
    const anchor = seen === 0 ? baseAnchor : `${baseAnchor}-${seen + 1}`;
    const order = headings.length + 1;
    headings.push(
      Object.freeze({
        id: `heading-${order}-${anchor}`,
        level,
        text,
        rawText,
        anchor,
        order,
        startOffset,
        endOffset,
        line,
        column,
      }),
    );
  };

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];

    if (fence !== null) {
      if (isFenceClosing(line.text, fence)) {
        fence = null;
      }
      continue;
    }

    const opening = parseFenceOpening(line.text);
    if (opening !== null) {
      fence = opening;
      continue;
    }

    const atx = /^( {0,3})(#{1,6})(?:[ \t]+(.*?)|[ \t]*)$/u.exec(line.text);
    if (atx) {
      const level = atx[2].length as ReaderHeadingLevel;
      const rawText = atx[3] ?? "";
      const text = stripAtxClosingSequence(rawText);
      appendHeading(level, text, rawText, line.start, line.end, line.number, atx[1].length + 1);
      continue;
    }

    const next = lines[index + 1];
    if (next === undefined || line.text.trim().length === 0) {
      continue;
    }
    const setext = /^ {0,3}(=+|-+)[ \t]*$/u.exec(next.text);
    if (!setext) {
      continue;
    }
    const leadingSpaces = /^ */u.exec(line.text)?.[0].length ?? 0;
    if (leadingSpaces <= 3) {
      const level: ReaderHeadingLevel = setext[1][0] === "=" ? 1 : 2;
      const text = line.text.trim();
      appendHeading(level, text, line.text, line.start, next.end, line.number, leadingSpaces + 1);
      index += 1;
    }
  }

  return headings;
}