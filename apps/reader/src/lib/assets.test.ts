import { describe, expect, it, vi } from "vitest";
import { ReaderAssetUrls } from "./assets";

describe("ReaderAssetUrls", () => {
  it("resolves only registered local assets and releases URLs", () => {
    const create = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:reader-asset");
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const registry = new ReaderAssetUrls();
    registry.register([{ path: "sample/images/a.png", mime: "image/png", bytes: new Uint8Array([1, 2, 3]) }]);
    expect(registry.resolve("images/a.png")).toBe("blob:reader-asset");
    expect(registry.resolve("./images/a%2Epng")).toBe("blob:reader-asset");
    expect(registry.resolve("https://example.com/a.png")).toBeUndefined();
    registry.clear();
    expect(registry.resolve("images/a.png")).toBeUndefined();
    expect(revoke).toHaveBeenCalledWith("blob:reader-asset");
    create.mockRestore();
  });
});
