import { copyBytes } from "./bytes";
import { readerError } from "./errors";

const UTF8_BOM = Object.freeze([0xef, 0xbb, 0xbf]);

function invalidUtf8(byteOffset: number, reason: string): never {
  throw readerError("invalid_utf8", `Invalid UTF-8 at byte ${byteOffset}: ${reason}.`, {
    details: { byteOffset, reason },
  });
}

/**
 * Strictly decodes UTF-8 bytes. Only one leading UTF-8 BOM is accepted and removed. Overlong
 * forms, surrogate code points, code points above U+10FFFF, truncated sequences, and invalid
 * continuation bytes are rejected.
 */
export function decodeUtf8Strict(input: Uint8Array | ArrayBuffer): string {
  const bytes = copyBytes(input);
  let offset = 0;

  if (
    bytes.byteLength >= 3 &&
    bytes[0] === UTF8_BOM[0] &&
    bytes[1] === UTF8_BOM[1] &&
    bytes[2] === UTF8_BOM[2]
  ) {
    offset = 3;
  }

  const chunks: string[] = [];
  let text = "";

  while (offset < bytes.byteLength) {
    const first = bytes[offset];

    if (first <= 0x7f) {
      text += String.fromCharCode(first);
      offset += 1;
      if (text.length >= 8_192) {
        chunks.push(text);
        text = "";
      }
      continue;
    }

    let codePoint: number;
    let width: number;

    if (first >= 0xc2 && first <= 0xdf) {
      width = 2;
      if (offset + 1 >= bytes.byteLength) {
        invalidUtf8(offset, "truncated two-byte sequence");
      }
      const second = bytes[offset + 1];
      if ((second & 0xc0) !== 0x80) {
        invalidUtf8(offset + 1, "invalid continuation byte");
      }
      codePoint = ((first & 0x1f) << 6) | (second & 0x3f);
    } else if (first >= 0xe0 && first <= 0xef) {
      width = 3;
      if (offset + 2 >= bytes.byteLength) {
        invalidUtf8(offset, "truncated three-byte sequence");
      }
      const second = bytes[offset + 1];
      const third = bytes[offset + 2];
      if ((second & 0xc0) !== 0x80 || (third & 0xc0) !== 0x80) {
        invalidUtf8(offset + 1, "invalid continuation byte");
      }
      if (first === 0xe0 && second < 0xa0) {
        invalidUtf8(offset, "overlong three-byte sequence");
      }
      if (first === 0xed && second >= 0xa0) {
        invalidUtf8(offset, "UTF-16 surrogate is not a Unicode scalar value");
      }
      codePoint = ((first & 0x0f) << 12) | ((second & 0x3f) << 6) | (third & 0x3f);
    } else if (first >= 0xf0 && first <= 0xf4) {
      width = 4;
      if (offset + 3 >= bytes.byteLength) {
        invalidUtf8(offset, "truncated four-byte sequence");
      }
      const second = bytes[offset + 1];
      const third = bytes[offset + 2];
      const fourth = bytes[offset + 3];
      if ((second & 0xc0) !== 0x80 || (third & 0xc0) !== 0x80 || (fourth & 0xc0) !== 0x80) {
        invalidUtf8(offset + 1, "invalid continuation byte");
      }
      if (first === 0xf0 && second < 0x90) {
        invalidUtf8(offset, "overlong four-byte sequence");
      }
      if (first === 0xf4 && second > 0x8f) {
        invalidUtf8(offset, "code point above U+10FFFF");
      }
      codePoint =
        ((first & 0x07) << 18) |
        ((second & 0x3f) << 12) |
        ((third & 0x3f) << 6) |
        (fourth & 0x3f);
    } else {
      invalidUtf8(offset, "invalid leading byte");
    }

    if (codePoint <= 0xffff) {
      text += String.fromCharCode(codePoint);
    } else {
      const adjusted = codePoint - 0x10000;
      text += String.fromCharCode(0xd800 + (adjusted >> 10), 0xdc00 + (adjusted & 0x3ff));
    }
    offset += width;

    if (text.length >= 8_192) {
      chunks.push(text);
      text = "";
    }
  }

  if (text.length > 0) {
    chunks.push(text);
  }
  return chunks.join("");
}