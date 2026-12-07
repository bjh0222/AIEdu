import { describe, expect, it } from "vitest";
import { normalizeReaderError } from "./sync";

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
});
