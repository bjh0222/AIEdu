import { describe, expect, it } from "vitest";
import { topOpenLayer } from "./back-stack";

describe("topOpenLayer", () => {
  it("closes an open sheet before leaving the reader", () => {
    expect(topOpenLayer(new Set(["toc"]))).toBe("toc");
    expect(topOpenLayer(new Set(["search", "settings"]))).toBe("search");
    expect(topOpenLayer(new Set())).toBeNull();
  });
});
