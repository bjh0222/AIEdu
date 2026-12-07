import type { ReaderBook } from "./model";

export type BuiltExportFile = { path: string; bytes: Uint8Array };

function safeName(value: string): string {
  return value.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "-").replace(/\.+$/g, "").trim() || "Reader";
}

export function buildBookMarkdown(book: ReaderBook): string {
  const body = book.units
    .slice()
    .sort((a, b) => a.order - b.order)
    .map((unit) => unit.markdown.trim())
    .filter(Boolean)
    .join("\n\n");
  return `${body}\n`;
}

export function buildBookExport(book: ReaderBook): BuiltExportFile[] {
  return [{
    path: `${safeName(book.title)}.md`,
    bytes: new TextEncoder().encode(buildBookMarkdown(book)),
  }];
}
