import { progressPercent, relativeDateLabel } from "../core";
import type { ReaderBookmark, ReaderBookmarkDraft } from "../types";
import { ReaderPanel, ReaderSheet } from "./ReaderSheet";
import { ReaderIcon } from "./icons";

export interface BookmarksSheetProps {
  open?: boolean;
  variant?: "panel" | "sheet";
  bookmarks: ReaderBookmark[];
  onSelect: (bookmark: ReaderBookmark) => void;
  onRemove?: (bookmark: ReaderBookmark) => void;
  onAddCurrent?: (draft?: ReaderBookmarkDraft) => void;
  onClose?: () => void;
  currentDraft?: ReaderBookmarkDraft;
  className?: string;
}

function BookmarksContent({
  bookmarks,
  onSelect,
  onRemove,
  onAddCurrent,
  currentDraft,
}: Pick<BookmarksSheetProps, "bookmarks" | "onSelect" | "onRemove" | "onAddCurrent" | "currentDraft">) {
  return (
    <div className="reader-bookmarks">
      {onAddCurrent ? (
        <button
          type="button"
          className="reader-primary-button reader-add-bookmark"
          onClick={() => onAddCurrent(currentDraft)}
        >
          <ReaderIcon name="bookmark" size={18} />
          添加当前书签
        </button>
      ) : null}
      {bookmarks.length === 0 ? (
        <p className="reader-empty-line">暂无书签</p>
      ) : (
        <ul className="reader-bookmark-list">
          {bookmarks.map((bookmark) => (
            <li key={bookmark.id} className="reader-bookmark-item">
              <button type="button" className="reader-bookmark-open" onClick={() => onSelect(bookmark)}>
                <span className="reader-bookmark-title">{bookmark.label}</span>
                {bookmark.excerpt ? <span className="reader-bookmark-excerpt">{bookmark.excerpt}</span> : null}
                <span className="reader-bookmark-meta">
                  <span>{progressPercent(bookmark.progress)}%</span>
                  {relativeDateLabel(bookmark.createdAt) ? <span>{relativeDateLabel(bookmark.createdAt)}</span> : null}
                </span>
              </button>
              {onRemove ? (
                <button
                  type="button"
                  className="reader-icon-button reader-bookmark-remove"
                  onClick={() => onRemove(bookmark)}
                  aria-label={`删除书签：${bookmark.label}`}
                >
                  <ReaderIcon name="trash" size={18} />
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function BookmarksSheet({
  open = true,
  variant = "sheet",
  bookmarks,
  onSelect,
  onRemove,
  onAddCurrent,
  onClose,
  currentDraft,
  className = "",
}: BookmarksSheetProps) {
  const content = (
    <BookmarksContent
      bookmarks={bookmarks}
      onSelect={onSelect}
      onRemove={onRemove}
      onAddCurrent={onAddCurrent}
      currentDraft={currentDraft}
    />
  );
  if (variant === "panel") {
    return (
      <ReaderPanel title="书签" onClose={onClose} className={className}>
        {content}
      </ReaderPanel>
    );
  }
  return (
    <ReaderSheet open={open} title="书签" onClose={onClose ?? (() => undefined)} className={className}>
      {content}
    </ReaderSheet>
  );
}
