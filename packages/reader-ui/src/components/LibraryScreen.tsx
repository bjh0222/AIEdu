import { useMemo, useState } from "react";
import { progressPercent, relativeDateLabel } from "../core";
import type { LibraryItem, ReaderMaterialItem, ReaderTheme } from "../types";
import { READER_BRAND_ICON_URL, READER_BRAND_NAME } from "../brand";
import { ReaderIcon } from "./icons";

export interface LibraryScreenProps {
  items: LibraryItem[];
  recent?: LibraryItem[];
  search?: string;
  defaultSearch?: string;
  onSearchChange?: (value: string) => void;
  onOpen: (item: LibraryItem) => void;
  onImport?: () => void;
  onImportFolder?: () => void;
  onExport?: (item: LibraryItem) => void;
  onRemove?: (item: LibraryItem) => void;
  onSettings?: () => void;
  onSync?: () => void;
  syncLabel?: string;
  materials?: ReaderMaterialItem[];
  onMaterialOpen?: (item: ReaderMaterialItem) => void;
  busy?: boolean;
  message?: string;
  theme?: ReaderTheme;
  className?: string;
  ariaLabel?: string;
}

function statusLabel(item: LibraryItem): string {
  if (item.status === "draft") return "草稿";
  if (item.status === "missing") return "文件缺失";
  if (item.status === "error") return "无法读取";
  return "";
}

function matchesSearch(item: LibraryItem, query: string): boolean {
  const needle = query.trim().toLocaleLowerCase("zh-CN");
  if (!needle) return true;
  return [item.title, item.subtitle, item.excerpt, item.versionLabel]
    .filter(Boolean)
    .some((value) => String(value).toLocaleLowerCase("zh-CN").includes(needle));
}

function BookMark({ title }: { title: string }) {
  const initial = Array.from(title.trim())[0] ?? "书";
  return <span className="reader-book-mark" aria-hidden="true">{initial}</span>;
}

function LibraryRow({ item, onOpen, onExport, onRemove }: {
  item: LibraryItem;
  onOpen: (item: LibraryItem) => void;
  onExport?: (item: LibraryItem) => void;
  onRemove?: (item: LibraryItem) => void;
}) {
  const status = statusLabel(item);
  const date = relativeDateLabel(item.lastOpenedAt ?? item.updatedAt);
  return (
    <article className="reader-library-row">
      <BookMark title={item.title} />
      <button type="button" className="reader-library-row-main" onClick={() => onOpen(item)}>
        <span className="reader-library-title-line">
          <strong>{item.title}</strong>
          {status ? <span className="reader-status-label" data-tone={item.status}>{status}</span> : null}
        </span>
        {item.subtitle ? <span className="reader-library-subtitle">{item.subtitle}</span> : null}
        {item.excerpt ? <span className="reader-library-excerpt">{item.excerpt}</span> : null}
        <span className="reader-library-meta">
          {item.versionLabel ? <span>{item.versionLabel}</span> : null}
          {typeof item.progress === "number" ? <span>{progressPercent(item.progress)}%</span> : null}
          {date ? <span>{date}</span> : null}
        </span>
      </button>
      <div className="reader-library-actions">
        <button type="button" className="reader-small-button" onClick={() => onOpen(item)}>阅读</button>
        {onExport ? (
          <button type="button" className="reader-icon-button" onClick={() => onExport(item)} aria-label={`导出 Markdown：${item.title}`}>
            <ReaderIcon name="download" size={18} />
          </button>
        ) : null}
        {onRemove ? (
          <button type="button" className="reader-icon-button reader-danger-button" onClick={() => onRemove(item)} aria-label={`移除：${item.title}`}>
            <ReaderIcon name="trash" size={18} />
          </button>
        ) : null}
      </div>
    </article>
  );
}

export function LibraryScreen({
  items,
  recent,
  search,
  defaultSearch = "",
  onSearchChange,
  onOpen,
  onImport,
  onImportFolder,
  onExport,
  onRemove,
  onSettings,
  onSync,
  syncLabel,
  materials = [],
  onMaterialOpen,
  busy = false,
  message,
  theme = "paper",
  className = "",
  ariaLabel = "书架",
}: LibraryScreenProps) {
  const [internalSearch, setInternalSearch] = useState(defaultSearch);
  const searchValue = search ?? internalSearch;
  const filtered = useMemo(() => items.filter((item) => matchesSearch(item, searchValue)), [items, searchValue]);
  const recentItems = useMemo(() => {
    if (recent) return recent;
    return [...items]
      .filter((item) => item.lastOpenedAt !== undefined || (item.progress ?? 0) > 0)
      .sort((a, b) => {
        const at = typeof a.lastOpenedAt === "number" ? a.lastOpenedAt : Date.parse(String(a.lastOpenedAt ?? 0));
        const bt = typeof b.lastOpenedAt === "number" ? b.lastOpenedAt : Date.parse(String(b.lastOpenedAt ?? 0));
        return (Number.isFinite(bt) ? bt : 0) - (Number.isFinite(at) ? at : 0);
      })
      .slice(0, 3);
  }, [items, recent]);
  const continueItem = recentItems[0];
  const searching = Boolean(searchValue.trim());

  const updateSearch = (value: string) => {
    if (search === undefined) setInternalSearch(value);
    onSearchChange?.(value);
  };

  return (
    <div className={`aiedu-reader reader-library ${className}`.trim()} data-theme={theme} aria-label={ariaLabel}>
      <header className="reader-library-header">
        <div className="reader-library-header-inner">
          <div className="reader-library-brand">
            <img className="reader-library-brand-mark" src={READER_BRAND_ICON_URL} alt="" draggable={false} />
            <h1>{READER_BRAND_NAME}</h1>
          </div>
          <div className="reader-library-tools">
            <label className="reader-library-search">
              <ReaderIcon name="search" size={19} />
              <span className="reader-visually-hidden">搜索教程</span>
              <input
                type="search"
                value={searchValue}
                placeholder="搜索"
                autoComplete="off"
                onChange={(event) => updateSearch(event.currentTarget.value)}
              />
              {searchValue ? (
                <button type="button" aria-label="清空搜索" onClick={() => updateSearch("")}>
                  <ReaderIcon name="close" size={17} />
                </button>
              ) : null}
            </label>
            {onSync ? (
              <button type="button" className="reader-icon-button reader-sync-button" onClick={onSync} aria-label={syncLabel ?? "同步"} title={syncLabel ?? "同步"}>
                <ReaderIcon name="sync" />
              </button>
            ) : null}
            {onImport ? (
              <button
                type="button"
                className="reader-primary-button reader-import-button"
                onClick={onImport}
                disabled={busy}
                aria-label={busy ? "正在导入，Markdown 导入暂不可用" : "导入 Markdown"}
                aria-busy={busy || undefined}
                data-busy={busy ? "true" : "false"}
                title={busy ? "正在导入，Markdown 导入暂不可用" : "导入 Markdown"}
              >
                <ReaderIcon
                  name={busy ? "sync" : "upload"}
                  size={18}
                  className={busy ? "reader-import-spinner" : undefined}
                />
                <span className="reader-import-button-label">{busy ? "正在导入" : "导入 Markdown"}</span>
              </button>
            ) : null}
            {onImportFolder ? (
              <button
                type="button"
                className="reader-icon-button"
                onClick={onImportFolder}
                disabled={busy}
                aria-label={busy ? "正在导入，文件夹导入暂不可用" : "导入文件夹"}
                aria-busy={busy || undefined}
                data-busy={busy ? "true" : "false"}
                title={busy ? "正在导入，文件夹导入暂不可用" : "导入文件夹"}
              >
                <ReaderIcon name="folder" />
              </button>
            ) : null}
            {onSettings ? (
              <button type="button" className="reader-icon-button" onClick={onSettings} aria-label="设置">
                <ReaderIcon name="settings" />
              </button>
            ) : null}
          </div>
        </div>
        {busy ? (
          <div className="reader-library-message reader-library-message-busy" role="status">正在导入，请稍候…</div>
        ) : message ? (
          <div className="reader-library-message" role="status">{message}</div>
        ) : null}
      </header>

      <main className="reader-library-main">
        {items.length === 0 ? (
          <section className="reader-library-empty">
            <ReaderIcon name="book" size={34} />
            <h2>书架为空</h2>
            {onSync ? (
              <button type="button" className="reader-icon-button reader-sync-button" onClick={onSync} aria-label={syncLabel ?? "同步"} title={syncLabel ?? "同步"}>
                <ReaderIcon name="sync" />
              </button>
            ) : null}
            {onImport ? (
              <button
                type="button"
                className="reader-primary-button"
                onClick={onImport}
                disabled={busy}
                aria-label={busy ? "正在导入，Markdown 导入暂不可用" : "导入 Markdown"}
                aria-busy={busy || undefined}
              >
                <ReaderIcon name={busy ? "sync" : "upload"} size={18} className={busy ? "reader-import-spinner" : undefined} />
                {busy ? "正在导入" : "导入 Markdown"}
              </button>
            ) : null}
            {onImportFolder ? (
              <button
                type="button"
                className="reader-quiet-button"
                onClick={onImportFolder}
                disabled={busy}
                aria-label={busy ? "正在导入，文件夹导入暂不可用" : "导入文件夹"}
                aria-busy={busy || undefined}
              >
                <ReaderIcon name="folder" size={18} />
                {busy ? "暂不可用" : "导入文件夹"}
              </button>
            ) : null}
          </section>
        ) : (
          <>
            {!searching && continueItem ? (
              <section className="reader-continue-section" aria-labelledby="reader-continue-title">
                <h2 id="reader-continue-title">继续阅读</h2>
                <button type="button" className="reader-continue-card" onClick={() => onOpen(continueItem)}>
                  <span className="reader-continue-copy">
                    <span className="reader-continue-kicker">{continueItem.subtitle ?? (statusLabel(continueItem) || "继续阅读")}</span>
                    <strong>{continueItem.title}</strong>
                    <span className="reader-continue-progress">
                      {continueItem.versionLabel ? <span>{continueItem.versionLabel}</span> : null}
                      <span>{progressPercent(continueItem.progress)}%</span>
                    </span>
                  </span>
                  <span className="reader-continue-arrow" aria-hidden="true"><ReaderIcon name="chevron-right" size={22} /></span>
                </button>
              </section>
            ) : null}

            {!searching && materials.length > 0 ? (
              <section className="reader-materials-section" aria-labelledby="reader-materials-title">
                <div className="reader-section-heading"><h2 id="reader-materials-title">资料</h2><span>{materials.length}</span></div>
                <div className="reader-material-list">
                  {materials.map((material) => (
                    <button key={material.id} type="button" className="reader-material-row" onClick={() => onMaterialOpen?.(material)}>
                      <ReaderIcon name="folder" size={20} />
                      <span><strong>{material.title}</strong><small>{material.subtitle}</small></span>
                      {material.integrity ? <span className="reader-material-integrity" data-integrity={material.integrity}>{material.integrity === "verified" ? "已校验" : material.integrity === "unavailable" ? "离线缓存" : "未验证"}</span> : null}
                    </button>
                  ))}
                </div>
              </section>
            ) : null}
            {!searching && recentItems.length > 1 ? (
              <section className="reader-recent-section" aria-labelledby="reader-recent-title">
                <div className="reader-section-heading"><h2 id="reader-recent-title">最近阅读</h2></div>
                <div className="reader-recent-strip">
                  {recentItems.slice(1).map((item) => (
                    <button key={item.id} type="button" className="reader-recent-item" onClick={() => onOpen(item)}>
                      <BookMark title={item.title} />
                      <span><strong>{item.title}</strong><small>{progressPercent(item.progress)}%</small></span>
                    </button>
                  ))}
                </div>
              </section>
            ) : null}

            <section className="reader-all-section" aria-labelledby="reader-all-title">
              <div className="reader-section-heading">
                <h2 id="reader-all-title">{searching ? "搜索结果" : "全部教程"}</h2>
                <span>{filtered.length}</span>
              </div>
              {filtered.length === 0 ? (
                <div className="reader-library-empty reader-library-empty-inline">
                  <h3>没有找到教程</h3>
                  <button type="button" className="reader-quiet-button" onClick={() => updateSearch("")}>清空搜索</button>
                </div>
              ) : (
                <div className="reader-library-list">
                  {filtered.map((item) => (
                    <LibraryRow key={item.id} item={item} onOpen={onOpen} onExport={onExport} onRemove={onRemove} />
                  ))}
                </div>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
