import { readerError, ReaderDataError } from "./errors";
import {
  isCodeLikePath,
  isExternalReference,
  isSafeImagePath,
  resolveRelativeAssetPath,
  splitReferenceTarget,
} from "./paths";
import { buildLineStarts, locateOffset } from "./text";
import type { ReaderResourceReference, ReaderResourceReferenceKind } from "./types";

interface Range {
  start: number;
  end: number;
}

interface ReferenceCandidate {
  readonly kind: ReaderResourceReferenceKind;
  readonly rawTarget: string;
  readonly alt: string;
  readonly startOffset: number;
  readonly endOffset: number;
}

export interface ExtractResourceReferencesOptions {
  readonly markdownPath: string;
  readonly availablePaths: ReadonlySet<string>;
  readonly maxReferences?: number;
  readonly maxPathLength?: number;
}

function findFenceRanges(markdown: string): Range[] {
  const ranges: Range[] = [];
  let fence: { character: "`" | "~"; length: number } | null = null;
  let fenceStart = 0;
  let lineStart = 0;

  while (lineStart <= markdown.length) {
    const newline = markdown.indexOf("\n", lineStart);
    const lineEnd = newline < 0 ? markdown.length : newline;
    const nextStart = newline < 0 ? markdown.length : newline + 1;
    const text = markdown.slice(lineStart, lineEnd).replace(/\r$/u, "");

    if (fence === null) {
      const match = /^ {0,3}(`{3,}|~{3,})(.*)$/u.exec(text);
      if (match && !(match[1][0] === "`" && match[2].includes("`"))) {
        fence = { character: match[1][0] as "`" | "~", length: match[1].length };
        fenceStart = lineStart;
      }
    } else {
      const match = /^ {0,3}(`{3,}|~{3,})[ \t]*$/u.exec(text);
      if (match && match[1][0] === fence.character && match[1].length >= fence.length) {
        ranges.push({ start: fenceStart, end: nextStart });
        fence = null;
      }
    }

    if (newline < 0) {
      break;
    }
    lineStart = nextStart;
  }

  if (fence !== null) {
    ranges.push({ start: fenceStart, end: markdown.length });
  }
  return ranges;
}

function findInlineCodeRanges(markdown: string): Range[] {
  const ranges: Range[] = [];
  const pattern = /(`+)([^]*?)\1/gu;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(markdown)) !== null) {
    ranges.push({ start: match.index, end: match.index + match[0].length });
  }
  return ranges;
}

function findCommentRanges(markdown: string): Range[] {
  const ranges: Range[] = [];
  const pattern = /<!--[^]*?-->/gu;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(markdown)) !== null) {
    ranges.push({ start: match.index, end: match.index + match[0].length });
  }
  return ranges;
}

function mergeRanges(ranges: readonly Range[]): Range[] {
  const sorted = [...ranges].sort((left, right) => left.start - right.start || left.end - right.end);
  const merged: Range[] = [];
  for (const range of sorted) {
    const previous = merged[merged.length - 1];
    if (previous !== undefined && range.start <= previous.end) {
      previous.end = Math.max(previous.end, range.end);
    } else {
      merged.push({ ...range });
    }
  }
  return merged;
}

function blankRanges(markdown: string, ranges: readonly Range[]): string {
  const merged = mergeRanges(ranges);
  let cursor = 0;
  let result = "";
  for (const range of merged) {
    result += markdown.slice(cursor, range.start);
    result += markdown.slice(range.start, range.end).replace(/[^\n]/gu, " ");
    cursor = range.end;
  }
  result += markdown.slice(cursor);
  return result;
}

function normalizedReferenceLabel(label: string): string {
  return label.trim().replace(/\s+/gu, " ").toLowerCase();
}
export function extractResourceReferences(
  markdown: string,
  options: ExtractResourceReferencesOptions,
): ReaderResourceReference[] {
  const maxReferences = options.maxReferences ?? 20_000;
  if (!Number.isSafeInteger(maxReferences) || maxReferences <= 0) {
    throw readerError("invalid_input", "maxReferences must be a positive safe integer.");
  }

  const masked = blankRanges(markdown, [
    ...findFenceRanges(markdown),
    ...findInlineCodeRanges(markdown),
    ...findCommentRanges(markdown),
  ]);
  const definitions = new Map<string, string>();
  const definitionPattern = /^ {0,3}\[([^\]\n]+)\]:[ \t]*(?:<([^>\n]+)>|([^\s\n]+))/gmu;
  let definitionMatch: RegExpExecArray | null;
  while ((definitionMatch = definitionPattern.exec(masked)) !== null) {
    const label = normalizedReferenceLabel(definitionMatch[1]);
    const target = definitionMatch[2] ?? definitionMatch[3];
    if (label.length > 0 && target !== undefined && !definitions.has(label)) {
      definitions.set(label, target);
    }
  }

  const candidates: ReferenceCandidate[] = [];
  const inlineImagePattern = /!\[([^\]\n]*)\]\(\s*(?:<([^>\n]+)>|([^\s)\n]+))(?:\s+(?:"[^"\n]*"|'[^'\n]*'|\([^)\n]*\)))?\s*\)/gu;
  let imageMatch: RegExpExecArray | null;
  while ((imageMatch = inlineImagePattern.exec(masked)) !== null) {
    const target = imageMatch[2] ?? imageMatch[3];
    if (target !== undefined) {
      candidates.push({
        kind: "image",
        rawTarget: target,
        alt: imageMatch[1],
        startOffset: imageMatch.index,
        endOffset: imageMatch.index + imageMatch[0].length,
      });
    }
  }

  const referenceImagePattern = /!\[([^\]\n]*)\]\[([^\]\n]*)\]/gu;
  let referenceMatch: RegExpExecArray | null;
  while ((referenceMatch = referenceImagePattern.exec(masked)) !== null) {
    const label = normalizedReferenceLabel(referenceMatch[2] || referenceMatch[1]);
    const target = definitions.get(label);
    if (target !== undefined) {
      candidates.push({
        kind: "image",
        rawTarget: target,
        alt: referenceMatch[1],
        startOffset: referenceMatch.index,
        endOffset: referenceMatch.index + referenceMatch[0].length,
      });
    }
  }

  const inlineLinkPattern = /\[([^\]\n]*)\]\(\s*(?:<([^>\n]+)>|([^\s)\n]+))(?:\s+(?:"[^"\n]*"|'[^'\n]*'|\([^)\n]*\)))?\s*\)/gu;
  let linkMatch: RegExpExecArray | null;
  while ((linkMatch = inlineLinkPattern.exec(masked)) !== null) {
    if (linkMatch.index > 0 && masked[linkMatch.index - 1] === "!") {
      continue;
    }
    const target = linkMatch[2] ?? linkMatch[3];
    if (target !== undefined) {
      candidates.push({
        kind: "attachment",
        rawTarget: target,
        alt: linkMatch[1],
        startOffset: linkMatch.index,
        endOffset: linkMatch.index + linkMatch[0].length,
      });
    }
  }

  const htmlImagePattern = /<img\b[^>]*\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))[^>]*>/giu;
  let htmlMatch: RegExpExecArray | null;
  while ((htmlMatch = htmlImagePattern.exec(masked)) !== null) {
    const target = htmlMatch[1] ?? htmlMatch[2] ?? htmlMatch[3];
    if (target !== undefined) {
      const altMatch = /\balt\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/iu.exec(htmlMatch[0]);
      candidates.push({
        kind: "image",
        rawTarget: target,
        alt: altMatch?.[1] ?? altMatch?.[2] ?? altMatch?.[3] ?? "",
        startOffset: htmlMatch.index,
        endOffset: htmlMatch.index + htmlMatch[0].length,
      });
    }
  }

  const unique = new Map<string, ReferenceCandidate>();
  for (const candidate of candidates) {
    const key = `${candidate.kind}:${candidate.startOffset}:${candidate.endOffset}:${candidate.rawTarget}`;
    if (!unique.has(key)) {
      unique.set(key, candidate);
    }
  }
  const ordered = [...unique.values()].sort(
    (left, right) => left.startOffset - right.startOffset || left.endOffset - right.endOffset,
  );
  if (ordered.length > maxReferences) {
    throw readerError(
      "limit_exceeded",
      `Document exceeds the ${maxReferences}-resource-reference limit.`,
      {
        details: { limit: "maxResourceReferencesPerDocument", actual: ordered.length, maximum: maxReferences },
      },
    );
  }

  const lineStarts = buildLineStarts(markdown);
  const references: ReaderResourceReference[] = [];

  for (const candidate of ordered) {
    const parts = splitReferenceTarget(candidate.rawTarget);
    if (candidate.kind === "attachment") {
      const lowerPath = parts.path.toLowerCase();
      if (parts.path.length === 0 || lowerPath.endsWith(".md") || isExternalReference(parts.path)) {
        continue;
      }
    }

    let resolvedPath: string | null = null;
    let status: ReaderResourceReference["status"];
    if (isExternalReference(candidate.rawTarget)) {
      status = "external_blocked";
    } else try {
      resolvedPath = resolveRelativeAssetPath(options.markdownPath, candidate.rawTarget, {
        maxPathLength: options.maxPathLength,
      });
      if (resolvedPath === null) {
        status = "unsafe_path_blocked";
      } else if (candidate.kind === "image" && !isSafeImagePath(resolvedPath)) {
        status = "unsupported_type";
      } else if (candidate.kind === "attachment" && isCodeLikePath(resolvedPath)) {
        status = "unsupported_type";
      } else {
        status = options.availablePaths.has(resolvedPath) ? "available" : "missing";
      }
    } catch (error) {
      if (
        error instanceof ReaderDataError &&
        ["absolute_path", "path_traversal", "path_control_character", "invalid_path"].includes(
          error.code,
        )
      ) {
        status = "unsafe_path_blocked";
      } else {
        throw error;
      }
    }

    const location = locateOffset(lineStarts, candidate.startOffset);
    references.push(
      Object.freeze({
        id: `resource-ref-${references.length + 1}`,
        kind: candidate.kind,
        rawTarget: candidate.rawTarget,
        alt: candidate.alt,
        resolvedPath,
        status: status!,
        startOffset: candidate.startOffset,
        endOffset: candidate.endOffset,
        line: location.line,
        column: location.column,
      }),
    );
  }

  return references;
}