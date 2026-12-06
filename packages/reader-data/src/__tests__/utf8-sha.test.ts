import { describe, expect, it } from "vitest";

import { encodeUtf8, sha256Hex, sha256Text } from "../index";
import { decodeUtf8Strict } from "../utf8";

describe("decodeUtf8Strict", () => {
  it("decodes Chinese text and strips one leading UTF-8 BOM", () => {
    const encoded = encodeUtf8("第一章");
    const withBom = new Uint8Array(encoded.length + 3);
    withBom.set([0xef, 0xbb, 0xbf]);
    withBom.set(encoded, 3);
    expect(decodeUtf8Strict(withBom)).toBe("第一章");
  });

  const illegalCases: readonly [string, readonly number[]][] = [
    ["overlong", [0xc0, 0xaf]],
    ["lone continuation", [0x80]],
    ["truncated", [0xe4, 0xb8]],
    ["surrogate", [0xed, 0xa0, 0x80]],
    ["above Unicode", [0xf4, 0x90, 0x80, 0x80]],
  ];
  for (const [label, bytes] of illegalCases) {
    it(`rejects ${label}`, () => {
      expect(() => decodeUtf8Strict(Uint8Array.from(bytes))).toThrowError(
        expect.objectContaining({ code: "invalid_utf8" }),
      );
    });
  }

  it("rejects a lone surrogate in the string convenience path", () => {
    expect(() => encodeUtf8("a\ud800b")).toThrowError(
      expect.objectContaining({ code: "invalid_utf8" }),
    );
  });
});

describe("sha256", () => {
  it("matches known SHA-256 vectors", () => {
    expect(sha256Hex(encodeUtf8(""))).toBe(
      "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    );
    expect(sha256Text("abc")).toBe(
      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    );
    expect(sha256Text("中文")).toHaveLength(64);
  });
});