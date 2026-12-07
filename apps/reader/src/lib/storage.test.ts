import { describe, expect, it } from "vitest";
import type { ReaderBook, ReaderMaterial } from "./model";
import { mergeReaderSnapshot, type ReaderSyncSnapshot } from "./sync";
import type { NativeSyncStatus } from "./platform";
import { ReaderRepository, type ReaderSyncMetadata } from "./storage";

const STATUS: NativeSyncStatus = {
  configured: true,
  serverUrl: "https://reader.example.test",
  deviceId: "device-1",
  deviceName: "测试设备",
  ownerId: "owner-1",
  ownerDisplayName: "测试用户",
  lastSyncAt: "",
};

function book(id: string, artifactId?: string): ReaderBook {
  return {
    id,
    title: id,
    rootName: id,
    importedAt: "2026-12-06T00:00:00.000Z",
    contentHash: `hash-${id}`,
    units: [{
      id: `${id}-unit`,
      title: "第一章",
      order: 1,
      sourceName: `${id}.md`,
      markdown: "# 第一章\n\n正文",
      headings: [],
      contentHash: `unit-${id}`,
    }],
    assets: [],
    ...(artifactId ? { source: "sync" as const, remoteArtifactId: artifactId } : {}),
    warnings: [],
    sourceFiles: [`${id}.md`],
  };
}

function material(id: string, text = "资料"): ReaderMaterial {
  return {
    id,
    goalId: "goal-1",
    taskTitle: "任务",
    kind: "reference",
    filename: `${id}.md`,
    ext: ".md",
    contentType: "text/markdown",
    size: text.length,
    status: "ready",
    extractStatus: "ok",
    errorMessage: "",
    charCount: text.length,
    sourceCharCount: text.length,
    sha256: "a".repeat(64),
    extractedSha256: "b".repeat(64),
    note: "",
    createdAt: "2026-12-06T00:00:00.000Z",
    updatedAt: "2026-12-06T00:00:00.000Z",
    text,
    integrity: "verified",
  };
}

function metadata(etag: string, tombstones: ReaderSyncMetadata["tombstones"] = []): ReaderSyncMetadata {
  return {
    schema: "aiedu.reader.sync.local.v1",
    etag,
    ownerId: STATUS.ownerId,
    syncedAt: "2026-12-06T00:00:00.000Z",
    issues: [],
    tombstones,
  };
}

function snapshot(version = 1, includeTutorial = true): ReaderSyncSnapshot {
  return {
    schema: "aiedu.reader.sync.v1",
    snapshot_id: `snapshot-${version}`,
    owner: { id: STATUS.ownerId },
    tutorials: includeTutorial ? [{
      task_id: "task-1",
      artifact_id: "artifact-1",
      version_id: `version-${version}`,
      version,
      title: "同步教程",
      content_hash: `content-${version}`,
      quality_scope: "correctness_only.v1",
      quality_status: "not_run",
      calibration_status: "not_calibrated",
      professional_certification: false,
      delivery_status: "draft",
      updated_at: "2026-12-06T00:00:00.000Z",
      units: [{
        unit_id: "unit-1",
        title: "第一章",
        body: `# 第一章 v${version}\n\n正文`,
        content_hash: `unit-content-${version}`,
        assets: [],
      }],
    }] : [],
    materials: [],
    issues: [],
  };
}

describe("ReaderRepository", () => {
  it("keeps the previous library when replacing and restores it", async () => {
    const repository = await ReaderRepository.open(`reader-test-${crypto.randomUUID()}`);
    await repository.replaceLibrary([{ id: "a" }]);
    await repository.replaceLibrary([{ id: "b" }]);
    expect((await repository.getLibrary<{ id: string }>())?.books).toEqual([{ id: "b" }]);
    expect((await repository.getPreviousLibrary<{ id: string }>())?.books).toEqual([{ id: "a" }]);
    const restored = await repository.restorePreviousLibrary<{ id: string }>();
    expect(restored?.books).toEqual([{ id: "a" }]);
    expect((await repository.getLibrary<{ id: string }>())?.books).toEqual([{ id: "a" }]);
    repository.close();
  });

  it("commits library, materials and sync metadata in one transaction", async () => {
    const repository = await ReaderRepository.open(`reader-test-${crypto.randomUUID()}`);
    const syncMetadata = metadata("etag-1");
    await repository.commitSync({
      books: [book("local")],
      materials: [material("m1", "第一份资料")],
      metadata: syncMetadata,
    });

    expect((await repository.getLibrary<ReaderBook>())?.books.map((item) => item.id)).toEqual(["local"]);
    expect((await repository.getAll<ReaderMaterial>("materials")).map((item) => item.id)).toEqual(["m1"]);
    expect(await repository.getSyncMetadata()).toEqual(syncMetadata);
    repository.close();
  });

  it("rolls back library, materials and sync metadata when the transaction fails", async () => {
    const repository = await ReaderRepository.open(`reader-test-${crypto.randomUUID()}`);
    const original = metadata("etag-original");
    await repository.commitSync({
      books: [book("old")],
      materials: [material("old-material", "旧资料")],
      metadata: original,
    });

    const invalidMaterial = { ...material("bad-material"), invalid: () => undefined } as unknown as ReaderMaterial;
    let failed = false;
    try {
      await repository.commitSync({
        books: [book("new")],
        materials: [invalidMaterial],
        metadata: metadata("etag-new"),
      });
    } catch {
      failed = true;
    }

    expect(failed).toBe(true);
    expect((await repository.getLibrary<ReaderBook>())?.books.map((item) => item.id)).toEqual(["old"]);
    expect((await repository.getAll<ReaderMaterial>("materials")).map((item) => item.id)).toEqual(["old-material"]);
    expect(await repository.getSyncMetadata()).toEqual(original);
    repository.close();
  });

  it("tombstones a removed synced book and keeps progress plus bookmarks", async () => {
    const repository = await ReaderRepository.open(`reader-test-${crypto.randomUUID()}`);
    const synced = book("sync-book", "artifact-1");
    await repository.commitSync({
      books: [synced],
      materials: [material("m1")],
      metadata: metadata("etag-1"),
    });
    await repository.set("progress", synced.id, { bookId: synced.id, unitId: "unit-1", scrollRatio: 0.4, updatedAt: "2026-12-06T00:00:00.000Z" });
    await repository.set("bookmarks", synced.id, [{ id: "bm1", bookId: synced.id, unitId: "unit-1", label: "第一章", scrollRatio: 0.4, createdAt: "2026-12-06T00:00:00.000Z" }]);

    expect(await repository.removeSyncedBook<ReaderBook>(synced.id, "artifact-1", STATUS.ownerId)).toEqual([]);
    const stored = await repository.getSyncMetadata();
    expect(stored?.tombstones).toEqual([expect.objectContaining({ artifactId: "artifact-1", bookId: synced.id })]);
    expect(await repository.get("progress", synced.id)).toMatchObject({ scrollRatio: 0.4 });
    expect(await repository.get("bookmarks", synced.id)).toHaveLength(1);

    const blocked = await mergeReaderSnapshot(snapshot(1), STATUS, [synced], [], stored?.tombstones ?? [], "etag-2");
    expect(blocked.books).toHaveLength(0);

    const afterServerDeletion = await mergeReaderSnapshot(snapshot(1, false), STATUS, [synced], [], stored?.tombstones ?? [], "etag-3");
    expect(afterServerDeletion.books).toHaveLength(0);
    const untombstoned = await mergeReaderSnapshot(snapshot(1, false), STATUS, [synced], [], [], "etag-3b");
    expect(untombstoned.books).toHaveLength(1);
    expect(untombstoned.books[0]).toMatchObject({ id: synced.id, remoteMissing: true });
    const afterReappearance = await mergeReaderSnapshot(snapshot(1), STATUS, [], [], afterServerDeletion.tombstones, "etag-4");
    expect(afterReappearance.books).toHaveLength(0);
    repository.close();
  });

  it("keeps a same-artifact local import when remote materialization fails", async () => {
    const local = {
      ...book("local-artifact"),
      version: { schema: "aiedu.reader.markdown.v1" as const, artifactId: "artifact-1" },
    };
    const malformed = snapshot(1);
    malformed.tutorials![0].units = [];
    const merged = await mergeReaderSnapshot(malformed, STATUS, [local], [], [], "etag-local-fallback");
    expect(merged.books.some((item) => item.id === local.id)).toBe(true);
    expect(merged.issues).toContainEqual(expect.objectContaining({ code: "CLIENT_TUTORIAL_MATERIALIZE_FAILED" }));
  });
  it("keeps R0 and F0 as a union and retains a prior synced book missing from a new snapshot", async () => {
    const local = book("local-import");
    const prior = book("prior-sync", "artifact-1");
    const merged = await mergeReaderSnapshot(snapshot(1), STATUS, [local, prior], [], [], "etag-union");
    expect(merged.books.some((item) => item.id === local.id)).toBe(true);
    expect(merged.books.some((item) => item.remoteArtifactId === "artifact-1")).toBe(true);
    expect(merged.books).toHaveLength(2);

    const newer = await mergeReaderSnapshot(snapshot(2), STATUS, merged.books, [], [], "etag-union-2");
    expect(newer.books.some((item) => item.id === local.id)).toBe(true);
    expect(newer.books.some((item) => item.remoteArtifactId === "artifact-1")).toBe(true);
    expect(newer.books.find((item) => item.remoteArtifactId === "artifact-1")?.units[0].markdown).toContain("v2");

    const missing = await mergeReaderSnapshot(snapshot(2, false), STATUS, newer.books, [], [], "etag-union-3");
    expect(missing.books.some((item) => item.id === local.id)).toBe(true);
    expect(missing.books.some((item) => item.remoteArtifactId === "artifact-1")).toBe(true);
    expect(missing.books.find((item) => item.remoteArtifactId === "artifact-1")?.remoteMissing).toBe(true);
  });
  it("updates a synced book without changing its id or losing progress and bookmarks", async () => {
    const repository = await ReaderRepository.open(`reader-test-${crypto.randomUUID()}`);
    const first = await mergeReaderSnapshot(snapshot(1), STATUS, [], [], [], "etag-1");
    await repository.commitSync({ books: first.books, materials: first.materials, metadata: metadata("etag-1") });
    const bookId = first.books[0].id;
    await repository.set("progress", bookId, { bookId, unitId: "unit-1", scrollRatio: 0.65, updatedAt: "2026-12-06T00:00:00.000Z" });
    await repository.set("bookmarks", bookId, [{ id: "bm1", bookId, unitId: "unit-1", label: "第一章", scrollRatio: 0.65, createdAt: "2026-12-06T00:00:00.000Z" }]);

    const updated = await mergeReaderSnapshot(snapshot(2), STATUS, first.books, [], first.tombstones, "etag-2");
    expect(updated.books).toHaveLength(1);
    expect(updated.books[0].id).toBe(bookId);
    expect(updated.books[0].units[0].markdown).toContain("v2");
    await repository.commitSync({ books: updated.books, materials: updated.materials, metadata: metadata("etag-2") });

    expect(await repository.get("progress", bookId)).toMatchObject({ scrollRatio: 0.65 });
    expect(await repository.get("bookmarks", bookId)).toHaveLength(1);
    expect((await repository.getSyncMetadata())?.etag).toBe("etag-2");
    repository.close();
  });
});
