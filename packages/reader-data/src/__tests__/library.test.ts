import { describe, expect, it } from "vitest";

import { encodeUtf8, parseMarkdownDocument, parseMarkdownLibrary } from "../index";

const imageBytes = Uint8Array.from([0x89, 0x50, 0x4e, 0x47]);

describe("parseMarkdownLibrary", () => {
  it("imports a single Markdown file and derives H2 chapters", () => {
    const library = parseMarkdownLibrary(
      [{ path: "book.md", content: "# My Book\n\nIntro\n\n## First\nBody\n### Detail\n" }],
      { mode: "single" },
    );
    const book = library.books[0];
    expect(library.stats.bookCount).toBe(1);
    expect(book.title).toBe("My Book");
    expect(book.units).toHaveLength(1);
    expect(book.units[0].chapters.map((chapter) => chapter.title)).toEqual(["First"]);
    expect(book.units[0].headings.map((heading) => heading.text)).toEqual([
      "My Book",
      "First",
      "Detail",
    ]);
  });

  it("imports multiple root Markdown files as one natural-sorted tutorial", () => {
    const library = parseMarkdownLibrary(
      [
        { path: "10.md", content: "# Ten\n\n## A\n" },
        { path: "2.md", content: "# Two\n\n## B\n" },
      ],
      { rootName: "Course" },
    );
    expect(library.books).toHaveLength(1);
    expect(library.books[0].title).toBe("Course");
    expect(library.books[0].units.map((unit) => unit.relativePath)).toEqual(["2.md", "10.md"]);
  });

  it("recognizes a full library by top-level directories and excludes code files", () => {
    const library = parseMarkdownLibrary(
      [
        { path: "math/01.md", content: "# Algebra\n\n## Linear\n" },
        { path: "math/10.md", content: "# Geometry\n" },
        { path: "physics/01.md", content: "# Mechanics\n" },
        { path: "math/example.ts", content: "export const answer = 42;" },
      ],
      { rootName: "Lessons" },
    );
    expect(library.name).toBe("Lessons");
    expect(library.books.map((book) => book.title).sort()).toEqual(["math", "physics"]);
    expect(library.books.find((book) => book.title === "math")?.units.map((unit) => unit.title)).toEqual([
      "Algebra",
      "Geometry",
    ]);
    expect(library.stats.ignoredFileCount).toBe(1);
    expect(library.ignoredFiles[0]).toMatchObject({ path: "math/example.ts", reason: "code_file" });
  });

  it("marks a missing image without rejecting readable Markdown", () => {
    const library = parseMarkdownLibrary(
      [{ path: "book.md", content: "# Book\n\n![diagram](images/missing.png)\n" }],
      { mode: "single" },
    );
    const unit = library.books[0].units[0];
    expect(unit.resourceReferences[0].status).toBe("missing");
    expect(unit.diagnostics.map((item) => item.code)).toContain("resource_missing");
    expect(library.stats.missingResourceCount).toBe(1);
  });

  it("blocks external images while preserving the document", () => {
    const library = parseMarkdownLibrary(
      [{ path: "book.md", content: "# Book\n\n![remote](https://example.com/image.png)\n" }],
      { mode: "single" },
    );
    const reference = library.books[0].units[0].resourceReferences[0];
    expect(reference.status).toBe("external_blocked");
    expect(library.books[0].units[0].diagnostics.map((item) => item.code)).toContain(
      "resource_external_blocked",
    );
  });
  it("hashes available resources and records referencing units", () => {
    const library = parseMarkdownLibrary(
      [
        { path: "book.md", content: "# Book\n\n![cover](images/cover.png)\n" },
        { path: "images/cover.png", content: imageBytes },
      ],
      { mode: "single" },
    );
    const book = library.books[0];
    expect(book.resources[0].path).toBe("images/cover.png");
    expect(book.resources[0].sizeBytes).toBe(imageBytes.length);
    expect(book.resources[0].sha256).toHaveLength(64);
    expect(book.resources[0].referencedBy).toEqual([book.units[0].id]);
  });

  it("accepts local SVG images for img-only offline rendering", () => {
    const library = parseMarkdownLibrary(
      [
        { path: "book.md", content: "# Book\n\n![diagram](images/diagram.svg)\n" },
        { path: "images/diagram.svg", content: '<svg xmlns="http://www.w3.org/2000/svg"></svg>' },
      ],
      { mode: "single" },
    );
    const reference = library.books[0].units[0].resourceReferences[0];
    expect(reference.status).toBe("available");
    expect(library.books[0].resources[0].mediaType).toBe("image/svg+xml");
  });

  it("produces deterministic IDs for identical input", () => {
    const files = [{ path: "book.md", content: "# Book\n\n## Section\n" }];
    const first = parseMarkdownLibrary(files, { mode: "single" });
    const second = parseMarkdownLibrary(files, { mode: "single" });
    expect(second.contentHash).toBe(first.contentHash);
    expect(second.books[0].id).toBe(first.books[0].id);
    expect(second.books[0].units[0].id).toBe(first.books[0].units[0].id);
  });

  it("supports direct document parsing with explicit resource availability", () => {
    const unit = parseMarkdownDocument(
      {
        path: "notes/one.md",
        content: encodeUtf8("# One\n\n![alt](images/x.png)\n"),
      },
      {
        resources: [{ path: "notes/images/x.png", content: imageBytes }],
      },
    );
    expect(unit.title).toBe("One");
    expect(unit.resourceReferences[0].status).toBe("available");
  });
});