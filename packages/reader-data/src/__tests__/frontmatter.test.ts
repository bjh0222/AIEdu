import { describe, expect, it } from "vitest";

import { parseFrontMatter, sha256Text } from "../index";

function metadataSource(body: string, hash: string): string {
  return [
    "---",
    "aiedu_reader:",
    "  schema: aiedu.reader.markdown.v1",
    '  task_id: "task-1"',
    '  artifact_id: "artifact-1"',
    '  version_id: "version-1"',
    "  version: 3",
    `  content_hash: "${hash}"`,
    '  quality_scope: "correctness_only.v1"',
    '  delivery_status: "draft"',
    "---",
    body,
  ].join("\n");
}

describe("parseFrontMatter", () => {
  it("treats front matter as optional", () => {
    const result = parseFrontMatter("# Title\n\nBody");
    expect(result.present).toBe(false);
    expect(result.metadataStatus).toBe("absent");
    expect(result.verification.status).toBe("not_declared");
    expect(result.body).toBe("# Title\n\nBody");
  });

  it("verifies a matching content hash without changing the body", () => {
    const body = "# Title\n\n正文\n";
    const result = parseFrontMatter(metadataSource(body, sha256Text(body)));
    expect(result.present).toBe(true);
    expect(result.body).toBe(body);
    expect(result.metadata?.taskId).toBe("task-1");
    expect(result.metadata?.version).toBe(3);
    expect(result.verification.status).toBe("verified");
    expect(result.verification.matches).toBe(true);
  });

  it("keeps readable content when the hash does not match", () => {
    const body = "# Title\n\nChanged\n";
    const result = parseFrontMatter(metadataSource(body, "0".repeat(64)));
    expect(result.body).toBe(body);
    expect(result.verification.status).toBe("unverified_import");
    expect(result.verification.matches).toBe(false);
    expect(result.diagnostics.map((item) => item.code)).toContain("content_hash_mismatch");
  });

  it("marks unsupported metadata as unverified rather than rejecting the document", () => {
    const source = "---\naiedu_reader:\n  schema: other.v1\n---\n# Title\n";
    const result = parseFrontMatter(source);
    expect(result.metadataStatus).toBe("invalid");
    expect(result.verification.status).toBe("unverified_import");
    expect(result.body).toBe("# Title\n");
  });
});