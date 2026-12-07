export type ReaderDataErrorCode =
  | "invalid_input"
  | "invalid_utf8"
  | "invalid_path"
  | "absolute_path"
  | "path_traversal"
  | "path_control_character"
  | "case_collision"
  | "duplicate_path"
  | "symlink_rejected"
  | "limit_exceeded"
  | "no_markdown"
  | "invalid_mode"
  | "invalid_hash"
  | "search_index_invalid";

export interface ReaderDataErrorOptions {
  readonly path?: string;
  readonly startOffset?: number;
  readonly line?: number;
  readonly column?: number;
  readonly details?: Readonly<Record<string, unknown>>;
  readonly cause?: unknown;
}

export class ReaderDataError extends Error {
  readonly code: ReaderDataErrorCode;
  readonly path: string | undefined;
  readonly startOffset: number | undefined;
  readonly line: number | undefined;
  readonly column: number | undefined;
  readonly details: Readonly<Record<string, unknown>> | undefined;

  constructor(code: ReaderDataErrorCode, message: string, options: ReaderDataErrorOptions = {}) {
    super(message);
    this.name = "ReaderDataError";
    this.code = code;
    this.path = options.path;
    this.startOffset = options.startOffset;
    this.line = options.line;
    this.column = options.column;
    this.details = options.details;
    if (options.cause !== undefined) {
      Object.defineProperty(this, "cause", {
        configurable: true,
        enumerable: false,
        value: options.cause,
        writable: false,
      });
    }
  }
}

export function readerError(
  code: ReaderDataErrorCode,
  message: string,
  options: ReaderDataErrorOptions = {},
): ReaderDataError {
  return new ReaderDataError(code, message, options);
}