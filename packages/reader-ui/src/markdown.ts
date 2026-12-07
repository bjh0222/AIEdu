const FENCE_OR_CODE = /(^\s*`{3,}[^\n]*\n[\s\S]*?^\s*`{3,}\s*$|^\s*~{3,}[^\n]*\n[\s\S]*?^\s*~{3,}\s*$|`[^`\n]+`)/m;

function escaped(source: string, at: number): boolean {
  let slashes = 0;
  while (at > 0 && source[--at] === "\\") slashes += 1;
  return slashes % 2 === 1;
}

/** Convert LaTeX \(...\) and \[...\] delimiters outside code into remark-math syntax. */
function projectLatexDelimiters(source: string): string {
  const parts = source.split(FENCE_OR_CODE);
  return parts.map((piece, index) => {
    if (index % 2) return piece;
    let cursor = 0;
    let output = "";
    for (const match of piece.matchAll(/\\\[([\s\S]*?)\\\]|\\\(([\s\S]*?)\\\)/g)) {
      const at = match.index ?? 0;
      const closingAt = at + match[0].length - 2;
      if (escaped(piece, at) || escaped(piece, closingAt)) continue;
      const display = match[1] !== undefined;
      const body = display ? match[1] : match[2];
      output += piece.slice(cursor, at);
      if (display) {
        const lead = /^\r?\n/.test(body) ? "" : "\n";
        const trail = /\r?\n$/.test(body) ? "" : "\n";
        output += `$$${lead}${body}${trail}$$`;
      } else {
        output += `$${body}$`;
      }
      cursor = at + match[0].length;
    }
    return output + piece.slice(cursor);
  }).join("");
}

/** Add the line boundaries remark-math requires for flow math without editing stored bytes. */
function projectDisplayMath(source: string): string {
  const insertions = new Set<number>();
  const delimiter = (at: number) => source.slice(at, at + 2) === "$$"
    && source[at - 1] !== "$" && source[at + 2] !== "$" && !escaped(source, at);
  let at = 0;
  while (at < source.length) {
    if (at === 0 || source[at - 1] === "\n") {
      const lineEnd = source.indexOf("\n", at);
      const line = source.slice(at, lineEnd < 0 ? undefined : lineEnd);
      const fence = /^ {0,3}(`{3,}|~{3,})/.exec(line);
      if (fence) {
        const close = new RegExp(`^ {0,3}${fence[1][0]}{${fence[1].length},}[ \\t]*$`);
        at = lineEnd < 0 ? source.length : lineEnd + 1;
        while (at < source.length) {
          const end = source.indexOf("\n", at);
          const candidate = source.slice(at, end < 0 ? undefined : end);
          at = end < 0 ? source.length : end + 1;
          if (close.test(candidate)) break;
        }
        continue;
      }
    }
    if (source[at] === "`" && !escaped(source, at)) {
      const run = /^`+/.exec(source.slice(at))?.[0];
      if (!run) {
        at += 1;
        continue;
      }
      let end = source.indexOf(run, at + run.length);
      while (end >= 0 && (source[end - 1] === "`" || source[end + run.length] === "`")) {
        end = source.indexOf(run, end + run.length);
      }
      at = end < 0 ? at + run.length : end + run.length;
      continue;
    }
    if (!delimiter(at)) {
      at += 1;
      continue;
    }
    let end = source.indexOf("$$", at + 2);
    while (end >= 0 && !delimiter(end)) end = source.indexOf("$$", end + 2);
    if (end < 0) break;
    const body = source.slice(at + 2, end);
    if (body.includes("\n") && !/^ {0,3}(?:`{3,}|~{3,})/m.test(body)) {
      if (source.slice(source.lastIndexOf("\n", at - 1) + 1, at).trim()) insertions.add(at);
      if (!/[\r\n]/.test(source[at + 2] ?? "")) insertions.add(at + 2);
      if (source[end - 1] !== "\n") insertions.add(end);
      if (end + 2 < source.length && !/[\r\n]/.test(source[end + 2])) insertions.add(end + 2);
    }
    at = end + 2;
  }
  if (!insertions.size) return source;
  const offsets = [...insertions].sort((a, b) => a - b);
  let output = "";
  let cursor = 0;
  for (const offset of offsets) {
    output += `${source.slice(cursor, offset)}\n`;
    cursor = offset;
  }
  return output + source.slice(cursor);
}

/**
 * Render-only compatibility projection for generated Markdown.
 * Stored/exported Markdown remains authoritative; this function only adapts
 * common LaTeX delimiters and flow-math line boundaries before parsing.
 */
export function normalizeReaderMarkdown(source: string): string {
  if (!source) return "";
  return projectDisplayMath(projectLatexDelimiters(source.replace(/\r\n?/g, "\n")));
}
