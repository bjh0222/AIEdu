# @aiedu/reader-data

React-free Markdown data core for Reader. This package does not import Next.js, FastAPI, Tauri,
React, a browser API, a network client, or a filesystem API. It accepts already-selected file
bytes or strings from the caller and returns deterministic, serializable data structures.

## Public API

```ts
import {
  decodeUtf8Strict,
  parseFrontMatter,
  validateRelativeAssetPath,
  parseMarkdownDocument,
  parseMarkdownLibrary,
  splitMarkdownUnits,
  extractMarkdownHeadings,
  buildSearchIndex,
  searchIndex,
  naturalCompare,
} from "@aiedu/reader-data";
```

`parseMarkdownLibrary` accepts a list of root-relative files or an object with `files` and an
optional `rootName`. Input paths must use a relative, portable path. Absolute paths, `..`
traversal, NUL/control characters, case-only collisions, Unicode-normalization collisions, and
symbolic-link entries are rejected. Non-Markdown code files and hidden files are excluded from
the library; they are reported in `ignoredFiles`.

Import modes are `auto`, `single`, `tutorial-folder`, `library`, and `files`. Auto mode uses a
single file as one book, nested top-level directories as a library, and root-level Markdown files
as a multi-unit tutorial. A caller can use `files` when each root-level document is a separate
book.

`parseMarkdownDocument` is the single-document entry point. Bytes are strictly decoded as UTF-8;
one leading UTF-8 BOM is accepted and removed. Markdown strings are accepted as a convenience but
are checked for lone UTF-16 surrogates. Fenced code blocks are ignored when headings and resource
references are scanned.

Front matter is optional. When `aiedu_reader.schema` is `aiedu.reader.markdown.v1`, known fields
are validated. `content_hash` is SHA-256 of the decoded Markdown body after front matter removal;
a mismatch is reported as `unverified_import` and never blocks reading. Invalid front matter is
also retained as readable content with diagnostics.

`buildSearchIndex` creates a deterministic, JSON-serializable index. `searchIndex` performs
case-insensitive literal search by default and returns title/heading/body hits, line and column
positions, heading anchors, and snippets with match offsets. The index can be rebuilt from the
library graph at any time.

All size and count limits are supplied through `limits` and are checked before data is accepted.
`DEFAULT_READER_DATA_LIMITS` documents the defaults. Limit errors use `ReaderDataError` with a
stable `code` and `details` such as `actual` and `maximum`.

## Local verification

The package is source-exported as ESM and intentionally has no `dist` output.

```powershell
pnpm --filter @aiedu/reader-data typecheck
pnpm --filter @aiedu/reader-data test
```

If the workspace dependencies are not installed, install the workspace from the repository root;
do not add runtime dependencies to this package. The local package can also be checked with its
own TypeScript and Vitest binaries after an isolated install.