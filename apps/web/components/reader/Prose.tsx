"use client";

import { Children, isValidElement, useEffect, useId, useMemo, useRef, useState, type ComponentProps, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";
import katex from "katex";
import "katex/dist/katex.min.css";
import { decodeReaderTargetHref, extractHeadings, projectDisplayMath, projectLatexDelimiters, READER_INVALID_HREF_PREFIX, READER_MISSING_HREF_PREFIX, resolveWikiLinks, safeDecodeURIComponent, type Heading, type ReaderTarget } from "@/lib/v2/reader-core";

export type Pin = { n: number; start: number; end: number; state: "confirmed" | "suspected" };

type MdNode = { type: string; value?: string; depth?: number; children?: MdNode[]; checked?: boolean; position?: { start: { offset?: number }; end: { offset?: number } }; data?: Record<string, unknown>; lang?: string };

// Legacy projections can prepend an answer label to an already labelled final.
// Run after source pins: only presentation changes, never the frozen offsets.
function remarkAnswerLabels() {
  return (tree: MdNode) => {
    let answers = false;
    for (const node of tree.children ?? []) {
      if (node.type === "heading" && (node.depth ?? 0) <= 3) {
        answers = node.children?.map((child) => child.value ?? "").join("") === "参考答案";
      }
      if (!answers || node.type !== "paragraph") continue;
      const ordinal = node.children?.[0];
      if (ordinal?.type !== "strong" || !/^\d+\.$/.test(ordinal.children?.map((child) => child.value ?? "").join("") ?? "")) continue;
      const leaves: MdNode[] = [];
      const collect = (child: MdNode): boolean => {
        if (child.type === "text") { leaves.push(child); return true; }
        if (child.type !== "emphasis" && child.type !== "strong") return false;
        return (child.children ?? []).every(collect);
      };
      // Source pins may wrap either label or split it between text nodes. Keep
      // those wrappers and original positions; remove only the redundant label.
      for (const child of node.children?.slice(1) ?? []) if (!collect(child)) break;
      const text = leaves.map((leaf) => leaf.value ?? "").join("");
      const match = /^(\s*答案\s*[:：]\s*)答案\s*[:：]\s*/.exec(text);
      if (!match) continue;
      let offset = 0;
      for (const leaf of leaves) {
        const value = leaf.value ?? "";
        const start = Math.max(0, match[1].length - offset);
        const end = Math.min(value.length, match[0].length - offset);
        if (start < end) leaf.value = value.slice(0, start) + value.slice(end);
        offset += value.length;
      }
    }
  };
}

// Answer entries also begin with **n.**, so mark question paragraphs only up
// to the answer heading. This keeps the three-line reading gap between prompts
// without adding the same gap between answer explanations.
function remarkQuestionBlocks() {
  return (tree: MdNode) => {
    let inAnswers = false;
    let inQuestion = false;
    for (const node of tree.children ?? []) {
      if (node.type === "heading") {
        const heading = node.children?.map((child) => child.value ?? "").join("").trim();
        if (heading === "参考答案") {
          inAnswers = true;
          const data = (node.data ?? {}) as Record<string, unknown>;
          const props = (data.hProperties as Record<string, unknown> | undefined) ?? {};
          const current = Array.isArray(props.className) ? props.className.map(String) : props.className ? [String(props.className)] : [];
          node.data = { ...data, hProperties: { ...props, className: [...current, "answer-heading"] } };
        } else if ((node.depth ?? 7) <= 2) {
          // A merged export concatenates units; a new top-level section ends the previous answer region.
          inAnswers = false;
        }
        inQuestion = false;
      }
      if (inAnswers) continue;
      if (node.type !== "paragraph") continue;
      const ordinal = node.children?.[0];
      const startsQuestion = ordinal?.type === "strong" &&
        /^\d+\.$/.test(ordinal.children?.map((child) => child.value ?? "").join("") ?? "");
      if (startsQuestion) inQuestion = true;
      if (!inQuestion) continue;
      const firstText = node.children?.find((child) => child.type === "text")?.value?.trimStart() ?? "";
      const isOptions = !startsQuestion && /^[A-H][.．、]/.test(firstText);
      if (isOptions) {
        const groups: MdNode[][] = [];
        let current: MdNode[] = [];
        const pushChild = (child: MdNode) => {
          if (child.type !== "text" || !child.value) {
            current.push(child);
            return;
          }
          const parts = child.value.split(/(?:\n|　{2,}|\s{4,})(?=[A-H][.．、])/);
          parts.forEach((part, partIndex) => {
            if (partIndex) {
              groups.push(current);
              current = [];
            }
            if (part) current.push({ ...child, value: part });
          });
        };
        for (let index = 0; index < (node.children?.length ?? 0); index++) {
          const child = node.children![index];
          if (child.type === "break") {
            const next = node.children![index + 1];
            const nextText = next?.type === "text" ? next.value?.trimStart() ?? "" : "";
            if (/^[A-H][.．、]/.test(nextText)) {
              groups.push(current);
              current = [];
              continue;
            }
          }
          pushChild(child);
        }
        groups.push(current);
        const optionGroups = groups.filter((group) => group.length);
        if (optionGroups.length >= 2) {
          node.data = {
            ...(node.data ?? {}),
            hName: "div",
            hProperties: {
              ...((node.data?.hProperties as object) ?? {}),
              className: ["question-block", "question-options"],
              dataColumns: "1",
            },
          };
          node.children = optionGroups.map((children) => ({
            type: "emphasis",
            data: {
              hName: "span",
              hProperties: { className: ["question-option"] },
            },
            children,
          }));
          continue;
        }
      }
      const classes = ["question-block", ...(startsQuestion ? ["question-start"] : [])];
      node.data = {
        ...(node.data ?? {}),
        hProperties: { ...((node.data?.hProperties as object) ?? {}), className: classes },
      };
    }
  };
}

// Older frozen exercises contain marker-only list items. GFM normally needs
// text after the marker; adapt the AST without changing source bytes/offsets.
function remarkEmptyTasks() {
  return (tree: MdNode) => {
    const visit = (node: MdNode) => {
      const paragraph = node.children?.[0];
      const text = paragraph?.children?.[0];
      const match = node.type === "listItem" && paragraph?.type === "paragraph" && paragraph.children?.length === 1 &&
        text?.type === "text" ? /^\[([ xX])\]$/.exec(text.value ?? "") : null;
      if (match && text) { node.checked = match[1].toLowerCase() === "x"; text.value = ""; }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

function ReadingCheckbox({ initialChecked }: { initialChecked: boolean }) {
  const [checked, setChecked] = useState(initialChecked);
  return <input type="checkbox" checked={checked} onChange={(event) => setChecked(event.target.checked)} aria-label="本页阅读勾选" title="本页阅读勾选" />;
}

// 《练习生成规范》v27 的判断题作答位是逐字固定的这一行。Markdown 不解析行内 HTML，
// rehype-sanitize 之前把它换成等价元素，再由 sanitize 放行 p[align] 与 input[checkbox]；
// 只认这一个字面串，其它原始 HTML 一律保持 raw（不解析、不执行）。
const ANSWER_SLOT_HTML = '<p align="right"><input type="checkbox"> </p>';

function rehypeAnswerSlot() {
  return (tree: MdNode) => {
    const visit = (node: MdNode) => {
      if (node.type === "raw" && (node.value ?? "").trim() === ANSWER_SLOT_HTML) {
        Object.assign(node, {
          type: "element", tagName: "p", properties: { align: "right" },
          children: [{ type: "element", tagName: "input", properties: { type: "checkbox" }, children: [] }],
        });
      }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

// ---- remark 插件：==高亮==（只作用于文本节点，围栏/行内代码内的 == 不受影响）----
function remarkMark() {
  return (tree: MdNode) => {
    const walk = (node: MdNode) => {
      if (!node.children || node.type === "code" || node.type === "inlineCode" || node.type === "math" || node.type === "inlineMath") return;
      const next: MdNode[] = [];
      for (const child of node.children) {
        if (child.type === "text" && child.value && child.value.includes("==")) {
          const parts = child.value.split(/(==[^=\n]+?==)/);
          for (const p of parts) {
            if (/^==[^=\n]+==$/.test(p)) {
              next.push({ type: "emphasis", data: { hName: "mark" }, children: [{ type: "text", value: p.slice(2, -2) }] });
            } else if (p) next.push({ type: "text", value: p });
          }
        } else {
          walk(child);
          next.push(child);
        }
      }
      node.children = next;
    };
    walk(tree);
  };
}

// ---- remark 插件：> [!note] callout → aside[data-callout] ----
function remarkCallout() {
  return (tree: MdNode) => {
    const walk = (node: MdNode) => {
      if (node.type === "blockquote" && node.children?.[0]?.type === "paragraph") {
        const first = node.children[0].children?.[0];
        const m = first?.type === "text" && first.value ? /^\[!([A-Za-z]+)\][+-]?[ \t]*/.exec(first.value) : null;
        if (m && first) {
          first.value = first.value!.slice(m[0].length);
          if (!first.value) node.children[0].children!.shift();
          node.data = { hName: "aside", hProperties: { className: ["callout"], dataCallout: m[1].toLowerCase() } };
        }
      }
      node.children?.forEach(walk);
    };
    walk(tree);
  };
}

// ---- remark 插件：问题标记。先落到文本节点；落不进去（如整段代码）就标在所在顶层块上。----
function remarkPins(pins: Pin[]) {
  return () => (tree: MdNode) => {
    for (const pin of pins) {
      let anchored = false;
      const visit = (node: MdNode): boolean => {
        if (!node.children) return false;
        for (let i = 0; i < node.children.length; i++) {
          const child = node.children[i];
          if (child.type === "text" && child.value && child.position?.start.offset !== undefined) {
            const off = child.position.start.offset;
            if (pin.start >= off && pin.start < off + child.value.length && child.position.end.offset === off + child.value.length) {
              const a = pin.start - off;
              const b = Math.min(child.value.length, pin.end - off);
              const wrap: MdNode = {
                type: "emphasis",
                data: { hName: "span", hProperties: { className: ["pin"], dataPin: String(pin.n), dataState: pin.state } },
                children: [{ type: "text", value: child.value.slice(a, b) }],
              };
              const at = (from: number, to: number) => ({ start: { offset: off + from }, end: { offset: off + to } });
              wrap.position = at(a, b);
              const replacement: MdNode[] = [];
              if (a > 0) replacement.push({ type: "text", value: child.value.slice(0, a), position: at(0, a) });
              replacement.push(wrap);
              if (b < child.value.length) replacement.push({ type: "text", value: child.value.slice(b), position: at(b, child.value.length) });
              node.children.splice(i, 1, ...replacement);
              return true;
            }
          } else if (child.type !== "code" && child.type !== "inlineCode" && visit(child)) return true;
        }
        return false;
      };
      anchored = visit(tree);
      if (!anchored) {
        const block = tree.children?.find((c) => c.position?.start.offset !== undefined && c.position.end.offset !== undefined && pin.start >= c.position.start.offset! && pin.start < c.position.end.offset!);
        if (block) block.data = { ...(block.data ?? {}), hProperties: { ...((block.data?.hProperties as object) ?? {}), dataPinBlock: String(pin.n), dataState: pin.state } };
      }
    }
  };
}

// ---- remark plugin: CJK/full-width punctuation emphasis compatibility ----
function isUnicodePunctuation(ch: string): boolean {
  return !!ch && /[\p{P}\p{S}]/u.test(ch);
}
function isCjkChar(ch: string): boolean {
  return !!ch && /[\u3400-\u9fff\uf900-\ufaff]/.test(ch);
}
function isAsciiWordChar(ch: string): boolean {
  return !!ch && /[A-Za-z0-9]/.test(ch);
}
function findClosingDelimiter(source: string, start: number, marker: string, length: number): number {
  let cursor = start;
  while (cursor < source.length) {
    if (source[cursor] === "\\") { cursor += 2; continue; }
    if (source[cursor] !== marker) { cursor += 1; continue; }
    let run = 1;
    while (source[cursor + run] === marker) run += 1;
    if (run === length) return cursor;
    cursor += run;
  }
  return -1;
}
/** Recover strong/emphasis/delete runs in CJK text that CommonMark flanking rules reject. */
function remarkCjkEmphasis() {
  return (tree: MdNode) => {
    const parseText = (value: string): MdNode[] | null => {
      if (!value || (!value.includes("**") && !value.includes("__") && !value.includes("~~") && !value.includes("*") && !value.includes("_"))) return null;
      const out: MdNode[] = [];
      let cursor = 0;
      let changed = false;
      while (cursor < value.length) {
        const marker = value[cursor];
        if (marker !== "*" && marker !== "_" && marker !== "~") { out.push({ type: "text", value: value[cursor] }); cursor += 1; continue; }
        let run = 1;
        while (value[cursor + run] === marker) run += 1;
        const allowed = marker === "~" ? run === 2 : run <= 3;
        if (!allowed || (marker === "_" && cursor > 0 && isAsciiWordChar(value[cursor - 1]))) {
          out.push({ type: "text", value: value.slice(cursor, cursor + run) });
          cursor += run;
          continue;
        }
        const close = findClosingDelimiter(value, cursor + run, marker, run);
        if (close < 0) {
          out.push({ type: "text", value: value.slice(cursor, cursor + run) });
          cursor += run;
          continue;
        }
        let inner = value.slice(cursor + run, close);
        if (inner.endsWith(" ") || inner.endsWith("\u3000")) inner = inner.slice(0, -1);
        const after = close + run < value.length ? value[close + run] : "";
        const before = cursor > 0 ? value[cursor - 1] : "";
        const cjkContext = isCjkChar(before) || isCjkChar(after) || isCjkChar(inner[0] ?? "") ||
          isCjkChar(inner[inner.length - 1] ?? "") || isUnicodePunctuation(before) || isUnicodePunctuation(inner[inner.length - 1] ?? "");
        if (!cjkContext || !inner) {
          out.push({ type: "text", value: value.slice(cursor, close + run) });
          cursor = close + run;
          continue;
        }
        changed = true;
        const markerNode = marker === "~" ? "delete" : run === 1 ? "emphasis" : "strong";
        out.push({ type: markerNode, children: parseText(inner) ?? [{ type: "text", value: inner }] });
        cursor = close + run;
      }
      const coalesced: MdNode[] = [];
      for (const node of out) {
        const last = coalesced[coalesced.length - 1];
        if (node.type === "text" && last?.type === "text") last.value = (last.value ?? "") + (node.value ?? "");
        else coalesced.push(node);
      }
      return changed ? coalesced : null;
    };
    const visit = (node: MdNode) => {
      if (node.type === "code" || node.type === "inlineCode" || node.type === "math" || node.type === "inlineMath" || node.type === "html") return;
      if (!node.children) return;
      const next: MdNode[] = [];
      for (const child of node.children) {
        if (child.type === "text" && typeof child.value === "string") {
          const parsed = parseText(child.value);
          if (parsed) {
            for (const p of parsed) (p as MdNode).position = child.position;
            next.push(...parsed);
            continue;
          }
        } else visit(child);
        next.push(child);
      }
      node.children = next;
    };
    visit(tree);
  };
}

function collectText(node: MdNode | undefined): string {
  if (!node) return "";
  if (typeof node.value === "string") return node.value;
  return (node.children ?? []).map((child) => collectText(child)).join("");
}

function remarkGeneratedMath() {
  return (tree: MdNode) => {
    const mathPatterns = [/\\\(([\s\S]*?)\\\)/g, /\\\[([\s\S]*?)\\\]/g, /\\begin\{([A-Za-z*]+)\}[\s\S]*?\\end\{\1\}/g];
    const visit = (node: MdNode) => {
      if (node.type === "code" || node.type === "inlineCode" || node.type === "math" || node.type === "inlineMath" || node.type === "html") return;
      if (node.type === "paragraph" && node.children?.length === 1 && node.children[0]?.type === "text") {
        const trimmed = (node.children[0].value ?? "").trim();
        if (/^\\begin\{([A-Za-z*]+)\}[\s\S]*\\end\{\1\}$/.test(trimmed)) { node.type = "math"; node.value = trimmed; delete node.children; return; }
      }
      if (!node.children) return;
      const next: MdNode[] = [];
      for (const child of node.children) {
        if (child.type === "text" && typeof child.value === "string") {
          const value = child.value;
          const parts: Array<{ at: number; end: number; display: boolean; tex: string }> = [];
          for (let k = 0; k < mathPatterns.length; k += 1) {
            const re = mathPatterns[k]; re.lastIndex = 0;
            for (let m = re.exec(value); m; m = re.exec(value)) parts.push({ at: m.index, end: m.index + m[0].length, display: k > 0, tex: k === 2 ? m[0] : m[1] });
          }
          if (parts.length) {
            parts.sort((a, b) => a.at - b.at || b.end - a.end);
            const out: MdNode[] = [];
            let cursor = 0;
            for (const part of parts) {
              if (part.at < cursor) continue;
              if (part.at > cursor) out.push({ type: "text", value: value.slice(cursor, part.at), position: child.position });
              out.push({ type: part.display ? "math" : "inlineMath", value: part.tex, position: child.position } as MdNode);
              cursor = part.end;
            }
            if (cursor < value.length) out.push({ type: "text", value: value.slice(cursor), position: child.position });
            next.push(...out); continue;
          }
        } else visit(child);
        next.push(child);
      }
      node.children = next;
    };
    visit(tree);
  };
}

const schema = {
  ...defaultSchema,
  tagNames: [...(defaultSchema.tagNames ?? []), "mark", "aside", "details", "summary", "figure", "figcaption", "del", "input"],
  attributes: {
    ...defaultSchema.attributes,
    "*": [...(defaultSchema.attributes?.["*"] ?? []), "className", "dataPin", "dataState", "dataPinBlock"],
    aside: ["className", "dataCallout"],
    div: [...(defaultSchema.attributes?.div ?? []), "className", "dataColumns"],
    p: [...(defaultSchema.attributes?.p ?? []), "className"],
    span: [...(defaultSchema.attributes?.span ?? []), "className", "dataPin", "dataState"],
    code: [...(defaultSchema.attributes?.code ?? []), ["className", /^language-[\w-]+$/, "math-inline", "math-display"]],
    section: [...(defaultSchema.attributes?.section ?? []), "className", "data-footnotes"],
    sup: [...(defaultSchema.attributes?.sup ?? []), "id", "className"],
    li: [...(defaultSchema.attributes?.li ?? []), "id", "className"],
    input: [...(defaultSchema.attributes?.input ?? []), "type", "checked", "disabled"],
    details: [...(defaultSchema.attributes?.details ?? []), "open", "id", "className"],
    summary: [...(defaultSchema.attributes?.summary ?? []), "className"],
    mark: [...(defaultSchema.attributes?.mark ?? []), "className"],
    table: [...(defaultSchema.attributes?.table ?? []), "align"],
    th: [...(defaultSchema.attributes?.th ?? []), "align"],
    td: [...(defaultSchema.attributes?.td ?? []), "align"],
  },
};

const CALLOUT_LABEL: Record<string, string> = {
  note: "注释", info: "信息", tip: "提示", hint: "提示", important: "重要", warning: "警告", caution: "注意", danger: "危险", error: "错误",
  success: "成功", question: "问题", example: "示例", quote: "引用", abstract: "摘要", summary: "摘要", bug: "缺陷", todo: "待办",
};

function textOf(node: ReactNode): string {
  let out = "";
  Children.forEach(node, (c) => {
    if (typeof c === "string" || typeof c === "number") out += String(c);
    else if (isValidElement<{ children?: ReactNode }>(c)) out += textOf(c.props.children);
  });
  return out;
}

export function useCopy() {
  const [done, setDone] = useState<string | null>(null);
  const copy = async (text: string, id: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setDone(id);
      setTimeout(() => setDone((d) => (d === id ? null : d)), 1800);
    } catch {
      setDone(`fail:${id}`);
    }
  };
  return { done, copy };
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const id = useId();
  const { done, copy } = useCopy();
  return (
    <button type="button" className="copy-btn" onClick={() => copy(text, id)} aria-label={label} data-copy-source>
      {done === id ? "已复制" : done === `fail:${id}` ? "无法复制，请手动选择" : "复制"}
    </button>
  );
}

let mermaidReady: Promise<typeof import("mermaid").default> | null = null;
function loadMermaid() {
  if (!mermaidReady) {
    mermaidReady = import("mermaid").then((m) => {
      const dark = document.documentElement.dataset.theme === "dark";
      m.default.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "neutral", fontFamily: "inherit" });
      return m.default;
    });
  }
  return mermaidReady;
}

function MermaidBlock({ source }: { source: string }) {
  const id = "mmd" + useId().replace(/[^a-zA-Z0-9]/g, "");
  const [svg, setSvg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    loadMermaid()
      .then(async (mermaid) => {
        await mermaid.parse(source);
        const out = await mermaid.render(id, source);
        if (alive) setSvg(out.svg);
      })
      .catch((e: unknown) => {
        document.getElementById("d" + id)?.remove();
        if (alive) setError(e instanceof Error ? e.message.split("\n")[0] : "图表语法错误");
      });
    return () => {
      alive = false;
    };
  }, [id, source]);
  if (error) {
    return (
      <figure className="code-block mermaid-fallback">
        <figcaption className="code-head">
          <span>mermaid · 图表无法渲染：{error}</span>
          <CopyButton text={source} label="复制图表源代码" />
        </figcaption>
        <div className="code-scroll" tabIndex={0}>
          <pre><code>{source}</code></pre>
        </div>
      </figure>
    );
  }
  // SVG 由 Mermaid strict 模式生成（已净化），仅在此容器内注入。
  return svg ? <div className="mermaid-figure" role="img" aria-label="图表" dangerouslySetInnerHTML={{ __html: svg }} /> : <div className="mermaid-figure" aria-busy="true">图表加载中</div>;
}

function TexMath({ tex, display }: { tex: string; display: boolean }) {
  const id = useId();
  const { done, copy } = useCopy();
  const { html, failed } = useMemo(() => {
    try {
      return { html: katex.renderToString(tex, { displayMode: display, throwOnError: true, trust: false, strict: "ignore", output: "htmlAndMathml" }), failed: false };
    } catch {
      return { html: "", failed: true };
    }
  }, [tex, display]);
  if (failed) {
    return (
      <span className={display ? "math-fail math-block" : "math-fail"} role="note">
        <code>{tex}</code>
        <small>公式无法渲染，已显示原文</small>
      </span>
    );
  }
  return display ? (
    <div className="math-block" tabIndex={0} aria-label={`公式：${tex}`}>
      <span dangerouslySetInnerHTML={{ __html: html }} />
      <button type="button" className="copy-btn math-copy" onClick={() => copy(tex, id)} data-copy-source aria-label="复制原 TeX">{done === id ? "已复制" : "复制 TeX"}</button>
    </div>
  ) : (
    <span className="math-inline" aria-label={`公式：${tex}`} dangerouslySetInnerHTML={{ __html: html }} />
  );
}

export type ProseAssetMap = Map<string, string>;

export type ProseProps = {
  source: string;
  /** 把 [[wikilink]] 目标映射到显式 ReaderTarget；Prose 不直接查找或操作正文 DOM。 */
  wikiTargets?: Map<string, ReaderTarget>;
  assets?: ProseAssetMap;
  pins?: Pin[];
  onPinClick?: (n: number) => void;
  onWikiNavigate?: (target: ReaderTarget) => void;
  headings?: Heading[];
};

function stripFrontmatter(source: string): string {
  const m = /^---\r?\n[\s\S]*?\r?\n---\r?\n?/.exec(source);
  if (!m) return source;
  // 只遮蔽 front matter；保留换行数与后续正文，保证行号/偏移与原文一一对应。
  return source.slice(0, m[0].length).replace(/[^\n]/g, " ") + source.slice(m[0].length);
}

export default function Prose({ source, wikiTargets, assets, pins = [], onPinClick, onWikiNavigate, headings }: ProseProps) {
  const transformed = useMemo(() => {
    const wiki = resolveWikiLinks(stripFrontmatter(source), wikiTargets ?? new Map<string, ReaderTarget>());
    const latex = projectLatexDelimiters(wiki.text);
    const math = projectDisplayMath(latex.text);
    return { text: math.text, map: (offset: number) => math.map(latex.map(wiki.map(offset))) };
  }, [source, wikiTargets]);
  const rendered = transformed.text;
  const mappedPins = useMemo(() => pins.map((p) => ({ ...p, start: transformed.map(p.start), end: transformed.map(p.end) })), [pins, transformed]);
  const list = useMemo(() => headings ?? extractHeadings(source), [headings, source]);
  const byLine = useMemo(() => {
    const offsets = [0];
    for (let i = 0; i < source.length; i++) if (source[i] === "\n") offsets.push(i + 1);
    return new Map(list.map((h) => [rendered.slice(0, transformed.map(offsets[h.line] ?? 0)).split("\n").length - 1, h]));
  }, [list, source, rendered, transformed]);
  const ref = useRef<HTMLDivElement>(null);

  const components = useMemo<Components>(() => {
    const heading = (Tag: "h1" | "h2" | "h3" | "h4" | "h5" | "h6"): Components["h1"] =>
      function H({ node, children, ...rest }) {
        const line = (node?.position?.start.line ?? 1) - 1;
        const h = byLine.get(line);
        const { ...props } = rest as ComponentProps<"h1">;
        return (
          <Tag {...props} id={h?.id}>
            {children}
            {h ? <a className="anchor" href={`#${h.id}`} aria-label={`本节链接：${h.text}`}>#</a> : null}
          </Tag>
        );
      };
    return {
      h1: heading("h1"), h2: heading("h2"), h3: heading("h3"), h4: heading("h4"), h5: heading("h5"), h6: heading("h6"),
      // 判断题作答位（规范 v27）：align="right" 是过时属性，显式落成右对齐类。
      p: ({ children, className, node, ...rest }) => {
        void node;
        const align = (rest as { align?: string }).align;
        return <p {...rest} className={align === "right" ? "answer-slot" : className}>{children}</p>;
      },
      table: ({ children }) => (
        <div className="table-scroll" tabIndex={0} role="region" aria-label="表格（可横向滚动）">
          <table>{children}</table>
        </div>
      ),
      // 代码块：真实 <pre><code>；复制取原 source（hast 文本去掉 mdast→hast 加的那一个结尾换行）。
      pre: ({ node, children, ...rest }) => {
        const codeEl = node?.children?.[0] as { properties?: { className?: string[]; [k: string]: unknown }; children?: { value?: string }[] } | undefined;
        const classes = codeEl?.properties?.className ?? [];
        const lang = classes.find((c) => c.startsWith("language-"))?.slice(9) ?? "";
        const raw = (codeEl?.children ?? []).map((c) => c.value ?? "").join("");
        const sourceText = raw.endsWith("\n") ? raw.slice(0, -1) : raw;
        if (lang === "math") {
          return <TexMath tex={sourceText} display />;
        }
        if (lang === "mermaid") return <MermaidBlock source={sourceText} />;
        const pinBlock = ((rest as Record<string, unknown>)["data-pin-block"] ?? (codeEl?.properties as Record<string, unknown> | undefined)?.dataPinBlock) as string | undefined;
        return (
          <figure className="code-block" data-pin-block={pinBlock as string | undefined} data-state={((rest as Record<string, unknown>)["data-state"] ?? (codeEl?.properties as Record<string, unknown> | undefined)?.dataState) as string | undefined}>
            <figcaption className="code-head">
              <span>{lang || "文本"}</span>
              <CopyButton text={sourceText} label={`复制${lang || ""}代码原文`} />
            </figcaption>
            <div className="code-scroll" tabIndex={0} role="region" aria-label="代码（可横向滚动）">
              <pre>{children}</pre>
            </div>
          </figure>
        );
      },
      code: ({ node, className, children, ...rest }) => {
        void node;
        const cls = className ?? "";
        if (cls.includes("language-math") || cls.includes("math-inline")) return <TexMath tex={textOf(children)} display={false} />;
        return <code className={cls || undefined} {...rest}>{children}</code>;
      },
      aside: ({ node, children, ...rest }) => {
        void node;
        const kind = String((rest as Record<string, unknown>)["data-callout"] ?? "note");
        const label = CALLOUT_LABEL[kind] ?? kind;
        return (
          <aside className={`callout callout-${CALLOUT_LABEL[kind] ? kind : "note"}`} data-callout={kind} role="note">
            <p className="callout-title">{label}</p>
            {children}
          </aside>
        );
      },
      span: ({ node, children, className, ...rest }) => {
        void node;
        const n = (rest as Record<string, unknown>)["data-pin"] as string | undefined;
        if (className?.includes("pin") && n) {
          const state = (rest as Record<string, unknown>)["data-state"] as string;
          return (
            <span className="pin" data-pin={n} data-state={state} tabIndex={0} role="button" aria-label={`问题 ${n}（${state === "confirmed" ? "已确认" : "疑似"}），回车查看`}>
              {children}
              <sup className="pin-mark">{state === "confirmed" ? "◆" : "◇"}{n}</sup>
            </span>
          );
        }
        return <span className={className}>{children}</span>;
      },
      a: ({ href, children, node, ...rest }) => {
        void node;
        if (href?.startsWith(READER_MISSING_HREF_PREFIX)) {
          return <span className="wiki-missing">{children}<small>（目标不存在）</small></span>;
        }
        if (href?.startsWith(READER_INVALID_HREF_PREFIX)) {
          return <span className="wiki-missing">{children}<small>（引用无效）</small></span>;
        }
        if (href?.startsWith("#reader-target:")) {
          const target = decodeReaderTargetHref(href);
          if (!target || !onWikiNavigate) return <span className="wiki-missing">{children}<small>（引用无效）</small></span>;
          return (
            <a className="wiki-link" href={href} onClick={(event) => {
              event.preventDefault();
              onWikiNavigate(target);
            }}>{children}</a>
          );
        }
        if (href && /^https?:/i.test(href)) return <a {...rest} href={href} target="_blank" rel="noopener noreferrer nofollow">{children}</a>;
        if (href && /^mailto:/i.test(href)) return <a {...rest} href={href}>{children}</a>;
        // 页内锚点（含脚注引用/返回）：保留 data-footnote-* 与 id，往返定位才成立。
        if (href?.startsWith("#")) return <a {...rest} href={href}>{children}</a>;
        return <span>{children}</span>;
      },
      // 不加载外部图片（隐私与安全）：原 key 优先，再安全解码同一来源映射。
      img: ({ alt, src, ...rest }) => {
        void rest;
        const original = typeof src === "string" ? src : "";
        const decoded = safeDecodeURIComponent(original);
        const mapped = assets?.get(original) ?? (decoded !== null ? assets?.get(decoded) : undefined);
        // eslint-disable-next-line @next/next/no-img-element -- imported immutable assets are same-origin and already hashed
        if (mapped) return <img src={mapped} alt={alt ?? ""} loading="lazy" />;
        if (decoded === null) return <span className="img-blocked">（图片引用无效{alt ? `：${alt}` : ""}）</span>;
        return <span className="img-blocked">（图片未加载{alt ? `：${alt}` : ""}）</span>;
      },
      input: ({ checked, type, node }) => (type === "checkbox" ? <ReadingCheckbox key={`${source}:${node?.position?.start.offset ?? 0}`} initialChecked={Boolean(checked)} /> : null),
      mark: ({ children }) => <mark>{children}</mark>,
    };
  }, [assets, byLine, onWikiNavigate, source]);

  useEffect(() => {
    const el = ref.current;
    if (!el || !onPinClick) return;
    const handler = (e: Event) => {
      const t = (e.target as HTMLElement).closest<HTMLElement>("[data-pin]");
      if (t) onPinClick(Number(t.dataset.pin));
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Enter" || e.key === " ") {
        const t = (e.target as HTMLElement).closest<HTMLElement>("[data-pin]");
        if (t) {
          e.preventDefault();
          onPinClick(Number(t.dataset.pin));
        }
      }
    };
    el.addEventListener("click", handler);
    el.addEventListener("keydown", key);
    return () => {
      el.removeEventListener("click", handler);
      el.removeEventListener("keydown", key);
    };
  }, [onPinClick]);

  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    const update = () => {
      for (const block of root.querySelectorAll<HTMLElement>(".question-options")) {
        const options = Array.from(block.querySelectorAll<HTMLElement>(":scope > .question-option"));
        if (options.length !== 4) continue;
        const fontSize = Number.parseFloat(getComputedStyle(block).fontSize) || 16;
        const gap = Number.parseFloat(getComputedStyle(block).columnGap) || fontSize * 3;
        for (const option of options) {
          option.style.width = "max-content";
          option.style.maxWidth = "none";
          option.style.whiteSpace = "nowrap";
        }
        const widths = options.map((option) => option.scrollWidth);
        for (const option of options) {
          option.style.width = "";
          option.style.maxWidth = "";
          option.style.whiteSpace = "";
        }
        const available = block.clientWidth;
        block.dataset.columns =
          widths.reduce((sum, width) => sum + width, 0) + gap * 3 <= available
            ? "4"
            : Math.max(...widths) * 2 + gap <= available
              ? "2"
              : "1";
      }
    };
    const frame = requestAnimationFrame(update);
    const observer = new ResizeObserver(update);
    observer.observe(root);
    void document.fonts?.ready.then(update);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [rendered]);

  const remarkPlugins = useMemo(() => [remarkGfm, remarkEmptyTasks, [remarkMath, { singleDollarTextMath: true }], remarkGeneratedMath, remarkPins(mappedPins), remarkAnswerLabels, remarkQuestionBlocks, remarkMark, remarkCallout, remarkCjkEmphasis] as never, [mappedPins]);

  return (
    <div className="prose" ref={ref} lang="zh-CN">
      <ReactMarkdown remarkPlugins={remarkPlugins} rehypePlugins={[rehypeAnswerSlot, [rehypeSanitize, schema]]} components={components} skipHtml={false}>
        {rendered}
      </ReactMarkdown>
    </div>
  );
}
