# @aiedu/reader-ui

Reader 的纯 React 阅读组件包。组件不导入 Next.js 路由、`/api/v2`、在线 API client、阅读问答、知识图、跨章整合或导出弹窗；包内不发起网络请求。

## 安装与样式

```tsx
import {
  ReaderScreen,
  LibraryScreen,
  DEFAULT_READER_SETTINGS,
  type ReaderSettings,
} from "@aiedu/reader-ui";
import "@aiedu/reader-ui/styles.css";
```

`package.json` 使用 ESM，`exports["."]` 指向 `src/index.ts`，`exports["./styles.css"]` 独立导出 CSS。React 与 ReactDOM 是 peer dependencies；Markdown、GFM、数学公式、清洗和 KaTeX 依赖随包安装。

## ReaderScreen

`ReaderScreen` 是展示型组件。文档、偏好、书签和持久化由宿主管理；宿主未提供设置时，组件自身保留当前会话内的未受控设置。

```tsx
<ReaderScreen
  document={{ id, title, markdown, versionLabel: "版本 v3" }}
  settings={settings}
  onSettingsChange={setSettings}
  initialPosition={{ headingId: "第三章", progress: 0.42 }}
  onPositionChange={(position) => savePosition(position)}
  onBack={openLibrary}
  bookmarks={bookmarks}
  onAddBookmark={(draft) => addBookmark(draft)}
  onRemoveBookmark={(bookmark) => removeBookmark(bookmark.id)}
  resolveAssetUrl={(src) => localAssetUrl(src)}
  onExternalLink={(href) => openSystemBrowser(href)}
/>
```

| Prop | 类型 | 说明 |
|---|---|---|
| `document` | `ReaderDocument` | 必填。当前教程内容、标题和可选版本标签。 |
| `settings` | `ReaderSettings` | 受控阅读设置。提供时由宿主回写。 |
| `defaultSettings` | `Partial<ReaderSettings>` | 未提供 `settings` 时的初始设置。 |
| `onSettingsChange` | `(settings: ReaderSettings) => void` | 字号、行距、段落间距、边距、字体和主题变化。 |
| `initialPosition` | `Partial<ReaderPosition>` | 首次打开或切换文档时恢复 `scrollTop`、标题锚点或 0—1 进度。 |
| `onPositionChange` | `(position: ReaderPosition) => void` | 滚动后报告进度、当前标题和滚动位置。 |
| `onBack` | `() => void` | 返回书架。未提供时不显示返回入口。 |
| `bookmarks` | `ReaderBookmark[]` | 当前教程书签。 |
| `onAddBookmark` | `(draft: ReaderBookmarkDraft) => void` | 添加书签；启用顶部书签按钮和书签面板的添加入口。 |
| `onRemoveBookmark` | `(bookmark: ReaderBookmark) => void` | 删除书签。 |
| `onBookmarkOpen` | `(bookmark: ReaderBookmark) => void` | 打开书签前的通知；组件同时定位到书签标题。 |
| `onPreviousChapter` | `() => void` | 外部章节切换。未提供时在文内一级/二级章节间定位。 |
| `onNextChapter` | `() => void` | 同上。 |
| `previousChapterLabel` | `string` | 底部上一章按钮的标题。 |
| `nextChapterLabel` | `string` | 底部下一章按钮的标题。 |
| `resolveAssetUrl` | `(source: string) => string \| undefined \| null` | 仅对 Markdown 中安全相对路径调用，返回本地可显示 URL。 |
| `onExternalLink` | `(href: string) => void` | 外部 `http(s)` 或 `mailto:` 链接的宿主处理。 |
| `mermaidRenderer` | `(source: string) => ReactNode \| Promise<ReactNode>` | 可选的安全 Mermaid 渲染器；进入视口后才调用。默认安全降级为源码详情。 |
| `initialChromeVisible` | `boolean` | 初始是否显示顶部和底部工具，默认 `true`。 |
| `className` | `string` | 根节点附加类名。 |
| `ariaLabel` | `string` | 阅读区域可访问名称，默认使用文档标题。 |

### ReaderDocument

```ts
interface ReaderDocument {
  id: string;
  title: string;
  markdown: string;
  subtitle?: string;
  collection?: string;
  versionLabel?: string;
  statusLabel?: string;
}
```

### ReaderSettings

```ts
interface ReaderSettings {
  fontSize: number;        // 18—36 CSS px；18=100%，36=200%
  lineHeight: number;      // 1.4—2.2
  paragraphSpacing: number;// 0.35—2 em
  pageMargin: number;      // 12—64 CSS px
  fontFamily: "serif" | "sans";
  theme: "paper" | "sepia" | "night" | "system";
}
```

默认值由 `DEFAULT_READER_SETTINGS` 导出。`normalizeReaderSettings()` 会校验所有范围和取值。`system` 通过 `prefers-color-scheme` 解析为纸白或夜墨 token。

### ReaderHeading 与搜索结果

```ts
interface ReaderHeading {
  id: string;
  text: string;
  level: number; // 1—6
  line: number;  // Markdown 源文件行号，从 0 开始
}

interface ReaderSearchResult {
  id: string;
  headingId: string;
  headingText: string;
  snippet: string;
  line: number;
}
```

`extractHeadings()` 跳过代码围栏，并为重复标题生成稳定后缀；`searchMarkdown()` 返回标题与正文命中，同时绑定最近章节锚点。

### ReaderPosition 与书签

```ts
interface ReaderPosition {
  progress: number;       // 0—1
  headingId: string | null;
  scrollTop: number;
}

interface ReaderBookmarkDraft {
  headingId: string;
  label: string;
  excerpt: string;
  progress: number;       // 0—1
}

interface ReaderBookmark extends ReaderBookmarkDraft {
  id: string;
  createdAt?: string;
}
```

## LibraryScreen

```tsx
<LibraryScreen
  items={libraryItems}
  theme={settings.theme}
  onOpen={(item) => openReader(item.id)}
  onImport={importMarkdown}
  onExport={(item) => exportMarkdown(item.id)}
  onRemove={(item) => removeItem(item.id)}
  onSettings={() => openSettings()}
/>
```

| Prop | 类型 | 说明 |
|---|---|---|
| `items` | `LibraryItem[]` | 必填。书架条目。 |
| `recent` | `LibraryItem[]` | 覆盖内部按 `lastOpenedAt` 推导的最近阅读。 |
| `search` | `string` | 受控搜索词。 |
| `defaultSearch` | `string` | 非受控初始搜索词。 |
| `onSearchChange` | `(value: string) => void` | 搜索词变化。 |
| `onOpen` | `(item: LibraryItem) => void` | 必填。打开教程。 |
| `onImport` | `() => void` | 显示“导入 Markdown”入口。 |
| `onExport` | `(item: LibraryItem) => void` | 显示条目导出入口。 |
| `onRemove` | `(item: LibraryItem) => void` | 显示条目移除入口。 |
| `onSettings` | `() => void` | 显示设置入口。 |
| `busy` | `boolean` | 导入中状态，禁用导入按钮。 |
| `message` | `string` | 一行状态或错误信息。 |
| `theme` | `ReaderTheme` | 书架主题，默认 `paper`。 |

```ts
interface LibraryItem {
  id: string;
  title: string;
  subtitle?: string;
  excerpt?: string;
  progress?: number; // 0—1
  lastOpenedAt?: string | number;
  updatedAt?: string | number;
  status?: "ready" | "draft" | "missing" | "error";
  versionLabel?: string;
}
```

## MarkdownContent

```tsx
<MarkdownContent
  markdown={markdown}
  resolveAssetUrl={resolveLocalAsset}
  onExternalLink={openSystemBrowser}
  answersOpenByDefault={false}
  highlightQuery={searchTerm}
/>
```

- 使用 `react-markdown`、`remark-gfm`、`remark-math`、`rehype-sanitize` 与 KaTeX。
- `skipHtml` 阻止原始 HTML 执行；清洗规则不允许脚本、iframe 和未知 HTML。
- 图片只接受无协议、无 `..` 段的相对路径，并必须经 `resolveAssetUrl` 返回受支持的本地 URL；远程图片、根路径和越界路径显示“图片缺失”。
- 图片使用 `loading="lazy"`；图片错误也降级为“图片缺失”。
- Mermaid 默认不加载任何第三方运行时，只显示可展开的安全源码。提供 `mermaidRenderer` 时，图表进入视口附近才调用，返回 ReactNode（不使用 `dangerouslySetInnerHTML`）。
- `参考答案`、`答案`、`答案与解析` 标题后的内容自动形成可展开题答区；标题锚点保留在 `<details>` 容器上。
- 表格、代码块、GFM 任务列表、脚注和行内/块级公式使用独立样式。
- `highlightQuery` 会在正文文本中插入安全的 `<mark>`，不会改源码。

| Prop | 类型 | 说明 |
|---|---|---|
| `markdown` | `string` | 必填。 |
| `resolveAssetUrl` | `(source: string) => string \| undefined \| null` | 本地资源解析。 |
| `onExternalLink` | `(href: string) => void` | 外部链接回调。 |
| `mermaidRenderer` | `(source: string) => ReactNode \| Promise<ReactNode>` | 可选安全渲染器。 |
| `answersOpenByDefault` | `boolean` | 题答区默认展开，默认 `false`。 |
| `highlightQuery` | `string` | 搜索命中高亮。 |
| `className` | `string` | 附加类名。 |
| `ariaLabel` | `string` | 正文可访问名称。 |

## 独立面板组件

- `TocPanel`：`headings`、`activeHeadingId`、`onSelect`、`onClose`、`variant: "panel" | "sheet"`、`open`。
- `SearchSheet`：`open`、`query`、`results`、`onQueryChange`、`onSelect`、`onClose`。
- `BookmarksSheet`：`bookmarks`、`onSelect`、`onRemove`、`onAddCurrent`、`currentDraft`、`variant`。
- `SettingsSheet`：`settings`、`onChange`、`onOpenDiagnostics`、`variant`。
- `DiagnosticPanel`：`open`、`onClose`、`theme`。显示 CSS 视口、屏幕、DPR、visualViewport、方向、安全区、16px 行高、正文行高和 UA。
- `SplashScreen`：`enabled`、`sessionKey`、`durationMs`、`onFinish`。

### SplashScreen 字体契约

`SplashScreen` 在显示任何文字前执行以下校验：

1. 以 `FontFace` 加载包内 `src/assets/huawen-xingkai-splash.woff`。
2. 等待加载成功并加入 `document.fonts`。
3. 使用 `document.fonts.check()` 校验目标字体和全部可见字符。
4. 失败、超时或浏览器不支持时立即跳过开屏，不显示系统回退字体。

同一个 `sessionStorage` key 和同会话内存只播放一次。跳过按钮可获得键盘/辅助功能焦点，Escape 也可跳过。字体文件及许可说明位于 `src/assets/`。

## 安全与离线边界

- 不调用 `fetch`、不创建 WebSocket、不导入在线 API client。
- 不加载远程字体、远程图片、iframe 或脚本。
- 外部链接仅在用户点击后通知宿主；宿主可交给系统浏览器。
- Mermaid 默认不执行；自定义渲染器返回 ReactNode，禁止字符串 HTML 注入。
- 所有图片必须由宿主提供本地映射，缺失时保留明确占位。
- 动画遵循 `prefers-reduced-motion`。
- 所有主要操作为 48dp 触控目标，根布局使用 `env(safe-area-inset-*)`。

## 响应式布局

- `width < 600`：手机布局，顶部栏、单列正文、底部工具栏；目录、搜索、书签、设置使用底部 sheet。
- `600 ≤ width < 840`：平板竖屏，左侧窄 rail + 单列正文；面板以覆盖层打开。
- `width ≥ 840` 且 `height ≥ 560` 且横向：平板横屏，左侧 rail + 主阅读区 + 可收起目录/书签/设置辅助面板。
- 手机横屏保持 compact height，不启用持久双栏。
- 点按正文切换工具条；存在文本选择、从链接/按钮/题答摘要开始时不会切换。

## 开发与验证

```bash
pnpm --filter @aiedu/reader-ui typecheck
pnpm --filter @aiedu/reader-ui test
```

若工作区尚未安装依赖，先在仓库根执行 `pnpm install`；本包本身不修改根锁文件。类型检查与 jsdom 组件测试不等于 Android/iOS 真机、TalkBack/VoiceOver、安全区、200% 系统字体和真实 WebView 校验。
