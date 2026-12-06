import { Fragment, type ReactNode } from "react";
import type { ReaderSearchResult } from "../types";
import { ReaderIcon } from "./icons";
import { ReaderSheet } from "./ReaderSheet";

export interface SearchSheetProps {
  open: boolean;
  query: string;
  results: ReaderSearchResult[];
  onQueryChange: (query: string) => void;
  onSelect: (result: ReaderSearchResult) => void;
  onClose: () => void;
  className?: string;
}

function markedSnippet(snippet: string, query: string): ReactNode {
  const needle = query.trim();
  if (!needle) return snippet;
  const regex = new RegExp(`(${needle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "giu");
  return snippet.split(regex).map((part, index) =>
    part.toLocaleLowerCase("zh-CN") === needle.toLocaleLowerCase("zh-CN")
      ? <mark key={`${part}-${index}`}>{part}</mark>
      : <Fragment key={`${part}-${index}`}>{part}</Fragment>,
  );
}

export function SearchSheet({
  open,
  query,
  results,
  onQueryChange,
  onSelect,
  onClose,
  className = "",
}: SearchSheetProps) {
  return (
    <ReaderSheet open={open} title="搜索" onClose={onClose} className={className}>
      <div className="reader-search">
        <label className="reader-search-field">
          <ReaderIcon name="search" size={19} />
          <span className="reader-visually-hidden">搜索本书</span>
          <input
            data-reader-autofocus
            type="search"
            value={query}
            placeholder="搜索本书"
            autoComplete="off"
            onChange={(event) => onQueryChange(event.currentTarget.value)}
          />
          {query ? (
            <button type="button" className="reader-search-clear" aria-label="清空搜索" onClick={() => onQueryChange("")}>
              <ReaderIcon name="close" size={17} />
            </button>
          ) : null}
        </label>
        <div className="reader-search-summary" aria-live="polite">
          {query.trim() ? (results.length ? `${results.length} 条结果` : "没有找到结果") : "输入关键词搜索本书"}
        </div>
        {results.length ? (
          <ul className="reader-search-results">
            {results.map((result) => (
              <li key={result.id}>
                <button type="button" className="reader-search-result" onClick={() => onSelect(result)}>
                  <span className="reader-search-result-heading">{result.headingText}</span>
                  <span className="reader-search-result-snippet">{markedSnippet(result.snippet, query)}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </ReaderSheet>
  );
}
