import { readerError } from "./errors";
import { assertWithinLimit, resolveReaderDataLimits } from "./limits";
import { naturalCompare } from "./natural";
import { sha256Text } from "./sha256";
import { buildLineStarts, locateOffset, safeSliceEnd, safeSliceStart } from "./text";
import type {
  ReaderBook,
  ReaderBuildSearchIndexOptions,
  ReaderLibrary,
  ReaderSearchDocument,
  ReaderSearchHit,
  ReaderSearchIndex,
  ReaderSearchOptions,
  ReaderSearchResult,
  ReaderSearchSnippet,
  ReaderSearchHitKind,
} from "./types";

type SearchInput = ReaderBook | ReaderLibrary | readonly ReaderBook[];

function normalizeBooks(input: SearchInput): readonly ReaderBook[] {
  if (Array.isArray(input)) {
    return input;
  }
  if (input !== null && typeof input === "object" && "schemaVersion" in input) {
    if (input.schemaVersion !== "aiedu.reader.library.v1" || !Array.isArray(input.books)) {
      throw readerError("invalid_input", "Expected an aiedu.reader.library.v1 library.");
    }
    return input.books;
  }
  if (
    input !== null &&
    typeof input === "object" &&
    typeof (input as ReaderBook).id === "string" &&
    Array.isArray((input as ReaderBook).units)
  ) {
    return [input as ReaderBook];
  }
  throw readerError("invalid_input", "buildSearchIndex expects a book, library, or book array.");
}

export function buildSearchIndex(
  input: SearchInput,
  options: ReaderBuildSearchIndexOptions = {},
): ReaderSearchIndex {
  const limits = resolveReaderDataLimits(options.limits);
  const books = normalizeBooks(input);
  const documents: ReaderSearchDocument[] = [];
  let characterCount = 0;

  for (const book of [...books].sort((left, right) => naturalCompare(left.title, right.title))) {
    for (const unit of [...book.units].sort(
      (left, right) => naturalCompare(left.relativePath, right.relativePath),
    )) {
      assertWithinLimit(
        "maxSearchDocuments",
        documents.length + 1,
        limits.maxSearchDocuments,
        unit.relativePath,
      );
      characterCount += unit.title.length + unit.markdown.length;
      assertWithinLimit(
        "maxSearchDocumentChars",
        characterCount,
        limits.maxSearchDocumentChars,
        unit.relativePath,
      );
      documents.push(
        Object.freeze({
          id: `${book.id}:${unit.id}`,
          bookId: book.id,
          bookTitle: book.title,
          unitId: unit.id,
          unitTitle: unit.title,
          unitPath: unit.relativePath,
          title: unit.title,
          titleAnchor: unit.titleAnchor,
          body: unit.markdown,
          headings: Object.freeze(
            unit.headings.map((heading) =>
              Object.freeze({
                anchor: heading.anchor,
                title: heading.text,
                startOffset: heading.startOffset,
                line: heading.line,
                column: heading.column,
              }),
            ),
          ),
        }),
      );
    }
  }

  const sourceContentHash = sha256Text(
    [...books]
      .map((book) => `${book.id}\0${book.contentHash}`)
      .sort((left, right) => left.localeCompare(right, "en"))
      .join("\n"),
  );

  return Object.freeze({
    schemaVersion: "aiedu.reader.search-index.v1",
    sourceContentHash,
    documents: Object.freeze(documents),
    stats: Object.freeze({
      bookCount: books.length,
      unitCount: documents.length,
      documentCount: documents.length,
      characterCount,
    }),
    limits: Object.freeze({
      maxResults: limits.maxSearchResults,
      maxQueryLength: limits.maxSearchQueryLength,
      maxSnippetChars: limits.maxSnippetChars,
    }),
  });
}
interface CandidateHit {
  readonly kind: ReaderSearchHitKind;
  readonly headingAnchor: string | null;
  readonly headingTitle: string | null;
  readonly fieldText: string;
  readonly matchStart: number;
  readonly matchEnd: number;
  readonly startOffset: number | null;
  readonly endOffset: number | null;
  readonly line: number | null;
  readonly column: number | null;
  readonly score: number;
}

function makeSnippet(
  text: string,
  matchStart: number,
  matchEnd: number,
  requestedContext: number,
  maxSnippetChars: number,
): ReaderSearchSnippet {
  const matchLength = matchEnd - matchStart;
  const availableContext = Math.max(0, Math.floor((maxSnippetChars - matchLength) / 2));
  const context = Math.min(requestedContext, availableContext);
  const rawStart = Math.max(0, matchStart - context);
  const rawEnd = Math.min(text.length, matchEnd + context);
  let safeStart = safeSliceStart(text, rawStart);
  let safeEnd = safeSliceEnd(text, rawEnd);

  if (safeEnd - safeStart > maxSnippetChars) {
    safeStart = safeSliceStart(text, matchEnd - Math.min(matchLength, maxSnippetChars));
    safeEnd = safeSliceEnd(text, safeStart + maxSnippetChars);
  }

  const snippetText = text.slice(safeStart, safeEnd);
  return Object.freeze({
    text: snippetText,
    matchStart: matchStart - safeStart,
    matchEnd: matchEnd - safeStart,
    truncatedStart: safeStart > 0,
    truncatedEnd: safeEnd < text.length,
  });
}

function occurrenceOffsets(text: string, query: string, caseSensitive: boolean): number[] {
  const haystack = caseSensitive ? text : text.toLowerCase();
  const needle = caseSensitive ? query : query.toLowerCase();
  if (needle.length === 0) {
    return [];
  }
  const offsets: number[] = [];
  let cursor = 0;
  while (cursor <= haystack.length - needle.length) {
    const found = haystack.indexOf(needle, cursor);
    if (found < 0) {
      break;
    }
    offsets.push(found);
    cursor = found + Math.max(1, needle.length);
  }
  return offsets;
}

function fieldScore(
  kind: ReaderSearchHitKind,
  matchStart: number,
  textLength: number,
  queryLength: number,
): number {
  const base = kind === "title" ? 1_000 : kind === "heading" ? 700 : 200;
  const exactBonus = textLength === queryLength ? 200 : 0;
  const prefixBonus = matchStart === 0 ? 100 : 0;
  return base + exactBonus + prefixBonus + Math.max(0, 50 - matchStart);
}

function nearestHeading(
  document: ReaderSearchDocument,
  offset: number,
): { readonly anchor: string | null; readonly title: string | null } {
  let selected: ReaderSearchDocument["headings"][number] | null = null;
  for (const heading of document.headings) {
    if (heading.startOffset > offset) {
      break;
    }
    selected = heading;
  }
  return selected === null
    ? { anchor: document.titleAnchor, title: document.unitTitle }
    : { anchor: selected.anchor, title: selected.title };
}

export function searchIndex(
  index: ReaderSearchIndex,
  query: string,
  options: ReaderSearchOptions = {},
): ReaderSearchResult {
  if (
    index === null ||
    typeof index !== "object" ||
    index.schemaVersion !== "aiedu.reader.search-index.v1"
  ) {
    throw readerError("search_index_invalid", "Expected an aiedu.reader.search-index.v1 index.");
  }
  if (typeof query !== "string") {
    throw readerError("invalid_input", "Search query must be a string.");
  }
  const normalizedQuery = query.trim();
  if (normalizedQuery.length === 0) {
    return Object.freeze({
      query: "",
      hits: Object.freeze([]),
      totalMatches: 0,
      truncated: false,
    });
  }
  if (normalizedQuery.length > index.limits.maxQueryLength) {
    throw readerError(
      "limit_exceeded",
      `Search query exceeds the ${index.limits.maxQueryLength}-character limit.`,
      {
        details: {
          limit: "maxSearchQueryLength",
          actual: normalizedQuery.length,
          maximum: index.limits.maxQueryLength,
        },
      },
    );
  }

  const limit = options.limit ?? Math.min(50, index.limits.maxResults);
  const matchesPerDocument = options.matchesPerDocument ?? 3;
  const contextChars = options.contextChars ?? 60;
  if (!Number.isSafeInteger(limit) || limit <= 0 || limit > index.limits.maxResults) {
    throw readerError(
      "invalid_input",
      `Search limit must be between 1 and ${index.limits.maxResults}.`,
    );
  }
  if (!Number.isSafeInteger(matchesPerDocument) || matchesPerDocument <= 0) {
    throw readerError("invalid_input", "matchesPerDocument must be a positive safe integer.");
  }
  if (!Number.isSafeInteger(contextChars) || contextChars < 0) {
    throw readerError("invalid_input", "contextChars must be a non-negative safe integer.");
  }
  if (normalizedQuery.length > index.limits.maxSnippetChars) {
    throw readerError("invalid_input", "Search query must fit inside the configured snippet size.");
  }

  const bookIds = options.bookIds === undefined ? null : new Set(options.bookIds);
  const caseSensitive = options.caseSensitive ?? false;
  const documentHits: ReaderSearchHit[][] = [];
  let totalMatches = 0;
  for (const document of index.documents) {
    if (bookIds !== null && !bookIds.has(document.bookId)) {
      continue;
    }
    const candidates: CandidateHit[] = [];
    const lineStarts = buildLineStarts(document.body);

    for (const offset of occurrenceOffsets(document.title, normalizedQuery, caseSensitive)) {
      candidates.push({
        kind: "title",
        headingAnchor: document.titleAnchor,
        headingTitle: document.unitTitle,
        fieldText: document.title,
        matchStart: offset,
        matchEnd: offset + normalizedQuery.length,
        startOffset: null,
        endOffset: null,
        line: null,
        column: null,
        score: fieldScore("title", offset, document.title.length, normalizedQuery.length),
      });
    }

    for (const heading of document.headings) {
      for (const offset of occurrenceOffsets(heading.title, normalizedQuery, caseSensitive)) {
        candidates.push({
          kind: "heading",
          headingAnchor: heading.anchor,
          headingTitle: heading.title,
          fieldText: heading.title,
          matchStart: offset,
          matchEnd: offset + normalizedQuery.length,
          startOffset: heading.startOffset + offset,
          endOffset: heading.startOffset + offset + normalizedQuery.length,
          line: heading.line,
          column: heading.column,
          score: fieldScore("heading", offset, heading.title.length, normalizedQuery.length),
        });
      }
    }

    for (const offset of occurrenceOffsets(document.body, normalizedQuery, caseSensitive)) {
      const location = locateOffset(lineStarts, offset);
      const heading = nearestHeading(document, offset);
      candidates.push({
        kind: "body",
        headingAnchor: heading.anchor,
        headingTitle: heading.title,
        fieldText: document.body,
        matchStart: offset,
        matchEnd: offset + normalizedQuery.length,
        startOffset: offset,
        endOffset: offset + normalizedQuery.length,
        line: location.line,
        column: location.column,
        score: fieldScore("body", offset, document.body.length, normalizedQuery.length),
      });
    }

    totalMatches += candidates.length;
    if (candidates.length === 0) {
      continue;
    }
    candidates.sort(
      (left, right) =>
        right.score - left.score ||
        (left.startOffset ?? -1) - (right.startOffset ?? -1) ||
        left.kind.localeCompare(right.kind, "en"),
    );
    documentHits.push(
      candidates.slice(0, matchesPerDocument).map((candidate) =>
        Object.freeze({
          bookId: document.bookId,
          bookTitle: document.bookTitle,
          unitId: document.unitId,
          unitTitle: document.unitTitle,
          unitPath: document.unitPath,
          kind: candidate.kind,
          headingAnchor: candidate.headingAnchor,
          headingTitle: candidate.headingTitle,
          startOffset: candidate.startOffset,
          endOffset: candidate.endOffset,
          line: candidate.line,
          column: candidate.column,
          snippet: makeSnippet(
            candidate.fieldText,
            candidate.matchStart,
            candidate.matchEnd,
            contextChars,
            index.limits.maxSnippetChars,
          ),
          score: candidate.score,
        }),
      ),
    );
  }

  const hits = documentHits
    .flat()
    .sort(
      (left, right) =>
        right.score - left.score ||
        naturalCompare(left.bookTitle, right.bookTitle) ||
        naturalCompare(left.unitPath, right.unitPath) ||
        (left.startOffset ?? -1) - (right.startOffset ?? -1),
    )
    .slice(0, limit);

  return Object.freeze({
    query: normalizedQuery,
    hits: Object.freeze(hits),
    totalMatches,
    truncated: totalMatches > hits.length,
  });
}