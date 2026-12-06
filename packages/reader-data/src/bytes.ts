import { readerError } from "./errors";
import type { ReaderInputContent } from "./types";

export function copyBytes(input: Exclude<ReaderInputContent, string>): Uint8Array {
  if (input instanceof ArrayBuffer) {
    return new Uint8Array(input.slice(0));
  }

  if (ArrayBuffer.isView(input)) {
    const view = input as ArrayBufferView;
    return new Uint8Array(view.buffer.slice(view.byteOffset, view.byteOffset + view.byteLength));
  }

  throw readerError("invalid_input", "Expected a Uint8Array or ArrayBuffer.");
}

/**
 * Encodes a JavaScript string as strict UTF-8. Lone UTF-16 surrogates are rejected rather than
 * silently replaced, so callers using a string API cannot smuggle in lossy decode output.
 */
export function encodeUtf8(value: string): Uint8Array {
  const bytes: number[] = [];

  for (let index = 0; index < value.length; index += 1) {
    const first = value.charCodeAt(index);

    if (first <= 0x7f) {
      bytes.push(first);
      continue;
    }

    if (first >= 0xd800 && first <= 0xdbff) {
      const second = value.charCodeAt(index + 1);
      if (!(second >= 0xdc00 && second <= 0xdfff)) {
        throw readerError("invalid_utf8", "String contains a lone high surrogate.", {
          details: { codeUnitOffset: index, codeUnit: first },
        });
      }
      const codePoint = 0x10000 + ((first - 0xd800) << 10) + (second - 0xdc00);
      bytes.push(
        0xf0 | (codePoint >> 18),
        0x80 | ((codePoint >> 12) & 0x3f),
        0x80 | ((codePoint >> 6) & 0x3f),
        0x80 | (codePoint & 0x3f),
      );
      index += 1;
      continue;
    }

    if (first >= 0xdc00 && first <= 0xdfff) {
      throw readerError("invalid_utf8", "String contains a lone low surrogate.", {
        details: { codeUnitOffset: index, codeUnit: first },
      });
    }

    if (first <= 0x7ff) {
      bytes.push(0xc0 | (first >> 6), 0x80 | (first & 0x3f));
      continue;
    }

    bytes.push(0xe0 | (first >> 12), 0x80 | ((first >> 6) & 0x3f), 0x80 | (first & 0x3f));
  }

  return Uint8Array.from(bytes);
}

export function materializeInputBytes(input: ReaderInputContent): Uint8Array {
  return typeof input === "string" ? encodeUtf8(input) : copyBytes(input);
}