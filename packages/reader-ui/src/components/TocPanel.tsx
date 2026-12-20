import { useEffect, useRef, type CSSProperties } from "react";
import type { ReaderDocumentChapter, ReaderHeading } from "../types";
import { ReaderPanel, ReaderSheet } from "./ReaderSheet";

export interface TocPanelProps {
  headings: ReaderHeading[];
  activeHeadingId?: string | null;
  onSelect: (heading: ReaderHeading) => void;
  onClose?: () => void;
  variant?: "panel" | "sheet";
  open?: boolean;
  className?: string;
  /** When supplied, the TOC spans the whole tutorial instead of one unit. */
  chapters?: ReaderDocumentChapter[];
  activeChapterId?: string | null;
  onSelectChapter?: (chapterId: string, headingId?: string) => void;
}

function TocList({
  headings,
  activeHeadingId,
  onSelect,
  chapters,
  activeChapterId,
  onSelectChapter,
}: Pick<TocPanelProps, "headings" | "activeHeadingId" | "onSelect" | "chapters" | "activeChapterId" | "onSelectChapter">) {
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const active = listRef.current?.querySelector<HTMLElement>("[aria-current='location']");
    active?.scrollIntoView({ block: "nearest" });
  }, [activeHeadingId, activeChapterId]);

  if (chapters && chapters.length > 1 && onSelectChapter) {
    return (
      <div ref={listRef} className="reader-toc-list reader-toc-book">
        {chapters.map((chapter) => {
          const chapterActive = chapter.id === activeChapterId;
          const chapterHeadings = (chapter.headings ?? []).filter((heading, index) =>
            !(index === 0 && heading.level === 1 && heading.text.trim() === chapter.title.trim()),
          );
          return (
            <section key={chapter.id} className="reader-toc-chapter" data-active={chapterActive ? "true" : "false"}>
              <button
                type="button"
                className="reader-toc-chapter-title"
                aria-current={chapterActive ? "location" : undefined}
                onClick={() => onSelectChapter(chapter.id)}
              >
                <span>{chapter.title || "未命名章节"}</span>
              </button>
              {chapterHeadings.length ? (
                <div className="reader-toc-chapter-sections">
                  {chapterHeadings.map((heading) => {
                    const active = chapterActive && heading.id === activeHeadingId;
                    return (
                      <button
                        key={`${chapter.id}:${heading.id}`}
                        type="button"
                        className="reader-toc-item"
                        data-active={active ? "true" : "false"}
                        aria-current={active ? "location" : undefined}
                        style={{ "--reader-toc-depth": Math.max(0, Math.min(4, heading.level - 1)) } as CSSProperties}
                        onClick={() => onSelectChapter(chapter.id, heading.id)}
                      >
                        <span>{heading.text}</span>
                      </button>
                    );
                  })}
                </div>
              ) : null}
            </section>
          );
        })}
      </div>
    );
  }

  if (headings.length === 0) {
    return <p className="reader-empty-line">暂无目录</p>;
  }

  return (
    <div ref={listRef} className="reader-toc-list">
      {headings.map((heading) => {
        const active = heading.id === activeHeadingId;
        return (
          <button
            key={heading.id}
            type="button"
            className="reader-toc-item"
            data-active={active ? "true" : "false"}
            aria-current={active ? "location" : undefined}
            style={{ "--reader-toc-depth": Math.max(0, Math.min(4, heading.level - 1)) } as CSSProperties}
            onClick={() => onSelect(heading)}
          >
            <span>{heading.text}</span>
          </button>
        );
      })}
    </div>
  );
}

export function TocPanel({
  headings,
  activeHeadingId,
  onSelect,
  onClose,
  variant = "panel",
  open = true,
  className = "",
  chapters,
  activeChapterId,
  onSelectChapter,
}: TocPanelProps) {
  const content = (
    <TocList
      headings={headings}
      activeHeadingId={activeHeadingId}
      onSelect={onSelect}
      chapters={chapters}
      activeChapterId={activeChapterId}
      onSelectChapter={onSelectChapter}
    />
  );
  if (variant === "sheet") {
    return (
      <ReaderSheet open={open} title="目录" onClose={onClose ?? (() => undefined)} className={className}>
        {content}
      </ReaderSheet>
    );
  }
  return (
    <ReaderPanel title="目录" onClose={onClose} className={className}>
      {content}
    </ReaderPanel>
  );
}
