import {
  Children,
  isValidElement,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeKatex from "rehype-katex";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import {
  isSafeRelativeAssetPath,
  isSafeResolvedAssetUrl,
  normalizeReaderDisplayText,
  slugifyHeading,
} from "../core";
import type { ReaderMermaidRenderer } from "../types";
import { normalizeReaderMarkdown } from "../markdown";

type MdNode = {
  type: string;
  value?: string;
  depth?: number;
  children?: MdNode[];
  data?: {
    hName?: string;
    hProperties?: Record<string, unknown>;
  };
};

type MdTree = MdNode & { children?: MdNode[] };

export interface MarkdownContentProps {
  markdown: string;
  resolveAssetUrl?: (source: string) => string | undefined | null;
  onExternalLink?: (href: string) => void;
  mermaidRenderer?: ReaderMermaidRenderer;
  answersOpenByDefault?: boolean;
  highlightQuery?: string;
  className?: string;
  ariaLabel?: string;
}

const answerHeading = /^(?:参考)?答案(?:\s*与?\s*解析)?$/u;

const sanitizeSchema = {
  ...defaultSchema,
  tagNames: [
    ...(defaultSchema.tagNames ?? []),
    "details",
    "summary",
    "figure",
    "figcaption",
    "mark",
  ],
  attributes: {
    ...defaultSchema.attributes,
    "*": [
      ...(defaultSchema.attributes?.["*"] ?? []),
      "id",
      "className",
      "data-reader-heading",
      "data-reader-heading-id",
      "data-footnote-ref",
      "data-footnote-backref",
      "data-footnotes",
    ],
    a: [...(defaultSchema.attributes?.a ?? []), "target", "rel", "href"],
    code: [...(defaultSchema.attributes?.code ?? []), ["className", /^language-/]],
    details: ["open", "id", "className"],
    summary: ["className"],
    span: [...(defaultSchema.attributes?.span ?? []), ["className", /^(?:math|katex)/]],
    mark: ["className"],
    input: ["type", "checked", "disabled"],
    section: ["className", "data-footnotes"],
    li: ["id", "className"],
    sup: ["id", "className"],
  },
};

function walk(node: MdNode, visitNode: (node: MdNode) => void) {
  visitNode(node);
  if (node.type === "code" || node.type === "inlineCode") return;
  node.children?.forEach((child) => walk(child, visitNode));
}

function remarkReaderCompatibility() {
  return (tree: MdTree) => {
    const visit = (node: MdNode) => {
      if (node.type === "code" || node.type === "inlineCode" || node.type === "html") return;
      if ((node.type === "inlineMath" || node.type === "math") && typeof node.value === "string") {
        node.value = normalizeReaderDisplayText(node.value);
      }
      const hChildren = (node.data as { hChildren?: Array<{ type?: string; value?: string }> } | undefined)?.hChildren;
      if (Array.isArray(hChildren)) {
        for (const child of hChildren) {
          if (child?.type === "text" && typeof child.value === "string") {
            child.value = normalizeReaderDisplayText(child.value);
          }
        }
      }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

/** Promote standalone bare TeX environments emitted without math delimiters. */
function remarkBareEnvironments() {
  return (tree: MdTree) => {
    const replace = (nodes: MdNode[]): MdNode[] => {
      const output: MdNode[] = [];
      for (const node of nodes) {
        if (node.type === "text" && typeof node.value === "string") {
          const value = node.value;
          const pattern = /\\begin\{([A-Za-z*]+)\}[\s\S]*?\\end\{\1\}/g;
          let cursor = 0;
          let match: RegExpExecArray | null;
          let changed = false;
          while ((match = pattern.exec(value))) {
            if (match.index > cursor) {
              const before = value.slice(cursor, match.index);
              if (before) output.push({ type: "text", value: before });
            }
            output.push({ type: "math", value: match[0] });
            cursor = match.index + match[0].length;
            changed = true;
          }
          if (changed) {
            if (cursor < value.length) output.push({ type: "text", value: value.slice(cursor) });
            continue;
          }
        }
        if (node.type === "paragraph" && node.children?.length === 1) {
          const only = node.children[0];
          if (only.type === "text" && /^\\begin\{([A-Za-z*]+)\}[\s\S]*\\end\{\1\}$/.test((only.value ?? "").trim())) {
            output.push({ type: "math", value: (only.value ?? "").trim() });
            continue;
          }
        }
        if (node.children) node.children = replace(node.children);
        output.push(node);
      }
      return output;
    };
    tree.children = replace(tree.children ?? []);
  };
}

function textFromNode(node: MdNode): string {
  if (typeof node.value === "string") return node.value;
  return (node.children ?? []).map(textFromNode).join("");
}

/** Give top-level numbered prompts a stable visual boundary without mutating source Markdown. */
function remarkReaderQuestionSpacing() {
  return (tree: MdTree) => {
    let inAnswers = false;
    let inQuestion = false;
    for (const node of tree.children ?? []) {
      if (node.type === "heading") {
        const heading = textFromNode(node).trim();
        if (heading === "参考答案") {
          inAnswers = true;
        } else if ((node.depth ?? 7) <= 2) {
          // A merged export concatenates units; a new top-level section ends the previous answer region.
          inAnswers = false;
        }
        inQuestion = false;
      }
      if (inAnswers || node.type !== "paragraph") continue;
      const first = node.children?.[0];
      const start = first?.type === "strong" ? textFromNode(first).trim() : "";
      const text = textFromNode(node).trimStart();
      const startsQuestion = /^\d+[.、]$/.test(start) || /^\d+[.、]\s/.test(text);
      if (startsQuestion) inQuestion = true;
      if (!inQuestion) continue;
      node.data = {
        ...node.data,
        hProperties: {
          ...node.data?.hProperties,
          className: ["reader-question", ...(startsQuestion ? ["reader-question-start"] : [])],
        },
      };
    }
  };
}

function remarkHeadingIds() {
  return (tree: MdTree) => {
    const seen = new Map<string, number>();
    walk(tree, (node) => {
      if (node.type !== "heading" || typeof node.depth !== "number") return;
      const text = (node.children ?? [])
        .filter((child) => child.type === "text" || child.type === "inlineCode")
        .map((child) => child.value ?? "")
        .join("")
        .trim();
      if (!text) return;
      const base = slugifyHeading(text);
      const ordinal = (seen.get(base) ?? 0) + 1;
      seen.set(base, ordinal);
      const id = ordinal === 1 ? base : `${base}-${ordinal}`;
      node.data = {
        ...node.data,
        hProperties: {
          ...node.data?.hProperties,
          id,
          "data-reader-heading": "true",
          "data-reader-heading-id": id,
        },
      };
    });
  };
}

function remarkAnswerDisclosures(options: { openByDefault?: boolean } = {}) {
  return (tree: MdTree) => {
    const source = tree.children ?? [];
    const output: MdNode[] = [];
    for (let index = 0; index < source.length; index += 1) {
      const node = source[index];
      const headingText = node.type === "heading"
        ? (node.children ?? []).map((child) => child.value ?? "").join("").trim()
        : "";
      if (!answerHeading.test(headingText)) {
        output.push(node);
        continue;
      }
      const level = node.depth ?? 6;
      let end = index + 1;
      while (end < source.length) {
        const candidate = source[end];
        if (candidate.type === "heading" && (candidate.depth ?? 6) <= level) break;
        end += 1;
      }
      const id = typeof node.data?.hProperties?.id === "string" ? node.data.hProperties.id : undefined;
      const summary: MdNode = {
        type: "paragraph",
        children: node.children ?? [],
        data: {
          hName: "summary",
          hProperties: { className: "reader-answer-summary" },
        },
      };
      const details: MdNode = {
        type: "blockquote",
        children: [summary, ...source.slice(index + 1, end)],
        data: {
          hName: "details",
          hProperties: {
            className: "reader-answer reader-answer-separated",
            "data-reader-heading": "true",
            ...(id ? { "data-reader-heading-id": id } : {}),
            ...(id ? { id } : {}),
            ...(options.openByDefault ? { open: true } : {}),
          },
        },
      };
      output.push(details);
      index = end - 1;
    }
    tree.children = output;
  };
}

function splitHighlightedText(value: string, query: string, remaining: number): MdNode[] {
  if (!value || remaining <= 0) return [{ type: "text", value }];
  const regex = new RegExp(query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "giu");
  const matches = Array.from(value.matchAll(regex)).slice(0, remaining);
  if (matches.length === 0) return [{ type: "text", value }];
  const output: MdNode[] = [];
  let cursor = 0;
  for (const match of matches) {
    const index = match.index ?? 0;
    if (index > cursor) output.push({ type: "text", value: value.slice(cursor, index) });
    output.push({
      type: "strong",
      children: [{ type: "text", value: match[0] }],
      data: { hName: "mark", hProperties: { className: "reader-search-hit" } },
    });
    cursor = index + match[0].length;
  }
  if (cursor < value.length) output.push({ type: "text", value: value.slice(cursor) });
  return output;
}

function remarkSearchHighlight(rawQuery: string) {
  return (tree: MdTree) => {
    const query = rawQuery.trim();
    if (!query) return;
    let count = 0;
    const rewrite = (node: MdNode) => {
      if (count >= 300) return;
      if (node.type === "code" || node.type === "inlineCode" || node.type === "html") return;
      if (!node.children) return;
      const next: MdNode[] = [];
      for (const child of node.children) {
        if (child.type === "text" && child.value) {
          const parts = splitHighlightedText(child.value, query, 300 - count);
          count += parts.filter((part) => part.type === "strong").length;
          next.push(...parts);
        } else {
          rewrite(child);
          next.push(child);
        }
      }
      node.children = next;
    };
    rewrite(tree);
  };
}

function nodeText(value: ReactNode): string {
  if (typeof value === "string" || typeof value === "number") return String(value);
  if (Array.isArray(value)) return value.map(nodeText).join("");
  if (isValidElement<{ children?: ReactNode }>(value)) return nodeText(value.props.children);
  return "";
}

function SafeImage({
  source,
  alt,
  resolveAssetUrl,
}: {
  source: string | undefined;
  alt: string;
  resolveAssetUrl?: MarkdownContentProps["resolveAssetUrl"];
}) {
  const [failed, setFailed] = useState(false);
  const resolved = useMemo(() => {
    if (!source || !isSafeRelativeAssetPath(source)) return null;
    const candidate = resolveAssetUrl?.(source);
    if (!candidate || !isSafeResolvedAssetUrl(candidate)) return null;
    return candidate;
  }, [resolveAssetUrl, source]);

  if (!resolved || failed) {
    return (
      <span className="reader-image-missing" role="img" aria-label={alt ? `图片缺失：${alt}` : "图片缺失"}>
        图片缺失
      </span>
    );
  }

  return (
    <img
      src={resolved}
      alt={alt}
      loading="lazy"
      decoding="async"
      draggable={false}
      onError={() => setFailed(true)}
    />
  );
}

function SafeMermaid({
  source,
  renderer,
}: {
  source: string;
  renderer?: ReaderMermaidRenderer;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(!renderer);
  const [result, setResult] = useState<ReactNode>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!renderer || visible) return;
    const host = hostRef.current;
    if (!host || typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "240px 0px" },
    );
    observer.observe(host);
    return () => observer.disconnect();
  }, [renderer, visible]);

  useEffect(() => {
    if (!renderer || !visible) return;
    let cancelled = false;
    setFailed(false);
    void Promise.resolve(renderer(source))
      .then((rendered) => {
        if (!cancelled) setResult(rendered);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [renderer, source, visible]);

  return (
    <div ref={hostRef} className="reader-mermaid" aria-label="Mermaid 图表">
      {result ? result : (
        <details className="reader-mermaid-fallback" open={failed ? true : undefined}>
          <summary>{failed ? "图表无法显示" : "图表"}</summary>
          <pre>{source}</pre>
        </details>
      )}
    </div>
  );
}

function codeInfo(children: ReactNode): { className: string; source: string } | null {
  const child = Children.toArray(children)[0];
  if (!isValidElement<{ className?: string; children?: ReactNode }>(child)) return null;
  return {
    className: child.props.className ?? "",
    source: nodeText(child.props.children).replace(/\n$/, ""),
  };
}

export function MarkdownContent({
  markdown,
  resolveAssetUrl,
  onExternalLink,
  mermaidRenderer,
  answersOpenByDefault = false,
  highlightQuery = "",
  className = "",
  ariaLabel = "正文",
}: MarkdownContentProps) {
  const components = useMemo<Components>(() => ({
    pre: ({ children, node: _node, ...props }) => {
      const info = codeInfo(children);
      if (info?.className.split(/\s+/).includes("language-mermaid")) {
        return <SafeMermaid source={info.source} renderer={mermaidRenderer} />;
      }
      return <pre {...props}>{children}</pre>;
    },
    code: ({ children, node: _node, ...props }) => <code {...props}>{children}</code>,
    img: ({ src, alt, node: _node, ...props }) => (
      <SafeImage
        source={typeof src === "string" ? src : undefined}
        alt={alt ?? ""}
        resolveAssetUrl={resolveAssetUrl}
      />
    ),
    a: ({ href, children, node: _node, ...props }) => {
      if (!href) return <span>{children}</span>;
      if (href.startsWith("#")) {
        return (
          <a
            {...props}
            href={href}
            onClick={(event) => {
              const root = event.currentTarget.closest<HTMLElement>(".reader-prose");
              if (!root) return;
              let decoded = href.slice(1);
              try {
                decoded = decodeURIComponent(decoded);
              } catch {
                return;
              }
              const ids = new Set([decoded, `user-content-${decoded}`]);
              const byId = Array.from(root.querySelectorAll<HTMLElement>("[id]")).find((element) => ids.has(element.id));
              const byHeading = Array.from(root.querySelectorAll<HTMLElement>("[data-reader-heading-id]"))
                .find((element) => element.dataset.readerHeadingId === decoded);
              const target = byHeading ?? byId;
              if (!target) return;
              event.preventDefault();
              target.scrollIntoView({
                block: "start",
                behavior: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
              });
            }}
          >
            {children}
          </a>
        );
      }
      const external = /^(?:https?:\/\/|mailto:)/i.test(href);
      if (!external) return <span>{children}</span>;
      return (
        <a
          {...props}
          href={href}
          target="_blank"
          rel="noopener noreferrer nofollow"
          onClick={(event) => {
            if (!onExternalLink) return;
            event.preventDefault();
            onExternalLink(href);
          }}
        >
          {children}
        </a>
      );
    },
    table: ({ children, node: _node, ...props }) => (
      <div className="reader-table-wrap">
        <table {...props}>{children}</table>
      </div>
    ),
    input: ({ checked, type, node: _node, ...props }) => (
      type === "checkbox"
        ? <input {...props} type="checkbox" checked={Boolean(checked)} readOnly />
        : null
    ),
  }), [mermaidRenderer, onExternalLink, resolveAssetUrl]);

  const remarkPlugins = useMemo(
    () => [
      remarkGfm,
      remarkBareEnvironments,
      [remarkMath, { singleDollarTextMath: true }],
      remarkReaderCompatibility,
      remarkReaderQuestionSpacing,
      remarkHeadingIds,
      [remarkAnswerDisclosures, { openByDefault: answersOpenByDefault }],
      [remarkSearchHighlight, highlightQuery],
    ] as never,
    [answersOpenByDefault, highlightQuery],
  );

  return (
    <div className={`reader-prose ${className}`.trim()} lang="zh-CN" aria-label={ariaLabel}>
      <ReactMarkdown
        remarkPlugins={remarkPlugins}
        rehypePlugins={[ [rehypeSanitize, sanitizeSchema], rehypeKatex ] as never}
        components={components}
        skipHtml
      >
        {normalizeReaderMarkdown(markdown)}
      </ReactMarkdown>
    </div>
  );
}
