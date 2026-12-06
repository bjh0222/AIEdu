import { appendDiagnostic } from "./diagnostics";
import { readerError } from "./errors";
import { resolveReaderDataLimits } from "./limits";
import { sha256Text } from "./sha256";
import type {
  ReaderDiagnostic,
  ReaderFrontMatterMetadata,
  ReaderFrontMatterOptions,
  ReaderFrontMatterResult,
  ReaderHashVerification,
} from "./types";

interface SourceLine {
  readonly text: string;
  readonly start: number;
  readonly end: number;
  readonly nextStart: number;
  readonly lineNumber: number;
}

interface YamlLine {
  readonly indent: number;
  readonly content: string;
  readonly lineNumber: number;
}

function scanLines(source: string): SourceLine[] {
  const lines: SourceLine[] = [];
  let start = 0;
  let lineNumber = 1;
  while (start < source.length) {
    const newline = source.indexOf("\n", start);
    const end = newline < 0 ? source.length : newline;
    const contentEnd = end > start && source.charCodeAt(end - 1) === 13 ? end - 1 : end;
    lines.push({
      text: source.slice(start, contentEnd),
      start,
      end,
      nextStart: newline < 0 ? source.length : newline + 1,
      lineNumber,
    });
    if (newline < 0) {
      break;
    }
    start = newline + 1;
    lineNumber += 1;
  }
  if (source.length === 0) {
    return [];
  }
  return lines;
}

function stripComment(value: string): string {
  let quote: "'" | '"' | null = null;
  let escaped = false;
  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (quote === '"') {
      if (escaped) {
        escaped = false;
      } else if (character === "\\") {
        escaped = true;
      } else if (character === '"') {
        quote = null;
      }
      continue;
    }
    if (quote === "'") {
      if (character === "'" && value[index + 1] === "'") {
        index += 1;
      } else if (character === "'") {
        quote = null;
      }
      continue;
    }
    if (character === '"' || character === "'") {
      quote = character;
    } else if (character === "#" && (index === 0 || /\s/u.test(value[index - 1]))) {
      return value.slice(0, index).trimEnd();
    }
  }
  return value.trimEnd();
}

function splitTopLevel(value: string, separator: string): string[] {
  const parts: string[] = [];
  let start = 0;
  let depth = 0;
  let quote: "'" | '"' | null = null;
  let escaped = false;

  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (quote === '"') {
      if (escaped) {
        escaped = false;
      } else if (character === "\\") {
        escaped = true;
      } else if (character === '"') {
        quote = null;
      }
      continue;
    }
    if (quote === "'") {
      if (character === "'" && value[index + 1] === "'") {
        index += 1;
      } else if (character === "'") {
        quote = null;
      }
      continue;
    }
    if (character === '"' || character === "'") {
      quote = character;
    } else if (character === "[" || character === "{") {
      depth += 1;
    } else if (character === "]" || character === "}") {
      depth -= 1;
    } else if (character === separator && depth === 0) {
      parts.push(value.slice(start, index));
      start = index + 1;
    }
  }
  parts.push(value.slice(start));
  return parts;
}

function parseScalar(value: string): unknown {
  const clean = stripComment(value).trim();
  if (clean.length === 0) {
    return null;
  }
  if (clean === "~" || /^null$/iu.test(clean)) {
    return null;
  }
  if (/^true$/iu.test(clean)) {
    return true;
  }
  if (/^false$/iu.test(clean)) {
    return false;
  }
  if (clean.startsWith('"')) {
    if (!clean.endsWith('"') || clean.length === 1) {
      throw new Error("Unterminated double-quoted YAML scalar");
    }
    return JSON.parse(clean) as unknown;
  }
  if (clean.startsWith("'")) {
    if (!clean.endsWith("'") || clean.length === 1) {
      throw new Error("Unterminated single-quoted YAML scalar");
    }
    return clean.slice(1, -1).replace(/''/gu, "'");
  }
  if (clean.startsWith("[") && clean.endsWith("]")) {
    const inner = clean.slice(1, -1).trim();
    if (inner.length === 0) {
      return [];
    }
    return splitTopLevel(inner, ",").map((part) => parseScalar(part));
  }
  if (clean.startsWith("{") && clean.endsWith("}")) {
    const inner = clean.slice(1, -1).trim();
    if (inner.length === 0) {
      return {};
    }
    const object: Record<string, unknown> = {};
    for (const item of splitTopLevel(inner, ",")) {
      const separator = findMappingSeparator(item);
      if (separator < 0) {
        throw new Error("Inline YAML mapping item has no key separator");
      }
      const key = parseKey(item.slice(0, separator));
      if (Object.prototype.hasOwnProperty.call(object, key)) {
        throw new Error(`Duplicate YAML key: ${key}`);
      }
      object[key] = parseScalar(item.slice(separator + 1));
    }
    return object;
  }
  if (/^[-+]?(?:0|[1-9]\d*)$/u.test(clean)) {
    const number = Number(clean);
    if (Number.isSafeInteger(number)) {
      return number;
    }
  }
  return clean;
}

function parseKey(value: string): string {
  const key = value.trim();
  if (key.length === 0) {
    throw new Error("YAML key must not be empty");
  }
  if ((key.startsWith('"') && key.endsWith('"')) || (key.startsWith("'") && key.endsWith("'"))) {
    const parsed = parseScalar(key);
    if (typeof parsed !== "string") {
      throw new Error("YAML key must be a string");
    }
    return parsed;
  }
  return key;
}

function findMappingSeparator(value: string): number {
  let quote: "'" | '"' | null = null;
  let depth = 0;
  let escaped = false;
  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (quote === '"') {
      if (escaped) {
        escaped = false;
      } else if (character === "\\") {
        escaped = true;
      } else if (character === '"') {
        quote = null;
      }
      continue;
    }
    if (quote === "'") {
      if (character === "'" && value[index + 1] === "'") {
        index += 1;
      } else if (character === "'") {
        quote = null;
      }
      continue;
    }
    if (character === '"' || character === "'") {
      quote = character;
    } else if (character === "[" || character === "{") {
      depth += 1;
    } else if (character === "]" || character === "}") {
      depth -= 1;
    } else if (character === ":" && depth === 0) {
      const next = value[index + 1];
      if (next === undefined || /\s/u.test(next)) {
        return index;
      }
    }
  }
  return -1;
}
function parseYamlSubset(raw: string, firstLineNumber: number): Record<string, unknown> {
  const lines: YamlLine[] = [];
  const rawLines = raw.replace(/\r\n?/gu, "\n").split("\n");
  for (let index = 0; index < rawLines.length; index += 1) {
    const rawLine = rawLines[index];
    if (/^[ ]*\t/u.test(rawLine)) {
      throw new Error("Tabs are not allowed for YAML indentation");
    }
    const withoutComment = stripComment(rawLine).trimEnd();
    if (withoutComment.trim().length === 0) {
      continue;
    }
    const indent = /^ */u.exec(withoutComment)?.[0].length ?? 0;
    lines.push({
      indent,
      content: withoutComment.slice(indent),
      lineNumber: firstLineNumber + index,
    });
  }

  if (lines.length === 0) {
    return {};
  }

  let cursor = 0;

  const isSequenceLine = (line: YamlLine): boolean => /^-(?:\s|$)/u.test(line.content);

  const parseSequence = (indent: number): unknown[] => {
    const result: unknown[] = [];
    while (cursor < lines.length) {
      const line = lines[cursor];
      if (line.indent < indent) {
        break;
      }
      if (line.indent !== indent || !isSequenceLine(line)) {
        throw new Error(`Unexpected YAML sequence indentation at line ${line.lineNumber}`);
      }
      const rest = line.content.slice(1).trimStart();
      cursor += 1;
      if (rest.length === 0) {
        const next = lines[cursor];
        if (next !== undefined && next.indent > indent) {
          result.push(parseBlock(next.indent));
        } else {
          result.push(null);
        }
      } else {
        result.push(parseScalar(rest));
      }
    }
    return result;
  };

  const parseMapping = (indent: number): Record<string, unknown> => {
    const result: Record<string, unknown> = {};
    while (cursor < lines.length) {
      const line = lines[cursor];
      if (line.indent < indent) {
        break;
      }
      if (line.indent !== indent || isSequenceLine(line)) {
        throw new Error(`Unexpected YAML mapping indentation at line ${line.lineNumber}`);
      }
      const separator = findMappingSeparator(line.content);
      if (separator < 0) {
        throw new Error(`YAML mapping has no key separator at line ${line.lineNumber}`);
      }
      const key = parseKey(line.content.slice(0, separator));
      if (Object.prototype.hasOwnProperty.call(result, key)) {
        throw new Error(`Duplicate YAML key "${key}" at line ${line.lineNumber}`);
      }
      const rest = line.content.slice(separator + 1).trimStart();
      cursor += 1;
      if (rest.length === 0) {
        const next = lines[cursor];
        if (next !== undefined && next.indent > indent) {
          result[key] = parseBlock(next.indent);
        } else {
          result[key] = null;
        }
      } else {
        result[key] = parseScalar(rest);
      }
    }
    return result;
  };

  const parseBlock = (indent: number): unknown => {
    const line = lines[cursor];
    return isSequenceLine(line) ? parseSequence(indent) : parseMapping(indent);
  };

  const parsed = parseBlock(lines[0].indent);
  if (cursor !== lines.length) {
    throw new Error(`Unexpected YAML content at line ${lines[cursor].lineNumber}`);
  }
  if (parsed === null || Array.isArray(parsed) || typeof parsed !== "object") {
    throw new Error("Front matter must contain a YAML mapping at the top level");
  }
  return parsed as Record<string, unknown>;
}

function normalizeDeclaredHash(
  value: string,
  diagnostics: ReaderDiagnostic[],
  limits: ReturnType<typeof resolveReaderDataLimits>,
): string {
  const normalized = value.trim().toLowerCase().replace(/^sha256:/u, "");
  if (!/^[a-f0-9]{64}$/u.test(normalized)) {
    appendDiagnostic(
      diagnostics,
      {
        code: "front_matter_metadata_invalid",
        severity: "warning",
        message: "Front matter content_hash must be a 64-character SHA-256 hex digest.",
        details: { field: "content_hash" },
      },
      limits,
    );
    throw new Error("Invalid content_hash");
  }
  return normalized;
}
function validateReaderMetadata(
  data: Record<string, unknown>,
  diagnostics: ReaderDiagnostic[],
  limits: ReturnType<typeof resolveReaderDataLimits>,
): { readonly metadata: ReaderFrontMatterMetadata | null; readonly status: "absent" | "valid" | "invalid" } {
  if (!Object.prototype.hasOwnProperty.call(data, "aiedu_reader")) {
    return { metadata: null, status: "absent" };
  }

  const value = data.aiedu_reader;
  if (value === null || Array.isArray(value) || typeof value !== "object") {
    appendDiagnostic(
      diagnostics,
      {
        code: "front_matter_metadata_invalid",
        severity: "warning",
        message: "aiedu_reader must be a YAML mapping.",
      },
      limits,
    );
    return { metadata: null, status: "invalid" };
  }

  const record = value as Record<string, unknown>;
  if (record.schema !== "aiedu.reader.markdown.v1") {
    appendDiagnostic(
      diagnostics,
      {
        code: "front_matter_schema_unsupported",
        severity: "warning",
        message: "aiedu_reader.schema must be aiedu.reader.markdown.v1.",
        details: { schema: record.schema },
      },
      limits,
    );
    return { metadata: null, status: "invalid" };
  }

  let invalid = false;
  const stringField = (key: string): string | null => {
    const field = record[key];
    if (field === undefined || field === null) {
      return null;
    }
    if (typeof field === "string" && field.trim().length > 0) {
      return field;
    }
    invalid = true;
    appendDiagnostic(
      diagnostics,
      {
        code: "front_matter_metadata_invalid",
        severity: "warning",
        message: `aiedu_reader.${key} must be a non-empty string.`,
        details: { field: key },
      },
      limits,
    );
    return null;
  };

  const taskId = stringField("task_id");
  const artifactId = stringField("artifact_id");
  const versionId = stringField("version_id");
  const sourceContentHashRaw = stringField("source_content_hash");
  const qualityScope = stringField("quality_scope");
  const deliveryStatus = stringField("delivery_status");

  let version: number | null = null;
  if (record.version !== undefined && record.version !== null) {
    if (Number.isSafeInteger(record.version) && (record.version as number) > 0) {
      version = record.version as number;
    } else {
      invalid = true;
      appendDiagnostic(
        diagnostics,
        {
          code: "front_matter_metadata_invalid",
          severity: "warning",
          message: "aiedu_reader.version must be a positive integer.",
          details: { field: "version", value: record.version },
        },
        limits,
      );
    }
  }

  let contentHash: string | null = null;
  if (record.content_hash !== undefined && record.content_hash !== null) {
    if (typeof record.content_hash === "string") {
      try {
        contentHash = normalizeDeclaredHash(record.content_hash, diagnostics, limits);
      } catch {
        invalid = true;
      }
    } else {
      invalid = true;
      appendDiagnostic(
        diagnostics,
        {
          code: "front_matter_metadata_invalid",
          severity: "warning",
          message: "aiedu_reader.content_hash must be a SHA-256 string.",
          details: { field: "content_hash" },
        },
        limits,
      );
    }
  }

  let sourceContentHash: string | null = null;
  if (sourceContentHashRaw !== null) {
    try {
      sourceContentHash = normalizeDeclaredHash(sourceContentHashRaw, diagnostics, limits);
    } catch {
      invalid = true;
    }
  }

  if (invalid) {
    return { metadata: null, status: "invalid" };
  }

  return {
    metadata: Object.freeze({
      schema: "aiedu.reader.markdown.v1",
      taskId,
      artifactId,
      versionId,
      version,
      contentHash,
      sourceContentHash,
      qualityScope,
      deliveryStatus,
    }),
    status: "valid",
  };
}
export function parseFrontMatter(
  source: string,
  options: ReaderFrontMatterOptions = {},
): ReaderFrontMatterResult {
  if (typeof source !== "string") {
    throw readerError("invalid_input", "parseFrontMatter expects a decoded string.");
  }
  const limits = resolveReaderDataLimits(options.limits);
  const diagnostics: ReaderDiagnostic[] = [];
  const bomOffset = source.charCodeAt(0) === 0xfeff ? 1 : 0;
  const effective = bomOffset === 1 ? source.slice(1) : source;
  const lines = scanLines(effective);

  if (lines.length === 0 || !/^---[ \t]*$/u.test(lines[0].text)) {
    const computedHash = sha256Text(effective);
    return Object.freeze({
      present: false,
      raw: "",
      body: effective,
      bodyOffset: bomOffset,
      data: Object.freeze({}),
      metadata: null,
      metadataStatus: "absent",
      verification: Object.freeze({
        status: "not_declared",
        declaredHash: null,
        computedHash,
        matches: null,
      }),
      diagnostics: Object.freeze([]),
    });
  }

  let closingIndex = -1;
  for (let index = 1; index < lines.length; index += 1) {
    if (/^(?:---|\.\.\.)[ \t]*$/u.test(lines[index].text)) {
      closingIndex = index;
      break;
    }
  }

  if (closingIndex < 0) {
    const computedHash = sha256Text(effective);
    appendDiagnostic(
      diagnostics,
      {
        code: "front_matter_unterminated",
        severity: "warning",
        message: "Opening front matter delimiter has no closing delimiter; content remains readable.",
        line: 1,
      },
      limits,
    );
    return Object.freeze({
      present: false,
      raw: "",
      body: effective,
      bodyOffset: bomOffset,
      data: Object.freeze({}),
      metadata: null,
      metadataStatus: "absent",
      verification: Object.freeze({
        status: "not_declared",
        declaredHash: null,
        computedHash,
        matches: null,
      }),
      diagnostics: Object.freeze(diagnostics),
    });
  }

  const raw = effective.slice(lines[0].nextStart, lines[closingIndex].start);
  const localBodyOffset = lines[closingIndex].nextStart;
  const body = effective.slice(localBodyOffset);
  const bodyHash = sha256Text(body);
  let data: Record<string, unknown> = {};
  let metadataStatus: "absent" | "valid" | "invalid" = "absent";
  let metadata: ReaderFrontMatterMetadata | null = null;

  try {
    data = parseYamlSubset(raw, 2);
    const validated = validateReaderMetadata(data, diagnostics, limits);
    metadataStatus = validated.status;
    metadata = validated.metadata;
  } catch (error) {
    metadataStatus = "invalid";
    appendDiagnostic(
      diagnostics,
      {
        code: "front_matter_invalid",
        severity: "warning",
        message: error instanceof Error ? error.message : "Front matter YAML could not be parsed.",
      },
      limits,
    );
  }

  const declaredHash = metadata?.contentHash ?? null;
  let matches: boolean | null = null;
  if (metadataStatus === "valid" && declaredHash !== null) {
    matches = declaredHash === bodyHash;
    if (!matches) {
      appendDiagnostic(
        diagnostics,
        {
          code: "content_hash_mismatch",
          severity: "warning",
          message: "Declared content_hash does not match the Markdown body; metadata is unverified.",
          details: { declaredHash, computedHash: bodyHash },
        },
        limits,
      );
    }
  } else if (metadataStatus === "valid") {
    appendDiagnostic(
      diagnostics,
      {
        code: "front_matter_hash_missing",
        severity: "warning",
        message: "aiedu_reader metadata has no content_hash; import is unverified.",
      },
      limits,
    );
  }

  let status: ReaderHashVerification["status"];
  if (metadataStatus === "absent") {
    status = "not_declared";
  } else if (metadataStatus === "valid" && matches === true) {
    status = "verified";
  } else {
    status = "unverified_import";
  }

  return Object.freeze({
    present: true,
    raw,
    body,
    bodyOffset: bomOffset + localBodyOffset,
    data: Object.freeze(data),
    metadata,
    metadataStatus,
    verification: Object.freeze({
      status,
      declaredHash,
      computedHash: bodyHash,
      matches,
    }),
    diagnostics: Object.freeze(diagnostics),
  });
}
