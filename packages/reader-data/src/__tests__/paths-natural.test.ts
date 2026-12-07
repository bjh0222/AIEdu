import { describe, expect, it } from "vitest";

import {
  assertDistinctPaths,
  naturalCompare,
  normalizeRelativePath,
  parseMarkdownLibrary,
  validateRelativeAssetPath,
} from "../index";

describe("path safety", () => {
  it("normalizes safe relative paths from Windows or POSIX input", () => {
    expect(validateRelativeAssetPath(".\\images\\cover.png")).toBe("images/cover.png");
    expect(() => validateRelativeAssetPath("./notes/../notes/file.png")).toThrowError(
      expect.objectContaining({ code: "path_traversal" }),
    );
  });

  const unsafeCases: readonly [string, string, string][] = [
    ["parent traversal", "../secret.md", "path_traversal"],
    ["nested traversal", "notes/../../secret.md", "path_traversal"],
    ["absolute POSIX", "/etc/passwd", "absolute_path"],
    ["absolute Windows", "C:\\Users\\secret.md", "absolute_path"],
    ["NUL", "notes/\u0000bad.md", "path_control_character"],
  ];

  for (const [label, path, code] of unsafeCases) {
    it(`rejects ${label}`, () => {
      expect(() => normalizeRelativePath(path)).toThrowError(expect.objectContaining({ code }));
    });
  }

  it("rejects paths that differ only by case", () => {
    const first = normalizeRelativePath("Book/A.md");
    const second = normalizeRelativePath("book/a.md");
    expect(() => assertDistinctPaths([first, second])).toThrowError(
      expect.objectContaining({ code: "case_collision" }),
    );
  });

  it("rejects symbolic link entries", () => {
    expect(() =>
      parseMarkdownLibrary([
        { path: "book.md", content: "# Book" },
        { path: "cover.png", content: new Uint8Array([1]), entryType: "symlink" },
      ]),
    ).toThrowError(expect.objectContaining({ code: "symlink_rejected" }));
  });
});

describe("naturalCompare", () => {
  it("orders numeric runs by value and remains deterministic", () => {
    const values = ["chapter-10.md", "chapter-2.md", "chapter-1.md", "Chapter-2.md"];
    expect(values.sort(naturalCompare)).toEqual([
      "chapter-1.md",
      "Chapter-2.md",
      "chapter-2.md",
      "chapter-10.md",
    ]);
  });
});