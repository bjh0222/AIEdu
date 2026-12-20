import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./platform", () => ({
  readerSyncAsset: vi.fn(),
  readerSyncLogin: vi.fn(),
  readerSyncMaterialContent: vi.fn(),
  readerSyncMaterialText: vi.fn(),
  readerSyncSnapshot: vi.fn(),
  readerSyncStatus: vi.fn(),
}));

import { readerSyncLogin, readerSyncSnapshot, readerSyncStatus } from "./platform";
import {
  compatibleSyncEtag,
  normalizeReaderError,
  normalizeSyncEtag,
  pairReader,
  readSyncEtag,
  rememberSyncEtag,
  SYNC_ETAG_KEY,
  syncReaderLibrary,
} from "./sync";

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

describe("normalizeReaderError", () => {
  it("preserves native code, stage and retryability from Tauri objects", () => {
    expect(normalizeReaderError({
      code: "READER_DEVICE_UNAUTHORIZED",
      message: "需要重新配对",
      stage: "snapshot",
      retryable: false,
      nativeCode: "READER_DEVICE_UNAUTHORIZED",
    })).toEqual({
      code: "READER_DEVICE_UNAUTHORIZED",
      message: "需要重新配对",
      stage: "snapshot",
      retryable: false,
      nativeCode: "READER_DEVICE_UNAUTHORIZED",
    });
  });

  it("uses the native code as the primary code when only native_code is present", () => {
    expect(normalizeReaderError({ native_code: "READER_DEVICE_UNAUTHORIZED", stage: "snapshot", retryable: false })).toMatchObject({
      code: "READER_DEVICE_UNAUTHORIZED",
      nativeCode: "READER_DEVICE_UNAUTHORIZED",
      stage: "snapshot",
      retryable: false,
    });
  });

  it("extracts a stable code from a native error string", () => {
    const error = normalizeReaderError("同步服务拒绝请求：HTTP_503（503）", "snapshot");
    expect(error.code).toBe("HTTP_503");
    expect(error.stage).toBe("snapshot");
    expect(error.retryable).toBe(true);
  });

  it("drops a cached ETag when its owner does not match the current session", () => {
    expect(compatibleSyncEtag('"hash"', "owner-old", "owner-new")).toBe("");
    expect(compatibleSyncEtag('"hash"', "owner-current", "owner-current")).toBe('"hash"');
    expect(compatibleSyncEtag("", "owner-current", "owner-current")).toBe("");
  });

  it("normalizes legacy and weak ETags to the quoted snapshot contract", () => {
    const digest = "a".repeat(64);
    expect(normalizeSyncEtag(digest)).toBe(`"${digest}"`);
    expect(normalizeSyncEtag(`W/"${digest}"`)).toBe(`"${digest}"`);
    expect(normalizeSyncEtag(`"${digest}"`)).toBe(`"${digest}"`);
    expect(normalizeSyncEtag("legacy-cache-value")).toBe("");
    expect(normalizeSyncEtag("")).toBe("");
  });

  it("persists a normalized ETag and reads it back for the second sync", () => {
    const digest = "b".repeat(64);
    rememberSyncEtag(digest, "owner-current");
    expect(localStorage.getItem(SYNC_ETAG_KEY)).toBe(`"${digest}"`);
    expect(readSyncEtag()).toBe(`"${digest}"`);
  });

  it("reuses the persisted ETag on a second sync and accepts a 304 response", async () => {
    const digest = "c".repeat(64);
    const status = {
      configured: true,
      serverUrl: "http://127.0.0.1:8010",
      deviceId: "device-1",
      deviceName: "Reader",
      ownerId: "owner-current",
      ownerDisplayName: "当前用户",
      lastSyncAt: "",
    };
    rememberSyncEtag(digest, "owner-current");
    vi.mocked(readerSyncStatus).mockResolvedValue(status);
    vi.mocked(readerSyncSnapshot).mockResolvedValue({
      notModified: true,
      etag: `"${digest}"`,
      snapshot: null,
    });

    const result = await syncReaderLibrary([], [], [], readSyncEtag(), "owner-current");

    expect(readerSyncSnapshot).toHaveBeenCalledWith(`"${digest}"`);
    expect(result.notModified).toBe(true);
    expect(result.etag).toBe(`"${digest}"`);
  });

  it("clears both local ETag cache keys after successful pairing", async () => {
    localStorage.setItem(SYNC_ETAG_KEY, '"hash"');
    localStorage.setItem("aiedu.reader.sync.owner.v1", "owner-current");
    vi.mocked(readerSyncLogin).mockResolvedValue({
      configured: true,
      serverUrl: "http://127.0.0.1:8010",
      deviceId: "device-1",
      deviceName: "Reader",
      ownerId: "owner-current",
      ownerDisplayName: "当前用户",
      lastSyncAt: "",
    });

    await pairReader("http://127.0.0.1:8010", "RDR-AAAAA-AAAAA", "Reader");

    expect(localStorage.getItem(SYNC_ETAG_KEY)).toBeNull();
    expect(localStorage.getItem("aiedu.reader.sync.owner.v1")).toBeNull();
  });
});
