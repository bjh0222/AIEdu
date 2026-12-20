type TextSegment = { text: string; code: boolean };
type MathSegment = { text: string; math: boolean };

function isEscaped(source: string, at: number): boolean {
  let slashes = 0;
  for (let index = at - 1; index >= 0 && source[index] === "\\"; index -= 1) slashes += 1;
  return slashes % 2 === 1;
}

function isWhitespace(value: string): boolean {
  return value === "" || /\s/u.test(value);
}

function isPunctuation(value: string): boolean {
  return value !== "" && /[\p{P}\p{S}]/u.test(value);
}

function isCjk(value: string): boolean {
  return /[\u3400-\u9fff\uf900-\ufaff]/u.test(value);
}

/** Split fenced code blocks and inline code spans from prose so projections never rewrite code. */
function splitCodeSegments(source: string): TextSegment[] {
  const segments: TextSegment[] = [];
  let textStart = 0;
  let index = 0;

  while (index < source.length) {
    const atLineStart = index === 0 || source[index - 1] === "\n";
    if (atLineStart) {
      const lineEnd = source.indexOf("\n", index);
      const line = source.slice(index, lineEnd < 0 ? source.length : lineEnd);
      const fence = /^( {0,3})(`{3,}|~{3,})(.*)$/.exec(line);
      if (fence && !(fence[2][0] === "`" && fence[3].includes("`"))) {
        const marker = fence[2][0];
        const size = fence[2].length;
        const closing = new RegExp(`^ {0,3}${marker === "`" ? "`" : "~"}{${size},}[ \\t]*$`);
        let cursor = lineEnd < 0 ? source.length : lineEnd + 1;
        while (cursor < source.length) {
          const end = source.indexOf("\n", cursor);
          const candidate = source.slice(cursor, end < 0 ? source.length : end);
          cursor = end < 0 ? source.length : end + 1;
          if (closing.test(candidate)) break;
        }
        if (index > textStart) segments.push({ text: source.slice(textStart, index), code: false });
        segments.push({ text: source.slice(index, cursor), code: true });
        textStart = cursor;
        index = cursor;
        continue;
      }
    }

    if (source[index] === "`" && !isEscaped(source, index)) {
      let run = 1;
      while (source[index + run] === "`") run += 1;
      let cursor = index + run;
      let found = -1;
      while (cursor < source.length) {
        if (source[cursor] === "`" && !isEscaped(source, cursor)) {
          let closeRun = 1;
          while (source[cursor + closeRun] === "`") closeRun += 1;
          if (closeRun === run) {
            found = cursor + closeRun;
            break;
          }
          cursor += closeRun;
          continue;
        }
        cursor += 1;
      }
      if (found >= 0) {
        if (index > textStart) segments.push({ text: source.slice(textStart, index), code: false });
        segments.push({ text: source.slice(index, found), code: true });
        textStart = found;
        index = found;
        continue;
      }
      index += run;
      continue;
    }
    index += 1;
  }

  if (textStart < source.length) segments.push({ text: source.slice(textStart), code: false });
  return segments;
}

/** Find the exclusive end of a $...$ or $$...$$ span, or -1 when unmatched. */
function findMathSpanEnd(source: string, at: number): number {
  if (source[at] !== "$" || isEscaped(source, at)) return -1;
  if (source.startsWith("$$", at) && source[at - 1] !== "$" && source[at + 2] !== "$") {
    let cursor = at + 2;
    while (cursor < source.length - 1) {
      if (
        source.startsWith("$$", cursor)
        && !isEscaped(source, cursor)
        && source[cursor - 1] !== "$"
        && source[cursor + 2] !== "$"
      ) return cursor + 2;
      cursor += 1;
    }
    return -1;
  }
  if (source[at + 1] === "$") return -1;
  let cursor = at + 1;
  while (cursor < source.length) {
    if (
      source[cursor] === "$"
      && !isEscaped(source, cursor)
      && source[cursor - 1] !== "$"
      && source[cursor + 1] !== "$"
    ) return cursor + 1;
    cursor += 1;
  }
  return -1;
}

function splitMathSegments(source: string): MathSegment[] {
  const segments: MathSegment[] = [];
  let textStart = 0;
  let index = 0;
  while (index < source.length) {
    if (source[index] === "$" && !isEscaped(source, index)) {
      const end = findMathSpanEnd(source, index);
      if (end > index) {
        if (index > textStart) segments.push({ text: source.slice(textStart, index), math: false });
        segments.push({ text: source.slice(index, end), math: true });
        textStart = end;
        index = end;
        continue;
      }
    }
    index += 1;
  }
  if (textStart < source.length) segments.push({ text: source.slice(textStart), math: false });
  return segments;
}

function isDisplayOnlyEnvironment(body: string): boolean {
  return /\\(?:begin|end)\{(?:align\*?|equation\*?|gather\*?|multline\*?|eqnarray\*?)\}/.test(body);
}

function compactInlineMath(body: string): string {
  return body.replace(/\n+/g, " ");
}

function projectLatexInPlainText(source: string): string {
  let output = "";
  let cursor = 0;
  let index = 0;
  while (index < source.length) {
    if (source[index] === "\\" && !isEscaped(source, index)) {
      const next = source[index + 1];
      if (next === "(" || next === "[") {
        const close = next === "(" ? "\\)" : "\\]";
        let end = index + 2;
        while (end < source.length) {
          if (source.startsWith(close, end) && !isEscaped(source, end)) break;
          end += 1;
        }
        if (end < source.length) {
          const body = source.slice(index + 2, end);
          const trimmed = body.replace(/^\n+|\n+$/g, "");
          if (trimmed && !trimmed.includes("$$")) {
            output += source.slice(cursor, index);
            if (next === "[" || isDisplayOnlyEnvironment(trimmed)) {
              output += `$$\n${trimmed}\n$$`;
            } else {
              output += `$${compactInlineMath(trimmed)}$`;
            }
            cursor = end + 2;
            index = end + 2;
            continue;
          }
        }
      }
    }
    index += 1;
  }
  return output + source.slice(cursor);
}

/** Convert LaTeX \(...\) and \[...\] delimiters outside code and math into remark-math syntax. */
function projectLatexDelimiters(source: string): string {
  return splitMathSegments(source).map((segment) => (
    segment.math ? segment.text : projectLatexInPlainText(segment.text)
  )).join("");
}

/** Wrap standalone bare \begin{...}...\end{...} blocks in flow math without touching code or existing math. */
function projectBareEnvironments(source: string): string {
  return splitMathSegments(source).map((segment) => {
    if (segment.math) return segment.text;
    return segment.text.replace(
      /^( {0,3})(\\begin\{([A-Za-z*]+)\}[\s\S]*?^ {0,3}\\end\{\3\})([ \t]*)([。，,.;；]?)[ \t]*$/gm,
      (whole, indent: string, block: string, env: string, trailing: string) => {
        if (env === "document" || block.includes("$$")) return whole;
        return `${indent}$$\n${block}\n${indent}$$${trailing}`;
      },
    );
  }).join("");
}

function structuralPrefix(before: string): { needsBreak: boolean; prefix: string; quote: string; blockPrefix: string } {
  if (!before.trim()) return { needsBreak: false, prefix: "", quote: "", blockPrefix: "" };
  const quote = /^(\s*(?:>\s*)+)/.exec(before);
  if (quote) {
    return {
      needsBreak: Boolean(before.slice(quote[1].length).trim()),
      prefix: quote[1],
      quote: quote[1],
      blockPrefix: "",
    };
  }
  const list = /^(\s*(?:[-+*]|\d+[.)])\s+)/.exec(before);
  if (list) {
    return {
      needsBreak: Boolean(before.slice(list[1].length).trim()),
      prefix: " ".repeat(list[1].length),
      quote: "",
      blockPrefix: "",
    };
  }
  const indent = /^([ \t]*)/.exec(before)?.[1] ?? "";
  return { needsBreak: true, prefix: "", quote: "", blockPrefix: indent };
}

function formatDisplayMath(source: string, openAt: number, closeAt: number): string {
  const lineStart = source.lastIndexOf("\n", openAt - 1) + 1;
  const before = source.slice(lineStart, openAt);
  const afterLineEnd = source.indexOf("\n", closeAt + 2);
  const after = source.slice(closeAt + 2, afterLineEnd < 0 ? source.length : afterLineEnd);
  const structure = structuralPrefix(before);
  const body = source.slice(openAt + 2, closeAt);
  const content = body.replace(/^\n+|\n+$/g, "");

  if (structure.quote) {
    const inner = content.split("\n").map((line) => {
      if (!line.trim()) return structure.quote.trimEnd();
      return line.startsWith(structure.quote) ? line : `${structure.quote}${line}`;
    }).join("\n");
    const lead = structure.needsBreak ? `\n${structure.quote.trimEnd()}\n` : "";
    const trail = after.trim() ? `\n${structure.quote.trimEnd()}` : "";
    return `${lead}${structure.quote}$$\n${inner}\n${structure.quote}$$${trail}`;
  }

  if (structure.prefix) {
    const prefix = structure.prefix;
    const inner = content.split("\n").map((line) => {
      if (!line.trim()) return "";
      return line.startsWith(prefix) ? line : `${prefix}${line}`;
    }).join("\n");
    const lead = structure.needsBreak ? `\n${prefix}` : "";
    const trail = after.trim() ? `\n${prefix}` : "";
    return `${lead}$$\n${inner}\n${prefix}$$${trail}`;
  }

  const inner = content.split("\n").map((line) => {
    if (!line.trim()) return "";
    return `${structure.blockPrefix}${line}`;
  }).join("\n");
  const lead = structure.needsBreak ? `\n${structure.blockPrefix}` : "";
  const trail = after.trim() ? `\n${structure.blockPrefix}` : "";
  return `${lead}$$\n${inner}\n${structure.blockPrefix}$$${trail}`;
}

/** Add flow-math line boundaries and turn double-dollar spans into display math. */
function projectDisplayMath(source: string): string {
  let output = "";
  let cursor = 0;
  let index = 0;
  while (index < source.length) {
    if (source[index] === "$" && !isEscaped(source, index)) {
      if (source.startsWith("$$", index) && source[index - 1] !== "$" && source[index + 2] !== "$") {
        let end = index + 2;
        while (end < source.length - 1) {
          if (
            source.startsWith("$$", end)
            && !isEscaped(source, end)
            && source[end - 1] !== "$"
            && source[end + 2] !== "$"
          ) break;
          end += 1;
        }
        if (end < source.length - 1) {
          output += source.slice(cursor, index) + formatDisplayMath(source, index, end);
          cursor = end + 2;
          index = end + 2;
          continue;
        }
      } else {
        const mathEnd = findMathSpanEnd(source, index);
        if (mathEnd > index) {
          index = mathEnd;
          continue;
        }
      }
    }
    index += 1;
  }
  return output + source.slice(cursor);
}

/** Keep multiline inline math on one source line and promote display-only environments to flow math. */
function normalizeInlineMath(source: string): string {
  return splitMathSegments(source).map((segment) => {
    if (!segment.math || segment.text.startsWith("$$")) return segment.text;
    const body = segment.text.slice(1, -1);
    if (isDisplayOnlyEnvironment(body)) {
      return `$$\n${body.replace(/^\n+|\n+$/g, "")}\n$$`;
    }
    if (!body.includes("\n")) return segment.text;
    return `$${compactInlineMath(body)}$`;
  }).join("");
}

function findClosingDelimiter(source: string, start: number, marker: string, length: number): number {
  let cursor = start;
  while (cursor < source.length) {
    if (source[cursor] === "\\") {
      cursor += 2;
      continue;
    }
    if (source[cursor] !== marker) {
      cursor += 1;
      continue;
    }
    let run = 1;
    while (source[cursor + run] === marker) run += 1;
    if (run === length) return cursor;
    cursor += run;
  }
  return -1;
}

function normalizeTightDelimiters(source: string): string {
  let output = "";
  let index = 0;
  while (index < source.length) {
    const marker = source[index];
    if (marker !== "*" && marker !== "_" && marker !== "~") {
      output += marker;
      index += 1;
      continue;
    }
    if (isEscaped(source, index)) {
      output += marker;
      index += 1;
      continue;
    }
    let run = 1;
    while (source[index + run] === marker) run += 1;
    const allowed = marker === "~" ? run === 2 : run >= 1 && run <= 3;
    if (!allowed) {
      output += marker.repeat(run);
      index += run;
      continue;
    }
    const close = findClosingDelimiter(source, index + run, marker, run);
    if (close < 0) {
      output += marker.repeat(run);
      index += run;
      continue;
    }
    const content = source.slice(index + run, close);
    if (!content || /\n[ \t]*\n/.test(content)) {
      output += marker.repeat(run);
      index += run;
      continue;
    }

    const prev = index > 0 ? source[index - 1] : "";
    const next = close + run < source.length ? source[close + run] : "";
    const openNext = source[index + run] ?? "";
    const closePrev = source[close - 1] ?? "";
    const prevIsWord = !isWhitespace(prev) && !isPunctuation(prev);
    const nextIsWord = !isWhitespace(next) && !isPunctuation(next);
    const openNextPunct = isPunctuation(openNext);
    const closePrevPunct = isPunctuation(closePrev);
    let before = "";
    let after = "";

    if (marker === "_") {
      const cjkContext = isCjk(prev) || isCjk(next) || isCjk(openNext) || isCjk(closePrev);
      if (cjkContext) {
        if (prevIsWord) before = "<!-- -->";
        if (nextIsWord) after = "<!-- -->";
      }
    } else {
      if (openNextPunct && prevIsWord) before = "<!-- -->";
      if (closePrevPunct && nextIsWord) after = "<!-- -->";
    }

    output += `${before}${marker.repeat(run)}${content}${marker.repeat(run)}${after}`;
    index = close + run;
  }
  return output;
}

function projectEmphasis(source: string): string {
  return splitMathSegments(source).map((segment) => {
    if (segment.math) return segment.text;
    const spaced = segment.text.replace(
      /(^|[\n\r])[ \t]{0,3}(\*\*[^*\n]{1,80}\*\*)(?=[\u4e00-\u9fffA-Za-z0-9(（[【])/gmu,
      (_whole, lead: string, marker: string) => `${lead}${marker} `,
    );
    return normalizeTightDelimiters(spaced);
  }).join("");
}

/**
 * Render-only compatibility projection for generated Markdown.
 * Stored/exported Markdown remains authoritative; this function only adapts
 * common LaTeX delimiters, display-math boundaries, and compact CJK emphasis
 * before parsing. Code fences and inline code are never rewritten.
 */
export function normalizeReaderMarkdown(source: string): string {
  if (!source) return "";
  const normalized = source.replace(/\r\n?/g, "\n");
  return splitCodeSegments(normalized).map((segment) => {
    if (segment.code) return segment.text;
    let text = projectLatexDelimiters(segment.text);
    text = normalizeInlineMath(text);
    text = projectBareEnvironments(text);
    text = projectDisplayMath(text);
    text = projectEmphasis(text);
    return text;
  }).join("");
}