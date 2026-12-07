import { useEffect, useRef, type CSSProperties } from "react";
import type { ReaderHeading } from "../types";
import { ReaderPanel, ReaderSheet } from "./ReaderSheet";

export interface TocPanelProps {
  headings: ReaderHeading[];
  activeHeadingId?: string | null;
  onSelect: (heading: ReaderHeading) => void;
  onClose?: () => void;
  variant?: "panel" | "sheet";
  open?: boolean;
  className?: string;
}

function TocList({
  headings,
  activeHeadingId,
  onSelect,
}: Pick<TocPanelProps, "headings" | "activeHeadingId" | "onSelect">) {
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const active = listRef.current?.querySelector<HTMLElement>("[aria-current='location']");
    active?.scrollIntoView({ block: "nearest" });
  }, [activeHeadingId]);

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
}: TocPanelProps) {
  const content = <TocList headings={headings} activeHeadingId={activeHeadingId} onSelect={onSelect} />;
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
