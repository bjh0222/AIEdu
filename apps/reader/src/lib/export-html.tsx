import { renderToStaticMarkup } from "react-dom/server";
import katexCss from "katex/dist/katex.min.css?raw";
import { MarkdownContent } from "@aiedu/reader-ui";
import type { ReaderBook } from "./model";

function dataUrl(mime: string, bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunk) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunk));
  }
  return `data:${mime || "application/octet-stream"};base64,${btoa(binary)}`;
}

function embedAssets(markdown: string, book: ReaderBook): string {
  const byPath = new Map(book.assets.map((asset) => [asset.path.replace(/\\/g, "/").replace(/^\.\//, ""), asset]));
  return markdown.replace(/(!\[[^\]]*\]\()([^) \t]+)(\s+["'][^"']*["'])?\)/g, (whole, open: string, href: string, title = "") => {
    if (/^(?:[a-z]+:|#|\/)/i.test(href)) return whole;
    let decoded = href;
    try { decoded = decodeURIComponent(href); } catch { return whole; }
    const normalized = decoded.replace(/^\.\//, "").replace(/\\/g, "/");
    const asset = byPath.get(normalized);
    return asset ? `${open}${dataUrl(asset.mime, asset.bytes)}${title})` : whole;
  });
}

const PRINT_CSS = `${katexCss}\n
:root{font-family:"Noto Serif SC","Source Han Serif SC","Songti SC",serif;color:#1d2428;background:#fff;font-size:12pt;line-height:1.72}
*{box-sizing:border-box}body{margin:0;background:#fff}.reader-prose{max-width:none;margin:0;color:#1d2428}
.reader-prose h1,.reader-prose h2,.reader-prose h3,.reader-prose h4{font-family:"Noto Sans SC","Source Han Sans SC",sans-serif;break-after:avoid;line-height:1.35;margin:1.2em 0 .55em}
.reader-prose h1{font-size:2em;margin-top:0}.reader-prose h2{font-size:1.5em}.reader-prose h3{font-size:1.22em}
.reader-prose p{margin:0 0 .82em}.reader-prose ul,.reader-prose ol{padding-inline-start:1.4em}
.reader-prose blockquote{margin:1em 0;padding:.35em 0 .35em 1em;border-left:3px solid #9aa7b1;color:#48545d}
.reader-prose code,.reader-prose pre{font-family:Consolas,"Liberation Mono",monospace}
.reader-prose code{padding:.08em .25em;background:#eef2f5;border-radius:3px}.reader-prose pre{padding:10px 12px;overflow:visible;white-space:pre-wrap;border:1px solid #d8e0e6;border-radius:6px;background:#f7f9fa}
.reader-prose pre code{padding:0;background:transparent}.reader-prose table{width:100%;border-collapse:collapse;font-size:.9em;break-inside:auto}.reader-prose th,.reader-prose td{padding:6px 8px;border:1px solid #d8e0e6;vertical-align:top}.reader-prose tr{break-inside:avoid}
.reader-prose img{max-width:100%;height:auto;display:block;margin:1em auto}.reader-prose a{color:#086ab8;text-decoration:none}
.reader-prose .katex{font-size:1.03em}.reader-prose .katex-display{overflow:visible;page-break-inside:avoid}.reader-prose .katex-error{color:#a40000}
.reader-answer-summary{cursor:default}.reader-prose details{break-inside:avoid}.reader-prose summary{font-weight:650}
@page{size:A4;margin:16mm 15mm 18mm}@media print{body{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
`;

export function buildBookHtml(book: ReaderBook): { html: string; title: string } {
  const units = book.units.slice().sort((a, b) => a.order - b.order);
  const body = units.map((unit) => renderToStaticMarkup(
    <MarkdownContent markdown={embedAssets(unit.markdown, book)} answersOpenByDefault />,
  )).join("\n<section class=\"reader-export-separator\"></section>\n");
  const title = book.title.replace(/[<>&"]/g, (char) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", "\"": "&quot;" }[char] ?? char));
  return {
    title: book.title,
    html: `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title><style>${PRINT_CSS}</style></head><body><main>${body}</main></body></html>`,
  };
}
